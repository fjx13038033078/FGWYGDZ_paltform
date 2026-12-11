# -*- coding: utf-8 -*-
r"""文档地图 v0：把一份已解析 PDF 变成「模型和人都能读的骨架」。

纯脚本、确定性，不调用任何模型：
  - 章节树（章/节 + 起止页 + 块数）
  - 表格清单（表名、页、行列数、表头、角色）
  - 图/扫描页/图纸页/空白页清单（扫描页标 needs_ocr）
  - 关键数字索引（总投资、中央资金、劳务报酬、人数…值 + 页 + 块号）
  - 覆盖率（有文字的页 / 总页 / 待 OCR 页）

用法：
  python _tool\pdfblocks\docmap.py [输出目录]
  不给目录则取 output\_web 下最新一次解析结果。
"""
from __future__ import annotations

import glob
import json
import os
import re
import sys
from collections import OrderedDict

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

NUM = r"([0-9][0-9,]*\.?[0-9]*)"

FIELDS = [
    ("总投资", rf"项目总投资[^0-9]{{0,12}}{NUM}\s*(万元|亿元)"),
    ("中央资金", rf"(?:申请)?(?:中央|上级)(?:预算内)?(?:资金|投资)?[^0-9]{{0,12}}{NUM}\s*(万元)"),
    ("劳务报酬", rf"劳务报酬[^0-9]{{0,12}}{NUM}\s*(万元)"),
    ("建安工程费", rf"建安工程费[^0-9]{{0,10}}{NUM}\s*(万元)"),
    ("其他费用", rf"(?:工程建设)?其他费用?[^0-9]{{0,10}}{NUM}\s*(万元)"),
    ("预备费", rf"预备费[^0-9]{{0,10}}{NUM}\s*(万元)"),
    ("带动就业", rf"(?:带动|吸纳|预计带动)[^0-9]{{0,10}}{NUM}\s*人"),
    ("常住人口", rf"常住人口[^0-9]{{0,10}}{NUM}\s*人"),
    ("劳务报酬占比", rf"占(?:中央|上级)?(?:资金|投资)[^0-9]{{0,8}}{NUM}\s*%"),
]

SUBGROUP = re.compile(r"(返乡|脱贫|监测|低收入|失业|退役军人|残疾|普通群众|重点群体)")

ROLE_HINTS = [    ("概算表", ("概算", "估算", "投资概算")),
    ("进度表", ("进度", "工期安排")),
    ("风险表", ("风险", "社会稳定")),
    ("用工表", ("用工", "劳动力", "务工")),
    ("报酬表", ("劳务报酬", "报酬发放", "发放标准")),
    ("投资表", ("投资", "资金筹措")),
    ("概况表", ("概况", "基本情况")),
]


def latest_dir() -> str:
    dirs = sorted(glob.glob(os.path.join(ROOT, "output", "_web", "*")))
    if not dirs:
        raise SystemExit("output\\_web 下没有解析结果")
    return dirs[-1]


def table_role(title: str) -> str:
    for name, keys in ROLE_HINTS:
        if any(k in title for k in keys):
            return name
    return "其他"


def cell(v) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()


TITLE_BY_HEADER = [
    ("身份证号", "人员名单表"),
    ("概算投资", "投资概算表"),
    ("综合单价", "工程量测算表"),
    ("工资标准", "劳务报酬标准表"),
    ("风险程度", "风险分析表"),
    ("风险", "风险分析表"),
    ("定额", "单价分析表"),
    ("材料", "人材机价差表"),
]


def guess_title(header: str, page: int, n: int) -> str:
    for key, name in TITLE_BY_HEADER:
        if key in header:
            return name
    cols = [c for c in header.split(" / ") if c][:2]
    if cols:
        return f"表 p{page}（{'/'.join(cols)}）"
    return f"表 p{page}#{n}"


def group_tables(tables: list) -> list:
    out = []
    for t in tables:
        key = ("H:" + norm(t["header"])) if t["title"].startswith("表 p") else norm(t["title"])
        if out:
            p = out[-1]
            consecutive = t["page"] == p["page_end"] + 1
            same_cols = t["cols"] == p["cols"]
            similar_rows = abs(t["rows"] - p["rows"]) <= max(3, int(0.3 * p["rows"]))
            caption_cont = (not p["title"].startswith("表 p")) and t["rows"] <= p["rows"] * 1.5
            if consecutive and same_cols and (p["_key"] == key or similar_rows or caption_cont):
                p["page_end"] = t["page"]
                p["rows"] += t["rows"]
                p["parts"] += 1
                continue
        tt = dict(t)
        tt["_key"] = key
        tt["page_end"] = t["page"]
        tt["parts"] = 1
        out.append(tt)
    return out


