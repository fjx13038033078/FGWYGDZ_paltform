"""2027 提前批评审要点：24 项脚本判定（10 否决 + 14 打分）。

不调模型；每项给出 状态/得分/原因/证据（页 + 原文），供界面表格与「原文」跳转。
"""
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_ROOT = os.path.join(os.path.dirname(os.path.dirname(HERE)), "output", "_web")


def _norm(t):
    return re.sub(r"\s+", "", t or "")


def load(rid):
    d = os.path.join(OUT_ROOT, rid)
    import approval_ocr
    # 读取评审结果必须只读。OCR由解析或显式识别动作完成，不能在刷新时重跑。
    blocks = json.load(open(os.path.join(d, "blocks.json"), encoding="utf-8"))["blocks"]
    res = json.load(open(os.path.join(d, "result.json"), encoding="utf-8"))
    meta = {**res.get("meta", {}), "toc_pages": res.get("toc_pages") or []}
    # 目录页不参与审查与证据（数字会命中目录条目）
    toc = set(res.get("toc_pages") or [])
    if toc:
        blocks = [b for b in blocks if (b.get("page_pdf") or 0) not in toc]
    vols = {}
    try:
        vols = {v["key"]: v for v in res.get("volumes", {}).get("vols", [])}
    except Exception:
        vols = {}
    import table_scope
    blocks=table_scope.from_folder(blocks,d)
    import v3_sources
    vols=v3_sources.correct_volumes(blocks+approval_ocr.blocks(d),vols)
    return d, blocks, meta, vols


# ---------- 取数 ----------

AMOUNT_RE = {
    "total": re.compile(r"总投资[^0-9]{0,12}([0-9][0-9,]*\.?[0-9]*)万元"),
    "central": re.compile(r"(?:申请中央(?:预算内)?(?:以工代赈)?(?:投资|资金)|中央预算内(?:以工代赈)?资金|中央资金|申请上级(?:以工代赈)?(?:财政)?资金|上级以工代赈资金|中央财政(?:常态化)?帮扶资金|中央财政资金)[^0-9]{0,14}([0-9][0-9,]*\.?[0-9]*)万元"),
    "wage": re.compile(r"劳务报酬[^0-9]{0,16}(?:共计|合计|总额|规模|为)?[^0-9]{0,6}([0-9][0-9,]*\.?[0-9]*)万元"),
    "build": re.compile(r"(?:建安(?:工程)?费|工程费用|建筑安装工程费)[^0-9]{0,8}([0-9][0-9,]*\.?[0-9]*)万元"),
    "other": re.compile(r"(?:工程建设)?其他费用?[^0-9]{0,8}([0-9][0-9,]*\.?[0-9]*)万元"),
    "reserve": re.compile(r"预备费[^0-9]{0,8}([0-9][0-9,]*\.?[0-9]*)万元"),
    "labor": re.compile(r"(?:吸纳|带动)[^0-9]{0,10}([0-9][0-9,]*)人"),
    "resident": re.compile(r"常住人口[^0-9]{0,6}([0-9][0-9,]*)人"),
}


def _num(s):
    try:
        return float(str(s).replace(",", ""))
    except Exception:
        return None


def _flat(t):
    """PDF 抽取会在数字与词之间插空格（如「733.61 万元」「资 金」），匹配前先压平。"""
    return re.sub(r"\s+", "", t or "")


_TBL_CACHE = {}


def _tables(blocks):
    k = id(blocks)
    if k not in _TBL_CACHE:
        try:
            import tgrid
            _TBL_CACHE[k] = tgrid.build(blocks)
        except Exception:
            _TBL_CACHE[k] = []
    return _TBL_CACHE[k]


def _scope_ok(text, key):
    """人口类数字：排除全镇/全乡口径，除非同段出现本村/项目村。"""
    if key != "resident":
        return True
    t = text or ""
    if any(w in t for w in ("本村", "项目村", "该村", "全村")):
        return True
    return not any(w in t for w in ("全镇", "全乡", "镇区", "乡域"))


def find_amount(blocks, key, limit=3):
    out = []
    rx = AMOUNT_RE[key]
    for b in blocks:
        if b["type"] != "text":
            continue
        if not _scope_ok(b.get("text"), key):
            continue
        for m in rx.finditer(_flat(b["text"])):
            v = _num(m.group(1))
            if v is None:
                continue
            out.append({"value": v, "page": b["page_pdf"], "quote": m.group(0)[:80]})
            break
        if len(out) >= limit:
            break
    # 表格通道：金额常只写在表里
    if len(out) < limit:
        for t in _tables(blocks):
            for r in t["rows"]:
                row = " | ".join(r["cells"])
                if not _scope_ok(row, key):
                    continue
                m = rx.search(_flat(row))
                if not m:
                    continue
                v = _num(m.group(1))
                if v is None:
                    continue
                out.append({"value": v, "page": t["page"], "quote": row[:80]})
                break
            if len(out) >= limit:
                break
    return out


def search(blocks, pattern, limit=40):
    rx = re.compile(pattern)
    hit = []
    for b in blocks:
        if b["type"] != "text":
            continue
        flat = _flat(b["text"])
        m = rx.search(flat)
        if m:
            hit.append({"page": b["page_pdf"], "quote": flat[max(0, m.start() - 20):m.end() + 40]})
            if len(hit) >= limit:
                break
    return hit


