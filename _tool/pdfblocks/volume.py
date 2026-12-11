"""卷目录：按 8 类要件判断“有没有”，只做存在性核查。

顺序固定：立项批复 → 用地预审 → 环评 → 其他要件 → 可研批复 → 初设批复 → 可研文本 → 初步设计（含概算图纸）。
分类靠每页文字（文本层优先，扫描页用 OCR），页级判定后按连续页归卷。
"""
import json
import os
import re
import sys
import scan_precheck

VOLS = [
    ("lixiang", "立项批复"),
    ("yongdi", "用地预审（用地审查意见）"),
    ("huanping", "环评"),
    ("qita", "其他要件"),
    ("ky_pf", "可研批复"),
    ("cs_pf", "初设批复"),
    ("ky_text", "可研文本"),
    ("cs_design", "初步设计（含概算图纸）"),
]

ORDER = {k: i for i, (k, _) in enumerate(VOLS)}
TITLE = dict(VOLS)

RE_KY_PF = re.compile(r"可行性研究报告[^。；]{0,24}批复|可研[^。；]{0,6}批复")
RE_CS_PF = re.compile(r"初步设计[^。；]{0,14}批复|初设[^。；]{0,6}批复")
RE_LX = re.compile(r"立项的批复|同意[^。；]{0,16}立项|项目建议书[^。；]{0,10}批复|政函")
RE_YD = re.compile(r"用地预审|选址|自然资源局|规划许可|用地审查")
RE_HP = re.compile(r"环评|环境影响|环保手续")
RE_KY = re.compile(r"可行性研究报告")
RE_CS = re.compile(r"初步设计|概算|预算|单位工程|工程量|图纸|设计图|平面图|断面图|分布图|大样图|布置图|配图")
RE_QT = re.compile(r"承诺|评审|专家[^。；]{0,6}意见|招标|核准|资质|营业执照|资信|委托|联合体|代码证|证书|说明|申请")


def norm(t: str) -> str:
    return re.sub(r"\s+", "", t or "")


RE_KY_STRONG = re.compile(r"^[^\n]{0,40}(可行性研究报告|可研报告)")
RE_CS_START = re.compile(r"^(概算|初步设计|单位工程|图纸|设计图|工程分布图|平面图|纵断面|横断面)")


def classify(text: str):
    """只看“页首”判断类别，避免正文里提到选址/环评/概算就被误判。"""
    t = norm(text)
    if not t:
        return None, ""
    head = t[:120]
    n = len(t)
    # 分卷也按发文题名定位：节能/稳评说明于正文引述可研批复，不能把本函分到批复卷。
    doc = scan_precheck.classify(text)
    if doc:
        kind, stage=doc
        key={"approval":"cs_pf" if stage=="design" else "ky_pf","land":"yongdi","environment":"huanping"}.get(kind,"qita")
        return key,"文书题名："+scan_precheck.MATERIAL[kind]
    if RE_KY_PF.search(head) or RE_KY_PF.search(t[:200]):
        return "ky_pf", "可研批复字样"
    if RE_CS_PF.search(head):
        return "cs_pf", "初设批复字样"
    if re.search(r"立项的批复|同意[^。；]{0,16}立项", head):
        return "lixiang", "立项批复"
    if n < 800 and re.search(r"用地预审|选址初审|选址意见|自然资源局", head):
        return "yongdi", "选址/用地"
    if n < 800 and re.search(r"环评手续|环境影响[^。；]{0,8}(说明|批复|登记)", head):
        return "huanping", "环评"
    if n < 800 and re.search(r"专家[^。；]{0,6}(意见|回复)", head):
        return "qita", "专家意见"
    if RE_CS_START.search(head) or re.search(r"概算汇总表|概算表|估算表|工程分布图|大样图|配图", head):
        return "cs_design", "概算/图纸"
    # 报告和批复都写「可研代初设」时，正文仍归可研，不拆成没有单独初设批复的初设卷。
    if re.search(r"可行性研究|可研报告|可研代", head) and re.search(r"代初步设计|代初设", head):
        return "ky_text", "可研封面（代初设）"
    if "代初步设计" in head or "代初设" in head:
        return "cs_design", "初设扉页"
    if re.match(r"^(目\s*录|第[一二三四五六七八九十]+章)", head):
        return "ky_text", "可研目录/章节"
    if RE_KY_STRONG.search(head) and re.search(r"第[一二三四五六七八九十]+章|目录|项目概况", t[:600]):
        return "ky_text", "可研正文"
    if n > 700:
        return "ky_text", "长正文"
    if re.search(r"承诺|评审|招标|核准|资质|营业执照|资信|委托|联合体|代码证|证书|说明", t[:300]):
        return "qita", "要件类"
    if RE_KY_STRONG.search(head):
        return "ky_text", "可研封面"
    return None, ""