def ranges(pages: list) -> str:
    if not pages:
        return ""
    pages = sorted(pages)
    out, start, prev = [], pages[0], pages[0]
    for p in pages[1:]:
        if p == prev + 1:
            prev = p
            continue
        out.append((start, prev))
        start = prev = p
    out.append((start, prev))
    return ", ".join(f"p{a}" if a == b else f"p{a}–p{b}" for a, b in out)


def table_head(cells: list) -> str:
    if not cells:
        return ""
    first = [cell(c) for c in cells[0] if cell(c)]
    if len(first) >= 2:
        return " / ".join(first[:6])
    return ""


def norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def build(outdir: str) -> dict:
    blocks_doc = json.load(open(os.path.join(outdir, "blocks.json"), encoding="utf-8"))
    result = json.load(open(os.path.join(outdir, "result.json"), encoding="utf-8"))

    blocks = blocks_doc["blocks"]
    pages = blocks_doc.get("pages") or []
    nodes = result["nodes"]
    chapters_raw = result.get("chapters") or []

    # ---- 章节 ----
    chapters = []

    def walk(items, parent=""):
        for it in items:
            ch = {
                "level": it.get("level", 1),
                "title": it.get("title", ""),
                "page": it.get("page_pdf"),
                "path": (parent + "/" + it.get("title", "")) if parent else it.get("title", ""),
                "subs": [],
            }
            chapters.append(ch)
            kids = it.get("children") or []
            if kids:
                walk(kids, ch["path"])
                ch["subs"] = [k for k in chapters if k["path"].startswith(ch["path"] + "/")]

    walk(chapters_raw)
    tops = [c for c in chapters if c["level"] == 1]
    for i, c in enumerate(tops):
        c["page_end"] = (tops[i + 1]["page"] - 1) if i + 1 < len(tops) else (len(pages) or 0)
        c["index"] = i + 1
        want = norm(c["title"])
        c["blocks"] = sum(1 for b in blocks if norm((b.get("chapter_path") or [""])[0]) == want)

    # ---- 表 / 图 / 占位页 ----
    tables, figures = [], []
    tally = {"table": 0, "img": 0}
    last_h = None
    recent_text = []  # (page, text), 用于给表格找题注
    for n in nodes:
        if n["k"] == "h":
            last_h = n
            recent_text = []
        elif n["k"] == "p":
            recent_text.append((n["p"], (n.get("t") or "").strip()))
            recent_text = recent_text[-8:]
        elif n["k"] == "t":
            tally["table"] += 1
            cells = n.get("cells") or []
            cols = max((len(r) for r in cells), default=0)
            first = next((cell(c) for c in (cells[0] if cells else []) if cell(c)), "")

            # 表名：优先找同页/上一页、以「表」结尾的短行；其次短标题；最后首格
            title = ""
            for p, t in reversed(recent_text):
                if abs(p - n["p"]) <= 1 and 3 <= len(t) <= 40 and re.search(r"(表|清单|一览表)\s*$", t):
                    title = t
                    break
            if not title:
                cand = cell(first)
                if (3 <= len(cand) <= 30 and re.search(r"(表|清单|一览表)\s*$", cand)
                        and not re.match(r"^[0-9]+$", cand)):
                    title = cand
            if not title:
                title = guess_title(table_head(cells), n["p"], tally["table"])
            tables.append({
                "id": f"t{n['p']:03d}-{tally['table']:02d}",
                "title": title,
                "page": n["p"],
                "chapter": (last_h or {}).get("ch") or "",
                "rows": len(cells),
                "cols": cols,
                "header": table_head(cells),
                "role": table_role(title + " " + table_head(cells)),
            })
        elif n["k"] == "img":
            tally["img"] += 1
            figures.append({"no": n.get("n"), "page": n["p"], "chapter": n.get("ch", ""), "kind": "image"})

    placeholders = [n for n in nodes if n["k"] == "ph"]
    scan_pages = sorted({n["p"] for n in placeholders if n.get("kind") == "scan"})
    draw_pages = sorted({n["p"] for n in placeholders if n.get("kind") == "drawing"})
    blank_pages = sorted({n["p"] for n in placeholders if n.get("kind") == "blank"})

    # ---- 关键数字 ----
    numbers = OrderedDict()
    for b in blocks:
        if b["type"] != "text":
            continue
        text = b.get("text") or ""
        for field, pat in FIELDS:
            for m in re.finditer(pat, text):
                val = (m.group(1) or "").replace(",", "")
                unit = m.group(2) if m.lastindex and m.lastindex >= 2 else ""
                key = (field, val, b["page_pdf"])
                if key in numbers:
                    continue
                start = max(0, m.start() - 24)
                head = text[max(0, m.start() - 18):m.start()]
                quote = text[start:m.end() + 8].replace("\n", " ")
                chapter = "/".join((b.get("chapter_path") or [])[:2])
                chapter = re.sub(r"^(第[一二三四五六七八九十百零〇\d]+[章节])\s*", r"\1 ", chapter)
                numbers[key] = {
                    "field": field,
                    "value": val,
                    "unit": unit,
                    "page": b["page_pdf"],
                    "block": b["block_id"],
                    "chapter": chapter,
                    "part": bool(SUBGROUP.search(head + text[m.end():m.end() + 12])),
                    "quote": quote.strip(),
                }

    tables = group_tables(tables)

    text_pages = {b["page_pdf"] for b in blocks if (b.get("text") or "").strip()}
    total_pages = len(pages) or (result.get("meta", {}).get("page_count") or 0)

    return {
        "doc": {
            "id": result.get("id"),
            "name": result.get("meta", {}).get("file_name"),
            "pages": total_pages,
            "blocks": len(blocks),
            "chars": sum(len(b.get("text") or "") for b in blocks if b.get("type") == "text"),
            "toc_pages": result.get("toc_pages") or [],
        },
        "coverage": {
            "pages_total": total_pages,
            "pages_with_text": len(text_pages),
            "text_ratio": round(len(text_pages) / total_pages, 3) if total_pages else 0,
            "scan_pages": scan_pages,
            "drawing_pages": draw_pages,
            "blank_pages": blank_pages,
            "needs_ocr": scan_pages,
        },
        "chapters": tops,
        "all_chapters": chapters,
        "tables": tables,
        "figures": figures,
        "numbers": list(numbers.values()),
        "warnings": result.get("warnings") or [],
    }