def chapters(blocks):
    out = []
    for b in blocks:
        if b.get("role") == "heading" or (b["type"] == "text" and re.match(r"^\s*(第[一二三四五六七八九十]+[章节]|[0-9]+(\.[0-9]+){0,2}\s)", b["text"])):
            out.append({"page": b["page_pdf"], "title": b["text"].split("\n")[0][:60], "text": b["text"]})
    return out


# ---------- V1 / V9 专用判据 ----------

# V1 路线乙：90% 是无条件上限；评审材料必须有其一，否则否决。
V1_REVIEW_RE = re.compile(
    r"不再进行财政(?:预算)?评审|不再进行评审|财政评审报告|财政评审意见|财政评审结论|财政评审|预算评审|评审报告")
V1_MODES_HINT = "「不再进行财政预算评审」文件，或财政评审报告/评审意见"

# V9：consistency=只查一致性；villager_only=只允许村民自建（后续可切）
V9_MODE = "consistency"
V9_SELF = ["村民自建", "村集体自建", "自建"]
V9_PROC = ["招投标", "招标", "竞争性磋商", "竞争性谈判", "单一来源", "委托施工企业", "政府采购"]
V9_NEG = ("不采用", "不得", "严禁", "不应", "不使用", "不进行", "不再")


def _eval_v1(blocks):
    cen = (find_amount(blocks, "central", 1) or [None])[0]
    wage = (find_amount(blocks, "wage", 1) or [None])[0]
    build = (find_amount(blocks, "build", 1) or [None])[0]
    rev = search(blocks, V1_REVIEW_RE.pattern, 1)

    detail, ev = [], []
    unknown = 0

    def add(name, state, page=None, quote=None):
        nonlocal unknown
        detail.append({"name": name, "ok": state is True, "page": page})
        if state is None:
            unknown += 1
        if quote:
            detail[-1]["quote"] = quote

    # ① 中央资金 200–800 万
    if cen:
        good = 200 <= cen["value"] <= 800
        add("中央资金 %.2f 万元（须 200–800）" % cen["value"], good, cen["page"], cen["quote"])
        ev.append(cen)
    else:
        add("中央资金：未取到", None)
    # ② 劳务报酬占比 ≥40%
    if cen and wage and cen["value"]:
        ratio = wage["value"] / cen["value"] * 100
        good = ratio >= 40
        add("劳务报酬 %.2f 万元，占中央资金 %.1f%%（须 ≥40%%）" % (wage["value"], ratio), good, wage["page"], wage["quote"])
        ev.append(wage)
    else:
        add("劳务报酬或中央资金：未取到，占比无法计算", None)
    # ③ 评审材料（乙：必须有其一）
    if rev:
        add("评审材料：已检出（%s）" % rev[0]["quote"][:30], True, rev[0]["page"], rev[0]["quote"])
        ev.append(rev[0])
    else:
        add("评审材料：未检出（既无「不再评审」文件，也无评审报告）", False)
    # ④ 中央资金 ≤ 建安费 90%（乙：无条件）
    if cen and build and build["value"]:
        cap = build["value"] * 0.9
        good = cen["value"] <= cap
        add("中央资金 %.2f 万元 / 建安费 %.2f 万元 = %.1f%%（须 ≤90%%，上限 %.2f 万元）"
            % (cen["value"], build["value"], cen["value"] / build["value"] * 100, cap), good, build["page"], build["quote"])
        ev.append(build)
    else:
        add("建安费：未取到，90%% 上限无法校验", None)

    hard_fail = any(d["ok"] is False for d in detail)
    if hard_fail:
        status, score = "fail", 0
    elif unknown:
        status, score = "manual", 0
    else:
        status, score = "pass", 0
    reason = "；".join(d["name"] for d in detail)

    data, rules = [], []
    if cen:
        data.append(_seg_data("中央资金：%.2f 万" % cen["value"], cen["page"]))
    else:
        data.append(_seg_data("中央资金：未检出", None, True))
    if build:
        data.append(_seg_data("建安费：%.2f 万" % build["value"], build["page"]))
    else:
        data.append(_seg_data("建安费：未检出", None, True))
    if wage:
        data.append(_seg_data("劳务报酬：%.2f 万" % wage["value"], wage["page"]))
    else:
        data.append(_seg_data("劳务报酬：未检出", None, True))
    if rev:
        data.append(_seg_data("评审材料：%s" % rev[0]["quote"][:24], rev[0]["page"]))
    else:
        data.append(_seg_data("评审材料：未检出（无「不再评审」文件或评审报告）", None, True))

    if cen:
        rules.append("200 ≤ %.2f ≤ 800 → %s" % (cen["value"], "满足" if 200 <= cen["value"] <= 800 else "不满足"))
    if cen and wage and cen["value"]:
        rr = wage["value"] / cen["value"] * 100
        rules.append("%.2f ÷ %.2f = %.1f%% ≥ 40%% → %s" % (wage["value"], cen["value"], rr, "满足" if rr >= 40 else "不满足"))
    if cen and build and build["value"]:
        cap = build["value"] * 0.9
        rr = cen["value"] / build["value"] * 100
        rules.append("%.2f ÷ %.2f = %.1f%% ≤ 90%% → %s（上限 %.2f 万%s）"
                     % (cen["value"], build["value"], rr, "满足" if cen["value"] <= cap else "不满足",
                        cap, "" if cen["value"] <= cap else "，超 %.2f 万" % (cen["value"] - cap)))
    rules.append("「不再评审」文件 / 评审报告 → %s" % ("有" if rev else "无"))

    if status == "fail":
        bits = []
        if cen and build and build["value"] and cen["value"] / build["value"] > 0.9:
            bits.append("中央资金超建安费 90%% 上限 %.2f 万" % (cen["value"] - build["value"] * 0.9))
        if not rev:
            bits.append("无评审材料")
        if cen and not (200 <= cen["value"] <= 800):
            bits.append("中央资金不在 200–800 万")
        concl = "不通过（%s）" % ("；".join(bits) or "存在硬性不满足项")
        kind = "bad"
    elif status == "manual":
        concl, kind = "数据不足，需人工复核", "mid"
    else:
        concl, kind = "通过（三项均满足）", "ok"

    return {"ok": sum(1 for d in detail if d["ok"]), "total": len(detail), "status": status,
            "score": score, "detail": detail, "evidence": ev, "reason": reason,
            "segs": {"data": data, "rules": rules, "concl": concl, "kind": kind}}


