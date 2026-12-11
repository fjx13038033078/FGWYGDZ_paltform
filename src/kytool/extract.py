# -*- coding: utf-8 -*-
"""块抽取：文本块 / 表格块 / 图片块。

输出统一 Block 列表，按页、按阅读顺序（先表格区外的文本，再表格）。
"""
from __future__ import annotations

import re
from typing import Iterable

import fitz

from .schema import Block
from .pdfdoc import PageInfo, parse_page_number


_WS = re.compile(r"[ \t\u3000]+")

def normalize_rotated_page(doc, number):
    """仅在内存中烘焙页面旋转，保留原文件并统一显示坐标。"""
    page=doc[number]
    if not page.rotation or not page.get_contents():return page,None
    angle=page.rotation;width,height=page.rect.width,page.rect.height
    temporary=fitz.open();target=temporary.new_page(width=width,height=height)
    try:
        page.set_rotation(0)
        target.show_pdf_page(target.rect,doc,number,rotate=(-angle)%360,clip=page.mediabox)
    finally:page.set_rotation(angle)
    return target,temporary


def has_table_signature(text):
    compact=re.sub(r'\s+','',text)
    return bool(re.search(r'表(?:[A-Za-z][.．])?\d|估算表|概算表|测算表|汇总表',compact)) and sum(k in compact for k in ('名称','单位','数量','金额','单价','定额','工日','费用','序号','代号','类别','费率'))>=3
# 章号（第一章 / 第 1 章）或节号（1.2 / 1.2.3）开头的短行，视为标题行
_HEADING_PREFIX = re.compile(
    r"^(?:第\s*[一二三四五六七八九十百零\d]{1,4}\s*[章节]"
    r"|\d{1,2}\.\d{1,2}"
    r"|[（(]\s*[一二三四五六七八九十]{1,3}\s*[)）]"
    r"|[一二三四五六七八九十]{1,3}\s*[、.．])"
)


def _clean(s: str) -> str:
    s = s.replace("\u00a0", " ")
    s = _WS.sub(" ", s)
    return "".join(ch for ch in s if ch == "\n" or ch >= " ").strip()


def _rect_overlap_ratio(inner: fitz.Rect, outer: fitz.Rect) -> float:
    """inner 被 outer 覆盖的面积比例。"""
    if inner.is_empty or outer.is_empty:
        return 0.0
    inter = fitz.Rect(inner)
    inter.intersect(outer)
    if inter.is_empty:
        return 0.0
    area = inner.width * inner.height
    return (inter.width * inter.height) / area if area else 0.0


# ------------------------------------------------------------------ 文本块

def _iter_lines(page: fitz.Page) -> Iterable[tuple[str, fitz.Rect, float, bool]]:
    """逐行产出 (文本, bbox, 最大字号, 是否加粗)。

    按 line 而不是按 block：一个 block 里可能同时含页眉和章标题，
    整块拿去比对页眉会把标题一起删掉。
    """
    d = page.get_text("dict")
    for b in d.get("blocks", []):
        if b.get("type", 0) != 0:
            continue
        for ln in b.get("lines", []):
            # 斜排/竖排文字（多见于整页水印「全国投资项目在线审批监管平台」）
            # 不是正文，混进来会被当成段落，也会污染表格单元格。
            if abs(float(ln.get("dir", (1, 0))[1])) > 0.01:
                continue
            parts: list[str] = []
            max_size = 0.0
            bold_chars = 0
            total = 0
            for sp in ln.get("spans", []):
                txt = sp.get("text", "")
                parts.append(txt)
                max_size = max(max_size, float(sp.get("size", 0) or 0))
                n = len(txt.strip())
                total += n
                flags = int(sp.get("flags", 0))
                font = str(sp.get("font", "")).lower()
                if (flags & 16) or "bold" in font or "hei" in font or "黑体" in font:
                    bold_chars += n
            line = "".join(parts)
            if not line.strip():
                continue
            bold = total > 0 and bold_chars / total > 0.6
            yield line.rstrip(), fitz.Rect(ln["bbox"]), round(max_size, 1), bold


