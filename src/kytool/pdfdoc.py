# -*- coding: utf-8 -*-
"""PDF 基础层：打开文档、页面几何、文本层判定、印刷页码解析。

不做任何业务判断，只回答"这一页是什么样"。
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, asdict
from datetime import datetime
from typing import Any

import fitz


# ---------------------------------------------------------------- 页码解析

_PATTERNS = [
    re.compile(r"第\s*(\d{1,4})\s*页"),            # 第 12 页
    re.compile(r"^[—\-–\s]*(\d{1,4})[—\-–\s]*$"),  # - 12 -
    re.compile(r"共\s*(\d{1,4})\s*页.*?第\s*(\d{1,4})\s*页"),
    re.compile(r"^\s*(\d{1,4})\s*/\s*(\d{1,4})\s*$"),
]
_ROMAN = re.compile(r"^\s*([ivxlcdm]{1,7})\s*$", re.I)


def parse_page_number(text: str) -> int | None:
    """从页脚文本里解析印刷页码；解析不出返回 None。"""
    if not text:
        return None
    t = text.replace("\u3000", " ").strip()
    for pat in _PATTERNS:
        m = pat.search(t)
        if m:
            groups = [g for g in m.groups() if g]
            try:
                return int(groups[-1])
            except (TypeError, ValueError):
                continue
    if _ROMAN.match(t):
        return None  # 罗马数字前置页，暂不参与正文页码
    return None


@dataclass
class PageInfo:
    page_pdf: int
    page_doc: int | None
    width: float
    height: float
    n_text_chars: int
    has_text: bool
    n_images: int
    n_drawings: int
    header_text: str = ""
    footer_text: str = ""
    needs_ocr: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def doc_sha1(path: str, chunk: int = 1 << 20) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def open_document(path: str) -> fitz.Document:
    doc = fitz.open(path)
    if doc.needs_pass:
        raise RuntimeError(f"PDF 加密，无法解析：{path}")
    return doc


def _band_text(page: fitz.Page, top_ratio: float, bottom_ratio: float,
               edge: str = "all") -> str:
    """取页面某个纵向条带内的文本（按 y 坐标裁剪）。

    edge="bottom" 只取带内最后一行：页脚带常常把正文末行一起圈进来，
    若整带返回，末行会被当成页脚删掉（偏关 p99）。
    """
    r = page.rect
    y0 = r.y0 + r.height * top_ratio
    y1 = r.y0 + r.height * bottom_ratio
    clip = fitz.Rect(r.x0, y0, r.x1, y1)
    txt = page.get_text("text", clip=clip).strip()
    if edge == "all":
        return txt
    # get_text("text") 的行序不等于 y 序（夹在带内的正文行可能排到最后），
    # 必须按坐标取真正最外侧的一行。
    rows = []
    for blk in page.get_text("dict", clip=clip).get("blocks", []):
        for ln in blk.get("lines", []):
            s = "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip()
            if s:
                rows.append((ln["bbox"][1], ln["bbox"][3], s))
    if not rows:
        return ""
    rows.sort(key=lambda x: (x[0], x[1]))
    return rows[0][2] if edge == "top" else rows[-1][2]


_CAD_CONTENT_BYTES = 250_000


def scan_pages(doc: fitz.Document, footer_ratio: float = 0.88,
               header_ratio: float = 0.075, progress=None) -> list[PageInfo]:
    """逐页扫一遍基础信息，并解析页脚页码。"""
    infos: list[PageInfo] = []
    for i, page in enumerate(doc, start=1):
        text = page.get_text("text").strip()
        n_chars = len(re.sub(r"\s", "", text))
        try:
            images = page.get_images(full=True)
        except Exception:
            images = []
        try:
            content_bytes = len(page.read_contents())
        except Exception:
            content_bytes = 0
        if content_bytes >= _CAD_CONTENT_BYTES:
            drawings = 9999
            footer = ""
            header = ""
        else:
            try:
                drawings = len(page.get_drawings())
            except Exception:
                drawings = 0
            footer = _band_text(page, footer_ratio, 1.0, edge="bottom")
            header = _band_text(page, 0.0, header_ratio)
        page_doc = parse_page_number(footer) or parse_page_number(text[-40:])

        infos.append(PageInfo(
            page_pdf=i,
            page_doc=page_doc,
            width=round(page.rect.width, 1),
            height=round(page.rect.height, 1),
            n_text_chars=n_chars,
            has_text=n_chars >= 15,
            n_images=len(images),
            n_drawings=drawings,
            header_text=header[:120],
            footer_text=footer[:120],
            needs_ocr=(n_chars < 15 and len(images) > 0),
        ))
        if progress:
            progress(i, len(doc))
    _calibrate_page_numbers(infos)
    return infos


def _calibrate_page_numbers(infos: list[PageInfo]) -> None:
    """页脚页码有缺漏时，用全书中位偏移补齐（只补连续正文页）。"""
    offsets = [p.page_doc - p.page_pdf for p in infos if p.page_doc]
    if not offsets:
        return
    offsets.sort()
    median = offsets[len(offsets) // 2]
    # 分母用"解析出页码的页数"：前置页/扫描页会把按总页数算的比例拉低
    same = sum(1 for o in offsets if o == median)
    if same < len(offsets) * 0.8:
        return
    for p in infos:
        if p.page_doc is None and p.has_text:
            p.page_doc = p.page_pdf + median


def doc_meta(doc: fitz.Document, path: str) -> dict[str, Any]:
    md = doc.metadata or {}
    first = doc[0].rect if doc.page_count else fitz.Rect(0, 0, 0, 0)
    return {
        "doc_id": "",
        "file_name": path.replace("\\", "/").split("/")[-1],
        "file_path": path,
        "page_count": doc.page_count,
        "sha1": doc_sha1(path),
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "producer": " / ".join(x for x in (md.get("producer"), md.get("creator")) if x),
        "page_width": round(first.width, 1),
        "page_height": round(first.height, 1),
    }
