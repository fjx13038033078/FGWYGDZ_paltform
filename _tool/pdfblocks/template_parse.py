# -*- coding: utf-8 -*-
"""把山西省以工代赈可研参考提纲 docx 解析成模板 JSON。

用法：python _tool/pdfblocks/template_parse.py [docx路径] [输出json]
默认读 知识库\\关于印发…参考提纲的通知.docx，写 rules/templates/shanxi_2024.json
"""
import json
import os
import re
import sys

from docx import Document

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_DOCX = os.path.join(
    r"C:\Users\Lenovo\Desktop\myz\专家库相关\可研审核工具\知识库",
    "关于印发山西省以工代赈项目可行性研究报告（或实施方案）参考提纲的通知.docx",
)
DEFAULT_OUT = os.path.join(ROOT, "_tool", "pdfblocks", "rules", "templates", "shanxi_2024.json")

RE_CH = re.compile(r"^第([一二三四五六七八九十]+)章\s*(.*)$")
RE_SEC = re.compile(r"^（([一二三四五六七八九十]+)）\s*(.*)$")
RE_ITEM = re.compile(r"^(\d{1,2})\s*[.、．]\s*(.+)$")

CN = "一二三四五六七八九十"


def cn_num(s):
    if s == "十":
        return 10
    if s.startswith("十"):
        return 10 + CN.index(s[1]) + 1
    if s.endswith("十"):
        return (CN.index(s[0]) + 1) * 10
    if "十" in s:
        a, b = s.split("十")
        return (CN.index(a) + 1) * 10 + (CN.index(b) + 1)
    return CN.index(s) + 1


def clean(t):
    return re.sub(r"\s+", " ", t).strip()


def item_label(text):
    """从“1. 项目名称：项目全称及简称。”里取出“项目名称”。"""
    t = clean(text).lstrip(".．· ")
    for sep in ("：", ":", "。"):
        if sep in t:
            head = t.split(sep)[0]
            if 2 <= len(head) <= 14:
                return head.strip("；;，,、 ")
            break
    if len(t) <= 14:
        return t.strip("；;，,、 ")
    return None


