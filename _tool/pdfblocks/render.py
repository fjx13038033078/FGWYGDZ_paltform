# -*- coding: utf-8 -*-
"""把 pipeline.Result 整理成"成型文字块"节点。

节点契约（前端渲染 / Markdown 导出 / 文本导出共用）：

    {"k": "h",   "lv": 1, "t": "第一章 总则", "p": 2}
    {"k": "p",   "t": "正文……", "p": 3}
    {"k": "t",   "cells": [["序号", "名称"], ...], "p": 4, "hdr": true}
    {"k": "img", "n": 1, "p": 5, "ch": "第二章 ……"}

这里只做"输出层"的清洗，不碰 blocks.json 的原始结构：
    - 去掉页眉、页脚、纯页码行
    - 段内折行合并（列表项保留换行）
    - 标题被 PDF 拆成两行时拼回（"第一章总" + "则"）
    - "第X条" 与其正文合并
    - 跨页断句接回
    - 跨页表格续接
    - 图片统一成占位块，编号 / 页码 / 所属章
"""
from __future__ import annotations

import re

_CJK = "\u3400-\u9fff"
_CJK_PUNCT = "，。、；：？！“”‘’（）《》〈〉【】"

# 纯页码行：- 12 - ／ — 12 — ／ 12 ／ 第 12 页 ／ 12 / 18
_PAGE_ONLY = [
    re.compile(r"^[\s\-—–_·]{0,6}\d{1,4}[\s\-—–_·]{0,6}$"),
    re.compile(r"^第\s*\d{1,4}\s*页(\s*[/／,，]\s*共\s*\d{1,4}\s*页)?$"),
    re.compile(r"^共\s*\d{1,4}\s*页\s*[，,·]?\s*第\s*\d{1,4}\s*页$"),
    re.compile(r"^\d{1,4}\s*[/／]\s*\d{1,4}$"),
]

# 行首列表标记：1、 1. （一） 一、 ① •
_LIST_START = re.compile(
    r"^(?:[（(]\s*[一二三四五六七八九十百\d]{1,3}\s*[)）]"
    r"|\d{1,2}[、.．)）]"
    r"|[一二三四五六七八九十]{1,3}[、.．]"
    r"|[①-⑳]|[•·])"
)

# 标题/条文的开头，防止把下一段误粘到标题后面
_HEADING_START = re.compile(
    r"^(?:第\s*[一二三四五六七八九十百零〇\d]{1,4}\s*[章节条]"
    r"|[（(]\s*[一二三四五六七八九十]{1,3}\s*[)）]"
    r"|[一二三四五六七八九十]{1,3}\s*[、.．]"
    r"|\d{1,2}\.\d)"
)

_CLAUSE = re.compile(r"^第\s*[一二三四五六七八九十百零〇\d]{1,4}\s*条$")
# "第一章总则" / "第一条为…" 在章号后补一个空格，读起来才像正式文本
_LABEL_HEAD = re.compile(r"^(第\s*[一二三四五六七八九十百零〇\d]{1,4}\s*[章节条])\s*(\S)")
_SENTENCE_END = re.compile(r"[，,、；;：:]$")
# 目录条目：标题 + 点线 + 页码
_TOC_ENTRY = re.compile(r"(?:\.{3,}|…{2,}|·{3,}|-{3,}|_{3,})\s*\d{1,4}\s*$")
# 跨页续排：上一段结尾没有句末标点（被页切断），下一段接着写
_HARD_END = re.compile(r"[。！？!?…”’）】》]$")

# 字体缺 ToUnicode 时留下的非法码位：U+FFFD 替换符、U+FFFF 未映射字形。
# 偏关 p334 的钢筋直径符号 φ 就是 U+FFFF，前后必跟数字（\uffff12@200）。
_BAD_FFFD = re.compile("[\ufffd\ufffe]")
_BAD_FFFF = re.compile("\uffff")
_DIA = re.compile("\uffff(?=\\s*\\d{1,3})")


