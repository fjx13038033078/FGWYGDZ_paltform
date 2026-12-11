"""提前批的关键证据组；只定位对照来源，不在这一层判分或证明真伪。"""

import re
from collections import defaultdict

import veto_evidence

APPROVAL_VOLUMES = ("ky_pf", "cs_pf")
STAGES = (("可研", "feasibility", "ky_pf", "ky_text"), ("初设", "design", "cs_pf", "cs_design"))
TITLE = re.compile(r"(?:关于|同意).{0,150}?(?:可行性研究报告|可研报告|初步设计|初设).{0,32}?批复")
DURATION = re.compile(
    r"(?:建设工期|施工工期|项目工期|建设期限|计划工期|建设周期|建设期|施工期)[：:为约]*"
    r"(?:\d+(?:\.\d+)?|[一二三四五六七八九十百]+)个?(?:月|年|日历天|天|日)"
)
CAPTION = re.compile(r"表\s*[\d一二三四五六七八九十]+(?:\s*[-—.－]\s*\d+)*\s*([^。；\n]{2,44}?表)")
AMOUNT = re.compile(r"[+-]?\d[\d,]*(?:\.\d+)?(?:万元|元)?$")
DOC_LABEL = {"ky_pf": "可研批复", "cs_pf": "初设批复"}


def flat(value):
    return re.sub(r"\s+", "", str(value if value is not None else ""))


def approval_ocr(scan, volumes):
    """未核 OCR 只在有批复卷线索的 V2/V3 作为候选，不回写共享审查块。"""
    pages = {k: veto_evidence.pages_of(volumes.get(k)) for k in APPROVAL_VOLUMES}
    out = []
    for p in scan.get("pages", []):
        page, text = p.get("page"), p.get("text") or ""
        kinds = [k for k, ps in pages.items() if page in ps]
        if (len(kinds) == 1 and p.get("status") == "OCR已提取" and
                not p.get("confirmed") and text.strip()):
            k = kinds[0]
            out.append({
                "type": "text", "block_id": f"p{page:04d}-aiocr", "page_pdf": page,
                "source_kind": "approval", "stage": "feasibility" if k == "ky_pf" else "design",
                "chapter_path": [DOC_LABEL[k] + "卷候选"], "text": text,
                "review_candidate": True,
            })
    return out


def _group(label, left_name, left, right_name=None, right=None, extra=()):
    return {
        "label": label,
        "sides": {left_name: left, **({right_name: right} if right_name else {})},
        "blocks": [*left, *(right or []), *extra],
    }


def _duration_groups(blocks, volumes):
    groups = []
    for label, stage, approval, report in STAGES:
        ab, rb = [], []
        ap, rp = [veto_evidence.pages_of(volumes.get(k)) for k in (approval, report)]
        for b in blocks:
            if b.get("type") != "text" or b.get("role") in ("toc", "policy_quote", "policy_ref"):
                continue
            text = b.get("text") or ""
            if re.search(r"\.{4,}|…{2,}|·{4,}", text):
                continue
            declared = {"ky": "feasibility", "cs": "design"}.get(b.get("stage"), b.get("stage"))
            kind = b.get("source_kind")
            page = b.get("page_pdf")
            if declared and declared != stage:
                continue
            if (kind == "approval" and declared == stage) or (kind in (None, "approval") and page in ap - rp):
                ab.append(b)
            elif (kind == "report" and declared == stage) or (kind in (None, "report") and page in rp - ap):
                if not any("附表" in str(t) or "附件" in str(t) for t in b.get("chapter_path") or []):
                    rb.append(b)
        if stage == "design" and not ab and not ap:
            # 初设是否另需批复由其它条款处理；不能从一页概算反推适用。
            continue
        left = [b for b in ab if DURATION.search(flat(b.get("text")))]
        right = [b for b in rb if DURATION.search(flat(b.get("text")))]
        # 批复题名可在上一页，仍随工期一起定位；不把分卷候选当批准文件。
        titles = [b for b in ab if TITLE.search(flat(b.get("text")))]
        group = _group(label + "工期", label + "批复", left, label + "报告", right, titles)
        groups.append(group)
    return groups


def _row_text(row):
    return " | ".join(str(c if c is not None else "").strip().replace("\n", " ") for c in row)


