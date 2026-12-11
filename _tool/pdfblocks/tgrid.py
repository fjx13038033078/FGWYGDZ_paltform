# -*- coding: utf-8 -*-
"""表格结构化：把 table 块转成「行号 + 列名 + 单元格值」的网格。

显示仍用原表（render 里按 cells 画 HTML 表），这里只供判据取数。
"""
import re

NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")


def num(s):
    if s is None:
        return None
    s = str(s).replace(",", "").replace("，", "").replace(" ", "")
    m = NUM_RE.search(s)
    return float(m.group()) if m else None


def build(blocks):
    out = []
    for b in blocks:
        if b.get("type") != "table":
            continue
        t = b.get("table") or {}
        cells = t.get("cells") or []
        if not cells:
            continue
        header = [str(c or "").strip() for c in cells[0]]
        rows = []
        for i, r in enumerate(cells[1:]):
            rows.append({"no": i + 1, "cells": [str(c or "").strip() for c in r]})
        out.append({
            "id": b.get("block_id"),
            "page": b.get("page_pdf"),
            "title": t.get("title") or "",
            "header": header,
            "rows": rows,
            "has_header": any(k in "".join(header) for k in ("序号", "名称", "单位", "数量", "金额", "合计")),
        })
    return out


def find(tables, *words, pages=None):
    """按标题/表头/首列关键词找表；words 全命中才算。"""
    hit = []
    for t in tables:
        if pages and t["page"] not in pages:
            continue
        text = (t["title"] or "") + " " + " ".join(t["header"])
        if all(w in text for w in words):
            hit.append(t)
    return hit


def col(t, *words):
    """返回表头中第一个含关键词的列号。"""
    for i, h in enumerate(t["header"]):
        if any(w in h for w in words):
            return i
    return -1


def col_sum(t, idx):
    total = 0.0
    n = 0
    for r in t["rows"]:
        if idx < len(r["cells"]):
            v = num(r["cells"][idx])
            if v is not None:
                total += v
                n += 1
    return total, n