def _scrub(t: str) -> str:
    """清掉非法码位；直径符号按上下文还原成 Φ。"""
    if not t:
        return t
    t = _BAD_FFFD.sub("", t)
    if "\uffff" in t:
        t = _DIA.sub("Φ", t)
        t = _BAD_FFFF.sub("", t)
    return t


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def _tidy(s: str) -> str:
    """压空格、去掉中文排版里的断行空格与数字单位间空格。"""
    s = _scrub(s or "").replace("\u00a0", " ").replace("\u3000", " ")
    s = re.sub(r"[ \t]+", " ", s)
    # 中文与中文之间的断行空格
    s = re.sub(rf"(?<=[{_CJK}{_CJK_PUNCT}])\s+(?=[{_CJK}{_CJK_PUNCT}])", "", s)
    # 数字 + 单位
    s = re.sub(r"(?<=\d)\s+(?=[年月日号页条章节项人户座%％])", "", s)
    # 第 57 号 / 共 12 页
    s = re.sub(r"(?<=[第共])\s+(?=\d)", "", s)
    # 标点前后的空格
    s = re.sub(rf"\s+(?=[，。、；：？！）》”’])", "", s)
    s = re.sub(rf"(?<=[（《“‘])\s+", "", s)
    return s.strip()


def _label_space(t: str) -> str:
    return _LABEL_HEAD.sub(r"\1 \2", t or "", count=1)


def _join_lines(text: str) -> str:
    """段内折行合并；列表项、目录条目保留换行。"""
    parts = [p.strip() for p in (text or "").split("\n") if p.strip()]
    if not parts:
        return ""
    out = ""
    for p in parts:
        # 目录的点线压成省略号，读起来干净：5.2 编制依据 …… 46
        is_toc = bool(_TOC_ENTRY.search(p))
        p = re.sub(r"(?:\.{3,}|…{2,}|·{3,}|-{3,}|_{3,})\s*(\d{1,4})\s*$", r" … \1", p)
        if not out:
            out = p
        elif _LIST_START.match(p) or is_toc:
            out += "\n" + p
        elif re.search(r"[A-Za-z0-9]$", out) and re.match(r"[A-Za-z0-9]", p):
            out += " " + p
        else:
            out += p
    return out


def _flatten(items):
    out = []
    for it in items or []:
        out.append(it)
        out.extend(_flatten(it.get("children")))
    return out


def _repeated_margins(blocks, pages, page_count: int) -> set[str]:
    """在页眉/页脚带里反复出现的短文本 = running header，输出时剔除。"""
    counts: dict[str, int] = {}
    for b in blocks:
        if b.type != "text":
            continue
        t = _norm(b.text)
        if not t or len(t) > 60:
            continue
        info = pages.get(b.page_pdf)
        h = float(info.get("height") or 842) if info else 842.0
        y0, y1 = b.bbox[1], b.bbox[3]
        if y0 < h * 0.12 or y1 > h * 0.88:
            counts[t] = counts.get(t, 0) + 1
    need = max(3, int(page_count * 0.25) + 1)
    return {t for t, c in counts.items() if c >= need}


def _frequent_lines(blocks, page_count: int) -> set[str]:
    """跨页反复出现的整行 = running header（项目名/文件名/单位名）。

    按"行"统计而不是按块：这些页眉常和图题、表题被导出成同一块，
    按块比对永远对不上，输出就成了「……建设工程楼沟乡在偏关县地理位置图」。
    """
    from collections import defaultdict
    seen: dict[str, set[int]] = defaultdict(set)
    for b in blocks:
        if b.type != "text":
            continue
        for ln in (b.text or "").split("\n"):
            n = _norm(ln)
            if 8 <= len(n) <= 80:
                seen[n].add(b.page_pdf)
    need = max(5, int(page_count * 0.08))
    return {t for t, ps in seen.items() if len(ps) >= need}


def _is_page_number(t: str) -> bool:
    return any(p.match(t) for p in _PAGE_ONLY)


_DRAWING_WORD = re.compile(
    r"VERSION|AUTHORI[SZ]ED\s*BY|EXAMINED\s*BY|CHECKED\s*BY|DESIGNED\s*BY", re.I)


