"""提前批 AI 复核：优先送同一判断的证据，按预算补上下文，并单独标明未核 OCR。"""
import hashlib
import json
import os
import re
import threading
import time
import uuid

import audit_ai
import preaudit
import rule_config
import score_engine
import scan_precheck
import pre_review_scope
import pre_decision
import survey_ai_scope

SYSTEM = audit_ai.SYSTEM

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_ROOT = os.path.join(HERE, "..", "..", "output", "_web")
_CACHE_LOCK = threading.Lock()


def _save_cache_entry(cache_path, qid, entry):
    from review_storage import write_json
    with _CACHE_LOCK:
        try:
            with open(cache_path, encoding="utf-8") as fh:
                cache = json.load(fh)
        except (OSError, ValueError):
            cache = {}
        previous = cache.get(qid)
        if isinstance(previous,dict):
            entry['history'] = [*previous.get('history',[]), pre_decision.receipt(previous)]
        cache[qid] = entry
        folder = os.path.dirname(cache_path)
        os.makedirs(folder, exist_ok=True)
        write_json(cache_path, cache, indent=1)


MAX_CHARS = 120000   # 长上下文默认上限（可在规则页 scoring_options.ai_max_chars 调整）
PER_HIT = 120        # 关键词命中大幅放宽（不再只抽26段丢信息）
BLOCK_CLIP = 4000    # 单段上限提升，避免长条款被腰斩

# 兼容兜底检索锚点；具体 AI 评审问题优先读取 review_rules.json 中用户可编辑的 ai_prompt
SPEC = {
    "V1": (r"申请中央|中央预算内|中央资金|申请上级资金|上级资金|劳务报酬|建安费|建安工程费|财政评审|不再评审",
           "三个数字是否同一项目、同一口径？劳务报酬占比的分子分母是否都是中央资金？可研与初设并存时分别列示对比。"),
    "V2": (r"可研批复|批复|概算|预算书|图纸目录|设计图纸|初步设计",
           "是否附本项目正式可研批复，以及初设/概算/图纸深度线索。"),
    "V3": (r"吸纳|务工|劳务报酬|项目总投资|中央资金|建设内容|组织模式|工期|建设期",
           "批复与报告在人数、报酬、总投资、中央资金、建设内容、组织模式及建设工期上是否一致？"),
    "V5": (r"常住人口|带动|重点群体|脱贫|监测|乡镇|受灾|救灾|建设地点|户籍人口|返乡农民工|退役军人|高校毕业生",
           "是否聚焦重点群体与重点地区？常住人口是否大于带动人数？建设地点是否分散？受灾证明是否齐全？"),
    "V6": (r"施工队|楼堂馆所|生产用房|大中型机械|交通工具|花草|苗木|种畜|化肥|管护岗位|道路宽度|桥梁|护坡|管涵|沟渠",
           "逐条区分政策引述与实际建设内容，核查负面清单及尺寸红线、批量采购与表格备注说明。"),
    "V7": (r"综合单价|单价|定额|工程量|晋建科字|154号|元/工日|土地整理|亩",
           "核查单项造价、必查计价文件（如晋建科字[2025]154号）、工日单价及亩均造价是否超基准红线。"),
    "V8": (r"总投资|中央资金|申请上级资金|建安|工程费用|其他费|预备费",
           "核查（总投资-中央资金）>（其他费+预备费）与建安费>中央资金两条严格大于不等式。"),
    "V9": (r"村民自建|劳务合作社|合作社|招投标|竞争性磋商|竞争性谈判|单一来源|委托施工|村委会|社区",
           "核查全文及批复关于施工承接方式与劳务组织模式（含村委会/社区等主体）是否完全统一。"),
    "V10": (r"公益岗|公益性岗位|折股|工资标准|岗位工种|资金渠道|承诺函",
            "公益岗/产业分红是否计入劳务报酬？工种、人数、工资标准、来源、资金渠道与专项承诺函是否齐全？"),
    "S1": (r"群众务工组织|务工需求|组织方式|人员安排|保障措施|班组|架构",
           "核查是否设专章及专章内务工需求、组织方式、人员安排、保障措施四要素完整度。"),
    "S2": (r"群众务工组织|领导小组|宣传|摸底|民主审议|报名|务工合同|考勤|监督",
           "逐项评估承接方式一致性、领导小组、宣传摸底与民主审议、报名/合同/考勤/监督全流程。"),
    "S3": (r"摸底|调查|常住人口|劳动力|重点群体|农业农村|人社|统计|应急|盖章|合作社|理事会",
           "核查部门盖章数据、项目村常住人口口径及乡镇村重点群体分析、台账与合作社情况。"),
    "S4": (r"吸纳|带动|重点群体|脱贫|监测|返乡|低收入|退役|高校|增收|收入",
           "核查带动人数与摸底互证，以及是否按各类重点群体分别分析增收效果（仅写总体人均增收应扣分）。"),
    "S5": (r"用工需求|劳务报酬测算|岗位|工日|概算|工程量",
           "核查是否设专章、测算要素完整度以及与工程量表、概算表是否对应。"),
    "S6": (r"人工|机械|工程量|人工挖|人工回填|机械费",
           "核查工程量表表头或工序行是否区分人工与机械，人工工序是否落到数量单价金额，有无倒推异常。"),
    "S7": (r"劳务报酬|概算|预算|估算|工日",
           "核查概算表是否细化到分部分项、单列劳务报酬并汇总、工日小数位是否异常。"),
    "S8": (r"岗位|工种|工日|工时|发放标准|工资标准|元/工日|劳务报酬|晋建科字|154号",
           "核查五要素闭合性、三表一致性及工日单价是否符合当地实际（注意250-300元/工日偏高）。"),
    "S9": (r"劳务报酬发放|发放对象|发放安排|监督管理",
           "核查是否设专章以及发放对象、发放安排、监督管理三项是否齐全。"),
    "S10": (r"一卡通|银行卡|转账|按月|每月|发放主体|财政局|财政所|施工单位|现金",
            "核查发放五要素及主体匹配性；施工单位直发或现金发放应提示扣分。"),
    "S11": (r"公示|公告|台账|考勤|监督|核查|资金保障|及时到位",
            "核查公示方式/地点/时限(>=7天)、资金保障（及时到位）与监督机制。"),
    "S12": (r"批复|政策要求|能用人工|承接方式|赈济模式|吸纳|重点群体|劳务报酬|工期",
            "核查批复五要点（含政策要求、赈济模式、重点群体人数）及与正文数据/工期一致性。"),
    "S13": (r"用地|选址|环评|永久基本农田|生态保护红线|稳评|节能|水土保持|资金承诺|不新增|债务|及时到位",
            "核查用地规划、环评、其他要件及资金承诺函（及时到位、不新增地方债务）的齐全与规范性。"),
    "S14": (r"简化|简易审批|合并办理|承诺函|配套资金|及时到位",
            "核查是否提供简化审批证明文件及配套资金承诺函（明确渠道与及时到位）。"),
}