def parse(path):
    doc = Document(path)
    nodes = []
    tables = []
    cover_idx = None

    cur_ch = None
    cur_sec = None
    ch_i = sec_i = item_i = 0
    pending_table_caption = None

    texts = [clean(p.text) for p in doc.paragraphs if clean(p.text)]
    appendix_items = []
    for k, t in enumerate(texts):
        if t.startswith("根据项目实际情况"):
            buf = t
            for nxt in texts[k + 1:k + 3]:
                if nxt and not nxt.startswith("第"):
                    buf += nxt
            m2 = re.search(r"(?:可一并附|一般应包括|包括)(.+?)(?:等。|。)", buf)
            body = re.sub(r"\s+", "", (m2.group(1) if m2 else buf))
            parts = re.split(r"[、](?=项目区)", body)
            appendix_items = [x.strip() for x in parts[0].split("，") if x.strip()]
            appendix_items += [x.strip() for x in parts[1:] if x.strip()]
            appendix_items = [x.rstrip("等").strip() for x in appendix_items]
            break

    for idx, t in enumerate(texts):
        prev = texts[idx - 1] if idx else ""

        if t == "封面格式":
            nodes.append({
                "id": "cover", "parent": None, "lv": 0, "kind": "cover",
                "title": "封面", "aliases": [], "required": True,
                "fields": ["项目名称", "建设单位", "编制单位", "日期"],
            })
            cover_idx = len(nodes) - 1
            continue

        m = RE_CH.match(t)
        if m and len(t) <= 40:
            ch_i += 1
            sec_i = 0
            cur_sec = None
            cid = f"c{ch_i}"
            nodes.append({
                "id": cid, "parent": None, "lv": 1, "kind": "chapter",
                "title": f"第{m.group(1)}章 {m.group(2)}".strip(),
                "aliases": [], "required": True, "num": cn_num(m.group(1)),
            })
            cur_ch = cid
            continue

        m = RE_SEC.match(t)
        if m and cur_ch:
            sec_i += 1
            sid = f"{cur_ch}s{sec_i}"
            nodes.append({
                "id": sid, "parent": cur_ch, "lv": 2, "kind": "section",
                "title": f"（{m.group(1)}）{m.group(2)}", "aliases": [],
                "required": True,
            })
            cur_sec = sid
            continue

        def add_table(src):
            name = src.replace("（参考模板）", "").replace("(参考模板)", "").strip("（）() ")
            name = re.sub(r"^[xX×\s]*以工代赈项目\s*", "", name)
            name = re.sub(r"^[xX×]{2,}\s*年?\s*[xX×]{2,}\s*月?\s*", "", name)
            tables.append({
                "id": f"t{len(tables)+1}",
                "anchor": cur_sec or cur_ch,
                "kind": "table",
                "title": name,
                "aliases": [],
                "required": True,
                "key_cols": [],
            })

        if t.strip("（）() ") == "参考模板":
            if prev and "参考模板" not in prev:
                add_table(prev)
            continue

        if "参考模板" in t:
            add_table(t)
            continue

        m = RE_ITEM.match(t)
        if m and cur_sec:
            label = item_label(m.group(2))
            if label and re.match(r"^[\u4e00-\u9fa5A-Za-z]", label):
                item_i += 1
                nodes.append({
                    "id": f"{cur_sec}i{item_i}", "parent": cur_sec, "lv": 3,
                    "kind": "item", "title": label, "aliases": [],
                    "required": True, "note": clean(m.group(2))[:120],
                })
                continue

        if t.startswith("根据项目实际情况") and cur_ch:
            nodes.append({
                "id": f"{cur_ch}appendix", "parent": cur_ch, "lv": 2,
                "kind": "appendix", "title": "附表、附图和附件清单",
                "aliases": [], "required": True,
                "note": t[:200], "items": appendix_items,
            })

    # 条件章：公益岗 / 折股 二选一
    conditions = []
    for n in nodes:
        if n["kind"] != "chapter":
            continue
        if "公益性岗位" in n["title"]:
            n["condition"] = "赈济模式含公益性岗位"
            conditions.append({"node": n["id"], "when": "赈济模式含公益性岗位", "else": "skip"})
        if "资产折股" in n["title"]:
            n["condition"] = "赈济模式含资产折股分红"
            conditions.append({"node": n["id"], "when": "赈济模式含资产折股分红", "else": "skip"})

    # 目录：可选提示项
    nodes.insert(cover_idx + 1 if cover_idx is not None else 0, {
        "id": "toc", "parent": None, "lv": 0, "kind": "toc",
        "title": "目录", "aliases": ["目次"], "required": False,
    })

    return {
        "meta": {
            "name": "山西省以工代赈项目可行性研究报告（或实施方案）参考提纲",
            "version": 1,
            "source": "山西省发展和改革委员会 2024-01-10 通知附件",
            "note": "kind: cover/toc/chapter/section/item/table/appendix；required=false 表示提示项",
        },
        "nodes": nodes,
        "tables": tables,
        "conditions": conditions,
    }


def main():
    docx = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_DOCX
    out = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_OUT
    data = parse(docx)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    ch = [n for n in data["nodes"] if n["kind"] == "chapter"]
    se = [n for n in data["nodes"] if n["kind"] == "section"]
    it = [n for n in data["nodes"] if n["kind"] == "item"]
    print("ok", out)
    print("chapters", len(ch), "sections", len(se), "items", len(it), "tables", len(data["tables"]))
    for n in ch:
        print(" ", n["id"], n["title"], "| 节", sum(1 for x in se if x["parent"] == n["id"]),
              "| 条", sum(1 for x in it if x["parent"] and x["parent"].startswith(n["id"] + "s")))
    for t in data["tables"]:
        print("  T", t["id"], t["title"], "->", t["anchor"])


if __name__ == "__main__":
    main()