def _is_drawing_boiler(t: str) -> bool:
    """图纸标题栏的纯英文栏目标签（偏关 p245–p294 出现 51 次）。

    每页的日期/姓名不同，所以跨页去重抓不到；无中文、长度很短才丢。
    """
    if len(t) > 300 or re.search(rf"[{_CJK}]", t):
        return False
    return bool(_DRAWING_WORD.search(t))

def _strip_running_head(t: str, repeated: set[str]) -> str:
    """去掉正文块开头粘着的 running header（页眉/项目名）。

    只在块本身起于页眉带时调用：偏关的图纸页、附表页常把「项目名」和
    「图题/表题」导出成同一段，留着会变成 "……建设工程楼沟乡在偏关县地理位置图"。
    """
    n = _norm(t)
    for r in repeated:
        if len(r) < 8 or len(n) <= len(r) or not n.startswith(r):
            continue
        k = 0
        for i, ch in enumerate(t):
            if k >= len(r):
                return t[i:].lstrip(" ：:·—-、，,")
            if ch.isspace():
                continue
            if ch != r[k]:
                break
            k += 1
    return t


def _heading_open(t: str) -> bool:
    """标题疑似被 PDF 拆行：第一章总 / 第八章附 / 第三节。"""
    s = _norm(t)
    return bool(re.match(r"^第\s*[一二三四五六七八九十百零〇\d]{1,4}\s*[章节]", s)) and s[-1:] in "章节总附"


def build(result) -> dict:
    pages = {p["page_pdf"]: p for p in result.pages}
    page_count = int(result.meta.get("page_count") or 0)
    heads = _flatten(result.chapters)
    head_by_block = {h.get("block_id"): h for h in heads if h.get("block_id")}
    repeated = _repeated_margins(result.blocks, pages, page_count)
    frequent = _frequent_lines(result.blocks, page_count)

    # 整页性质：扫描页（整页一张图）、图纸页（A2 以上大页）、无任何块的空白页
    scan_pages: set[int] = set()
    drawing_pages: set[int] = set()
    block_pages: set[int] = set()
    for b in result.blocks:
        block_pages.add(b.page_pdf)
        flags = [str(f) for f in (b.flags or [])]
        if any(f.startswith("scan=") for f in flags):
            scan_pages.add(b.page_pdf)
        if b.role == "drawing" or any(f.startswith("drawing=") for f in flags):
            drawing_pages.add(b.page_pdf)

    nodes: list[dict] = []
    for b in result.blocks:
        if b.type == "text":
            if b.role == "header_footer":
                continue
            lines = (b.text or "").split("\n")
            # running header 可能出现在块首，也可能被并进图纸标题栏中间：
            # 按行过滤，整行是跨页重复文本就丢。
            lines = [ln for ln in lines if _norm(ln) not in frequent]
            if not lines:
                continue
            t = _tidy(_join_lines("\n".join(lines)))
            if not t or _is_page_number(t) or _is_drawing_boiler(t) or _norm(t) in repeated:
                continue
            h = head_by_block.get(b.block_id)
            if h:
                lv = int(h.get("level") or 1)
                nodes.append({"k": "h", "lv": max(1, min(lv, 3)),
                              "t": _label_space(t), "p": b.page_pdf, "_id": b.block_id})
            else:
                nodes.append({"k": "p", "t": _label_space(t), "p": b.page_pdf,
                              "_id": b.block_id})

        elif b.type == "table":
            if not b.table or not b.table.get("cells"):
                continue
            cells = [[_tidy(c) for c in row] for row in b.table["cells"]]
            cells = [r for r in cells if any(c for c in r)]
            if not cells:
                continue
            nodes.append({
                "k": "t", "p": b.page_pdf, "_id": b.block_id,
                "cells": cells,
                "hdr": bool(b.table.get("header")),
                "_cont": b.table.get("continued_to") or "",
                "_ncols": int(b.table.get("n_cols") or 0),
            })

        elif b.type == "image":
            if any(str(f).startswith("scan=") for f in (b.flags or [])):
                # 扫描页整页就是一张图：标成「扫描件」比「图片N」有用
                nodes.append({"k": "ph", "kind": "scan", "p": b.page_pdf,
                              "ch": "", "_id": b.block_id})
            else:
                nodes.append({"k": "img", "p": b.page_pdf, "n": 0, "ch": "",
                              "_id": b.block_id})

    _drop_duplicate_title(nodes, result.meta.get("file_name", ""))
    _repair_headings(nodes)
    _join_clauses(nodes)
    _join_page_breaks(nodes)
    _merge_tables(nodes)
    _split_by_page(nodes)
    _tag_images(nodes)
    _fill_page_gaps(nodes, page_count,
                    scan_pages, drawing_pages,
                    {p for p in range(1, page_count + 1) if p not in block_pages})

    stats = {
        "blocks": len(nodes),
        "chapters": len(result.chapters or []),
        "headings": sum(1 for n in nodes if n["k"] == "h"),
        "paragraphs": sum(1 for n in nodes if n["k"] == "p"),
        "tables": sum(1 for n in nodes if n["k"] == "t"),
        "images": sum(1 for n in nodes if n["k"] == "img"),
        "scans": sum(1 for n in nodes if n["k"] == "ph" and n.get("kind") == "scan"),
        "drawings": sum(1 for n in nodes if n["k"] == "ph" and n.get("kind") == "drawing"),
        "blanks": sum(1 for n in nodes if n["k"] == "ph" and n.get("kind") == "blank"),
        "chars": sum(len(n.get("t") or "") for n in nodes),
    }
    for n in nodes:
        n.pop("_id", None)
        n.pop("_cont", None)
        n.pop("_ncols", None)

    return {
        "meta": {
            "file_name": result.meta.get("file_name", ""),
            "page_count": result.meta.get("page_count", 0),
            "text_chars": sum(len(b.text) for b in result.blocks if b.type == "text"),
        },
        "warnings": list(result.warnings or []),
        "toc_pages": sorted(getattr(result, "toc_pages", []) or []),
        "chapters": _slim_chapters(result.chapters),
        "stats": stats,
        "nodes": nodes,
    }