SCHEMA = (
    '{"verdict":"pass|fail|partial|manual|insufficient","score":null,'
    '"sub_scores":[{"id":"启用子项ID","earned":null,"max":0,"reason":"本子项得分/扣分依据",'
    '"evidence":[{"block_id":"本子项所据完整块号","page":1,"quote":"逐字原句或表行"}]}],'
    '"reason":"说明原文事实、具体扣分点、差距及可执行整改",'
    '"evidence":[{"block_id":"原文方括号中完整块号","page":1,"quote":"该块逐字原文"}],'
    '"evidence_refs":["与evidence一致的完整块号"],'
    '"missing":["应补充的具体材料或字段"],"risks":["..."],"next_steps":["对应评分点的具体补查或整改动作"]}'
)

_TOC_LIKE = re.compile(r"(?:\.{3,}|…{2,}|·{3,})")


def _norm(t):
    return re.sub(r"\s+", "", t or "")


def _ranges(pages):
    ranges=[]
    for p in sorted(pages):
        if ranges and ranges[-1][1]+1==p:ranges[-1][1]=p
        else:ranges.append([p,p])
    return '、'.join(str(a) if a==b else f'{a}–{b}' for a,b in ranges)


def _fmt_table_full(b, max_table_chars=6000, focus_rows=()):
    """宽表保留原列（含备注）；长表优先原表头、被引用行及表尾，保留物理行号。"""
    cells = (b.get("table") or {}).get("cells") or []
    if not cells:
        return ""
    rows = {i: f"R{i}: " + " | ".join(str(c if c is not None else '').replace("\n"," ").strip() for c in row)
            for i, row in enumerate(cells, 1) if any(c is not None and str(c).strip() for c in row)}
    if sum(len(line)+1 for line in rows.values()) <= max_table_chars:
        return "[完整表格]\n" + "\n".join(rows.values())
    order = dict.fromkeys([*focus_rows, *list(rows)[:3], *list(rows)[-3:], *rows])
    selected, size = set(), 0
    for i in order:
        if i in rows and size + len(rows[i])+1 <= max_table_chars:
            selected.add(i)
            size += len(rows[i])+1
    return "[表格节选]\n" + "\n".join(rows[i] for i in sorted(selected))


def _fmt(b, focus=()):
    if b.get("type") == "table" or b.get("table"):
        t = _fmt_table_full(b, focus_rows=[r['row'] for r in focus if isinstance(r.get('row'),int)])
    else:
        t = re.sub(r"[ \t]+", " ", (b.get("text") or "").strip())
        if len(t) > BLOCK_CLIP:
            # 单原文块过长时优先引用的逐字句；不要只送开头又报告整块已覆盖。
            offsets = [t.find(re.sub(r"[ \t]+"," ",r['quote'])) for r in focus if r.get('quote')]
            at = next((i for i in offsets if i >= 0), 0)
            start = max(0, min(at-160, len(t)-BLOCK_CLIP))
            t = ("…" if start else "") + t[start:start+BLOCK_CLIP] + ("…" if start+BLOCK_CLIP < len(t) else "")
    chap = " / ".join(b.get("chapter_path") or []) or (b.get("chapter_no") or "")
    return "[%s|p%s|%s] %s" % (b.get("block_id"), b.get("page_pdf") or 0, chap[:30], t)


def pick_blocks(blocks, pattern, limit=PER_HIT, min_chars=12):
    rx = re.compile(pattern) if pattern else None
    hits, seen = [], set()
    for b in blocks:
        if (b.get("type") or "text") != "text":
            continue
        t = _norm(b.get("text"))
        if _TOC_LIKE.search(t):
            continue
        if len(t) < min_chars:
            continue
        if rx and not rx.search(t):
            continue
        if b["block_id"] in seen:
            continue
        seen.add(b["block_id"])
        hits.append(b)
    if len(hits) <= limit:
        return sorted(hits, key=lambda x: (x.get("page_pdf") or 0))
    num = [b for b in hits if re.search(r"\d", _norm(b.get("text")))]
    rest = [b for b in hits if b not in num]

    def spread(arr, n):
        if len(arr) <= n:
            return arr
        step = len(arr) / float(n)
        return [arr[int(i * step)] for i in range(n)]

    n_num = min(len(num), int(limit * 0.7))
    out = spread(num, n_num) + spread(rest, limit - n_num)
    return sorted(out, key=lambda x: (x.get("page_pdf") or 0))


# 加载补充 AI 问题（仅作为兜底，不覆写用户 review_rules.json 中的 ai_prompt）
try:
    with open(os.path.join(HERE, "rules", "original_ai_review.json"), encoding="utf-8") as original_ai_file:
        for _k, _v in json.load(original_ai_file).items():
            if _k not in SPEC:
                SPEC[_k] = tuple(_v)
except OSError:
    pass


def pre_fingerprint(qid):
    scoring_basis = {"S12":"-verified-approval-v1","V10":"-same-stage-pay-table-v1","V1":"-stage-limit-v1","V3":"-total-variation-v1","V6":"-linked-dimensions-v1","V9":"-explicit-role-difference-v1"}.get(qid,"")
    import veto_ai_contract
    return hashlib.sha256((rule_fingerprint(qid) + preaudit.PRE_IMPLEMENTATION + "-fullctx-v2" + scoring_basis + (veto_ai_contract.VERSION if qid in veto_ai_contract.POINTS else '')).encode()).hexdigest()[:16]


def rule_ai_terms(qid):
    cfg = rule_config.rule(qid)
    if not cfg.get("ai_enabled", True):
        return []
    terms = [
        term for group in cfg.get("keyword_groups", []) if group.get("ai", True)
        for term in group.get("any", []) if term
    ]
    terms.extend(cfg.get("chapter_aliases", []))
    for part in cfg.get("score_parts", []):
        if part.get("enabled", True):
            terms.extend(part.get("keywords") or [])
            terms.extend(part.get("required_phrases") or [])
    return list(dict.fromkeys(terms))


def rule_ai_pattern(qid):
    if not rule_config.rule(qid).get("ai_enabled", True):
        return ""
    base = SPEC.get(qid, ("", ""))[0]
    terms = rule_ai_terms(qid)
    extra = "|".join(re.escape(x) for x in sorted(terms, key=len, reverse=True))
    return "|".join(x for x in (base, extra) if x)


def rule_fingerprint(qid):
    config = rule_config.load()
    payload = {
        "rule": config.get("rules", {}).get(qid),
        "ai": audit_ai.ai_settings(),
        "thresholds": config.get("thresholds"),
        "cost_benchmarks": config.get("cost_benchmarks"),
        "scoring_options": config.get("scoring_options"),
        "aliases": config.get("field_aliases"),
        "basis_terms": config.get("calculation_basis_terms"),
        "protocol": pre_decision.PROTOCOL,
    }
    if qid not in ("S3", "S4", "S6", "S7", "S8"):
        payload["implementation_version"] = preaudit.LOGIC_VERSION
    import table_review
    import table_rules
    if qid in table_review.SUBJECT_TABLES:
        payload["table_rules"] = table_rules.load()
        payload["table_protocol"] = table_review.AI_PROTOCOL
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