def _eval_v9(blocks):
    """只查一致性：判「本项目采用/选择某方式」的决定性句子，政策铺垫不算冲突。"""
    hits = []
    for b in blocks:
        if b["type"] != "text":
            continue
        t = _flat(b["text"])
        has_proj = "本项目" in t or "该项目" in t
        for mode in V9_SELF + V9_PROC:
            if mode == "自建":
                rx = re.compile(r"(?<!村)自建(?!管理|队伍)")
            else:
                rx = re.compile(re.escape(mode))
            for m in rx.finditer(t):
                pre = t[max(0, m.start() - 15):m.start()]
                if any(n in pre for n in V9_NEG):
                    continue
                kind = "self" if mode in V9_SELF else "proc"
                near = t[max(0, m.start() - 60):m.end() + 40]
                decisive = has_proj and bool(re.search(r"(采用|选择|确定|方式为)", near)) and not re.search(r"可(采用|选择)", near)
                hits.append({"page": b["page_pdf"], "kind": kind, "mode": mode,
                             "decisive": decisive, "quote": near})

    selfs = [x for x in hits if x["kind"] == "self"]
    procs = [x for x in hits if x["kind"] == "proc"]
    if not hits:
        return {"ok": 0, "total": 1, "status": "manual", "score": 0,
                "detail": [{"name": "未检出任何劳务组织模式表述", "ok": False, "page": None}],
                "evidence": [], "reason": "未检出劳务组织模式表述，需人工核对"}

    dec_self = [x for x in selfs if x["decisive"]]
    dec_proc = [x for x in procs if x["decisive"]]
    detail, ev = [], []
    for x in (dec_self + dec_proc + selfs + procs)[:8]:
        ev.append({"page": x["page"], "quote": x["quote"]})

    if V9_MODE == "villager_only":
        bad = procs
        detail.append({"name": ("出现非村民自建方式：" + "、".join(sorted({x["mode"] for x in bad})[:3])) if bad
                                else "仅村民自建", "ok": not bad, "page": (bad or selfs or procs)[0]["page"]})
    else:
        if dec_self and dec_proc:
            detail.append({"name": "不一致：本项目既写村民自建（p%d），又写 %s（p%d）"
                                   % (dec_self[0]["page"], dec_proc[0]["mode"], dec_proc[0]["page"]),
                           "ok": False, "page": dec_self[0]["page"]})
        else:
            decisive = dec_self + dec_proc
            pool = decisive or (selfs + procs)
            modes = sorted({x["mode"] for x in pool})
            note = "本项目采用 " if decisive and len({x["mode"] for x in decisive}) == 1 else "仅出现 "
            detail.append({"name": ("一致：" + note + "、".join(modes[:3]) + "（p%d）" % pool[0]["page"]), "ok": True,
                           "page": pool[0]["page"]})
    ok = all(d["ok"] for d in detail)
    reason = "；".join(d["name"] for d in detail) + "；共 %d 处模式表述" % len(hits)
    return {"ok": 1 if ok else 0, "total": 1, "status": "pass" if ok else "fail", "score": 0,
            "detail": detail, "evidence": ev, "reason": reason}



def has_chapter(blocks, kw):
    return [c for c in chapters(blocks) if kw in _norm(c["title"])]


def table_cols(blocks):
    cols = []
    for b in blocks:
        if b["type"] == "table":
            hdr = b.get("table", {}).get("header") or []
            cols.append({"page": b["page_pdf"], "header": [_norm(h) for h in hdr]})
    return cols


# ---------- 24 项 ----------

def _mk(qid, cat, group, title, points, checks):
    return {"id": qid, "cat": cat, "group": group, "title": title, "points": points, "checks": checks}


def checks_kw(*groups):
    """每个元素是一组同义词，命中任一即算该组满足。"""
    return [{"kind": "kwset", "groups": [list(g) for g in groups]}]


def _seg_data(name, page=None, missing=False):
    d = {"t": name, "p": page}
    if missing:
        d["miss"] = True
    return d