def _slim_chapters(items):
    out = []
    for it in items or []:
        out.append({
            "level": it.get("level", 1),
            "title": _label_space(it.get("title", "")),
            "page_pdf": it.get("page_pdf", 0),
            "children": _slim_chapters(it.get("children")),
        })
    return out


# ------------------------------------------------------------------ 后处理

def _repair_headings(nodes: list[dict]) -> None:
    """'第一章总' + '则' -> '第一章总则'。只吸收 1-2 个纯汉字。"""
    i = 0
    while i < len(nodes) - 1:
        n, nxt = nodes[i], nodes[i + 1]
        if (n["k"] == "h" and _heading_open(n["t"])
                and nxt["k"] == "p" and nxt["p"] == n["p"]
                and re.fullmatch(rf"[{_CJK}]{{1,2}}", nxt["t"])
                and not _HEADING_START.match(nxt["t"])):
            n["t"] += nxt["t"]
            del nodes[i + 1]
            continue
        i += 1


def _join_clauses(nodes: list[dict]) -> None:
    """单独的 '第一条' 与其正文合并，读起来才是一个块。"""
    i = 0
    while i < len(nodes) - 1:
        n, nxt = nodes[i], nodes[i + 1]
        if (n["k"] == "p" and _CLAUSE.match(n["t"])
                and nxt["k"] == "p" and nxt["p"] == n["p"]
                and re.match(rf"[{_CJK}]", nxt["t"])
                and not _HEADING_START.match(nxt["t"])):
            n["t"] = n["t"] + " " + nxt["t"]
            del nodes[i + 1]
            continue
        i += 1


def _join_page_breaks(nodes: list[dict]) -> None:
    """跨页断句接回：上一段以逗号/顿号或被页切断结尾，下一段在下一页开头。"""
    i = 0
    while i < len(nodes) - 1:
        a, b = nodes[i], nodes[i + 1]
        if (a["k"] == "p" and b["k"] == "p"
                and b["p"] == a["p"] + 1
                and (_SENTENCE_END.search(a["t"])
                     or (re.search(rf"[{_CJK}]$", a["t"]) and not _HARD_END.search(a["t"])))
                and re.match(rf"[{_CJK}]", b["t"])
                and not _HEADING_START.match(b["t"])
                and not _CLAUSE.match(b["t"])):
            a["_brk"] = (a.get("_brk") or []) + [[len(a["t"]), b["p"]]]
            a["t"] += b["t"]
            del nodes[i + 1]
            continue
        i += 1