def _table_infos(blocks):
    """用表题和真实表头区分概算/工程量；续页沿已解析的链继承表头。"""
    tables = {b["block_id"]: b for b in blocks if b.get("type") == "table" and
              b.get("block_id") and (b.get("table") or {}).get("cells")}
    text_by_page = defaultdict(list)
    for b in blocks:
        if b.get("type") == "text":
            for m in CAPTION.finditer(b.get("text") or ""):
                text_by_page[b.get("page_pdf")].append((b, m[0]))
    heads = {}
    for bid, b in tables.items():
        t = b["table"]
        if t.get("continued_from") in tables:
            continue
        hints = [(c, title) for c, title in text_by_page[b.get("page_pdf")]
                 if not (b.get("bbox") and c.get("bbox")) or c["bbox"][1] <= b["bbox"][1]]
        hints.sort(key=lambda h: (h[0].get("bbox") or [-1, -1])[1])
        title = str(t.get("title") or (hints[-1][1] if hints else ""))
        cells = t["cells"]
        header_row = next((i for i, row in enumerate(cells[:4])
                           if any("名称" in flat(c) or flat(c) in ("分项", "工程项目") for c in row)), None)
        if header_row is None:
            continue
        col = next(i for i, c in enumerate(cells[header_row])
                   if "名称" in flat(c) or flat(c) in ("分项", "工程项目"))
        body = header_row + 1
        while body < min(len(cells), header_row + 4) and not flat(cells[body][col] if col < len(cells[body]) else ""):
            body += 1
        header = "\n".join(_row_text(r) for r in cells[:body])
        h, name = flat(header), flat(title)
        if re.search(r"概算|估算|预算", name) and not re.search(r"用工|劳务报酬测算", name) or re.search(r"(?:概算|估算|预算)(?:投资|价值|金额)", h):
            role = "概算"
        elif (re.search(r"工程量|工程数量", name)
              or (("数量" in h or "工程量" in h) and "单价" in h and re.search(r"总价|合价|金额", h))):
            role = "工程量"
        else:
            continue
        heads[bid] = (b, role, title, header, col, body)
    for bid, b in tables.items():
        root, chain = bid, set()
        while root in tables and root not in chain and root not in heads:
            chain.add(root)
            root = tables[root]["table"].get("continued_from")
        if root not in heads:
            continue
        head, role, title, header, col, body = heads[root]
        t = b["table"]
        # 畸形断列不能强行沿用上页列索引。
        if root != bid and len(t["cells"][0]) != len(head["table"]["cells"][0]):
            continue
        yield b, head, role, title, header, col, body if root == bid else 0


def _table_groups(blocks):
    by_name = defaultdict(lambda: defaultdict(list))
    headers = {}
    for b, head, role, title, header, col, body in _table_infos(blocks):
        parent = b["block_id"]
        hid = head["block_id"] + "-head"
        headers[hid] = {
            "type": "text", "block_id": hid, "parent_id": head["block_id"], "page_pdf": head.get("page_pdf"),
            "chapter_path": [role + "表表头"], "text": (title + "\n" if title else "") + header,
        }
        for i, row in enumerate(b["table"]["cells"][body:], body + 1):
            name = flat(row[col]) if col < len(row) else ""
            if not name or re.fullmatch(r"[\d.]+|合计|小计|总计", name):
                continue
            if not any(AMOUNT.fullmatch(flat(c)) for j, c in enumerate(row) if j > col):
                continue
            by_name[name][role].append({
                "type": "text", "block_id": f"{parent}-r{i}", "parent_id": parent, "table_row": i,
                "page_pdf": b.get("page_pdf"), "header_id": hid, "chapter_path": [role + "原表行"],
                "text": _row_text(row),
            })
    groups = []
    for name, roles in by_name.items():
        if len(roles) != 2:
            continue
        # 对照相近的两表；同名只是待核线索，保留选中的两表原行而不自动认定口径。
        a, b = min(((a, b) for a in roles["概算"] for b in roles["工程量"]),
                   key=lambda pair: (abs(pair[0]["page_pdf"] - pair[1]["page_pdf"]),
                                     max(s["page_pdf"] for s in pair)))
        groups.append(_group(name, "概算", [a], "工程量", [b],
                             [headers[a["header_id"]], headers[b["header_id"]]]))
    return groups or [_group("同名分项", "概算", [], "工程量", [])]


def groups_for(qid, blocks, volumes):
    if qid == "V3":
        return _duration_groups(blocks, volumes)
    if qid == "V2":
        pages = set().union(*(veto_evidence.pages_of(volumes.get(k)) for k in APPROVAL_VOLUMES))
        titles = [b for b in blocks if b.get("type") == "text" and b.get("page_pdf") in pages
                  and TITLE.search(flat(b.get("text")))]
        return [_group("批复题名", "批复卷", titles)]
    if qid == "S8":
        return _table_groups(blocks)
    return []