def sync_concl(it):
    """按最终状态（AI/人工/外部）修正结论段，数据和规则不动。"""
    seg = it.get("segs")
    if not seg:
        return
    st = it.get("status")
    if st == "external":
        seg["concl"] = "需外部核验（项目库与红灯名单在 PDF 外）"
        seg["kind"] = "mid"
    elif st == "manual":
        seg["concl"] = "需人工复核（脚本证据不足或存在歧义）"
        seg["kind"] = "mid"
    elif it.get("adjusted"):
        seg["concl"] = "人工调整：" + (it.get("adjust_reason") or "已改判")
        seg["kind"] = {"pass": "ok", "fail": "bad", "partial": "mid"}.get(st, "mid")
    elif seg.get("kind") == "mid" and st == "pass":
        seg["concl"] = "通过"
        seg["kind"] = "ok"


def _segs_generic(item, detail, status, score):
    data = []
    for d in detail:
        nm = d["name"]
        if not d["ok"] and d.get("page") is None and "未" not in nm:
            nm = nm + "：未检出"
        data.append(_seg_data(nm, d.get("page"), missing=not d["ok"] and d.get("page") is None))
    ok = sum(1 for d in detail if d["ok"])
    rules = [RULE_HINT.get(item["id"], "按规则逐项比对")]
    rules.append("满足 %d / %d 项" % (ok, len(detail)))
    if status == "pass":
        concl = ("通过" + ("（%d / %d 项满足）" % (score, item["points"]) if item["points"] else "（各项均满足）"))
        kind = "ok"
    elif status == "fail":
        miss = [d["name"] for d in detail if not d["ok"]]
        concl = "不通过" + ("（缺少：%s）" % "、".join(miss[:3]) if miss else "")
        kind = "bad"
    elif status == "partial":
        miss = [d["name"] for d in detail if not d["ok"]]
        concl = ("部分（缺 %s）" % ("、".join(miss[:2]) or "项")) if not item["points"] else ("部分（缺 %s，得 %d / %d）" % ("、".join(miss[:2]) or "项", score, item["points"]))
        kind = "mid"
    else:
        concl, kind = "数据不足，需人工复核", "mid"
    return {"data": data, "rules": rules, "concl": concl, "kind": kind}


def evaluate(blocks, item, vols):
    if item["id"] in STRUCTURED_VETO:
        import current_veto
        return current_veto.evaluate(blocks,item,vols)

    detail = []
    ok = 0
    total = 0
    ev = []

    for c in item["checks"]:
        kind = c["kind"]
        if kind == "kwset":
            labels = c.get("labels") or []
            for gi, g in enumerate(c["groups"]):
                total += 1
                hit = None
                for kw in g:
                    h = search(blocks, re.escape(kw), 1)
                    if h:
                        hit = h[0]
                        break
                if hit:
                    ok += 1
                    ev.append(hit)
                _nm = labels[gi] if gi < len(labels) else "／".join(g[:3])
                detail.append({"name": _nm, "ok": bool(hit), "page": hit["page"] if hit else None})
        elif kind == "chapter":
            total += 1
            hs = has_chapter(blocks, c["kw"])
            if hs:
                ok += 1
                ev.append({"page": hs[0]["page"], "quote": hs[0]["title"]})
            detail.append({"name": "专章/专节：" + c["kw"], "ok": bool(hs), "page": hs[0]["page"] if hs else None})
        elif kind == "amount_range":
            total += 1
            arr = find_amount(blocks, c["key"], 1)
            v = arr[0]["value"] if arr else None
            good = v is not None and c["lo"] <= v <= c["hi"]
            if good:
                ok += 1
                ev.append(arr[0])
            detail.append({"name": f"{c['label']}={v if v is not None else '未取到'}", "ok": good, "page": arr[0]["page"] if arr else None})
        elif kind == "ratio":
            total += 1
            wage = find_amount(blocks, "wage", 1)
            cen = find_amount(blocks, "central", 1)
            ratio = None
            if wage and cen and cen[0]["value"]:
                ratio = wage[0]["value"] / cen[0]["value"] * 100
            good = ratio is not None and ratio >= c["min"]
            if good:
                ok += 1
                ev.append(wage[0])
                ev.append(cen[0])
            detail.append({"name": f"劳务报酬占比={round(ratio, 1) if ratio else '未取到'}%", "ok": good, "page": wage[0]["page"] if wage else None})
        elif kind == "ineq":
            total += 1
            vals = {k: (find_amount(blocks, k, 1) or [None])[0] for k in ("total", "central", "other", "reserve", "build")}
            if vals["total"] and vals["central"]:
                other = vals["other"]["value"] if vals["other"] else 0.0
                reserve = vals["reserve"]["value"] if vals["reserve"] else 0.0
                build = vals["build"]["value"] if vals["build"] else 0.0
                left = vals["total"]["value"] - vals["central"]["value"]
                right = other + reserve
                if c["op"] == "gt":
                    good = left > right
                    detail.append({"name": f"{c['label']}（{round(left,2)} 对 {round(right,2)}）", "ok": good, "page": vals["total"]["page"]})
                else:
                    good = build > vals["central"]["value"]
                    detail.append({"name": f"{c['label']}（{round(build,2)} 对 {round(vals['central']['value'],2)}）", "ok": good, "page": vals["build"]["page"] if vals["build"] else None})
                if good:
                    ok += 1
                    ev.append(vals["total"])
            else:
                detail.append({"name": c["label"], "ok": False, "page": None})
        elif kind == "volume":
            total += 1
            v = vols.get(c["key"])
            good = bool(v) and v.get("status") == "ok"
            if good:
                ok += 1
                ev.append({"page": v["pages"][0][0], "quote": v.get("evidence") or c["label"]})
            detail.append({"name": c["label"], "ok": good, "page": (v["pages"][0][0] if v and v.get("pages") else None)})
        elif kind == "table_col":
            total += 1
            found = None
            for t in table_cols(blocks):
                if any(c["kw"] in h for h in t["header"]):
                    found = t
                    break
            if found:
                ok += 1
                ev.append({"page": found["page"], "quote": "表头：" + "、".join(found["header"][:6])})
            detail.append({"name": c["label"], "ok": bool(found), "page": found["page"] if found else None})

    if total == 0:
        status, score = "unknown", 0
    elif ok == total:
        status, score = "pass", item["points"]
    elif ok == 0:
        status, score = "fail", 0
    else:
        status, score = "partial", int(item["points"] * 0.5)

    sat = [d["name"] for d in detail if d["ok"]]
    miss = [d["name"] for d in detail if not d["ok"]]
    if status == "pass":
        nums = [d["name"] for d in detail if re.search(r"[=＞]|占比|区间", d["name"])]
        reason = "；".join(nums) if nums else "已检出：" + "、".join(sat[:4])
    else:
        parts = []
        if sat:
            parts.append("已满足：" + "、".join(sat[:3]))
        if miss:
            parts.append("缺少：" + "、".join(miss[:4]))
        reason = "；".join(parts) or "未取到可用证据"
    return {"ok": ok, "total": total, "status": status, "score": score,
            "detail": detail, "evidence": ev, "reason": reason,
            "segs": _segs_generic(item, detail, status, score)}