def page_texts(payload: dict) -> dict:
    """从解析结果取每页文字（标题/段落/表格）。"""
    out = {}
    for n in payload.get("nodes", []):
        p = n.get("p")
        if not p:
            continue
        if n.get("k") == "t":
            txt = " ".join(" ".join(c for c in row if c) for row in (n.get("cells") or []))
        else:
            txt = n.get("t") or ""
        out[p] = (out.get(p, "") + " " + txt).strip()
    return out


def _ocr_page(pdf_path: str, p: int, cache: dict) -> str:
    key = str(p)
    if cache.get(key):
        return cache[key]
    try:
        from ocr import page_text  # 同目录，惰性导入（首次加载模型约 10 秒）
        txt = page_text(pdf_path, p)
    except Exception:
        txt = ""
    cache[key] = txt
    return txt


def build(pdf_path: str, payload: dict, outdir: str, allow_ocr: bool = True) -> dict:
    pages = int(payload.get("meta", {}).get("page_count") or payload.get("meta", {}).get("pages") or 0)
    texts = page_texts(payload)
    cache_path = os.path.join(outdir, "ocr_pages.json")
    cache = {}
    if os.path.exists(cache_path):
        try:
            cache = json.load(open(cache_path, encoding="utf-8"))
        except Exception:
            cache = {}
    scan_path = os.path.join(outdir, "scan_review.json")
    if os.path.exists(scan_path):
        try:
            sr = json.load(open(scan_path, encoding="utf-8"))
            for sp in sr.get("pages", []):
                if sp.get("status") == "OCR已提取" and sp.get("text") and not cache.get(str(sp.get("page"))):
                    cache[str(sp["page"])] = sp["text"]
        except Exception:
            pass

    # 只对“前置要件区”和“尾部”的扫描页做 OCR：未来文件按标准顺序，要件都在前面。
    # 前置区一旦连续两页有文字，说明已进入正文，立即停止，避免整本扫描件被逐页 OCR。
    need = []
    run_text = 0
    for p in range(1, min(pages, 30) + 1):
        if len(texts.get(p, "")) >= 40:
            run_text += 1
            if run_text >= 2:
                break
        else:
            run_text = 0
            need.append(p)
    for p in range(max(1, pages - 2), pages + 1):
        if p not in need and len(texts.get(p, "")) < 40:
            need.append(p)
    need = need[:32]
    if allow_ocr:
        for p in need:
            texts[p] = _ocr_page(pdf_path, p, cache)
        try:
            json.dump(cache, open(cache_path, "w", encoding="utf-8"), ensure_ascii=False)
        except Exception:
            pass
    else:
        for p in need:
            if str(p) in cache:
                texts[p] = cache[str(p)]

    page_cat = {}
    prev = None
    document = None
    mode = "front"
    for p in range(1, pages + 1):
        t = texts.get(p, "")
        head = norm(t)[:120]
        head = head if head else ""
        ky_start = bool(re.match(r"^(目\s*录|第[一二三四五六七八九十]+章)", head))
        cs_start = ((p > pages * 0.5) and len(t) < 400
                    and ("概算" in head or "单位工程" in head))
        if mode == "front" and ky_start:
            mode = "body"
        if mode == "front":
            document = scan_precheck.locate(p, t, document)
            if document and document.title_page != p:
                # 批复续页常转述“不招标”或“资金承诺”，不能因此改投其他卷。
                # 只调整导航范围，未确认文字不会变成 V9 等项目的正式证据。
                cat = "cs_pf" if document.stage == "design" else "ky_pf"
            else:
                cat, _ = classify(t)
        elif mode == "body":
            cat = "ky_text"
            if cs_start:
                mode = "design"
                cat = "cs_design"
        else:
            cat = "cs_design"
            if re.search(r"联合体|委托书|统一社会信用代码证书|机构代码", head):
                cat = "qita"
        if cat is None:
            cat = prev
        page_cat[p] = cat
        if cat:
            prev = cat

    vols = []
    for key, title in VOLS:
        ps = [p for p in range(1, pages + 1) if page_cat.get(p) == key]
        ranges = []
        for p in ps:
            if ranges and p == ranges[-1][1] + 1:
                ranges[-1][1] = p
            else:
                ranges.append([p, p])
        first = ps[0] if ps else None
        ev = (texts.get(first, "")[:80] if first else "")
        st = "ok" if ps else "missing"
        vols.append({
            "key": key,
            "title": title,
            "pages": ranges,
            "status": st,
            "page": first,
            "evidence": ev,
        })

    # 初设批复并进可研批复的情况（标题写“代初步设计”）
    ky = next(v for v in vols if v["key"] == "ky_pf")
    cs = next(v for v in vols if v["key"] == "cs_pf")
    if cs["status"] == "missing" and ky["status"] == "ok":
        t = norm(texts.get(ky["page"], ""))
        if "代初步设计" in t:
            cs["status"] = "merged"
            cs["note"] = "可研批复标题为「代初步设计」，初设与可研合并批复"

    missing = [v["title"] for v in vols if v["status"] == "missing"]
    return {
        "vols": vols,
        "missing": missing,
        "ocr_pages": len(need),
        "order": [k for k, _ in VOLS],
    }