def _is_band_line(line: str, bands: list[str], rect: fitz.Rect | None = None,
                  header_limit: float | None = None) -> bool:
    """该行是否就是页眉/页脚。

    注意：正文续行常复述项目名/标题（偏关 p16「组）以工代赈…」正是一个
    被页眉串吞掉的例子），所以"是页眉的子串"只有在页眉带内、且长度接近
    页眉时才成立，不能全页按子串删。
    """
    n = _WS.sub("", line)
    if not n:
        return False
    in_header = True
    if rect is not None and header_limit is not None:
        in_header = rect.y0 <= header_limit
    for b in bands:
        nb = _WS.sub("", b or "")
        if not nb:
            continue
        if n == nb:
            return True
        if len(n) >= 6 and n in nb:
            if in_header and len(n) >= 0.6 * len(nb):
                return True
            continue
        if 6 <= len(nb) <= 60 and nb in n:
            # 页眉与标题粘成一行：只有剩下的部分很短（页码/共X页）才整行删，
            # 否则保留——那一行里有真实内容。
            rest = n.replace(nb, "", 1)
            if len(rest) <= 8:
                return True
            continue
    return False


def _collect_line_blocks(page: fitz.Page, table_rects: list[fitz.Rect],
                         bands: list[str] | None = None,
                         vertical_rects: list[fitz.Rect] | None = None) -> list[tuple]:
    """把页面文本块（多为单行）收集为 (text, rect, size, bold) 列表。"""
    items: list[tuple] = []
    bands = bands or []
    header_limit = page.rect.height * 0.10
    for text, rect, size, bold in _iter_lines(page):
        if _is_band_line(text, bands, rect, header_limit):
            continue
        if any(_rect_overlap_ratio(rect, tr) > 0.6 for tr in table_rects):
            continue
        items.append((text, rect, size, bold))
    items = _merge_same_line(items)
    if vertical_rects:
        items = _merge_vertical(_vertical_chars(page, vertical_rects), items)
    return items


def _vertical_chars(page: fitz.Page, rects: list[fitz.Rect]) -> list[tuple]:
    """竖排表头：一格一个汉字、逐字向下排（偏关 p98 的「施工阶段」）。

    这些行的 dir 是竖直的，_iter_lines 会整体丢掉；但表格有时只识别出
    月份表头，阶段名不在任何单元格里，丢了就整块内容消失。
    """
    out: list[tuple] = []
    for b in page.get_text("dict").get("blocks", []):
        if b.get("type", 0) != 0:
            continue
        for ln in b.get("lines", []):
            if abs(float(ln.get("dir", (1, 0))[1])) <= 0.01:
                continue
            text = "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip()
            if len(text) != 1:
                continue
            r = fitz.Rect(ln["bbox"])
            if any(_rect_overlap_ratio(r, tr) > 0.6 for tr in rects):
                size = max((float(sp.get("size", 0) or 0) for sp in ln.get("spans", [])),
                           default=0.0)
                out.append((text, r, round(size, 1), False))
    return out


def _merge_vertical(extra: list[tuple], items: list[tuple]) -> list[tuple]:
    """把同一列、上下相邻的单字拼成词（施/工/阶/段 → 施工阶段）。"""
    out = list(items)
    for text, rect, size, bold in extra:
        merged = False
        for i, (t2, r2, s2, b2) in enumerate(out):
            if len(t2) > 8:
                continue
            if abs((r2.x0 + r2.x1) / 2 - (rect.x0 + rect.x1) / 2) > 4:
                continue
            gap = rect.y0 - r2.y1
            if -1 <= gap <= (size or 11) * 1.8:
                out[i] = (t2 + text, r2 | rect, max(s2, size), b2 or bold)
                merged = True
                break
        if not merged:
            out.append((text, rect, size, bold))
    return out


# 悬挂的条号/章号：第X条 第X章 第X节
_NUM_LABEL = re.compile(r"^第\s*[一二三四五六七八九十百零〇\d]{1,4}\s*[章节条]$")
# 页码样式的短串，绝不能拼进正文
_PAGE_LIKE = re.compile(
    r"^(?:[-—–_·\s]*\d{1,4}[-—–_·\s]*"
    r"|第\s*\d{1,4}\s*页"
    r"|共\s*\d{1,4}\s*页.*"
    r"|\d{1,4}\s*[/／]\s*\d{1,4})$"
)