def items():
    import rule_config
    builtin = {
        x["id"]: x for x in [
            _mk("V1", "否决", "形式审查", "规模与比例", 0, checks_kw(
                ["申请中央", "中央预算内", "中央资金"], ["劳务报酬"], ["建安费", "建安工程费"]) + [
                {"kind": "amount_range", "key": "central", "lo": 200, "hi": 800, "label": "中央资金"},
                {"kind": "ratio", "min": 40},
            ]),
            _mk("V2", "否决", "形式审查", "申报资料深度", 0, [
                {"kind": "volume", "key": "ky_pf", "label": "可研批复"},
                {"kind": "kwset", "groups": [["概算书", "概算"]], "labels": ["概算（概算书）"]},
                {"kind": "kwset", "groups": [["图纸目录", "图纸清单"]], "labels": ["图纸清单"]},
                {"kind": "kwset", "groups": [["初步设计"]], "labels": ["初步设计"]},
            ]),
            _mk("V3", "否决", "形式审查", "文本及数据一致性", 0, checks_kw(
                ["吸纳", "务工"], ["劳务报酬"], ["项目总投资"], ["建设内容"], ["组织模式"])),
            _mk("V4", "否决", "形式审查", "项目管理", 0, checks_kw(["项目库", "乡村振兴项目库"], ["红灯"])),
            _mk("V5", "否决", "政策符合性", "政策导向", 0, checks_kw(
                ["重点群体", "脱贫人口", "监测对象"], ["常住人口"], ["受灾", "救灾"])),
            _mk("V6", "否决", "政策符合性", "资金投向", 0, checks_kw(
                ["楼堂馆所", "生产用房"], ["中型机械", "大中型机械", "交通工具"], ["花草", "苗木", "种畜", "化肥"], ["培训", "管护岗位补贴"])),
            _mk("V7", "否决", "政策符合性", "造价合理性", 0, checks_kw(["综合单价", "单价"], ["定额"], ["概算", "预算"])),
            _mk("V8", "否决", "政策符合性", "前期费用控制", 0, checks_kw(["总投资"], ["工程建设其他费", "其他费用"]) + [
                {"kind": "ineq", "op": "gt", "label": "（总投资-中央）＞（其他费+预备费）"},
                {"kind": "ineq", "op": "build_gt", "label": "建安费＞中央资金"},
            ]),
            _mk("V9", "否决", "政策符合性", "受益主体", 0, checks_kw(["村民自建"], ["劳务合作社", "合作社"], ["招投标", "竞争性磋商"])),
            _mk("V10", "否决", "政策符合性", "劳务报酬比例测算", 0, checks_kw(
                ["公益性岗位", "公益岗"], ["岗位工种", "用工规模", "工资标准"], ["测算", "折股"])),
        ]
    }
    cfg_all = rule_config.load()
    rules = cfg_all.get("rules", {})
    out = []
    for rid in rule_config.ordered_rule_ids(only_enabled=True):
        rcfg = rules[rid]
        cat = rcfg.get("category") or ("否决" if rid.startswith("V") else "打分")
        base = dict(builtin.get(rid) or _mk(rid, cat, rcfg.get("group", ""), rcfg.get("title", rid), rcfg.get("points", 0), []))
        base.update({
            "id": rid,
            "cat": cat,
            "group": rcfg.get("group") or base.get("group", ""),
            "title": rcfg.get("title") or base.get("title", rid),
            "points": rcfg.get("points", base.get("points", 0)) if cat == "打分" else 0,
            "enabled": bool(rcfg.get("enabled", True)),
            "chapter_aliases": rcfg.get("chapter_aliases", []),
            "keyword_groups": rcfg.get("keyword_groups", []),
            "score_parts": rcfg.get("score_parts", []),
            "description": rcfg.get("description", ""),
            "logic": rcfg.get("logic", ""),
            "policy_basis": rcfg.get("basis", ""),
            "review_risks": rcfg.get("risks", ""),
            "ai_prompt": rcfg.get("ai_prompt", ""),
            "fail_mode": rcfg.get("fail_mode", "manual"),
            "rule_version": cfg_all.get("rule_version"),
        })
        out.append(base)
    return out


