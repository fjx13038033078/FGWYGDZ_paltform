"""提前批专用的扫描要件索引。不写回共享解析块，不认定文件/印章效力。

调用方只能从 for_item 取本条款的未确认文字。卷别是检索提示，不是文书身份。
"""
import re
import hashlib
import json
from collections import defaultdict
from typing import NamedTuple

import veto_evidence as ve

LABEL = "OCR 待人工复核"
MATERIAL = {
    "approval": "批复", "fiscal": "财评报告／免财评说明", "land": "用地意见",
    "environment": "环评意见", "post": "公益岗专项承诺函", "fund": "配套资金承诺函",
    "other": "其他前期要件", "simplification": "简化审批专项证明",
}
SCOPE = {
    "V1": {"fiscal", "approval"}, "V2": {"approval"}, "V3": {"approval"},
    "V10": {"post"}, "S12": {"approval"}, "S13": {"land", "environment", "other", "fund"},
    "S11": {"fund"}, "S14": {"approval", "fund", "simplification", "land", "environment"},
}
# 看题名而非泛搜全文：引述批复、列出附件、请求出具意见都不是文书本体。
# 「可研代初设」的批复和报告是同一阶段，括号里的代初步设计仍算可研批复。
_DAI = r"(?:[（(]代(?:初步设计|初设)[)）])?"
APPROVAL = re.compile(
    r"关于[^。；：:]{2,180}?(?P<subject>可行性研究报告|可研报告|初步设计(?:及概算)?|初设文件)"
    + _DAI + r"的?批复")
DOC = [
    ("post", r"(?:公益性?(?:管护)?岗位|管护岗位|公益岗)[^。；：:]{0,24}承诺[函书]"),
    ("fiscal", r"(?:免[予于]|不再|无需)(?:进行|开展)?财政(?:预算|投资)?评审[^。；：:]{0,15}(?:说明|函|通知)|财政(?:预算|投资)?评审(?:报告|意见|结论)"),
    ("land", r"(?:用地|规划选址|预审(?:与|和|及)选址)[^。；：:]{0,25}(?:意见书|意见的函|意见函|复函|说明|批复)"),
    ("environment", r"(?:环评|环境影响)[^。；：:]{0,36}(?:复意见|复函|复的函|意见函|情况说明|批复|意见书|意见的函|登记表)"),
    ("fund", r"(?:配套|自筹)资金[^。；：:]{0,14}承诺[函书]"),
    ("simplification", r"(?:简易审批|简化(?:审批|手续)|合并办理)[^。；：:]{0,24}(?:证明|说明|决定|批复|复函)"),
    ("other", r"(?:节能审查|水土保持|防洪影响|使用林地|社会稳定风险|社会稳定|真实性|未重复申报)[^。；：:]{0,24}(?:情况说明|风险评估报告|批复|许可决定|承诺[书函]|评估报告)"),
]
CONTINUED = re.compile(r"(?:^|[。；;])(?:[一二三四五六七八九十]+[、.]|[（(]\d+[）)])|(?:^|[。；;])(?:项目劳务用工组织方式|本批复|此文有效期)|^建设工期[：:]")


def flat(s):
    return re.sub(r"\s+", "", str(s or ""))


def classify(text):
    # 主送单位后的请示题名/引用不作发文标题。扫描换行不能切断标题。
    head = re.split(r"[：:。；;]", flat(text), maxsplit=1)[0][:260]
    if (not head or re.search(r"目录|要件清单|\.{3,}|…{2,}|编制依据|^根据|^依据|^按照", head)
            or re.search(r"(?:请示|批复申请|申请报告)$", head)
            or re.search(r"(?:拟附|附件[：:、\d一二三四五六七八九十]|已取得|待办理|应提交)", head[:30])):
        return None
    m = APPROVAL.search(head)
    if m and not re.search(r"申请|请示|根据|依据", head[:m.start()] + head[m.end():]):
        return "approval", ("design" if m["subject"].startswith(('初步设计', '初设文件')) else "feasibility")
    for kind, pattern in DOC:
        if re.search(pattern, head):
            if kind == "fund" and re.match(r"^(?:级)?配套资金承诺函[（(].{0,28}号[）)]", head):
                # 批复续页可能从支撑性文件列表中间起行。
                continue
            if kind == "environment" and "建设项目环境影响登记表" in head and not (
                    head.startswith("建设项目环境影响登记表") or
                    ("设计说明书" in head[:90] and re.search(r"登记表.{0,100}(?:建设单位|建设地点|项目投资)", flat(text)[:300]))):
                continue
            # 申请出具与受理机关的复函要区分。
            if re.search(r"申请出具|申请办理", head) and not re.search(r"函复意见|复函|批复|复意见", head):
                continue
            if head.startswith(("本项目", "该项目", "需提供", "已提供")):
                continue
            return kind, None
    return None