def _merge_same_line(items: list[tuple]) -> list[tuple]:
    """把同一基线上的碎片拼回一行。

    规章/公文类 PDF 常把悬挂条号与正文首行、或"第一章总"与"则"导出成
    两个 text block（y 相同、x 相邻）。不拼回去，条号会被并进上一段末尾，
    章标题也会断成两截。
    """
    if not items:
        return items
    items = sorted(items, key=lambda x: (x[1].y0, x[1].x0))
    out: list[tuple] = []
    for text, rect, size, bold in items:
        if out:
            ptext, prect, psize, pbold = out[-1]
            same_line = abs(rect.y0 - prect.y0) <= 2.5
            if same_line:
                if rect.x0 >= prect.x0:
                    gap, left, right = rect.x0 - prect.x1, ptext, text
                else:
                    gap, left, right = prect.x0 - rect.x1, text, ptext
                short = min(len(_WS.sub("", left)), len(_WS.sub("", right))) <= 12
                if (0 <= gap <= 28 and short
                        and not _PAGE_LIKE.match(_WS.sub("", text).strip())
                        and not _PAGE_LIKE.match(_WS.sub("", ptext).strip())):
                    joiner = " " if _NUM_LABEL.match(_WS.sub("", left).strip()) else ""
                    out[-1] = (left.rstrip() + joiner + right.lstrip(),
                               prect | rect, max(psize, size), pbold or bold)
                    continue
        out.append((text, rect, size, bold))
    return out


def _looks_heading(text: str) -> bool:
    """像章/节标题的行：不并入正文段落，留给章节树识别。"""
    t = _WS.sub(" ", text.replace("\n", " ")).strip()
    if not t or len(t) > 45:
        return False
    # "11.33%。计划发放…" 这类百分比开头的行不是标题
    if "%" in t or "％" in t:
        return False
    return bool(_HEADING_PREFIX.match(t))


# 章/条是天然的分段边界：行首出现就另起一块，否则整页会被并成一段
_CHAP_START = re.compile(r"^第\s*[一二三四五六七八九十百零〇\d]{1,4}\s*[章节]")
_CLAUSE_START = re.compile(r"^第\s*[一二三四五六七八九十百零〇\d]{1,4}\s*条")
# 编号条目：1. 2、3． ——段间距很小时 2–10 条会被并成一段，连续编号必须断开
_LIST_ITEM = re.compile(r"^\s*(\d{1,2})\s*[.、．](?!\d)")