CHAP = {
    "S1": ["群众务工组织", "群众务工组织方案"],
    "S2": ["群众务工组织", "群众务工组织方案"],
    "S3": ["群众务工组织", "劳动力摸底", "项目背景"],
    "S4": ["群众务工组织", "效益分析", "劳务报酬"],
    "S5": ["用工需求和劳务报酬测算", "用工需求分析及劳务报酬测算", "劳务报酬测算"],
    "S8": ["用工需求和劳务报酬测算", "劳务报酬测算", "劳务报酬"],
    "S9": ["劳务报酬发放", "劳务报酬发放方案"],
    "S10": ["劳务报酬发放", "劳务报酬发放方案"],
    "S11": ["劳务报酬发放", "监督管理", "公示"],
    "V6": ["建设内容", "建设方案", "工程方案"],
}

APPROVAL_RULES = {"V2", "V3", "S12", "S13", "S14"}


def nums_from(item):
    rows = [d["name"] for d in item.get("detail", []) if re.search(r"\d", d["name"])]
    if not rows:
        rows = [(e.get("quote") or "")[:60] for e in item.get("evidence", []) if re.search(r"\d", e.get("quote") or "")][:6]
    out = []
    for d in rows:
        for m in re.findall(r"\d[\d,，.]{2,}", d):
            x = re.sub(r"[^\d]", "", m)
            if len(x) >= 3 and x not in out:
                out.append(x)
    return out


