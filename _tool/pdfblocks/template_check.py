# -*- coding: utf-8 -*-
"""对照“山西省以工代赈可研参考提纲”检查一份解析结果。

用法：
  python _tool/pdfblocks/template_check.py <output/_web/rid> [模板json]
输出 <outdir>/template_check.json，并打印汇总。
"""
import difflib
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TPL = os.path.join(ROOT, "_tool", "pdfblocks", "rules", "templates", "shanxi_2024.json")

RE_CH = re.compile(r"^第([一二三四五六七八九十百零〇]+)章\s*(.*)$")
RE_SEC = re.compile(r"^（([一二三四五六七八九十]+)）\s*(.*)$")
CN = "零一二三四五六七八九十"


def cn_num(s):
    s = s.strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    if "十" in s:
        a, b = s.split("十", 1) if s.count("十") == 1 else ("", "")
        hi = CN.index(a) if a else 1
        lo = CN.index(b) if b else 0
        return hi * 10 + lo if a else 10 + lo
    return CN.index(s) if s in CN else None


def norm(s):
    s = str(s or "")
    s = s.replace("（", "(").replace("）", ")").replace("：", ":")
    s = re.sub(r"\s+", "", s)
    s = re.sub(r"[，,。.;；、·…\-—_]+$", "", s)
    return s


def strip_prefix(s):
    s = norm(s)
    s = re.sub(r"^第[一二三四五六七八九十百零〇\d]+[章节]", "", s)
    s = re.sub(r"^\([一二三四五六七八九十]+\)", "", s)
    s = re.sub(r"^\d+(\.\d+)*[.、]?", "", s)
    return s