def _report_names(blocks, vols):
    pages = ve.pages_of(ve.volume_map(vols).get("ky_text"))
    names = set()
    for b in blocks:
        if b.get("type") != "text" or ve.policy(b) or (pages and b.get("page_pdf") not in pages):
            continue
        # 保留跨行项目名，但不拼接不同项目/字段。
        m = re.match(r"(?:[（(]?[一二三四五六七八九十\d.]+[）).、]?)?项目名称[：:]([^。；：:]{2,110}?项目)(?:$|[。；]|[一二三四五六七八九十\d]+[.、])", flat(b.get("text")))
        if m:
            names.add(m[1])
    return names


def _identity(text, names):
    """合并发文可覆盖多个项目；仅与本项目全称匹配才允许作跨件比较。"""
    if len(names) == 1 and next(iter(names)) in flat(text):
        return "full_name"
    return "unverified"


class MaterialPage(NamedTuple):
    page: int
    kind: str
    stage: str | None
    title_page: int


def locate(page, text, previous=None):
    """文件题名或紧接同一批复的实质条款；分卷与预检共用边界。"""
    heading = classify(text)
    if heading:
        return MaterialPage(page, *heading, page)
    if (previous and previous.kind == "approval" and page == previous.page + 1
            and page - previous.title_page <= 5):
        compact = flat(text)
        if CONTINUED.search(compact) and not re.search(
                r"关于|申请核准表|项目总概算表|批复申请|^附件|^目录|^第一章", compact[:100]):
            return previous._replace(page=page)
    return None


def collect(scan, blocks, vols, excluded_pages=(), *, include_confirmed=False):
    """scan 必须来自 scan_review.load（它会验证源 PDF 指纹）。

    支持已确认/数字首页引领未确认的扫描续页；不跨失败页、另件标题或不明间隔。
    """
    pages = {p["page"]: p for p in scan.get("pages", []) if isinstance(p.get("page"), int)}
    if not pages:
        return []
    digital = defaultdict(list)
    for b in blocks:
        if b.get("type") == "text" and not ve.policy(b):
            digital[b.get("page_pdf")].append(b.get("text") or "")
    names = _report_names(blocks, vols)
    excluded = set(excluded_pages)
    out, previous, ident = [], None, "unverified"
    for n, p in sorted(pages.items()):
        if n in excluded or p.get("status") == "OCR失败":
            previous = None
            continue
        scanned = p.get("status") == "OCR已提取"
        text = (p.get("text") or "") if scanned else "\n".join(digital.get(n, []))
        previous = locate(n, text, previous)
        if previous is None:
            continue
        kind, stage, title_page = previous.kind, previous.stage, previous.title_page
        if n == title_page:
            ident = _identity(text, names)
            if kind == "approval":
                # 正文可能另行引用其他项目，只以发文题名（合并件以题名+项目名单）绑定工期。
                title = APPROVAL.search(re.split(r"[：:。；;]", flat(text), maxsplit=1)[0])
                ident = _identity(title[0] if title else "", names)
        if not scanned or (p.get("confirmed") and not include_confirmed) or not text.strip():
            continue
        material = ("可研批复" if stage == "feasibility" else "初设批复") if kind == "approval" else MATERIAL[kind]
        confirmed=bool(p.get("confirmed"))
        out.append({
            "block_id": f"p{n:04d}-"+("ocrtext" if confirmed else "preocr"), "page_pdf": n, "type": "text",
            "text": text, "chapter_path": [("OCR 文字已核" if confirmed else LABEL) + "·" + material],
            "material_kind": kind, "material": material, "stage": stage,
            "identity": ident, "title_page": title_page, "evidence_status": "ocr_text_confirmed" if confirmed else "ocr_pending",
            "ocr_provenance": {"engine": p.get("engine") or scan.get("engine"), "confirmed": confirmed},
        })
    return out


def for_item(index, qid, *, include_confirmed=False):
    return [b for b in index if b["material_kind"] in SCOPE.get(qid, ())
            and (include_confirmed or b["evidence_status"]=="ocr_pending")]