def build_evidence(blocks, qid, numbers=None, vols=None, return_coverage=False, *, candidates=(), priority_refs=(), max_budget=None, physical_pages=None, survey_scope=None, supplement_pages=(), restricted_pages=()):
    """按原文、分卷、表行及预算组包；只有实际序列化的内容才算送审。"""
    pending = scan_precheck.for_item(candidates,qid)
    sides = pre_review_scope.material_sides(qid, blocks, vols or {}, pending)
    original_pages = {b.get("page_pdf") for b in blocks if b.get("page_pdf")}
    # 所有条款（包括原页补充臂）均过滤实名资料及续页；只有指定要件的 OCR 可作为待核线索。
    blocks, private_pages = survey_ai_scope.select(
        [b for b in blocks if b.get("evidence_status") != "ocr_pending"] + pending,
        survey_scope, withhold_unconfirmed=(qid == 'S3'), private=restricted_pages)
    blocks = audit_ai.source_blocks(blocks)
    requested = sorted(set(supplement_pages))
    opts = rule_config.scoring_options()
    settings = audit_ai.ai_settings()
    budget = 22000 if audit_ai.is_workflow(settings) else int(opts.get("ai_max_chars", MAX_CHARS))
    if max_budget is not None:budget = min(budget,max_budget)
    full_chapter = bool(opts.get("ai_full_chapter", True))
    full_tables = bool(opts.get("ai_full_tables", True))

    doc_total_chars = sum(len(b.get("text") or "") for b in blocks if b.get("type") == "text")
    all_pages = {b.get("page_pdf") for b in blocks if b.get("page_pdf")}
    scan_pages = sorted({
        b.get("page_pdf") for b in blocks
        if b.get("page_pdf") and (b.get("type") == "image" or any(str(f).startswith("scan") for f in (b.get("flags") or [])))
    })

    picked = []
    seen = set()

    def _add(blk):
        bid = blk.get("block_id")
        if not bid or bid in seen:
            return
        seen.add(bid)
        picked.append(blk)

    cfg = rule_config.rule(qid)
    mode = "selected_evidence"
    lookup={b.get("block_id"):b for b in blocks}
    focus = {}
    for ref in priority_refs:
        if ref.get('block_id'):
            focus.setdefault(ref['block_id'], []).append(ref)
    priority=list(dict.fromkeys([*focus, *[b["block_id"] for b in pending],
        *[(bs or unbound)[0]['block_id'] for _,bs,unbound,_ in sides if bs or unbound]]))
    # 原页与自动臂使用相同可读块/隐私/预算限制，不添加人工写的引文或结论。
    supplement_ids = [b['block_id'] for b in blocks if b.get('page_pdf') in requested
                      and b.get('block_id') and (b.get('type') == 'text' or b.get('table'))]
    priority = list(dict.fromkeys(supplement_ids + priority))
    for bid in priority:
        if bid in lookup:_add(lookup[bid])

    # 1) 章节锚定题：送入整个对应专章全部正文与表格（不再截前40段！）
    chap_aliases = list(dict.fromkeys((cfg.get("chapter_aliases") or []) + CHAP.get(qid, [])))
    if full_chapter and chap_aliases:
        _, chap_blocks = score_engine._find_chapter_blocks(blocks, chap_aliases)
        if chap_blocks:
            mode = "chapter_and_table_selection"
            for b in chap_blocks:
                if b.get("type") in ("text", "table"):
                    _add(b)

    # 2) 审批/附件类题：送入前35页 + 末尾25页全部文字与表格，外加卷目录对应页
    if qid in APPROVAL_RULES:
        mode = "volume_and_attachment_selection"
        max_p = max(all_pages, default=0)
        vol_pages = set()
        for vk in ("ky_pf", "cs_pf", "yongdi", "huanping", "qita"):
            vol_pages |= score_engine._page_set_for_volume(vols or {}, vk)
        for b in blocks:
            p = b.get("page_pdf") or 0
            if b.get("type") in ("text", "table") and (p in vol_pages or p <= 35 or p >= max(1, max_p - 25)):
                _add(b)

    # 3) 脚本涉及的数字用于补充检索，优先级低于实际子项引用。
    if numbers:
        for b in blocks:
            if b.get("type") not in ("text", "table") or b.get("block_id") in seen:
                continue
            flat = _norm(b.get("text") if b.get("type") == "text" else str((b.get("table") or {}).get("cells") or ""))
            if any(n in flat for n in numbers):
                _add(b)

    # 4) 关键词命中正文块 + 完整相关表格（含备注列与表尾合计行）
    pat = rule_ai_pattern(qid)
    for b in pick_blocks(blocks, pat, limit=PER_HIT, min_chars=1 if qid == "V5" else 10):
        _add(b)

    if full_tables:
        rx = re.compile(pat) if pat else None
        for b in blocks:
            if not b.get("table") or b.get("block_id") in seen:
                continue
            cells = (b.get("table") or {}).get("cells") or []
            if not cells:
                continue
            flat_t = _norm(" ".join(str(c or "") for r in cells for c in r))
            if len(flat_t) < 8:
                continue
            if rx is None or rx.search(flat_t):
                _add(b)

    # 先排两侧原句及表行，再在本次请求的固定预算内补充上下文。
    order={bid:i for i,bid in enumerate(priority)}
    ordered = sorted(picked, key=lambda x: (order.get(x["block_id"],len(order)), x.get("page_pdf") or 0, x["block_id"]))
    chunks, sent_ids, total = [], [], 0
    pages_covered = set()
    tables_included = 0
    clipped, incomplete = set(), set()

    for b in ordered:
        bid = b['block_id']
        line = _fmt(b, focus.get(bid, ()))
        if not line.strip():
            continue
        if total + len(line)+1 > budget:
            continue
        chunks.append(line)
        if "[表格节选]" in line or (not b.get('table') and len(b.get('text') or '') > BLOCK_CLIP):
            clipped.add(bid)
        for ref in focus.get(bid, ()):
            # 带物理原行的引证核行是否出现；普通文字核逐字句未被截断。
            row = ref.get('row')
            if b.get('table') and isinstance(row,int):
                if f"\nR{row}: " not in line:
                    incomplete.add(bid)
            elif bid in clipped and ref.get('quote') and _norm(ref['quote']) not in _norm(line):
                incomplete.add(bid)
        sent_ids.append(b["block_id"])
        total += len(line) + 1
        if b.get("page_pdf"):
            pages_covered.add(b["page_pdf"])
        if b.get("type") == "table" or b.get("table"):
            tables_included += 1

    # 有余量则补充未命中段落。这不等于阅读全本 PDF（仍有图片、名册、表格和长段节选）。
    if total < budget * 0.7 and doc_total_chars <= budget:
        for b in blocks:
            if b.get("type") != "text" or b.get("block_id") in seen:
                continue
            if _TOC_LIKE.search(_norm(b.get("text"))):
                continue
            line = _fmt(b)
            if total + len(line)+1 > budget:
                break
            chunks.append(line)
            sent_ids.append(b["block_id"])
            seen.add(b["block_id"])
            total += len(line) + 1
            if "[表格节选]" in line or (not b.get('table') and len(b.get('text') or '') > BLOCK_CLIP):
                clipped.add(b["block_id"])
            if b.get('table'):
                tables_included += 1
            if b.get("page_pdf"):
                pages_covered.add(b["page_pdf"])
        mode = "selected_evidence_with_context"

    evidence = "\n".join(chunks)
    terms = rule_ai_terms(qid)
    matched = [term for term in terms if term in evidence]
    sent=set(sent_ids)
    pending_pages=sorted({b["page_pdf"] for b in pending if b["block_id"] in sent})
    scan_pages=sorted(set(scan_pages)-set(pending_pages)-{b.get("page_pdf") for b in blocks if (b.get("ocr_provenance") or {}).get("confirmation_reason")})
    readable_ids={b['block_id'] for b in blocks if b.get('block_id') and (b.get('type')=='text' and b.get('text') or b.get('table'))}
    full_count=len((readable_ids & sent) - clipped)
    unread_nav={e['page'] for e in priority_refs if e.get('navigation_only') and type(e.get('page')) is int
                and (e.get('block_id') not in readable_ids & sent or e.get('block_id') in clipped)}
    gaps=pre_review_scope.source_gaps(sides, sent)
    if unread_nav:gaps.append('关键原图 p'+_ranges(unread_nav)+' 未取得可核原句，仅作原页导航')
    coverage = {
        "mode": mode,
        "sent_chars": total,
        "budget_chars": budget,
        "doc_total_chars": doc_total_chars,
        # 保留百分数字段以兼容已有调用，分母是本条可送的可读块，并非原件页数或全文字数。
        "coverage_percent": round(100 * full_count / max(1, len(readable_ids)), 1),
        "coverage_basis": "完整送入块／本条可用的原文及表格块（不含未解析原图等）",
        "eligible_blocks": len(readable_ids), "complete_blocks_sent": full_count,
        "pages_covered": len(pages_covered),
        "total_pages": len(all_pages),
        "physical_pages": physical_pages,
        "source_gaps": gaps, "sent_page_ranges":_ranges(pages_covered),
        "priority_incomplete": sorted(incomplete),
        "all_source_content_sent": bool(not (unread_nav or private_pages) and physical_pages and len(pages_covered) == physical_pages and
            readable_ids <= sent and not (clipped or scan_pages or pending_pages)),
        "tables_included": tables_included,
        "full_tables_sent": bool(tables_included) and "[表格节选]" not in evidence,
        "ocr_pending_pages": pending_pages,
        "priority_omitted": [bid for bid in priority if bid not in sent],
        "scan_pages_unreadable": scan_pages[:40],
        "scan_pages_count": len(scan_pages),
        "private_pages_not_sent": private_pages,
        "supplement_requested_pages": requested,
        "supplement_sent_pages": sorted(set(requested) & pages_covered),
    }
    if return_coverage:
        if qid == "S3":
            coverage["total_pages"] = len(original_pages)
            survey_ai_scope.coverage(coverage, survey_scope, private_pages, any(
                p.get("kind") == "dept_stamp_check" and p.get("enabled", True) for p in cfg.get("score_parts") or []))
        return evidence, sent_ids, total, terms, matched, coverage
    return evidence, sent_ids, total, terms, matched


def _key_refs(item):
    # 先送工期两侧，之后才是其它数字；同一份可研的两页不能替代批复。
    checks = list(item.get("business_checks",[])) + list(item.get("sub_results",[]))
    if item.get('id')=='V9':
        return [r for c in checks if c.get('id') in ('V9-1','V9-2') for r in c.get('evidence',[])]
    first = [c for c in checks if c.get("field")=="duration" or c.get("id")=="S12-3"
             or any(e.get('row') for e in c.get('evidence',[]))]
    return [r for c in first for r in c.get("evidence",[])] + list(item.get("evidence",[])) + [
        r for c in checks if c not in first for r in c.get('evidence',[])]


def _call_system(user, payload, settings):
    body = {
        "model": settings["model"],
        "temperature": 0,
        "max_tokens": 4096,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
    }
    if audit_ai.is_workflow(settings):
        body = audit_ai.workflow_body(
            settings, payload, "请按配置的 review_payload 变量复核当前规则并返回 JSON。"
        )
    data = audit_ai.request_ai(settings, body)
    if (data.get("choices") or [{}])[0].get("finish_reason") == "length":
        body["max_tokens"] = 8192
        data = audit_ai.request_ai(settings, body)
        if (data.get("choices") or [{}])[0].get("finish_reason") == "length":
            raise ValueError("模型响应达到输出上限，未取得完整JSON；请重试，不采用被截断的结论")
    content = data["choices"][0]["message"]["content"]
    return (
        content,
        (data.get("usage") or {}).get("total_tokens") or 0,
        data.get("model") or settings["model"],
    )