# 这 7 项脚本先判、AI 只复核：脚本已通过时 AI 不降级，只作提示
RULE_HINT = {
    "V2": "四件齐全 → 通过；缺一 → 部分；全缺 → 不通过",
    "V3": "6 类数据在批复与报告之间一致 → 0 处冲突",
    "V4": "项目库与红灯名单在 PDF 外，固定「需外部核验」",
    "V5": "常住人口 > 带动人数；九类人群齐全",
    "V6": "实际建设内容不得出现负面清单条目",
    "V7": "综合单价与定额/当地水平比对，明显偏离即不通过",
    "V9": "全文只出现一种承接方式，且为「本项目采用」的决定性表述",
    "V10": "公益岗/折股要素齐全，且人数×工日×单价≈总额",
    "S1": "有专章且专章内 ≥3 段或 ≥200 字",
    "S2": "四组要素各 ≥1 项，满 4 项得满分",
    "S3": "九类人群摸底与带动人数可交叉印证",
    "S4": "人数×人均 ≈ 报酬总额，且与占比自洽",
    "S5": "专章含岗位/工日/单价/总额四要素",
    "S6": "工程量表分列人工与机械，人工费占比 ≤100%",
    "S7": "概算表分项到劳务报酬，列名层级到分项",
    "S8": "工日÷工期=人数，与岗位表人数一致；人数×人均≈总额",
    "S9": "对象/安排/监督 三要素齐全",
    "S10": "发放主体、金额、方式、周期、责任主体五项明确",
    "S11": "公示/台账/监督/核查四项齐全，公示期 ≥7 天",
    "S12": "批复覆盖本项目，五要素与报告一致",
    "S13": "用地/环评/水保/林草等附件齐全且盖章有效",
}

REVIEW = {"V1", "S3", "S6", "S7", "S10", "S11", "S13"}


ADVICE = {
    "V1": "请核对中央资金区间和劳务报酬比例。仅在财政评审报告和「不再评审」说明确认均无时，才正式适用中央资金占建安费的上限。",
    "V2": "必须附可研批复（本件卷目录未识别到）。",
    "V3": "批复与报告在吸纳人数、报酬规模、总投资等 6 类数据上须一致。",
    "V4": "正文须明确是否纳入乡村振兴项目库，并确认该县不在“红灯”名单。",
    "V5": "需写清重点群体、常住人口＞带动人数、建设地点集中、受灾证明。",
    "V6": "建设内容不得含负面清单（楼堂馆所、机械设备、观赏花木等）。",
    "V7": "单价须对得上行业定额与本地同类项目，关键参数不得超标准。",
    "V8": "（总投资-中央）须大于（其他费+预备费），且建安费＞中央资金。",
    "V9": "只查一致性：村民自建与招投标/竞争性磋商等采购方式不得同时作为承接方式（后续可切「只允许村民自建」）。",
    "V10": "公益岗/折股收入计入报酬的，须有岗位、规模、标准、测算过程与承诺函。",
    "S8": "需逐项写明岗位、工日、发放标准与报酬总额，并与概算、工程量表对得上。",
    "S14": "需提供简化审批证明或配套资金承诺函（渠道、到位）。",
}


def points_summary(items):
    scored=[i for i in items if i.get("cat",i.get("category"))=="打分"]
    def pending(i):return i.get('score_pending') or i['status']=='external'
    return {"score_total":sum(i["points"] for i in scored),
            "score_got":round(sum(i.get("known_score",0) if pending(i) else (i.get("score") or 0) for i in scored),2),
            "score_pending_items":[i["id"] for i in scored if pending(i)],
            "pending_points":round(sum(i.get("pending_points",i["points"]) for i in scored if pending(i)),2)}