def _drop_duplicate_title(nodes: list[dict], file_name: str) -> None:
    """首页居中重复的文档标题（与文件名相同）不再输出，H1 已经有了。

    标题行有时被 PDF 并进上一行（日期 + 标题），这里把尾部标题剪掉。
    """
    title = _norm(re.sub(r"\.pdf$", "", file_name or "", flags=re.I))
    if not title:
        return
    keep = []
    for n in nodes:
        if n["k"] == "p" and n["p"] <= 2:
            nt = _norm(n["t"])
            if nt == title:
                continue
            if nt.endswith(title) and 0 < len(nt) - len(title) <= 24:
                pat = re.compile(r"\s*".join(map(re.escape, title)) + r"\s*$")
                n["t"] = pat.sub("", n["t"]).rstrip(" ，,、;；")
                if not n["t"]:
                    continue
        keep.append(n)
    nodes[:] = keep


def _merge_tables(nodes: list[dict]) -> None:
    """跨页续接的表格拼成一张，重复表头只留一次。"""
    i = 0
    while i < len(nodes) - 1:
        a, b = nodes[i], nodes[i + 1]
        if (a["k"] == "t" and b["k"] == "t"
                and a.get("_cont") and a.get("_cont") == b.get("_id")
                and a.get("_ncols") == b.get("_ncols")):
            rows = b["cells"]
            if rows and a["cells"] and _norm("".join(rows[0])) == _norm("".join(a["cells"][0])):
                rows = rows[1:]
            a["_tbrk"] = (a.get("_tbrk") or []) + [[len(a["cells"]), b["p"]]]
            a["cells"] = a["cells"] + rows
            del nodes[i + 1]
            continue
        i += 1


def _split_by_page(nodes: list[dict]) -> None:
    """把跨页接合的段落/表格按页切开。

    网页按页出框，上一页不能出现下一页的文字；接合时记下的断点在这里还原：
    断点之前的片段留在原页，之后的片段归到对应页（续表补回表头）。
    """
    out: list[dict] = []
    for n in nodes:
        brk = n.pop("_brk", None)
        tbrk = n.pop("_tbrk", None)

        if n["k"] == "p" and brk:
            text = n["t"]
            pages = [n["p"]] + [p for _, p in brk]
            cuts = [at for at, _ in brk] + [len(text)]
            start = 0
            for i, end in enumerate(cuts):
                seg = text[start:end]
                start = end
                if not seg:
                    continue
                m = dict(n)
                m["t"] = seg
                m["p"] = pages[i]
                if i:
                    m.pop("_id", None)
                out.append(m)
            continue

        if n["k"] == "t" and tbrk:
            cells = n["cells"]
            pages = [n["p"]] + [p for _, p in tbrk]
            cuts = [at for at, _ in tbrk] + [len(cells)]
            start = 0
            for i, end in enumerate(cuts):
                chunk = cells[start:end]
                start = end
                if not chunk:
                    continue
                m = dict(n)
                if i and n.get("hdr") and chunk[0] != cells[0]:
                    m["cells"] = [cells[0]] + chunk   # 续表补表头
                else:
                    m["cells"] = chunk
                m["p"] = pages[i]
                m.pop("_cont", None)
                m.pop("_ncols", None)
                if i:
                    m.pop("_id", None)
                out.append(m)
            continue

        out.append(n)
    nodes[:] = out


def _tag_images(nodes: list[dict]) -> None:
    """图片编号 + 所属章（只认一级标题，找不到退到最近标题）。"""
    chap1 = ""
    chap_any = ""
    n = 0
    for node in nodes:
        if node["k"] == "h":
            chap_any = node["t"]
            if node.get("lv") == 1:
                chap1 = node["t"]
        elif node["k"] == "img":
            n += 1
            node["n"] = n
            node["ch"] = chap1 or chap_any or "正文前"
        elif node["k"] == "ph" and not node.get("ch"):
            node["ch"] = chap1 or chap_any or "正文前"