def sim(a, b):
    a, b = strip_prefix(a), strip_prefix(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if a in b or b in a:
        return 0.9
    return difflib.SequenceMatcher(None, a, b).ratio()


def flatten_chapters(chapters):
    out = []

    def walk(nodes, parent=None):
        for n in nodes:
            out.append({
                "level": n.get("level", 1),
                "title": n.get("title", ""),
                "page": n.get("page_pdf"),
                "parent": parent,
            })
            walk(n.get("children") or [], len(out) - 1)

    walk(chapters)
    return out


def load(outdir):
    with open(os.path.join(outdir, "result.json"), encoding="utf-8") as fh:
        res = json.load(fh)
    with open(os.path.join(outdir, "blocks.json"), encoding="utf-8") as fh:
        blk = json.load(fh)
    import scan_review
    return res, scan_review.augment(blk["blocks"],outdir)


def page_text(blocks, p0, p1):
    return "\n".join(b.get("text") or "" for b in blocks
                     if b.get("type") == "text" and p0 <= (b.get("page_pdf") or 0) <= p1)


def check(outdir, tpl_path=TPL):
    with open(tpl_path, encoding="utf-8") as fh:
        tpl = json.load(fh)
    res, blocks = load(outdir)
    toc = set(res.get("toc_pages") or [])
    heads = flatten_chapters(res.get("chapters") or [])
    blocks = [b for b in blocks if b.get("page_pdf") not in toc]
    pages = [b.get("page_pdf") or 0 for b in blocks]
    last_page = max([1, res.get("meta", {}).get("page_count") or 0, *pages])

    nodes = tpl["nodes"]
    by_id = {n["id"]: n for n in nodes}
    results = {}

    # ---- 章节 ----
    used = set()
    for n in [x for x in nodes if x["kind"] == "chapter"]:
        num = n.get("num")
        cand = [h for h in heads if h["level"] == 1 and id(h) not in used
                and (h["page"] or 0) > 0 and h["page"] not in toc]
        best, bs = None, 0.0
        for h in cand:
            m = RE_CH.match(norm(h["title"]))
            same = bool(m and cn_num(m.group(1)) == num)
            s = sim(n["title"], h["title"]) + (0.25 if same else 0)
            if s > bs:
                best, bs = h, s
        if best and bs >= 0.9:
            used.add(id(best))
            same_num = bool(RE_CH.match(norm(best["title"])) and
                            cn_num(RE_CH.match(norm(best["title"])).group(1)) == num)
            st = "ok" if (same_num or sim(n["title"], best["title"]) >= 0.95) else "warn"
            results[n["id"]] = {
                "status": st, "page": best["page"], "matched": best["title"],
                "score": round(min(bs, 1.2), 2),
                "reason": "" if st == "ok" else "章号与模板有差异",
            }
        else:
            results[n["id"]] = {"status": "miss", "page": None, "matched": "",
                                "score": round(bs, 2), "reason": "未找到该章"}

    # ---- 条件章 ----
    overview = results.get("c1", {}).get("page")
    next_chapter = min((r["page"] for r in results.values()
                        if overview and r["page"] and r["page"] > overview), default=last_page + 1)
    overview_text = page_text(blocks, overview, next_chapter - 1) if overview else ""
    mode_lines = re.findall(r"赈济模式\s*[:：]\s*([^\n。；;]+)", overview_text)
    declarations = [norm(line) for line in mode_lines if not re.search(r"或|二选一|不采用|不设置|未采用|×", line)]
    declared = {"公益性岗位": any("公益性岗位" in line for line in declarations),
                "资产折股": any("资产折股" in line for line in declarations)}
    for cond in tpl.get("conditions") or []:
        node = by_id.get(cond["node"])
        if not node:
            continue
        key = "公益性岗位" if "公益" in cond["when"] else "资产折股"
        current = results.get(node["id"], {})
        if current.get("status") == "miss" and sum(declared.values()) == 1 and not declared[key]:
            results[node["id"]] = {"status": "skip", "page": None, "matched": "",
                                   "score": 0, "reason": "项目概况明确采用另一种赈济模式"}
        elif current.get("status") == "miss" and sum(declared.values()) != 1:
            current.update(status="warn", reason="赈济模式未明确，需人工确认本章是否适用")

    # ---- 节 ----
    ch_page = {nid: (results[nid]["page"] or -1) for nid in results if by_id[nid]["kind"] == "chapter"}
    ch_order = sorted(((p, nid) for nid, p in ch_page.items() if p > 0))
    for n in [x for x in nodes if x["kind"] == "section"]:
        parent = n["parent"]
        pr = results.get(parent) or {}
        if not pr.get("page"):
            results[n["id"]] = {"status": "skip", "page": None, "matched": "", "score": 0,
                                "reason": "所属章不适用" if pr.get("status") == "skip" else "所属章未定位"}
            continue
        p0 = pr.get("page") or 0
        nxt = [p for p, _ in ch_order if p > p0]
        p1 = (min(nxt) - 1) if nxt else last_page
        local = [h for h in heads if h["level"] == 2 and h["page"] not in toc
                 and p0 <= (h["page"] or 0) <= p1]
        best, bs = None, 0.0
        for h in local:
            s = sim(n["title"], h["title"])
            if s > bs:
                best, bs = h, s
        if best and bs >= 0.72:
            results[n["id"]] = {"status": "ok" if bs >= 0.85 else "warn",
                                "page": best["page"], "matched": best["title"],
                                "score": round(bs, 2),
                                "reason": "" if bs >= 0.85 else "名称与模板有差异"}
        else:
            other = None
            for h in heads:
                if h["level"] == 2 and h["page"] and h["page"] not in toc and sim(n["title"], h["title"]) >= 0.85:
                    other = h
                    break
            if other:
                results[n["id"]] = {"status": "warn", "page": other["page"],
                                    "matched": other["title"], "score": 1.0,
                                    "reason": f"位置错：出现在第 {other['page']} 页，不属于本章"}
            else:
                results[n["id"]] = {"status": "miss", "page": None, "matched": "",
                                    "score": round(bs, 2), "reason": "本章内未找到该节"}

    # ---- 条目 ----
    for n in [x for x in nodes if x["kind"] == "item"]:
        parent = n["parent"]
        pr = results.get(parent) or {}
        if not pr.get("page") or pr.get("status") not in ("ok", "warn"):
            results[n["id"]] = {"status": "skip", "page": None, "matched": "", "score": 0,
                                "reason": "所属节未定位"}
            continue
        labels = [norm(x) for x in [n["title"], *(n.get("aliases") or [])] if norm(x)]
        p0 = results[parent].get("page") or 1
        chapter_id = by_id[parent].get("parent")
        siblings = [s for s in nodes if s["kind"] == "section" and s.get("parent") == chapter_id]
        later = siblings[siblings.index(by_id[parent]) + 1:]
        boundaries = [results[s["id"]]["page"] for s in later if (results.get(s["id"], {}).get("page") or 0) >= p0]
        boundaries += [p for p, _ in ch_order if p > p0]
        p1 = max(p0, min(boundaries) - 1) if boundaries else last_page
        txt = norm(page_text(blocks, p0, p1))
        matched_page = next((p for p in range(p0, p1 + 1)
                             if any(label in norm(page_text(blocks, p, p)) for label in labels)), None)
        if matched_page:
            results[n["id"]] = {"status": "ok", "page": matched_page, "matched": n["title"], "score": 1.0, "reason": ""}
        else:
            hit = any(len(label) > 4 and (label[:4] in txt or label[-4:] in txt) for label in labels)
            optional = n.get("required") is False
            results[n["id"]] = {"status": "warn" if hit else "skip" if optional else "miss", "page": p0,
                                "matched": n["title"] if hit else "",
                                "score": 0.5 if hit else 0,
                                "reason": "仅部分命中" if hit else
                                "参考或条件要点，按项目实际核对" if optional else "未在该节找到该要点"}

    # ---- 表 ----
    table_blocks = [b for b in blocks if b.get("type") == "table"]
    pos = {id(b): i for i, b in enumerate(blocks)}
    text_blocks = [(i, b) for i, b in enumerate(blocks) if b.get("type") == "text" and b.get("text")]
    pages_txt = {}
    for i, b in text_blocks:
        pg = b.get("page_pdf") or 0
        pages_txt[pg] = pages_txt.get(pg, "") + norm(b["text"])

    def primary(title):
        t = re.split(r"[（(]", norm(title))[0]
        t = re.sub(r"(表|清单|一览表|台账|公示|合同|领款单|单)$", "", t)
        t = t.replace("以工代赈", "").replace("项目", "")
        return t

    tbl_result = []
    for t in tpl.get("tables") or []:
        best, bs = None, 0.0
        key = primary(t["title"])
        for b in table_blocks:
            header = " ".join(str(c) for c in (b.get("table", {}).get("header") or []))
            pg = b.get("page_pdf") or 0
            caps = [x for i, x in text_blocks
                    if x.get("page_pdf") == pg and pos[id(x)] < pos[id(b)]
                    and re.search(r"(表|清单|一览表|台账|公示|合同|领款单|单)$", norm(x["text"]))]
            cap = norm(caps[-1]["text"]) if caps else ""
            ctx = pages_txt.get(pg, "")
            short_hit = any(
                (norm(t["title"]) in norm(x["text"]) or (key and len(key) >= 2 and key in norm(x["text"])))
                and len(norm(x["text"])) <= 50
                for _, x in text_blocks if (x.get("page_pdf") or 0) == pg
            )
            s = 0.0
            if cap:
                s = max(s, sim(t["title"], cap), 0.95 if norm(t["title"]) in cap else 0)
            if header:
                s = max(s, sim(t["title"], header) * 0.85)
            if short_hit:
                s = max(s, 0.95 if norm(t["title"]) in ctx else 0.9 if key and key in ctx else 0)
            if s > bs:
                best, bs = b, s
        if best and bs >= 0.6:
            tbl_result.append({"id": t["id"], "title": t["title"], "anchor": t.get("anchor"),
                               "status": "ok" if bs >= 0.8 else "warn",
                               "page": best.get("page_pdf"), "score": round(bs, 2),
                               "reason": "" if bs >= 0.8 else "表名匹配偏弱，需人工确认"})
        else:
            optional = t.get("required") is False
            tbl_result.append({"id": t["id"], "title": t["title"], "anchor": t.get("anchor"),
                               "status": "skip" if optional else "miss", "page": None, "score": round(bs, 2),
                               "reason": "参考或条件表单，按项目实际核对" if optional else "未定位该表，请核对材料"})

    # ---- 附录 ----
    app_result = []
    for n in [x for x in nodes if x["kind"] == "appendix"]:
        for it in n.get("items") or []:
            key = norm(it)
            start = results.get(n.get("parent"), {}).get("page")
            page = next((p for p, txt in sorted(pages_txt.items()) if start and p >= start and key in txt), None)
            app_result.append({"id": f'{n["id"]}:{key}', "title": it,
                               "status": "warn" if page else "skip", "page": page,
                               "score": 0, "required": False,
                               "reason": "附件章节找到名称，请核对实页" if page else "参考列举项，按项目实际核对"})

    # ---- 封面与目录 ----
    cover_limit = min(3, min(toc, default=4) - 1, (overview - 1) if overview else 3)
    cover_text = norm(page_text(blocks, 1, cover_limit))
    cover_fields = {
        "报告名称": any(t in cover_text for t in ("可行性研究报告", "实施方案")),
        "建设单位": "建设单位" in cover_text,
        "编制单位": "编制单位" in cover_text,
        "日期": bool(re.search(r"\d{4}[年.\-/]\d{1,2}[月.\-/]\d{1,2}", cover_text)),
    }
    cover_missing = [name for name, found in cover_fields.items() if not found]
    cover_ok = not cover_missing
    cover_st = "ok" if cover_ok else ("warn" if not cover_text else "miss")
    cover_reason = "" if cover_ok else (
        "前 3 页没有文字层（扫描件），封面要素请人工核对" if not cover_text
        else "封面待核对：" + "、".join(cover_missing))
    special = [{"id": "cover", "title": "封面（项目名称/建设单位/编制单位/日期）",
                "status": cover_st, "page": 1, "reason": cover_reason},
               {"id": "toc", "title": "目录", "status": "ok" if toc else "warn", "page": None,
                "reason": "" if toc else "未识别到目录页（提示项，不算错）"}]

    # ---- 汇总 ----
    def tally(kind, res_list):
        done = [x for x in res_list if x["status"] != "skip"]
        ok = sum(1 for x in res_list if x["status"] == "ok")
        warn = sum(1 for x in res_list if x["status"] == "warn")
        miss = sum(1 for x in res_list if x["status"] == "miss")
        return {"ok": ok, "warn": warn, "miss": miss, "total": len(done)}

    node_res = []
    for sp in special:
        if sp["id"] in by_id and sp["id"] not in results:
            results[sp["id"]] = {"status": sp["status"], "page": sp.get("page"),
                                 "matched": sp["title"], "score": 1 if sp["status"] == "ok" else 0,
                                 "reason": sp.get("reason", "")}
    tbl_map = {(t.get("anchor"), (t.get("title") or "").strip()): t for t in tbl_result}
    for n in nodes:
        r = results.get(n["id"])
        if r is None and n.get("kind") == "table":
            r = tbl_map.get((n.get("parent"), (n.get("title") or "").strip()))
        if r is None and n.get("kind") == "appendix":
            parent = results.get(n.get("parent")) or {}
            r = {"status": "warn" if parent.get("page") else "skip", "page": parent.get("page"),
                 "reason": "按项目核验实际附表、附图和批复要件"}
        r = r or {"status": "miss", "page": None, "matched": "", "score": 0, "reason": ""}
        node_res.append({**{k: n.get(k) for k in ("id", "kind", "title", "lv", "parent", "required", "num")},
                         **r})
    summary = {
        "chapters": tally("chapter", [x for x in node_res if x["kind"] == "chapter"]),
        "sections": tally("section", [x for x in node_res if x["kind"] == "section"]),
        "items": tally("item", [x for x in node_res if x["kind"] == "item"]),
        "tables": tally("table", tbl_result),
        "appendix": tally("appendix", app_result),
    }
    diffs = [{"id": x["id"], "kind": x["kind"], "title": x["title"], "status": x["status"],
              "page": x.get("page"), "reason": x.get("reason")}
             for x in node_res if x["kind"] not in ("table", "appendix") and x["status"] in ("miss", "warn")]
    diffs += [{"id": x["id"], "kind": "table", "title": x["title"], "status": x["status"],
               "page": x.get("page"), "reason": x.get("reason")} for x in tbl_result if x["status"] in ("miss", "warn")]
    diffs += [{"id": x["id"], "kind": "appendix", "title": x["title"], "status": x["status"],
               "page": x.get("page"), "reason": x.get("reason")}
              for x in app_result if x["status"] in ("miss", "warn")]

    out = {"doc": os.path.basename(outdir), "template": {"name": tpl["meta"]["name"],
                                                          "version": tpl["meta"].get("version", 1)},
           "summary": summary, "nodes": node_res, "tables": tbl_result,
           "appendix": app_result, "special": special, "diffs": diffs}
    with open(os.path.join(outdir, "template_check.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    return out


def main():
    outdir = sys.argv[1] if len(sys.argv) > 1 else sorted(
        os.path.join(ROOT, "output", "_web", d) for d in os.listdir(os.path.join(ROOT, "output", "_web"))
    )[-1]
    tpl_path = sys.argv[2] if len(sys.argv) > 2 else TPL
    out = check(outdir, tpl_path)
    print("outdir", outdir)
    for k, v in out["summary"].items():
        print(f"  {k:9s} 通过 {v['ok']:2d} / 可疑 {v['warn']:2d} / 缺失 {v['miss']:2d}  合计 {v['total']}")
    print("  diffs", len(out["diffs"]))


if __name__ == "__main__":
    main()