def apply_ai(data, cache):
    """只合并通过证据门的完整子项建议。工作流、否决项及未经核实的建议仍可查阅。"""
    import rule_config, pre_decision
    allow_sub = rule_config.scoring_options().get("allow_ai_sub_scoring", True)
    for it in data["items"]:
        ai = cache.get(it["id"])
        trail = it.setdefault("decision_trail", pre_decision.trail(it))
        if not ai:
            continue
        decision = pre_decision.adoption(it, ai, allow_sub, rule_config.rule(it['id']).get('score_parts') or [])
        adopted = decision['state'] == 'adopted'
        it["ai"] = {k:v for k,v in ai.items() if k != 'history'}
        it["ai"].update(advisory=not adopted, adoption=decision)
        trail.update(model=pre_decision.receipt(it["ai"]), adoption=decision, history=list(ai.get('history') or []))
        it.setdefault("script_status", it["status"])
        it.setdefault("script_score", it.get("score"))
        it.setdefault("script_reason", it["reason"])
        if adopted:
            it.update(score=ai['suggested_score'], status=ai['status'], ai_sub_scores=ai['sub_scores'],
                      reason=ai.get('reason') or it['reason'])
    res = data["items"]
    veto = [x for x in res if x["cat"] == "否决"]
    data["summary"].update({
        "veto_fail": sum(1 for x in veto if x["status"] == "fail"),
        "veto_pass": sum(1 for x in veto if x["status"] == "pass"),
        "veto_partial": sum(1 for x in veto if x["status"] == "partial"),
        "veto_external": sum(1 for x in veto if x["status"] == "external"),
        **points_summary(res),
        "pass": sum(1 for x in res if x["status"] == "pass"),
        "partial": sum(1 for x in res if x["status"] == "partial"),
        "fail": sum(1 for x in res if x["status"] == "fail"),
        "manual": sum(1 for x in res if x["status"] == "manual"),
        "external": sum(1 for x in res if x["status"] == "external"),
        "ai_checked": sum(1 for x in res if x.get("ai")),
    })
    for _it in data["items"]:
        sync_concl(_it)

    return data


def run(rid, item_ids=None):
    import rule_config
    import score_engine
    import scan_catalog, scan_precheck, scan_review
    d, blocks, meta, vols = load(rid)
    scan = scan_review.load(d)
    excluded = set(meta.get("toc_pages") or [])
    blocks = [b for b in scan_review.augment(blocks, d, scan=scan) if b.get("page_pdf") not in excluded]
    scan_index = scan_precheck.collect(scan, blocks, vols, excluded, include_confirmed=True)
    table_report = None
    try:
        import table_review
        table_report = table_review.analyze_cached(blocks)
    except Exception:
        table_report = None

    opts = rule_config.scoring_options()
    res = []
    by_id = {}
    for it in items():
        if item_ids is not None and it["id"] not in item_ids and not (
            it["id"] == "V5" and "S3" in item_ids and opts.get("s3_skip_deduction_on_v5_conflict")
        ):
            continue
        candidates = scan_precheck.for_item(scan_index, it["id"])
        if it["id"] == "V2":
            import approval_ocr
            check_blocks = blocks + [b for b in scan_catalog.ocr_blocks(d)+approval_ocr.blocks(d) if b["page_pdf"] not in excluded]
        elif it["id"] in ("V3","V5"):
            import approval_ocr
            check_blocks=blocks+[b for b in approval_ocr.blocks(d) if b['page_pdf'] not in excluded]
        else:
            check_blocks = blocks

        if re.fullmatch(r'V(?:[1-9]|10)',it['id']):
            import approval_ocr
            check_blocks=check_blocks+approval_ocr.review_blocks(d,blocks)
            if it['id'] in ('V1','V9'):check_blocks+=approval_ocr.blocks(d)

        if it["cat"] == "打分":
            ctx = {
                "table_report": table_report,
                "v3_result": by_id.get("V3"),
                "v9_result": by_id.get("V9"),
                "scan_candidates": scan_precheck.for_item(scan_index,it["id"],include_confirmed=True),
                "survey_folder": d if it["id"] == "S3" else None,
                "survey_scan": {"pages": [p for p in scan.get("pages", []) if p.get("page") not in excluded]}
                    if it["id"] == "S3" else None,
            }
            r = score_engine.evaluate_scoring_item(check_blocks, it, vols, ctx=ctx)
        elif it["id"] in STRUCTURED_VETO:
            import current_veto
            r = current_veto.evaluate(check_blocks, it, vols, candidates=candidates,table_report=table_report)
        else:
            r = score_engine.evaluate_custom_veto_item(check_blocks, it, vols)

        if re.fullmatch(r'V(?:[1-9]|10)',it['id']) and r.get('status')=='fail' and any(e.get('automatic_review_ocr') for e in r.get('evidence',[])):
            population_veto=it['id']=='V5' and any(c.get('id')=='V5-8' and c.get('status')=='fail' and c.get('affects_decision') for c in r.get('business_checks',[]))
            native_failure=any(c.get('status')=='fail' and any(not e.get('automatic_review_ocr') and not e.get('navigation_only') and e.get('evidence_status')!='ocr_pending' for e in c.get('evidence',[])) for c in r.get('business_checks',[]))
            retained=population_veto or native_failure
            r.update(status='fail' if retained else 'manual',need_human=True,risk_tier='high_risk')
            r['reason']+=(' 已有独立不满足依据；其他自动OCR文字仍须对照原图确认。' if retained else ' 自动OCR文字涉及不满足条件，需对照原图确认识别值后认定。')
            r.setdefault('segs',{}).update(concl='存在明确不满足项' if retained else '自动OCR涉及否决条件，需核原图',kind='bad' if retained else 'mid')

        if it["id"] == "V4" and r["status"] in ("fail", "partial"):
            r.update(status="external", score=0,
                     reason="项目库入库状态与“红灯”名单不在可研文本内，需到项目库系统核验。")

        if it["id"] == "S14":
            r["need_human"] = True
            if "人工确认" not in (r.get("reason") or ""):
                r["reason"] = r["reason"].rstrip("。") + "。脚本结论仅作初判，盖章与承诺有效性需人工确认。"

        if (it["id"] == "S3" and any(part.get('kind')=='dept_stamp_check' for part in it.get('score_parts',[]))
                and opts.get("s3_skip_deduction_on_v5_conflict")
                and any(c.get("id") == "V5-1" and c.get("status") == "fail"
                        for c in (by_id.get("V5") or {}).get("business_checks", []))):
            # V5 人口与吸纳人数的比较不在 S3 重复扣分；不得顺带免除签章、同口径摸底、台账的独立核验。
            r["risk"] = "常住人口与计划人数的差异交 V5 核对，S3 只按本项的各条独立证据计分。"
            r["reason"] += " " + r["risk"]

        if r["status"] not in ("pass", "external", "manual") and not r.get("sub_results"):
            r["reason"] = (r["reason"].rstrip("。") + "。" + ADVICE.get(it["id"], "")).strip("。") + "。"
        merged_item = {**it, **r}
        if it["id"] in scan_precheck.SCOPE:
            merged_item["scan_evidence_stamp"]=scan_precheck.stamp(candidates)
        if it["id"] == "S3":
            scope = next((s["survey_scope"] for s in r.get("sub_results", []) if s.get("survey_scope")), None)
            if scope:
                merged_item.update(survey_scope=scope, scan_evidence_stamp=scope["stamp"])
        if item_ids is None or it["id"] in item_ids:
            res.append(merged_item)
        by_id[it["id"]] = merged_item

    veto = [x for x in res if x["cat"] == "否决"]
    tbl_count = 0
    if item_ids is None:
        try:
            import tgrid
            tbs = tgrid.build(blocks)
            import json as _json
            with open(os.path.join(OUT_ROOT, rid, "tables.json"), "w", encoding="utf-8") as fh:
                _json.dump(tbs, fh, ensure_ascii=False)
            tbl_count = len(tbs)
        except Exception:
            pass
    return {
        "doc": rid,
        "meta": {"name": meta.get("file_name"), "pages": meta.get("page_count")},
        "items": res,
        "tables": {"count": tbl_count},
        "summary": {
            "veto_total": len(veto),
            "veto_fail": sum(1 for x in veto if x["status"] == "fail"),
            "veto_pass": sum(1 for x in veto if x["status"] == "pass"),
            "veto_partial": sum(1 for x in veto if x["status"] == "partial"),
            "veto_external": sum(1 for x in veto if x["status"] == "external"),
            "veto_high_risk": sum(1 for x in veto if x.get("risk_tier") == "high_risk"),
            **points_summary(res),
            "pass": sum(1 for x in res if x["status"] == "pass"),
            "partial": sum(1 for x in res if x["status"] == "partial"),
            "fail": sum(1 for x in res if x["status"] == "fail"),
            "manual": sum(1 for x in res if x["status"] == "manual"),
            "external": sum(1 for x in res if x["status"] == "external"),
        },
    }