def render_md(m: dict) -> str:
    d, cov = m["doc"], m["coverage"]
    L = []
    L.append(f"# 文档地图 · {d['name']}")
    L.append("")
    L.append(f"> {d['pages']} 页 · {d['blocks']} 块 · {d['chars']} 字 · 有文字页 {cov['pages_with_text']}/{cov['pages_total']}")
    L.append("")
    if m["warnings"]:
        L.append("**解析提示**：" + "；".join(m["warnings"][:4]) + ("…" if len(m["warnings"]) > 4 else ""))
        L.append("")

    L.append("## 一、章节骨架")
    L.append("")
    L.append("| 序 | 标题 | 起止页 | 块数 | 节数 |")
    L.append("|---|---|---|---|---|")
    for c in m["chapters"]:
        L.append(f"| {c['index']} | {c['title']} | p{c['page']}–{c['page_end']} | {c['blocks']} | {len(c['subs'])} |")
    L.append("")
    L.append("<details><summary>展开到节</summary>")
    L.append("")
    for c in m["all_chapters"]:
        if c["level"] == 1:
            continue
        L.append(f"- {c['path']} · p{c['page']}")
    L.append("")
    L.append("</details>")
    L.append("")

    L.append(f"## 二、表格清单（{len(m['tables'])} 组）")
    L.append("")
    L.append("| 表名 | 页 | 行×列 | 角色 | 表头（前 6 列） |")
    L.append("|---|---|---|---|---|")
    for t in m["tables"]:
        page = f"p{t['page']}" if t["parts"] == 1 else f"p{t['page']}–p{t['page_end']}（{t['parts']} 段）"
        L.append(f"| {t['title']} | {page} | {t['rows']}×{t['cols']} | {t['role']} | {t['header']} |")
    L.append("")

    L.append(f"## 三、图与占位页")
    L.append("")
    L.append(f"- 图片占位：{len(m['figures'])} 张（编号 1–{len(m['figures'])}）")
    L.append(f"- 扫描页（待 OCR）：{len(cov['scan_pages'])} 页 —— " + ranges(cov["scan_pages"]))
    L.append(f"- 图纸页：{len(cov['drawing_pages'])} 页 —— " + ranges(cov["drawing_pages"]))
    L.append(f"- 空白页：{len(cov['blank_pages'])} 页 —— " + (ranges(cov["blank_pages"]) or "无"))
    L.append("")

    L.append(f"## 四、关键数字索引（{len(m['numbers'])} 条）")
    L.append("")
    L.append("| 字段 | 值 | 性质 | 页 | 块 | 章 | 原文 |")
    L.append("|---|---|---|---|---|---|---|")
    for n in m["numbers"]:
        tag = "分项" if n.get("part") else "主值"
        L.append(f"| {n['field']} | {n['value']}{n['unit']} | {tag} | p{n['page']} | {n['block']} | {n['chapter']} | {n['quote'][:60]} |")
    L.append("")
    L.append("## 五、怎么用这份地图")
    L.append("")
    L.append("- 每道审查题先看「章节骨架」定位，再按「关键数字索引」找证据页；表格只取名片（表名+表头+前三列）。")
    L.append("- 扫描页没有文字层，任何涉及这些页的结论都必须标「需 OCR / 未校验」，不能默认已读。")
    L.append("- 地图由脚本生成，换 PDF 重跑即可；语义摘要与别名表是下一层（v1），不在这份文件里。")
    L.append("")
    return "\n".join(L)