def _fill_page_gaps(nodes: list[dict], page_count: int,
                    scan_pages: set[int], drawing_pages: set[int],
                    blank_pages: set[int]) -> None:
    """每一页都必须有至少一个节点，网页才能按页出框。

    四种页：
      scan    扫描页（整页一张图，没有文字层）
      drawing 图纸页（A2 以上大页，文字是标注）
      blank   空白页（连块都没有）
      merged  内容被并入上一页（跨页续表、断句接回），位置仍保留
    """
    if page_count <= 0:
        return
    by_page: dict[int, list[dict]] = {}
    for n in nodes:
        by_page.setdefault(int(n.get("p") or 0), []).append(n)

    merged: list[dict] = []
    chap1 = ""
    chap_any = ""
    for p in range(1, page_count + 1):
        for n in by_page.get(p, []):
            merged.append(n)
            if n["k"] == "h":
                chap_any = n["t"]
                if n.get("lv") == 1:
                    chap1 = n["t"]
        if p in by_page:
            continue
        if p in scan_pages:
            kind = "scan"
        elif p in drawing_pages:
            kind = "drawing"
        elif p in blank_pages:
            kind = "blank"
        else:
            kind = "merged"
        merged.append({"k": "ph", "kind": kind, "p": p,
                       "ch": chap1 or chap_any or "正文前"})
    nodes[:] = merged


# ------------------------------------------------------------------ 导出

_PH_LABEL = {"scan": "扫描件", "drawing": "图纸", "blank": "空白页",
             "merged": "接上页"}


def ph_line(node: dict) -> str:
    s = f"（{_PH_LABEL.get(node.get('kind'), '页面')}）第{node['p']}页"
    if node.get("ch"):
        s += " · " + node["ch"]
    return s


def image_line(node: dict) -> str:
    s = f"（图片{node['n']}）第{node['p']}页"
    if node.get("ch"):
        s += " · " + node["ch"]
    return s


def _md_table(cells: list[list[str]]) -> str:
    if not cells:
        return ""
    w = max(len(r) for r in cells)
    rows = [r + [""] * (w - len(r)) for r in cells]
    esc = lambda c: str(c).replace("|", "\\|")

    def line(r):
        return "| " + " | ".join(esc(c) for c in r) + " |"

    out = [line(rows[0]), "|" + "|".join(["---"] * w) + "|"]
    out += [line(r) for r in rows[1:]]
    return "\n".join(out)


def to_markdown(payload: dict) -> str:
    title = re.sub(r"\.pdf$", "", payload["meta"].get("file_name", ""), flags=re.I)
    st = payload.get("stats", {})
    out = [f"# {title}", "",
           f"> {payload['meta'].get('page_count', 0)} 页 · {st.get('chapters', 0)} 章 · "
           f"{st.get('tables', 0)} 表 · {st.get('images', 0)} 图", ""]
    for n in payload["nodes"]:
        if n["k"] == "h":
            out.append("#" * (min(int(n.get("lv") or 1), 3) + 1) + " " + n["t"])
            out.append("")
        elif n["k"] == "p":
            out.append(n["t"])
            out.append("")
        elif n["k"] == "t":
            out.append(_md_table(n["cells"]))
            out.append("")
        elif n["k"] == "img":
            out.append(image_line(n))
            out.append("")
        elif n["k"] == "ph":
            out.append(ph_line(n))
            out.append("")
    text = "\n".join(out)
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


def to_text(payload: dict) -> str:
    out = []
    for n in payload["nodes"]:
        if n["k"] == "h":
            out += ["", n["t"], ""]
        elif n["k"] == "p":
            out += [n["t"], ""]
        elif n["k"] == "t":
            out += [" | ".join(r) for r in n["cells"]]
            out.append("")
        elif n["k"] == "img":
            out += [image_line(n), ""]
        elif n["k"] == "ph":
            out += [ph_line(n), ""]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip() + "\n"
