# -*- coding: utf-8 -*-
"""数据契约：文档 -> 块 -> 表格。

设计原则：
1. 每个块自带定位信息（PDF 物理页、印刷页、bbox、章节全称），
   后续任何结论都能回到原文位置。
2. 块是"最小可引用单元"，AI 引用时必须指向 block_id。
3. 表格单独建模，保留行列结构，供勾稽/复算使用。
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any


BLOCK_TYPES = ("text", "table", "image")

# 块角色：决定它是否参与"本项目建设内容"类判定
ROLES = (
    "body",          # 正文陈述
    "policy_ref",    # 政策引用（转述政策条文）
    "compliance_neg",# 合规声明/否定句（不得用于……）
    "toc",           # 目录页
    "header_footer", # 页眉页脚
    "caption",       # 图表标题
    "attachment",    # 附件/证照扫描件
    "image",         # 图片块
    "unknown",
)


@dataclass
class Block:
    block_id: str
    doc_id: str
    type: str                      # text / table / image
    page_pdf: int                  # 1-based 物理页
    page_doc: int | None           # 页脚印刷页码（解析不出为 None）
    bbox: list[float]              # [x0, y0, x1, y1]，单位 pt
    text: str = ""
    chapter_path: list[str] = field(default_factory=list)   # 章节全称链
    chapter_no: str = ""                                     # 章号，如 "六"
    role: str = "body"
    ocr: bool = False
    confidence: float = 1.0
    flags: list[str] = field(default_factory=list)
    table: dict[str, Any] | None = None
    image: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def chapter_title(self) -> str:
        return self.chapter_path[-1] if self.chapter_path else ""


@dataclass
class Chapter:
    level: int
    title: str
    page_pdf: int
    page_doc: int | None = None
    source: str = "toc"            # toc / heading
    children: list["Chapter"] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d


@dataclass
class DocMeta:
    doc_id: str
    file_name: str
    file_path: str
    page_count: int
    sha1: str
    created_at: str
    producer: str = ""
    page_width: float = 0.0
    page_height: float = 0.0


def block_to_row(b: Block) -> list[str]:
    """表格块压平成一行文本，便于检索/喂模型。"""
    if b.type == "table" and b.table:
        return ["|".join(str(c) for c in row) for row in b.table.get("cells", [])]
    return [b.text]