def _merge_paragraphs(items: list[tuple]) -> list[dict]:
    """把同一段落的相邻行合并：按 y 间距自适应阈值 + 水平重叠判断。

    为什么必须合并：可研 PDF 常以"一行一个 text block"导出，不合并会得到
    每页 20+ 个碎片块，既不好引用也不好喂模型。
    """
    import statistics

    if not items:
        return []
    items.sort(key=lambda x: (x[1].y0, x[1].x0))
    gaps = [items[i + 1][1].y0 - items[i][1].y1 for i in range(len(items) - 1)]
    gaps = sorted(g for g in gaps if 0 <= g < 60)
    # 用 25 分位而不是中位数：段间距常常和行距数量相当，
    # 取中位数会把阈值抬到段间距之上，整页合成一段（偏关 p99 就是这样）。
    base = gaps[len(gaps) // 4] if gaps else 10.0
    thr = max(base * 1.45, base + 4)

    out: list[dict] = []
    cur = {"lines": [items[0][0]], "rect": fitz.Rect(items[0][1]),
           "size": items[0][2], "bold": items[0][3]}
    for text, rect, size, bold in items[1:]:
        gap = rect.y0 - cur["rect"].y1
        overlap = min(rect.x1, cur["rect"].x1) - max(rect.x0, cur["rect"].x0)
        # 连续编号条目（2. 3. 4. …）各自成块：可研里这些条目间距与行距接近，
        # 不显式断开会并成一大段。
        m_new = _LIST_ITEM.match(text)
        m_prev = _LIST_ITEM.match(cur["lines"][0]) if cur["lines"] else None
        if m_new and m_prev and int(m_new.group(1)) == int(m_prev.group(1)) + 1:
            out.append(cur)
            cur = {"lines": [text], "rect": fitz.Rect(rect), "size": size, "bold": bold}
            continue
        # 行首出现"第X章/第X条"就另起一段：条号是天然分段边界。
        if cur["lines"] and (_CHAP_START.match(text) or _CLAUSE_START.match(text)):
            out.append(cur)
            cur = {"lines": [text], "rect": fitz.Rect(rect), "size": size, "bold": bold}
            continue
        # 标题行单独成段：否则会被吸进上一段正文，章节树就漏节。
        # 只有"本行与上段有段落间距"才当标题——"1.8 米的屏障"这种段中行
        # 虽然形状像节号，间距却正常，应当继续合并。
        if gap > thr and _looks_heading(text):
            out.append(cur)
            out.append({"lines": [text], "rect": fitz.Rect(rect),
                        "size": size, "bold": bold})
            cur = {"lines": [], "rect": fitz.Rect(rect), "size": 0.0, "bold": False}
            continue
        # 当前段首就是标题且还没并入正文：标题只占一行，下一行必须另起段，
        # 否则"（一）项目概况"会和"1.项目名称：…"粘在一起。
        if len(cur["lines"]) == 1 and _looks_heading(cur["lines"][0]):
            out.append(cur)
            cur = {"lines": [text], "rect": fitz.Rect(rect), "size": size, "bold": bold}
            continue
        if cur["lines"] and -3 <= gap <= thr and overlap > 0:
            cur["lines"].append(text)
            cur["rect"] = cur["rect"] | rect
            cur["size"] = max(cur["size"], size)
            cur["bold"] = cur["bold"] or bold
        else:
            if cur["lines"]:
                out.append(cur)
            cur = {"lines": [text], "rect": fitz.Rect(rect), "size": size, "bold": bold}
    if cur["lines"]:
        out.append(cur)
    return out


def extract_text_blocks(page: fitz.Page, info: PageInfo, doc_id: str,
                        seq_start: int = 1,
                        table_rects: list[fitz.Rect] | None = None,
                        min_chars: int = 2,
                        merge: bool = True,
                        bands: list[str] | None = None,
                        vertical_rects: list[fitz.Rect] | None = None) -> list[Block]:
    out: list[Block] = []
    seq = seq_start
    if bands is None:
        bands = []
        if info.header_text:
            bands.append(info.header_text)
        # 页脚只允许"像页码"的短串参与删除，否则正文末行会被误杀。
        foot = info.footer_text
        if foot and (parse_page_number(foot) is not None
                     or len(re.sub(r"\s", "", foot)) <= 25):
            bands.append(foot)
    items = _collect_line_blocks(page, table_rects or [], bands, vertical_rects)
    groups = _merge_paragraphs(items) if merge else [
        {"lines": [t], "rect": r, "size": s, "bold": b} for t, r, s, b in items
    ]
    for g in groups:
        text = _clean("\n".join(g["lines"]))
        if len(text) < min_chars:
            continue
        rect = g["rect"]
        flags: list[str] = [f"size={g['size']}"] if g["size"] else []
        if g["bold"]:
            flags.append("bold")
        out.append(Block(
            block_id=f"p{info.page_pdf:04d}-t{seq:02d}",
            doc_id=doc_id,
            type="text",
            page_pdf=info.page_pdf,
            page_doc=info.page_doc,
            bbox=[round(v, 1) for v in (rect.x0, rect.y0, rect.x1, rect.y1)],
            text=text,
            flags=flags,
        ))
        seq += 1
    return out


# ------------------------------------------------------------------ 表格块

def _clean_cell(s: str) -> str:
    """单元格内换行是排版折行，直接去掉；连续空格压成一个。"""
    s = str(s).replace("\u00a0", " ")
    s = re.sub(r"\s*\n\s*", "", s)
    s = _WS.sub(" ", s)
    return "".join(ch for ch in s if ch >= " ").strip()


def _table_to_matrix(rows) -> list[list[str]]:
    m: list[list[str]] = []
    for r in rows or []:
        m.append([_clean_cell(c) if c is not None else "" for c in r])
    while m and all(not c for c in m[-1]):
        m.pop()
    return m


def _upright_chars(page: fitz.Page) -> tuple[list[tuple[fitz.Rect, str]], bool]:
    """返回 (水平文字的单字, 是否存在斜排/竖排文字)。

    斜排水印（如「全国投资项目在线审批监管平台」45°铺满整页）的字会落进
    表格单元格的 bbox，PyMuPDF 的 extract() 会把它们混进单元格文本，出现
    「管目监一、基本情况」这类脏字。有斜排文字时改用逐字重建单元格。
    """
    chars: list[tuple[fitz.Rect, str]] = []
    rotated = False
    for b in page.get_text("rawdict").get("blocks", []):
        if b.get("type", 0) != 0:
            continue
        for ln in b.get("lines", []):
            if abs(float(ln.get("dir", (1, 0))[1])) > 0.01:
                rotated = True
                continue
            for sp in ln.get("spans", []):
                for ch in sp.get("chars", []):
                    c = ch.get("c", "")
                    if c:
                        chars.append((fitz.Rect(ch["bbox"]), c))
    return chars, rotated


def _cells_from_chars(t, chars: list[tuple[fitz.Rect, str]]) -> list[list[str]]:
    """逐字重建表格单元格：只取落在单元格内的水平文字，按行拼回去。"""
    rows: list[list[str]] = []
    for r in t.rows or []:
        row: list[str] = []
        for c in (r.cells or []):
            if not c:
                row.append("")
                continue
            cr = fitz.Rect(c)
            sel: list[tuple[float, float, fitz.Rect, str]] = []
            for rc, ch in chars:
                cx, cy = (rc.x0 + rc.x1) / 2, (rc.y0 + rc.y1) / 2
                if cr.x0 - 1 <= cx <= cr.x1 + 1 and cr.y0 - 1 <= cy <= cr.y1 + 1:
                    sel.append((cy, rc.x0, rc, ch))
            sel.sort(key=lambda x: (x[0], x[1]))
            lines: list[list] = []  # [中心y, 文本, 上一个右边界]
            for cy, _, rc, ch in sel:
                if lines and abs(cy - lines[-1][0]) <= 3:
                    gap = rc.x0 - lines[-1][2]
                    if gap > 4 and not lines[-1][1].endswith(" "):
                        lines[-1][1] += " "
                    lines[-1][1] += ch
                    lines[-1][2] = rc.x1
                else:
                    lines.append([cy, ch, rc.x1])
            row.append("\n".join(x[1].strip() for x in lines))
        rows.append(row)
    return rows


def _looks_header(row: list[str]) -> bool:
    if not row:
        return False
    cells = [c for c in row if c]
    if not cells:
        return False
    digits = sum(1 for c in cells if re.fullmatch(r"[\d.,%％\-—~～/]+", c))
    return digits == 0 and len(cells) >= 2


def find_tables(page: fitz.Page) -> list[dict]:
    """返回 [{bbox, cells, n_rows, n_cols, header}]，失败返回空。

    用 strategy="lines" 而不是默认的 lines_strict：可研里的进度表、风险矩阵
    常只画了部分框线，严格模式会整张漏掉，文字就散成一格一格的碎片
    （偏关 p98「1月/2月…」、p196 风险矩阵）。
    """
    try:
        tf = page.find_tables(strategy="lines")
    except TypeError:
        try:
            tf = page.find_tables()
        except Exception:
            return []
    except Exception:
        return []
    tables = getattr(tf, "tables", None)
    if tables is None:
        try:
            tables = list(tf)
        except TypeError:
            return []
    out: list[dict] = []
    if not tables:
        return out
    chars, rotated = _upright_chars(page)
    for t in tables:
        try:
            rows = t.extract()
        except Exception:
            continue
        cells = _table_to_matrix(rows)
        if rotated:
            rebuilt = _table_to_matrix(_cells_from_chars(t, chars))
            if rebuilt:
                cells = rebuilt
        if not cells:
            continue
        n_cols = max((len(r) for r in cells), default=0)
        cells = [r + [""] * (n_cols - len(r)) for r in cells]
        if n_cols < 2:
            continue
        if len(cells) < 2:
            # 单行多列表：方案比选这类表只画了一条外框（偏关 p79 是 1 行 3 列），
            # 丢掉之后整张表会散成「乡村适配性 / 家车混行 / 巷优势不足」碎片。
            filled = sum(1 for c in cells[0] if c.strip())
            if filled < 3:
                continue
        bbox = tuple(round(float(v), 1) for v in t.bbox)
        merge_spans=[]
        rects=[cell for row in t.rows for cell in row.cells if cell is not None]
        xs=sorted({round(float(c[i]),1) for c in rects for i in (0,2)})
        ys=sorted({round(float(c[i]),1) for c in rects for i in (1,3)})
        for cell in rects:
            x0,y0,x1,y1=[round(float(v),1) for v in cell]
            c0,c1=xs.index(x0),xs.index(x1)-1
            r0,r1=ys.index(y0),ys.index(y1)-1
            if c1>c0 or r1>r0:
                merge_spans.append({'row_start':r0,'row_end':r1,'col_start':c0,'col_end':c1})
        header = cells[0] if _looks_header(cells[0]) else []
        out.append({
            "bbox": bbox,
            "cells": cells,
            "n_rows": len(cells),
            "n_cols": n_cols,
            "header": header,
            "merge_spans":merge_spans,
        })
    return out


def _to_markdown(cells: list[list[str]]) -> str:
    if not cells:
        return ""
    w = max(len(r) for r in cells)
    fixed = [r + [""] * (w - len(r)) for r in cells]
    lines = ["| " + " | ".join(c.replace("|", "\\|") for c in fixed[0]) + " |",
             "|" + "|".join(["---"] * w) + "|"]
    for r in fixed[1:]:
        lines.append("| " + " | ".join(c.replace("|", "\\|") for c in r) + " |")
    return "\n".join(lines)


def extract_table_blocks(page: fitz.Page, info: PageInfo, doc_id: str,
                         tables: list[dict] | None = None) -> list[Block]:
    tables = tables if tables is not None else find_tables(page)
    out: list[Block] = []
    for i, t in enumerate(tables, start=1):
        cells = t["cells"]
        flat = "\n".join(" | ".join(r) for r in cells)
        out.append(Block(
            block_id=f"p{info.page_pdf:04d}-b{i:02d}",
            doc_id=doc_id,
            type="table",
            page_pdf=info.page_pdf,
            page_doc=info.page_doc,
            bbox=list(t["bbox"]),
            text=flat,
            chapter_path=[],
            flags=[f"rows={t['n_rows']}", f"cols={t['n_cols']}"],
            table={
                "n_rows": t["n_rows"],
                "n_cols": t["n_cols"],
                "header": t["header"],
                "cells": cells,
                "merge_spans":t.get('merge_spans',[]),
                "extractor":t.get('extractor','pymupdf'),
                "checked_extractors":t.get('checked_extractors',[t.get('extractor','pymupdf')]),
                "row_bboxes":t.get('row_bboxes',[]),
                "title":t.get('title',''),
                "title_source":t.get('title_source'),
                "markdown": _to_markdown(cells),
                "continued_from": None,
                "continued_to": None,
            },
        ))
    return out


# ------------------------------------------------------------------ 图片块

def extract_image_blocks(page: fitz.Page, info: PageInfo, doc_id: str,
                         seq_start: int = 1) -> list[Block]:
    out: list[Block] = []
    seq = seq_start
    d = page.get_text("dict")
    for b in d.get("blocks", []):
        if b.get("type", 0) != 1:
            continue
        rect = fitz.Rect(b["bbox"])
        if rect.width < 40 or rect.height < 40:
            continue
        out.append(Block(
            block_id=f"p{info.page_pdf:04d}-i{seq:02d}",
            doc_id=doc_id,
            type="image",
            page_pdf=info.page_pdf,
            page_doc=info.page_doc,
            bbox=[round(v, 1) for v in (rect.x0, rect.y0, rect.x1, rect.y1)],
            text="",
            image={
                "width": b.get("width"), "height": b.get("height"),
                "ext": b.get("ext", ""), "xref": b.get("xref"),
            },
            flags=["image"],
        ))
        seq += 1
    return out
