# -*- coding: utf-8 -*-
"""串联层：一个 PDF → blocks + 章节树 + 表格 + 质量报告。

输出即 L0 文档层产物，后续所有审核都从这里取块。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any

import fitz

from .schema import Block
from .pdfdoc import PageInfo, scan_pages, open_document, doc_meta
from .extract import (extract_text_blocks, extract_table_blocks,
                      extract_image_blocks, find_tables, _clean)
from . import chapters as chap


# 超过这个尺寸的页按图纸页处理（A4=595x842，A3=842x1195）
_DRAWING_W = 900
_DRAWING_H = 1200
_CAD_CONTENT_BYTES = 250_000
_MAX_TABLE_DRAWINGS = 2500


def _is_drawing(info: PageInfo) -> bool:
    return info.width > _DRAWING_W or info.height > _DRAWING_H


# ------------------------------------------------------------------ 角色标注

_NEG = re.compile(r"(不得|严禁|禁止|不予|不允许|不应|不可)\s*(用于|挪|挤占|截留|列支|安排|计入)?")
_POLICY = re.compile(r"(根据|依据|按照|遵照|符合)《[^》]{2,60}》|(根据|依据|按照)\s*[\u4e00-\u9fa5]{2,20}(通知|办法|意见|规定|方案|规划|细则|条例)")
_CAPTION = re.compile(r"^(表|图)\s*\d+(?:[-—.]\d+)*\s*")


def tag_roles(blocks: list[Block], pages: list[PageInfo]) -> None:
    info = {p.page_pdf: p for p in pages}
    for b in blocks:
        p = info.get(b.page_pdf)
        if b.type == "table":
            b.role = "table"
            continue
        if b.type == "image":
            b.role = "image"
            continue
        t = b.text.strip()
        if p and p.header_text and len(t) <= 120 and _sim(t, p.header_text) > 0.75 and b.bbox[1] < p.height * 0.12:
            b.role = "header_footer"
            continue
        if p and p.footer_text and len(t) <= 40 and _sim(t, p.footer_text) > 0.75 and b.bbox[3] > p.height * 0.88:
            b.role = "header_footer"
            continue
        if _CAPTION.match(t) and len(t) <= 60:
            b.role = "caption"
            continue
        if _NEG.search(t) and len(t) <= 300:
            b.role = "compliance_neg"
            continue
        if _POLICY.search(t):
            b.role = "policy_ref"
            continue
        b.role = "body"


def _sim(a: str, b: str) -> float:
    from difflib import SequenceMatcher
    na, nb = re.sub(r"\s", "", a), re.sub(r"\s", "", b)
    if not na or not nb:
        return 0.0
    if na in nb or nb in na:
        return 1.0
    return SequenceMatcher(None, na, nb).ratio()


# ------------------------------------------------------------------ 跨页表

def _resolve_toc_pages(merged, pages: list[PageInfo]) -> None:
    """目录里有、正文没匹配上的标题，page_pdf=0；用印刷页码反推物理页。"""
    by_doc: dict[int, int] = {}
    for p in pages:
        if p.page_doc is not None:
            by_doc.setdefault(p.page_doc, p.page_pdf)
    # 该页已有标题的最大 y：toc-only 标题应排在同页最后一个标题之后，
    # 否则会插到章标题前面、被 build_tree 挂到上一章。
    max_y: dict[int, float] = {}
    for h in merged:
        if h.page_pdf:
            max_y[h.page_pdf] = max(max_y.get(h.page_pdf, -1.0), h.y)
    for h in merged:
        if h.page_pdf == 0:
            pdf = by_doc.get(h.page_doc)
            if pdf is not None:
                h.page_pdf = pdf
                h.y = max_y[pdf] + 0.5 if pdf in max_y else -1.0

def link_continued_tables(blocks: list[Block], pages: list[PageInfo]) -> None:
    info = {p.page_pdf: p for p in pages}
    by_page: dict[int, list[Block]] = {}
    for b in blocks:
        if b.type == "table":
            by_page.setdefault(b.page_pdf, []).append(b)
    for pg in sorted(by_page):
        cur = sorted(by_page[pg], key=lambda x: x.bbox[1])
        nxt = sorted(by_page.get(pg + 1, []), key=lambda x: x.bbox[1])
        if not cur or not nxt:
            continue
        a, b = cur[-1], nxt[0]
        pa, pb = info.get(pg), info.get(pg + 1)
        if not (pa and pb):
            continue
        same_cols = a.table["n_cols"] == b.table["n_cols"]
        a_at_bottom = a.bbox[3] > pa.height * 0.70
        b_at_top = b.bbox[1] < pb.height * 0.30
        # 续接页首行若与上页表头一致，也算续接
        same_header = a.table["header"] == b.table["header"] and bool(a.table["header"])
        # 同列数不是续表证据：新表题优先切断，避免“下一张同格式表”误并。
        title_a=re.sub(r'\s+|[（(]续表?[）)]','',a.table.get('title') or '')
        title_b=re.sub(r'\s+|[（(]续表?[）)]','',b.table.get('title') or '')
        new_title=bool(title_b and title_b!=title_a)
        if same_cols and not new_title and (same_header or not b.table["header"]) and a_at_bottom and b_at_top:
            a.table["continued_to"] = b.block_id
            b.table["continued_from"] = a.block_id
            b.flags.append("continued")
            a.flags.append("continued")


# ------------------------------------------------------------------ 主流程

@dataclass
class Result:
    meta: dict[str, Any]
    pages: list[dict]
    blocks: list[Block]
    chapters: list[dict]
    warnings: list[str] = field(default_factory=list)
    toc_pages: list[int] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {
            "meta": self.meta,
            "pages": self.pages,
            "chapters": self.chapters,
            "warnings": self.warnings,
            "stats": {
                "blocks": len(self.blocks),
                "text_blocks": sum(1 for b in self.blocks if b.type == "text"),
                "table_blocks": sum(1 for b in self.blocks if b.type == "table"),
                "image_blocks": sum(1 for b in self.blocks if b.type == "image"),
                "chars": sum(len(b.text) for b in self.blocks if b.type == "text"),
            },
            "blocks": [b.to_dict() for b in self.blocks],
        }


def run(path: str, progress=None) -> Result:
    doc = open_document(path)
    meta = doc_meta(doc, path)
    doc_id = os.path.splitext(meta["file_name"])[0]
    meta["doc_id"] = doc_id

    pages = scan_pages(doc, progress=(lambda done,total: progress("扫描页结构",done,total)) if progress else None)
    warnings: list[str] = []
    from . import plumber_tables
    try:
        plumber = plumber_tables.open_optional(path)
    except Exception as exc:
        plumber = None
        warnings.append('pdfplumber未能打开，使用现有抽表引擎：'+type(exc).__name__)
    meta['table_extractors'] = ['pymupdf'] + (['pdfplumber'] if plumber else [])
    if plumber is None:
        warnings.append('pdfplumber未启用；当前使用PyMuPDF抽表及原有OCR补漏。')

    blocks: list[Block] = []
    from .extract import normalize_rotated_page,has_table_signature
    upright_documents=[]
    warn_drawing: list[int] = []
    for done, info in enumerate(pages):
        if progress:
            progress("抽取正文与表格",done,len(pages))
        page,temporary = normalize_rotated_page(doc,info.page_pdf-1)
        if temporary is not None:upright_documents.append(temporary)
        if not info.has_text:
            if info.needs_ocr:
                warnings.append(f"p{info.page_pdf}: 无文本层，需 OCR（{info.n_images} 图）")
                # 扫描页整页就是一张图：收一个满页图片块，否则这页在输出里整页消失
                blocks.append(Block(
                    block_id=f"p{info.page_pdf:04d}-i01",
                    doc_id=doc_id, type="image",
                    page_pdf=info.page_pdf, page_doc=info.page_doc,
                    bbox=[0.0, 0.0, round(info.width, 1), round(info.height, 1)],
                    text="", role="image",
                    flags=[f"scan={info.n_images}"],
                    image={"kind": "scan", "n_images": info.n_images},
                ))
            continue
        content_bytes = len(page.read_contents())
        # 图纸页（A2 及以上）：标注文字散落几百个碎片，既不该拼成段落，
        # 也不该跑 find_tables（单页 2s 起）。高密度 CAD 矢量流也直接按图纸处理。
        if _is_drawing(info) and (content_bytes >= _CAD_CONTENT_BYTES or not has_table_signature(page.get_text("text"))):
            txt = _clean(page.get_text("text"))
            if txt:
                blocks.append(Block(
                    block_id=f"p{info.page_pdf:04d}-d01",
                    doc_id=doc_id, type="text",
                    page_pdf=info.page_pdf, page_doc=info.page_doc,
                    bbox=[0.0, 0.0, round(info.width, 1), round(info.height, 1)],
                    text=txt[:8000], role="drawing",
                    flags=[f"size=0", f"drawing={round(info.width)}x{round(info.height)}"],
                ))
            else:
                blocks.append(Block(
                    block_id=f"p{info.page_pdf:04d}-d01",
                    doc_id=doc_id, type="image",
                    page_pdf=info.page_pdf, page_doc=info.page_doc,
                    bbox=[0.0, 0.0, round(info.width, 1), round(info.height, 1)],
                    text="", role="drawing",
                    flags=[f"drawing={round(info.width)}x{round(info.height)}"],
                ))
            warn_drawing.append(info.page_pdf)
            continue
        # 快速路径：无边框/无表格线条的纯文字页及高密度 CAD 矢量页跳过昂贵的 find_tables
        if content_bytes >= _CAD_CONTENT_BYTES:
            tables = []
        else:
            n_drawings = info.n_drawings if temporary is None else len(page.get_drawings())
            tables = find_tables(page) if 4 <= n_drawings <= _MAX_TABLE_DRAWINGS else []
        if plumber is not None and temporary is None and content_bytes < _CAD_CONTENT_BYTES and (tables or has_table_signature(page.get_text('text'))):
            try:
                tables = plumber_tables.supplement(tables, plumber_tables.extract(plumber.pages[info.page_pdf-1]))
            except Exception as exc:
                warnings.append(f'p{info.page_pdf}: pdfplumber补抽失败，保留现有结果：{type(exc).__name__}')
        rects = []
        loose = []
        for t in tables:
            r = fitz.Rect(t["bbox"])
            # 单行却很高的"表"：只识别出月份表头，阶段名是竖排单字落在
            # bbox 里但不在任何单元格内（偏关 p98）。排除区域裁到表头带，
            # 让竖排文字还能被收成段落。
            if t["n_rows"] == 1 and r.height > 120:
                loose.append(r)
                cut = r.y0 + min(60.0, r.height * 0.3)
                rects.append(fitz.Rect(r.x0, r.y0, r.x1, cut))
            else:
                rects.append(r)
        tb = extract_text_blocks(page, info, doc_id, table_rects=rects,
                                 vertical_rects=loose)
        bb = extract_table_blocks(page, info, doc_id, tables=tables)
        ib = extract_image_blocks(page, info, doc_id)
        blocks.extend(tb)
        blocks.extend(bb)
        blocks.extend(ib)

    if progress:
        progress("抽取正文与表格",len(pages),len(pages))
    for temporary in upright_documents:temporary.close()
    if plumber is not None:plumber.close()
    link_continued_tables(blocks, pages)
    tag_roles(blocks, pages)

    toc = chap.detect_toc(doc, pages)
    toc_pages = chap.find_toc_pages(doc, pages)
    heads = chap.detect_headings(blocks,
                                 {chap._norm(x["title"]) for x in toc},
                                 exclude_pages=toc_pages)
    merged = chap.merge_toc_and_heading(toc, heads) if toc else heads
    _resolve_toc_pages(merged, pages)
    merged.sort(key=lambda h: (h.page_pdf, h.y))
    tree = chap.build_tree(merged)
    chap.assign_to_blocks(blocks, merged)

    blocks.sort(key=lambda b: (b.page_pdf, b.bbox[1], b.bbox[0]))

    if len(merged) < 5:
        warnings.append(f"章节只识别出 {len(merged)} 条，目录解析可能失败")
    no_chap = sum(1 for b in blocks if not b.chapter_path)
    if no_chap > len(blocks) * 0.2:
        warnings.append(f"{no_chap}/{len(blocks)} 个块未归入章节")
    empty_pages = [p.page_pdf for p in pages if p.n_text_chars == 0]
    if empty_pages:
        warnings.append(f"{len(empty_pages)} 页无任何文字：{empty_pages[:20]}")
    if warn_drawing:
        warnings.append(f"{len(warn_drawing)} 页为图纸/大尺寸页，按整页文本收录：{warn_drawing[:12]}")

    return Result(
        meta=meta,
        pages=[p.to_dict() for p in pages],
        blocks=blocks,
        chapters=[h.to_dict() for h in tree],
        warnings=warnings,
        toc_pages=sorted(toc_pages),
    )


# ------------------------------------------------------------------ 导出

def export(result: Result, outdir: str) -> dict[str, str]:
    os.makedirs(outdir, exist_ok=True)
    paths = {}
    p = os.path.join(outdir, "blocks.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(result.to_json(), f, ensure_ascii=False, indent=1)
    paths["json"] = p

    p = os.path.join(outdir, "blocks.md")
    with open(p, "w", encoding="utf-8") as f:
        f.write(_render_md(result))
    paths["md"] = p

    p = os.path.join(outdir, "chapters.md")
    with open(p, "w", encoding="utf-8") as f:
        f.write(_render_chapters(result))
    paths["chapters"] = p
    return paths


def _flat_chapters(items: list[dict], depth: int = 0) -> list[str]:
    out = []
    for it in items:
        out.append("  " * depth + f"- [{it['level']}] {it['title']}  (p{it['page_pdf']}/d{it['page_doc']})")
        out += _flat_chapters(it.get("children", []), depth + 1)
    return out


def _render_chapters(result: Result) -> str:
    lines = [f"# {result.meta['file_name']}", "", f"共 {result.meta['page_count']} 页", ""]
    lines += _flat_chapters(result.chapters)
    return "\n".join(lines) + "\n"


def _render_md(result: Result) -> str:
    lines = [f"# {result.meta['file_name']}", ""]
    lines.append(f"- 页数：{result.meta['page_count']}- 解析时间：{result.meta['created_at']}")
    lines.append("")
    if result.warnings:
        lines.append("## 质量告警")
        lines += [f"- {w}" for w in result.warnings]
        lines.append("")
    cur = None
    for b in result.blocks:
        tag = b.chapter_path[-1] if b.chapter_path else "（未归章）"
        if tag != cur:
            lines.append(f"\n## {b.chapter_path[0] if b.chapter_path else tag}\n")
            cur = tag
        head = f"**[{b.block_id}]** p{b.page_pdf}"
        if b.page_doc:
            head += f"/d{b.page_doc}"
        head += f" · {b.role}"
        lines.append(head)
        if b.type == "table":
            lines.append("")
            lines.append(b.table["markdown"])
            lines.append("")
        else:
            lines.append(b.text)
            lines.append("")
    return "\n".join(lines)