def stamp(candidates):
    # 后台 OCR 到达/更新、人工确认或批复归属变化时，旧 AI 建议均不匹配。
    return hashlib.sha256(json.dumps(candidates,ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:20]


def cite(block, pattern=None):
    """保留原始空白/换行；定位命中句而不是给出 OCR 全页或生成的摘要作为逐字引文。"""
    text = block["text"]
    indices = [i for i, c in enumerate(text) if not c.isspace()]
    match = re.search(pattern, flat(text)) if pattern else None
    if match and match.end() > match.start():
        a, z = indices[match.start()], indices[match.end()-1]+1
        a = max(text.rfind("。", 0, a)+1, a-32)
        end = text.find("。", z)
        z = min(end+1 if end >= 0 else len(text), z+110)
        quote = text[a:z].strip()
    else:
        quote = text[:160].strip()
    return ve.ref(block, quote)


def describe(refs):
    return "、".join(dict.fromkeys(f"{r['material']} p{r['page']}" for r in refs))


# 子项先取对应文书，再取该文书的实质条款；不用一页机构名称充当整份合规结论。
PART = {
    "S12-1": ("approval", r"竞争性磋商|竞争性谈判|村民自建|务工组织|赈济模式|能用人工", "核政策要求、实际承接方式和综合赈济模式。"),
    "S12-2": ("approval", r"吸纳务工人数|劳务报酬|重点群体", "核吸纳总数与重点群体分项、劳务报酬及占比；总数不代替分项。"),
    "S12-3": ("approval", None, "须比对同项目、同阶段的批复和报告。"),
    "S13-1": ("land", r"不涉及新增建设用地|不占用|无需办理|同意选址", "分别核用地结论、基本农田与生态红线；不新增用地不等于两线均已核。"),
    "S13-2": ("environment", r"不纳入.{0,15}环境影响评价管理|无需办理|予以批复|备案号", "核主管部门意见、适用工程内容及手续；不纳入环评管理的函不能当作未附环评意见。"),
    "S13-3": ("other", r"无需办理|不涉及|真实性|风险评估|节能审查", "逐件核适用性；节能或稳评不能代替水保、林地等许可。"),
    "S13-4": ("fund", r"(?:由县财政|配套解决|及时到位|隐性债务)", "分别核资金渠道、到位时限及不新增债务承诺。"),
}


def score_lead(part, candidates, v3):
    config = PART.get(part["id"])
    if not config:
        return None
    kind, rx, prompt = config
    scoped = [b for b in candidates if b["material_kind"]==kind]
    if not scoped:
        return None
    # 独立的已核差异照常处理，不能靠任一未核扫描附件消除。
    if part.get("kind")=="v3_consistency_link" and v3.get("status") in ("pass","fail"):
        return None
    pages = [b for b in scoped if rx and re.search(rx, flat(b["text"]))] or scoped[:1]
    refs = [cite(b, rx) for b in pages[:4]]
    if part.get("kind")=="v3_consistency_link":
        checks = [c for c in v3.get("business_checks", []) if c.get("field")=="duration"]
        if checks:
            refs = [e for c in checks for e in c["evidence"]]
            prompt = " ".join(c["reason"] for c in checks)
    loc = describe([r for r in refs if r.get("material")]) or describe([cite(scoped[0])])
    status_label = LABEL if any(b["evidence_status"]=="ocr_pending" for b in scoped) else "OCR 文字已核，文书效力待核"
    # 告诉评审具体还差什么；只陈述该候选文本中读到/未读到，不把省略表述等同于违法。
    content="\n".join(flat(b["text"]) for b in scoped)
    missing=[]
    if part["id"]=="S13-1":
        missing=[w for w in ("永久基本农田","生态保护红线") if w not in content]
    elif part["id"]=="S13-4":
        if not re.search(r"及时到位|足额到位|(?:于|在).{0,18}(?:日前|之前|前到位)",content):
            missing=["资金到位时限"]
    if missing:
        prompt+=" 当前候选正文未读出："+"、".join(missing)+"。"
    if any(r.get("identity")=="unverified" for r in refs):
        prompt += " 文件与本项目的对应关系待核。"
    return {"id":part["id"], "label":part["label"], "kind":part["kind"],
            "max_points":float(part["points"]), "earned":None, "status":"manual",
            "need_human":True, "evidence":refs,
            "reason":f"{status_label}（{loc}）。{prompt}请核原件后定分。"}