def run_one(rid, idx, force=False, *, supplement_pages=()):
    import scan_review, veto_ai_contract
    doc, blocks, meta, vols = preaudit.load(rid)
    data = preaudit.run(rid)
    item = data["items"][idx]
    qid = item["id"]
    if re.fullmatch(r'V(?:[1-9]|10)',qid):
        import approval_ocr
        blocks=blocks+approval_ocr.review_blocks(doc,blocks)+approval_ocr.blocks(doc)
    fingerprint = pre_fingerprint(qid)
    if any(type(p) is not int or p < 1 or (meta.get('page_count') and p > meta['page_count'])
           for p in supplement_pages):
        raise ValueError("补充页必须是本原件有效的物理页码")
    supplement_pages = sorted(set(supplement_pages))
    folder = os.path.join(OUT_ROOT, rid)
    original, input_stamp = pre_decision.inputs(folder)
    cfg = rule_config.rule(qid)
    basis_stamp = pre_decision.basis(item, cfg, preaudit.PRE_IMPLEMENTATION, original)
    # 指定原页复验使用独立回执，永不进入正式自动取证的采纳链。
    cache_path = os.path.join(folder, "pre_ai_supplement.json" if supplement_pages else "pre_ai.json")
    cache = {}
    if os.path.exists(cache_path):
        try:
            cache = json.load(open(cache_path, encoding="utf-8"))
        except Exception:
            cache = {}
    current_settings = audit_ai.ai_settings()
    def unavailable(message,execution='not_called'):
        """失败/无送审证据也更新本项，不能让上一轮AI意见看似仍是本轮结果。"""
        if not re.fullmatch(r'V(?:[1-9]|10)',qid):
            return {'ok':execution!='failed','qid':qid,'skipped':execution!='failed','reason':message,'error':message if execution=='failed' else None,'result':None}
        message=pre_decision.safe_prose(message,500)
        entry=dict(protocol=pre_decision.PROTOCOL,attempt_id=uuid.uuid4().hex,at=time.strftime('%Y-%m-%d %H:%M:%S'),
            qid=qid,source_sha256=original,input_stamp=input_stamp,basis_stamp=basis_stamp,rule_fingerprint=fingerprint,
            scan_evidence_stamp=item.get('scan_evidence_stamp'),program=pre_decision.snapshot(item),
            verdict='insufficient',status='manual',score=None,suggested_score=None,execution_status=execution,
            reason=message,review_issue=message,manual_review_required=True,advisory_only=True,evidence=[],
            missing=['本次AI有效复核结果'],provider=current_settings['provider'],requested_model=current_settings['model'],
            model=current_settings['model'] if execution=='failed' else '未调用模型',
            review_summary=dict(conclusion='insufficient',summary=message,confirmed=[],findings=[],
                missing=['本次AI有效复核结果'],next_steps=['核对提示后点击本项重试'],validation_pending=True,validation_issues=[message]),
            adoption={'state':'withheld','reason':message})
        if qid=='V4' and execution=='not_called':
            missing=['本项目项目库入库记录或可核对的项目代码','县级红灯状态的最新查询结果及查询日期']
            entry.update(reason='本项按规则由人工/外部核验；PDF不能代替项目库及红灯状态查询，本次未调用模型',missing=missing)
            entry['review_summary'].update(conclusion='manual',summary=entry['reason'],missing=missing,
                next_steps=['人工查询项目库与红灯状态，在本项核验区记录结果及凭证'])
        _save_cache_entry(cache_path,qid,entry)
        return {'ok':execution!='failed','qid':qid,'skipped':execution!='failed','reason':message,'error':message if execution=='failed' else None,'result':entry}
    survey_scope = item.get("survey_scope")
    scan=scan_review.load(doc)
    if qid == "S3" and survey_scope:
        import labor_survey
        recalculated = labor_survey.attachment_snapshot(blocks, scan, meta.get("toc_pages") or [])[0]
        if recalculated["stamp"] != survey_scope["stamp"]:
            return {"ok":False,"qid":qid,"error":"摸底扫描依据刚更新，请刷新初判后重试。"}
    if (
        pre_decision.matches(cache.get(qid), fingerprint, basis_stamp, input_stamp, item, current_settings)
        and cache[qid].get("supplement_pages", []) == supplement_pages
        and not (cache[qid].get("table_ai") or {}).get("failed")
        and not force
        and cache[qid].get('execution_status') not in ('failed','not_called')
        and (qid not in veto_ai_contract.POINTS or cache[qid].get('detail_contract')==veto_ai_contract.DETAIL_VERSION)
    ):
        return {"ok": True, "qid": qid, "cached": True, "result": cache[qid]}

    if (item["status"] == "external" and qid!='V4') or not rule_ai_pattern(qid):
        reason = "需要外部材料或专业核验" if item["status"] == "external" else "规则关闭了 AI 或没有可用取证关键词"
        return unavailable(reason)

    candidates=[]
    if qid in scan_precheck.SCOPE:
        candidates=scan_precheck.for_item(scan_precheck.collect(scan,blocks,vols,meta.get("toc_pages",[])),qid)
        if "scan_evidence_stamp" in item and scan_precheck.stamp(candidates)!=item["scan_evidence_stamp"]:
            return {"ok":False,"qid":qid,"error":"扫描证据刚更新，请刷新后重试。"}
    restricted=survey_ai_scope.scan_private_pages(scan)
    project_survey=next((i.get('survey_scope') for i in data['items'] if i.get('id')=='S3'),None)
    restricted.update((project_survey or {}).get('form_pages') or [])
    def context(limit=None):
        return build_evidence(blocks,qid,nums_from(item),vols=vols,return_coverage=True,
                              candidates=candidates,priority_refs=_key_refs(item),max_budget=limit,
                              physical_pages=meta.get('page_count'), survey_scope=survey_scope, supplement_pages=supplement_pages,
                              restricted_pages=restricted)
    evidence, refs, chars, ai_terms, matched_terms, coverage = context()
    if not evidence and qid == "V4":
        return unavailable('本项未找到可送审原文片段；请核对解析文字、相关原页或补充扫描识别，本次未调用模型')

    # 读取用户最新配置的完整规则（不再用旧版硬编码覆写！）
    score_parts = [p for p in (cfg.get("score_parts") or []) if p.get("enabled", True) and not p.get("advisory_only")]
    ai_question = cfg.get("ai_prompt") or SPEC.get(qid, ("", cfg.get("logic") or item["title"]))[1]
    benchmarks = rule_config.cost_benchmarks()

    private = bool(coverage.get('private_pages_not_sent'))
    data_rows = [] if private else [pre_decision.safe_prose(d["name"]) for d in item.get("detail", []) if re.search(r"\d", d["name"])]
    if item["cat"] == "打分" and score_parts:
        mode = "sub_item_scoring"
        parts_desc = "\n".join(
            f"- [{p['id']}] {p['label']}（满分 {p['points']} 分）：{p.get('ai_prompt') or p.get('label')}"
            for p in score_parts
        )
        task = (
            "【任务】请严格按下方每一条子评分点逐项核查原文与表格（含表格备注列），"
            "每个启用ID只返回一次，各自填写 earned、reason、evidence（本行的块号、物理页、逐字引文）。"
            "对应文书本体或本章原句不能证实时 earned=null、整项score=null，不能用0或其他子项的引文代替。"
            "0分和部分扣分也需原件正面证实，核身份、核签章或清单缺列只是疑点。"
            "完整时score为各子项得分之和按满分归一，保留小数；顶层evidence列出所用原句。\n"
            "【子评分细则】\n" + parts_desc
        )
    elif item["status"] == "fail" and item["cat"] == "否决":
        mode = "recheck_fail"
        task = (
            "【任务】脚本已判定“不通过”，请你复核是否误判：数字是否取错、口径是否理解错、"
            "是否把政策引用/别的项目的数据当成本项目内容。若确认不通过，verdict=fail；"
            "如果有证据表明程序可能误判，在 next_steps 指出核查点、原文和修正动作，供核查。"
        )
    elif data_rows:
        mode = "verify_data"
        task = (
            "【任务】脚本已提取下列数据与初判，请结合实际送审的原文及表格核对数据、口径和缺口。\n"
            "【脚本初判明细】" + "；".join(data_rows[:8])
        )
    else:
        mode = "check_exist"
        task = (
            "【任务】请在送审原文中核查是否存在该内容、在第几页、缺什么。"
            "存在且完整→pass；明确缺失→fail；材料不足以下结论→insufficient。"
        )

    import veto_ai_contract
    task+=veto_ai_contract.task(qid,item)
    if item["cat"] == "打分":
        task += "\n逐条回答本项规则及程序启用评分点。以程序分项结果为核查基线。发现证据差异时，在 next_steps 说明原文和补查动作；发布结果以程序及人工核验为准。"
    if not evidence:
        task+="\n本次没有可发送的原文。请返回 insufficient，并逐项说明缺少的核验依据，引用留空，不得推断合规、缺件或外部核验结果。"

    if qid=='S2':
        task += '\n班组核本项目理事会下设的施工管理、质量监督、财务、采购、物资或档案小组及人员职责；原则上每组不少于3人。缺专业人才时，核民主议定、公示后聘有资质人员或委托机构的具体安排。政策摘录不能作为本项目设置。'
    if qid in ('S6','S7','S8'):
        task += '\n三表的分项金额差额使用100元容差；只有同口径劳务报酬合计比较用10000元。人工费用总计除以劳务报酬总额只展示，不评分。'
    if qid=='S3':
        task += '\n部门盖章佐证按程序给出的脱敏页、出具部门、摸底统计内容、项目村及章印图像线索核查；印章候选不能证明真伪，政策文件的章不算项目摸底附件。'
        leads = [lead for row in item.get('sub_results',[]) for lead in row.get('survey_attachment_leads',[])]
        if leads:
            task += '\n程序在本机定位的脱敏附件信息：'+json.dumps(leads,ensure_ascii=False)

    if candidates:
        task+="\n标为“OCR 待人工复核”的块仅是候选，不证明材料归属、签章或效力；双侧未送齐、仅有待核来源时不得定分或否决。"
    task+="\n只审本包。原件某侧未送入、表行节选或无对应文书时，指出尚需核的文书和页码；不能将“送审未见”表述为“项目未提供”。跨文书按同项目、同阶段比对，核对数据口径和表格备注。"
    if qid == 'V9':
        task += "\nV9检查申报材料已有的实际组织模式表述是否统一，不强制要求两份独立文书。已明确本项目实际方式且未见冲突，可表述为已检出范围内未见不一致；不要声称已核验缺失材料。两份材料明确列出不同的完整可比组织主体，列不满足并指出具体差别；同一报告内互斥的实际方式也须指出原句和页码。政策允许不招标、核准方案引用与项目选择竞争性磋商可以并存，不作实际方式冲突。主体集合差异另列；未检出实际组织方式仍应说明缺口。"
    if qid == 'V3':
        task += "\n请逐字段列同项目同阶段批复本体与报告原句、页码、单位；首页不能代替工期续页。先报告工期差异与应核的变更依据，不把 OCR 候选作有效批复。"
    if qid == 'V10':
        task += "\n先对照同阶段用工需求及劳务报酬测算表和续页，核实建后公益岗报酬是否进入申报合计。若程序已核同阶段建设期分项合计且原文明确另筹资金，核实后只写未触发否决，不追加建后岗位要件缺项。只遇到同金额但用途不符、或未取得完整表及合计时，不推定已计入或未计入。"
    program_reason = '含本机保留资料，仅提供程序状态及分数，请独立核送入原文。' if private else pre_decision.safe_prose(item.get('reason'))
    rubric = cfg.get("logic") or program_reason
    configured = (
        "【当前生效配置规则】\n"
        f"规则版本：{rule_config.load().get('rule_version', '')}\n"
        f"审查说明：{cfg.get('description', '')}\n"
        f"需提取字段：{cfg.get('extract_fields', '')}\n"
        f"触发条件：{cfg.get('triggers', '')}\n"
        f"政策依据：{cfg.get('basis', '')}\n"
        f"复核风险：{cfg.get('risks', '')}\n"
        f"造价与工资基准：{json.dumps(benchmarks, ensure_ascii=False)}\n"
        f"本次AI送审范围：模式={coverage['mode']}，片段共{coverage['sent_chars']}字，"
        f"完整送入{coverage['complete_blocks_sent']}/{coverage['eligible_blocks']}个本条可用原文或表格块，"
        f"涉及{coverage['pages_covered']}/{coverage['total_pages']}个解析页（原件物理页数：{coverage['physical_pages'] or '未记录'}），含表格块{coverage['tables_included']}个，"
        f"OCR候选页={coverage['ocr_pending_pages']}；未含可核文字的扫描提示页={coverage['scan_pages_count']}页；"
        f"应补核的文书侧={coverage['source_gaps']}；未完整送入的关键引用={coverage['priority_incomplete']+coverage['priority_omitted']}\n"
    )
    output_schema=(SCHEMA.rsplit(',\"next_steps\"',1)[0]+',"conclusion":"pass|fail|stage_pass|insufficient|manual","confirmed":["已证实的内容"],"findings":["具体不符或差异"],"next_steps":["完成复核需要的操作"],"located_items":[{"field":"具体字段名称","content":"实际名称、数值单位、文号或公式过程，不写空泛已找到","evidence":[{"block_id":"完整块号","page":1,"quote":"逐字原文"}]}]}' if qid in veto_ai_contract.POINTS else SCHEMA)
    user = (
        "【审查项】%s %s（%s，满分 %s 分）\n【核心复核问题】%s\n%s%s\n"
        "【脚本初判】%s；初判分 %s/%s；初判说明：%s\n【判定逻辑】%s\n"
        "【送审原文及表格】仅可引用下列方括号块号：\n%s\n"
        "【输出】按此 JSON 作答：%s"
        % (
            qid, item["title"], item["cat"], item["points"], ai_question, configured, task,
            item["status"], item["score"], item["points"], program_reason,
            rubric, evidence, output_schema,
        )
    )
    traces = [] if private else item.get("calculation_evidence", [])
    if qid == "V7":
        traces = [row for row in traces if row.get('group') != '分项工程金额'][:12]
    payload = {
        "rule_id": qid,
        "title": item["title"],
        "rule": {key: value for key, value in cfg.items() if key not in ("keyword_groups","score_parts")},
        "score_parts": score_parts,
        "cost_benchmarks": benchmarks,
        "coverage": coverage,
        "ai_keywords": ai_terms,
        "matched_ai_keywords": matched_terms,
        "script_result": {
            "status": item["status"],
            "score": item["score"],
            "points": item["points"],
            "reason": program_reason,
            "sub_results": [{k:s.get(k) for k in ("id","label","earned","status")} for s in item.get("sub_results",[])],
        },
        "policy_basis": cfg.get("basis", ""),
        "calculation_process": traces,
        "review_task": task,
        "evidence": evidence,
        "output_instruction": "对应每个启用子项给出独立引文与分数；未知填null，不作0分。JSON结构：" + output_schema,
    }
    if traces:
        user += "\n【测算过程依据】" + json.dumps(traces, ensure_ascii=False)

    settings = audit_ai.ai_settings()
    is_workflow = audit_ai.is_workflow(settings)
    t0 = time.time()
    try:
        # 30k 上限计入整个序列化 payload（含换行转义）；缩减普通上下文，而非裁断某个块或悄悄丢失工期一侧。
        if is_workflow:
            size=lambda:len(json.dumps(payload,ensure_ascii=False,separators=(",",":")).encode("utf-16-le"))//2
            while size()>30000:
                limit=chars-(size()-30000)-200
                if limit<256:raise ValueError("规则及关键证据超过工作流预算，需人工复核")
                evidence,refs,chars,ai_terms,matched_terms,coverage=context(limit)
                if not refs:raise ValueError("无法在工作流预算内送入原文，请人工复核")
                payload.update(evidence=evidence,coverage=coverage,matched_ai_keywords=matched_terms)
        content, tokens, actual_model = _call_system(user, payload, settings)
        content = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", content.strip(), flags=re.I)
        obj = json.loads(content)
        if not isinstance(obj, dict):
            raise ValueError("复核响应不是 JSON 对象")
        if obj.get("rule_id") not in (None, qid):
            raise ValueError("工作流返回的规则编号不匹配")
        verdict = veto_ai_contract.verdict(obj,audit_ai.normalize_verdict) if qid in veto_ai_contract.POINTS else audit_ai.normalize_verdict(obj.get("verdict") or obj.get("ai_result"))
        if verdict not in ("pass", "fail", "partial", "manual", "insufficient"):
            raise ValueError("模型未返回可识别的复核结论："+pre_decision.safe_prose(str(obj.get('verdict') or obj.get('ai_result') or obj.get('conclusion')),80))
    except audit_ai.AIAuthenticationError as e:
        return {**unavailable(str(e),'failed'),'error_code':'ai_auth'}
    except Exception as e:
        return unavailable('AI调用未完成：%s'%e,'failed')

    quote_repair={'attempted':False,'improved':False}
    if qid in veto_ai_contract.POINTS:
        obj=veto_ai_contract.include_located_evidence(obj)
        first_check=audit_ai.parse_and_check(json.dumps(obj,ensure_ascii=False),evidence,recover_unique_quote=True)
        first_details,_=veto_ai_contract.located_items(obj,first_check['evidence'])
        needs_details=bool(first_check['evidence'] and not first_details and obj.get('confirmed'))
        if first_check['invalid_quotes'] or not first_check['evidence'] or needs_details:
            quote_repair['attempted']=True
            quote_repair['detail_completion']=needs_details
            try:
                repair_user=user+'\n【仅一次证据及明细补全】请校正无法匹配的引用，并补全每项已找到事实的located_items（具体名称、人数、金额单位、文号或公式和全部基数出处），不能只写“已找到”。只引用同一块中连续15—60字短句；表格须原样保留分隔符，不要把归纳或计算写进quote。返回完整JSON。上一答复：'+json.dumps(obj,ensure_ascii=False)
                fixed,used,fixed_model=_call_system(repair_user,{**payload,'repair_quotes':True},settings)
                fixed=re.sub(r'^\s*```(?:json)?\s*|\s*```\s*$','',fixed.strip(),flags=re.I)
                candidate=veto_ai_contract.include_located_evidence(json.loads(fixed))
                fixed_verdict=veto_ai_contract.verdict(candidate,audit_ai.normalize_verdict)
                test=audit_ai.parse_and_check(json.dumps(candidate,ensure_ascii=False),evidence,recover_unique_quote=True)
                fixed_details,_=veto_ai_contract.located_items(candidate,test['evidence'])
                tokens+=used
                if fixed_verdict in ('pass','fail','partial','manual','insufficient') and test['evidence'] and (not test['invalid_quotes'] or test['invalid_quotes']<first_check['invalid_quotes']) and (not needs_details or fixed_details):
                    obj,verdict,actual_model=candidate,fixed_verdict,fixed_model
                    quote_repair['improved']=True
            except Exception:
                quote_repair['failed']=True  # 保留首轮意见及待核提示，不将校正失败冒充有效引用。
    reported = obj.get("evidence_refs")
    reported = (
        [audit_ai.normalize_block_ref(ref) if isinstance(ref, str) else ref for ref in reported]
        if isinstance(reported, list) else []
    )
    checked = audit_ai.parse_and_check(json.dumps(obj, ensure_ascii=False), evidence,recover_unique_quote=qid in veto_ai_contract.POINTS)
    quotes = [row for row in checked["evidence"] if row["block_id"] in refs]
    pending_by_id={b["block_id"]:b for b in candidates}
    for row in quotes:
        b=pending_by_id.get(row["block_id"])
        if b:
            row.update(evidence_status="ocr_pending",material=b["material"])
    v10_scoped = veto_ai_contract.apply_v10_gate(item,obj) if qid=='V10' else None
    if v10_scoped:
        verdict = v10_scoped
        quotes = veto_ai_contract.v10_scope_quotes(item,quotes)
    valid = list(dict.fromkeys(row["block_id"] for row in quotes))
    located,detail_issues=veto_ai_contract.located_items(obj,quotes) if qid in veto_ai_contract.POINTS else ([],[])
    review_issues = list(detail_issues)
    if not valid:
        review_issues.append("未取得可校验的逐字引用")
    if checked["invalid_quotes"] or (qid not in veto_ai_contract.POINTS and any(not isinstance(ref,str) or ref not in valid for ref in reported)):
        review_issues.append("存在无法核对的原文引用")
    if obj.get("conflict_with_script") is True:
        review_issues.append("AI 发现结论或口径与脚本冲突")
    if verdict in ("manual", "insufficient") or obj.get("manual_review_required") is True or obj.get("evidence_valid") is False:
        review_issues.append("模型提示需人工核验或补充材料")
    if obj.get('conclusion')=='stage_pass':review_issues.append('本次仅现阶段符合，具体条件或材料仍待核')
    if qid=='V4':review_issues.append('本项固定需人工/外部核验；AI仅提供材料线索与核验清单')
    scope_limit = (pre_review_scope.veto_decision_limit(item, verdict, quotes) if qid in ('V3','V9') else '')
    scope_limit = '；'.join(filter(None,(scope_limit, pre_review_scope.decision_limit(coverage, obj))))
    if scope_limit:
        review_issues.append(scope_limit)

    sub_scores, sub_total, known = [], None, None
    raw_score = obj.get("score")
    reported_score = raw_score if pre_decision.number(raw_score) else None
    raw = {"verdict":verdict, "score":reported_score if item["cat"] == "打分" else None}
    if item["cat"] == "打分":
        import pre_score_validation
        validation = pre_score_validation.validate_sub_scores(obj.get('sub_scores'), score_parts,
            qid=qid, item=item, evidence=evidence, blocks=[*blocks,*candidates], vols=vols, coverage=coverage)
        sub_scores, sub_total, known = (validation[k] for k in ('sub_scores','sub_total','known_score'))
        review_issues.extend(validation['issues'])
        if sub_total is None:
            review_issues.append("未取得每个启用子项的有效评分，不采用整项分。")
        else:
            expected = 'pass' if sub_total == item['points'] else 'fail' if sub_total == 0 else 'partial'
            if (reported_score is None or abs(reported_score - sub_total) > 1e-6 or verdict != expected):
                review_issues.append("模型总分或结论与有效子项合计不一致。")
    if candidates:
        review_issues.append("含 OCR 待人工复核的要件，请先查看标注原页。")
    if item.get('score_pending'):
        review_issues.append("程序尚有待核子项，本次不能自动定整项分。")
    review_issues = list(dict.fromkeys(pre_decision.safe_prose(s,600) for s in review_issues if s))
    manual_required = bool(review_issues)
    status = 'manual' if manual_required or verdict in ('manual','insufficient') else verdict
    suggested_score = sub_total if not manual_required else None
    score = suggested_score if item["cat"] == "打分" else None
    if manual_required:
        verdict = "insufficient"
    for row in sub_scores:
        row['reason'] = pre_decision.safe_prose(row.get('reason'))
        for ref in row.get('evidence') or []:
            ref['quote'] = pre_decision.safe_prose(ref.get('quote'), 360)
    for row in quotes:
        row['quote'] = pre_decision.safe_prose(row.get('quote'), 360)
    entry = {
        "protocol":pre_decision.PROTOCOL, "attempt_id":uuid.uuid4().hex,
        "at":time.strftime('%Y-%m-%d %H:%M:%S'), "source_sha256":original,
        "input_stamp":input_stamp, "basis_stamp":basis_stamp, "supplement_pages":supplement_pages,
        "packet_stamp":pre_decision.stamp(payload if is_workflow else user),
        "program":pre_decision.snapshot(item), "raw_suggestion":raw, "validated_known_score":known,
        # 保留原报数（含重复），不存模型回显的材料、姓名或未经核实的自由文本。
        "reported_parts":[{"id":r["id"],"earned":r.get("earned") if pre_decision.number(r.get("earned")) else None}
            for r in (obj.get("sub_scores") if isinstance(obj.get("sub_scores"),list) else [])
            if isinstance(r,dict) and r.get("id") in [p['id'] for p in score_parts]][:2*len(score_parts)],
        "qid": qid,
        "verdict": verdict,
        "status": status,
        "score": score,
        "suggested_score": suggested_score,
        "sub_scores": sub_scores,
        "coverage": coverage,
        "mode": mode,
        "reason": scope_limit or ('；'.join(review_issues) if manual_required else pre_decision.safe_prose(obj.get("reason"))),
        "risks": [pre_decision.safe_prose(r) for r in obj["risks"][:8]] if not manual_required and isinstance(obj.get("risks"), list) else [],
        "missing": [pre_decision.safe_prose(r) for r in obj["missing"][:8]] if not manual_required and isinstance(obj.get("missing"), list) else [],
        "evidence_refs": valid,
        "chars": chars,
        "tokens": tokens,
        "ms": int((time.time() - t0) * 1000),
        "provider": settings["provider"],
        "requested_model": settings["model"],
        "model": actual_model,
        "advisory_only": is_workflow or manual_required or item['cat'] == '否决',
        "invalid_quotes":checked["invalid_quotes"],
        "quote_repair":quote_repair,
        "ocr_pending":bool(candidates), "scan_evidence_stamp":item.get("scan_evidence_stamp"),
        "manual_review_required": manual_required,
        "review_issue": "；".join(review_issues),
        "calculation_review": None if manual_required else pre_decision.safe_prose(obj.get("calculation_review")),
        "basis_review": None if manual_required else pre_decision.safe_prose(obj.get("basis_review")),
        "rule_fingerprint": fingerprint,
        "ai_keywords": ai_terms,
        "matched_ai_keywords": matched_terms,
        "evidence": [{**row,"id":row["block_id"]} for row in quotes],
    }
    if qid in veto_ai_contract.POINTS:
        # 未送审名册页不妨碍展示本包汇总数据；仍逐字段清除个人信息和密钥。
        entry['review_summary']=veto_ai_contract.presentation(obj,review_issues,qid=qid)
        entry['answer_contract']=veto_ai_contract.VERSION
        entry['detail_contract']=veto_ai_contract.DETAIL_VERSION
        entry['located_items']=located
        entry['missing']=(entry['review_summary'] or {}).get('missing',[])
    if item['cat']=='打分':
        entry['review_summary'] = veto_ai_contract.presentation(obj,review_issues,qid=qid)
    entry['adoption'] = pre_decision.adoption(item, entry, rule_config.scoring_options().get('allow_ai_sub_scoring',True), score_parts)
    if (pre_decision.inputs(folder)[1] != input_stamp or pre_fingerprint(qid) != fingerprint):
        return {"ok":False, "qid":qid, "error":"本次复核期间材料或规则发生变化，请刷新重试；本次意见未采纳。"}
    _save_cache_entry(cache_path, qid, entry)
    return {"ok": True, "qid": qid, "result": entry}


def picked_of(blocks, ids):
    by = {b["block_id"]: b for b in blocks}
    return [by[i] for i in ids if i in by]


if __name__ == "__main__":
    import sys

    rid = sys.argv[1]
    idx = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    print(json.dumps(run_one(rid, idx, True), ensure_ascii=False)[:2000])