if __name__ == "__main__":
    import sys

    rid = sys.argv[1] if len(sys.argv) > 1 else sorted(os.listdir(OUT_ROOT))[-1]
    out = run(rid)
    print(json.dumps(out["summary"], ensure_ascii=False))
    for x in out["items"]:
        print(x["id"], x["status"], x["score"], x["ok"], "/", x["total"], x["title"])

def apply_adjust(data, adj):
    """人工改分/改状态：覆盖脚本与 AI 结果，保留原值。"""
    if not adj:
        return data
    for it in data["items"]:
        a = adj.get(it["id"])
        if not a:
            continue
        it["orig"] = {"status": it["status"], "score": it["score"]}
        if a.get("status"):
            it["status"] = a["status"]
        if a.get("score") is not None and it["cat"] == "打分":
            it["score"] = int(a["score"])
            it["score_pending"] = False
        if a.get("reason"):
            it["reason"] = (it.get("reason", "").rstrip("。") + "。人工调整（" + (a.get("ts") or "") + "）：" + a["reason"])
        it["adjusted"] = True
        it["adjust_reason"] = a.get("reason") or ""
    res = data["items"]
    veto = [x for x in res if x["cat"] == "否决"]
    data["summary"].update({
        "veto_fail": sum(1 for x in veto if x["status"] == "fail"),
        "veto_pass": sum(1 for x in veto if x["status"] == "pass"),
        "veto_partial": sum(1 for x in veto if x["status"] == "partial"),
        "veto_external": sum(1 for x in veto if x["status"] == "external"),
        **points_summary(res),
        "pass": sum(1 for x in res if x["status"] == "pass"),
        "partial": sum(1 for x in res if x["status"] == "partial"),
        "fail": sum(1 for x in res if x["status"] == "fail"),
        "manual": sum(1 for x in res if x["status"] == "manual"),
        "external": sum(1 for x in res if x["status"] == "external"),
        "adjusted": sum(1 for x in res if x.get("adjusted")),
    })
    for _it in data["items"]:
        sync_concl(_it)

    return data

STRUCTURED_VETO = frozenset("V"+str(i) for i in range(1,11))
VERSION="veto-expert-depth-20261201-image-packets-r4"