def render_brief(m) -> str:
    """给 AI 的紧凑版：只保留定位所需，约 5k 字。"""
    doc, cov = m["doc"], m["coverage"]
    L = [f"# 文档地图（精简）· {doc['name']}", ""]
    L.append(f"{doc['pages']} 页 · {doc['blocks']} 块 · {doc['chars']} 字 · 有文字页 {cov['pages_with_text']}/{cov['pages_total']} · 表 {len(m['tables'])} 组 · 图 {len(m['figures'])}")
    L.append("")
    L.append("## 章")
    for c in m["chapters"]:
        L.append(f"{c['index']}. {c['title']} p{c['page']}–{c['page_end']}（{c['blocks']} 块）")
    L.append("")
    L.append("## 表")
    for t in m["tables"]:
        page = f"p{t['page']}" if t["parts"] == 1 else f"p{t['page']}–p{t['page_end']}"
        head = " / ".join([h for h in t["header"].split(" / ") if h][:4])
        L.append(f"- {t['title']} | {page} | {t['rows']}×{t['cols']} | {t['role']} | {head}")
    L.append("")
    L.append("## 关键数字（同值多页合并）")
    seen = OrderedDict()
    for n in m["numbers"]:
        k = (n["field"], n["value"], n["unit"])
        seen.setdefault(k, {"pages": [], "tag": "分项" if n.get("part") else "主值"})
        if n["page"] not in seen[k]["pages"]:
            seen[k]["pages"].append(n["page"])
        if not n.get("part"):
            seen[k]["tag"] = "主值"
    for (field, val, unit), v in seen.items():
        L.append(f"- {field} = {val}{unit}（{v['tag']}）p" + ", p".join(str(p) for p in v["pages"]))
    L.append("")
    L.append("## 无文字页")
    L.append(f"- 扫描页：{ranges(cov['scan_pages'])}（须 OCR，未读）")
    L.append(f"- 图纸页：{ranges(cov['drawing_pages'])}（作者/图名不在文本层）")
    L.append(f"- 空白页：{ranges(cov['blank_pages']) or '无'}")
    L.append("")
    return "\n".join(L)


def main():
    outdir = sys.argv[1] if len(sys.argv) > 1 else latest_dir()
    m = build(outdir)
    json_path = os.path.join(ROOT, "文档地图.json")
    md_path = os.path.join(ROOT, "文档地图.md")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=1)
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(render_md(m))
    brief_path = os.path.join(ROOT, "文档地图_精简.md")
    with open(brief_path, "w", encoding="utf-8") as f:
        f.write(render_brief(m))
    print(json.dumps({
        "dir": outdir,
        "pages": m["doc"]["pages"],
        "chapters": len(m["chapters"]),
        "tables": len(m["tables"]),
        "figures": len(m["figures"]),
        "numbers": len(m["numbers"]),
        "text_ratio": m["coverage"]["text_ratio"],
        "scan": len(m["coverage"]["scan_pages"]),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
