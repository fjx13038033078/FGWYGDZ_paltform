"""2027 提前批评审要点：24 项脚本判定（10 否决 + 14 打分）。

不调模型；每项给出 状态/得分/原因/证据（页 + 原文），供界面表格与「原文」跳转。
"""
import json
import os
import re
from decimal import Decimal, ROUND_HALF_UP

import calculation
import rule_config
import v5_policy
import veto_evidence
import legacy_veto
LOGIC_VERSION = legacy_veto.VERSION
PRE_IMPLEMENTATION='pre-evidence-decisions-20261203-nine-clause-results-r33'

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_ROOT = os.path.join(os.path.dirname(os.path.dirname(HERE)), "output", "_web")


def _norm(t):
    return re.sub(r"\s+", "", t or "")


def load(rid):
    d = os.path.join(OUT_ROOT, rid)
    blocks = json.load(open(os.path.join(d, "blocks.json"), encoding="utf-8"))["blocks"]
    import scan_review
    blocks=scan_review.augment(blocks,d)
    blocks=[{**b,'text':str(b.get('text') or ''),'chapter_path':b.get('chapter_path') or []} for b in blocks]
    res = json.load(open(os.path.join(d, "result.json"), encoding="utf-8"))
    meta = {**res.get("meta", {}), "toc_pages":res.get("toc_pages") or []}
    # 目录页不参与审查与证据（数字会命中目录条目）
    toc = set(res.get("toc_pages") or [])
    if toc:
        blocks = [b for b in blocks if (b.get("page_pdf") or 0) not in toc]
    vols = {}
    try:
        vols = {v["key"]: v for v in res.get("volumes", {}).get("vols", [])}
    except Exception:
        vols = {}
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


def _amount_rx(key):
    """字段别名来自配置；数值格式与单位仍由代码统一约束。"""
    fallback = AMOUNT_RE[key]
    configured = rule_config.aliases(key)
    if not configured:
        return fallback
    alias = rule_config.alias_pattern(key)
    gap = 14 if key in ("central", "wage") else 10
    unit = "人" if key in ("labor", "resident") else "万元"
    return re.compile(alias + rf"[^0-9]{{0,{gap}}}([0-9][0-9,]*\.?[0-9]*){unit}")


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
    rx = _amount_rx(key)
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

# V1：有财政评审报告或“不再评审”说明时不触发90%分支；两者皆无时才校验。
V1_REVIEW_RE = re.compile(
    r"(?:已提供|已附|已取得|已出具|已收到)[^。；，]{0,12}(?:财政(?:预算)?评审报告|财政评审意见|财政评审结论)"
    r"|(?:已取得|已提供|已附|政府出具|财政部门出具)[^。；，]{0,16}不再进行(?:财政(?:预算)?)?评审")
V1_MODES_HINT = "「不再进行财政预算评审」文件，或财政评审报告/评审意见"

# V9：consistency=只查一致性；villager_only=只允许村民自建（后续可切）
V9_MODE = "consistency"
V9_SELF = ["村民自建", "村集体自建", "自建"]
V9_PROC = ["招投标", "招标", "竞争性磋商", "竞争性谈判", "单一来源", "委托施工企业", "政府采购"]
V9_NEG = ("不采用", "不得", "严禁", "不应", "不使用", "不进行", "不再")


def _eval_v1(blocks, vols=None, amount_finder=None, fiscal_refs=None):
    amount_finder=amount_finder or find_amount
    verified=veto_evidence.approval(blocks,vols)['verified']
    priority={'approval':0,'report':1,'application':2,'basic':3,'unknown':4}
    blocks=sorted(blocks,key=lambda b:priority[veto_evidence.source_of(b,vols)] if verified else (0 if b.get('type')=='table' else 1))
    cen = (amount_finder(blocks, "central", 1) or [None])[0]
    wage = (amount_finder(blocks, "wage", 1) or [None])[0]
    build = (amount_finder(blocks, "build", 1) or [None])[0]
    rev = veto_evidence.fiscal_proof(blocks) if fiscal_refs is None else fiscal_refs

    detail, ev = [], []
    unknown = 0

    def add(name, state, page=None, quote=None):
        nonlocal unknown
        detail.append({"name": name, "ok": state, "page": page})
        if state is None:
            unknown += 1
        if quote:
            detail[-1]["quote"] = quote

    fund_min = rule_config.threshold("central_fund_min_wan", 200)
    fund_max = rule_config.threshold("central_fund_max_wan", 800)
    wage_min = rule_config.threshold("wage_ratio_min_percent", 40)
    build_cap = rule_config.threshold("central_to_build_max_percent", 90)

    # ① 中央资金区间
    if cen:
        good = fund_min <= cen["value"] <= fund_max
        add("中央资金 %.2f 万元（须 %g–%g）" % (cen["value"], fund_min, fund_max), good, cen["page"], cen["quote"])
        detail[-1]['evidence']=[dict(cen,input_name='中央资金')]
        ev.append(cen)
    else:
        add("中央资金：未取到", None)
    # ② 劳务报酬占比 ≥40%
    if cen and wage and cen["value"]:
        ratio = wage["value"] / cen["value"] * 100
        good = ratio >= wage_min
        add("劳务报酬 %.2f 万元，占中央资金 %.1f%%（须 ≥%g%%）" % (wage["value"], ratio, wage_min), good, wage["page"], wage["quote"])
        detail[-1]['evidence']=[dict(wage,input_name='劳务报酬'),dict(cen,input_name='中央资金')]
        ev.append(wage)
    else:
        add("劳务报酬或中央资金：未取到，占比无法计算", None)
    # ③ 财评材料决定是否进入 90% 分支，不再把“缺材料”单独判死。
    if rev:
        add("评审材料：已检出（%s）" % rev[0]["quote"][:30], True, rev[0]["page"], rev[0]["quote"])
        ev.append(rev[0])
    else:
        add("评审材料：未检出，进入中央资金/建安费比例分支", True)
    # ④ 仅在既无财评报告也无“不再评审”说明时检查比例上限。
    if rev:
        add("建安费比例分支：有评审材料，不触发", True)
    elif cen and build and build["value"]:
        cap = build["value"] * build_cap / 100
        good = cen["value"] <= cap
        add("中央资金 %.2f 万元 / 建安费 %.2f 万元 = %.2f%%（须 ≤%g%%，上限 %.2f 万元）"
            % (cen["value"], build["value"], cen["value"] / build["value"] * 100, build_cap, cap), good, build["page"], build["quote"])
        detail[-1]['evidence']=[dict(cen,input_name='中央资金'),dict(build,input_name='建安费')]
        ev.append(build)
    else:
        add("建安费：未取到，比例上限无法校验", None)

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
        rules.append("%g ≤ %.2f ≤ %g → %s" % (fund_min, cen["value"], fund_max, "满足" if fund_min <= cen["value"] <= fund_max else "不满足"))
    if cen and wage and cen["value"]:
        rr = wage["value"] / cen["value"] * 100
        rules.append("%.2f ÷ %.2f = %.1f%% ≥ %g%% → %s" % (wage["value"], cen["value"], rr, wage_min, "满足" if rr >= wage_min else "不满足"))
    if not rev and cen and build and build["value"]:
        cap = build["value"] * build_cap / 100
        rr = cen["value"] / build["value"] * 100
        rules.append("%.2f ÷ %.2f = %.1f%% ≤ %g%% → %s（上限 %.2f 万%s）"
                     % (cen["value"], build["value"], rr, build_cap, "满足" if cen["value"] <= cap else "不满足",
                        cap, "" if cen["value"] <= cap else "，超 %.2f 万" % (cen["value"] - cap)))
    rules.append("「不再评审」文件 / 评审报告 → %s；%s比例分支" % ("有" if rev else "无", "不触发" if rev else "触发"))

    if status == "fail":
        bits = []
        if not rev and cen and build and build["value"] and cen["value"] / build["value"] > build_cap / 100:
            bits.append("中央资金超建安费 %g%% 上限 %.2f 万" % (build_cap, cen["value"] - build["value"] * build_cap / 100))
        if cen and not (fund_min <= cen["value"] <= fund_max):
            bits.append("中央资金不在 %g–%g 万" % (fund_min, fund_max))
        concl = "不通过（%s）" % ("；".join(bits) or "存在硬性不满足项")
        kind = "bad"
    elif status == "manual":
        concl, kind = "数据不足，需人工复核", "mid"
    else:
        concl, kind = "通过（适用分支均满足）", "ok"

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
    original=next(x for x in legacy_veto.items() if x['id']==item['id'])
    return legacy_veto.evaluate(blocks,original,vols)


def items():
    return legacy_veto.items()


# 这 7 项脚本先判、AI 只复核：脚本已通过时 AI 不降级，只作提示
RULE_HINT = {
    "V2": "核实本项目可研批复；未检出与确认缺件分开，合并批复须正文覆盖本项目可研",
    "V3": "6 类数据在批复与报告之间一致 → 0 处冲突",
    "V4": "项目库与红灯名单在 PDF 外，固定「需外部核验」",
    "V5": "常住人口 ≥ 带动人数；其他政策条件仍须核验",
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
    "V1": "中央资金须在配置区间内、劳务报酬占比达到配置下限；既无财政评审报告也无“不再评审”说明时，中央资金占建安费不得超过配置上限。",
    "V2": "必须附可研批复（本件卷目录未识别到）。",
    "V3": "批复与报告在吸纳人数、报酬规模、总投资等 6 类数据上须一致。",
    "V4": "正文须明确是否纳入乡村振兴项目库，并确认该县不在“红灯”名单。",
    "V5": "需核对重点群体、常住人口≥带动人数、建设地点和适用的受灾证明。",
    "V6": "建设内容不得含负面清单（楼堂馆所、机械设备、观赏花木等）。",
    "V7": "单价须对得上行业定额与本地同类项目，关键参数不得超标准。",
    "V8": "（总投资-中央）须大于（其他费+预备费），且建安费＞中央资金。",
    "V9": "只查一致性：村民自建与招投标/竞争性磋商等采购方式不得同时作为承接方式（后续可切「只允许村民自建」）。",
    "V10": "公益岗/折股收入计入报酬的，须有岗位、规模、标准、测算过程与承诺函。",
    "S8": "需逐项写明岗位、工日、发放标准与报酬总额，并与概算、工程量表对得上。",
    "S14": "需提供简化审批证明或配套资金承诺函（渠道、到位）。",
}


def apply_ai(data, cache):
    return legacy_veto.apply_ai(data,cache)


def drawing_review(blocks, terms):
    """Collect leads for checking submitted drawings without inferring design quality."""
    pages = {}
    for block in blocks:
        block_id = str(block.get("block_id") or "")
        match = re.match(r"^p(\d+)-", block_id)
        page = int(match[1]) if match else block.get("page_pdf")
        if not isinstance(page, int) or page < 1:
            continue
        raw = block.get("text") or ""
        flat = re.sub(r"\s+", "", raw)
        hits = [term for term in terms if re.sub(r"\s+", "", term) in flat]
        flags = block.get("flags") or []
        if block.get("role") == "drawing" or any(f.startswith("drawing=") for f in flags):
            kind, rank = ("图纸候选（有文字层）", 4) if flat else ("图纸候选（需看原图）", 3)
        elif hits:
            kind, rank = "图纸目录或提及", 2
        elif block.get("role") == "scan" or any(str(f).startswith("scan") for f in flags):
            kind, rank = "扫描页（材料类型未确认）", 1
        else:
            continue
        if page in pages and pages[page][0] >= rank:
            continue
        offset = next((raw.find(term) for term in hits if term in raw), 0)
        pages[page] = (rank, {"page": page, "block_id": block_id, "kind": kind,
                              "keywords": hits, "quote": raw[max(0, offset-20):max(0, offset-20)+220]})
    ordered = sorted(pages.values(), key=lambda row: (-row[0], row[1]["page"]))
    return {"pages": [row[1] for row in ordered[:30]], "total": len(ordered),
            "drawing_candidates": sum(rank >= 3 for rank, _ in ordered)}


def run(rid):
    return legacy_veto.run(rid, item_ids={f"V{i}" for i in range(1, 11)})


def _special_result(status, reason, detail=None, evidence=None, score=0):
    detail = detail or []
    evidence = evidence or []
    ok = sum(1 for x in detail if x.get("ok"))
    return {
        "ok": ok, "total": len(detail), "status": status, "score": score,
        "detail": detail, "evidence": evidence, "reason": reason,
        "segs": {
            "data": [_seg_data(x.get("name", ""), x.get("page"), missing=not x.get("ok") and not x.get("page")) for x in detail],
            "rules": [reason],
            "concl": {"pass": "通过", "fail": "不通过", "manual": "需人工复核",
                      "external": "需外部核验", "partial": "部分满足"}.get(status, "数据不足"),
            "kind": "ok" if status == "pass" else ("bad" if status == "fail" else "mid"),
        },
    }


def _eval_v2(blocks, vols):
    review=veto_evidence.approval(blocks,vols)
    result=_special_result(review['status'],review['reason'],[{'name':'本项目可研批复已核实' if review['verified'] else '本项目可研批复待核','ok':review['verified'],'page':review['evidence'][0]['page'] if review['evidence'] else None}],review['evidence'])
    result.update(approval_review=review,need_human=not review['verified'],missing_type=review['missing_type'])
    return result


def assess_v10(blocks, result):
    review=veto_evidence.income_review(blocks,rule_config.threshold('calculation_deviation_percent',5))
    detail=[{'name':c['id']+' '+c['title']+'：'+c['reason'],'ok':c['status']=='supported','page':c['evidence'][0]['page'] if c['evidence'] else None} for branch in review['branches'] for c in branch['checks']]
    result.update(_special_result(review['status'],review['reason'],detail,review['evidence']))
    result.update(income_review=review,calculation_triggered=review['calculation_triggered'],calculation_evidence=[],need_human=review['status']=='manual',ai_advisory_only=True)


def _eval_v3(blocks, vols=None):
    review=veto_evidence.consistency(blocks,vols)
    detail=[{'name':row['title']+'：'+row['reason'],'ok':row['status']=='pass','page':row['values'][0]['page'] if row['values'] else None} for row in review['comparisons']]
    result=_special_result(review['status'],review['reason'],detail,review['evidence'])
    result.update(consistency_review=review,rule_conflicts=review['rule_conflicts'],need_human=review['status']!='pass')
    return result


def _eval_v6(blocks):
    import current_veto
    return current_veto.v6(blocks)


def _eval_v7(blocks):
    price = search(blocks, r"综合单价|单价", 3)
    baseline = search(blocks, r"定额|造价信息|信息价|同类项目|市场询价", 3)
    detail = [
        {"name": "项目单价", "ok": bool(price), "page": price[0]["page"] if price else None},
        {"name": "定额/当地价格依据", "ok": bool(baseline), "page": baseline[0]["page"] if baseline else None},
    ]
    reason = "已定位单价及比价依据，仍需接入当地定额/造价库核验偏差。" if price and baseline else "缺少可自动比对的单价或当地定额依据，不能据关键词判定造价合理。"
    return _special_result("external", reason, detail, (price + baseline)[:5])


def _eval_v8(blocks):
    vals = {key: (find_amount(blocks, key, 1) or [None])[0]
            for key in ("total", "central", "other", "reserve", "build")}
    required = ("total", "central", "other", "reserve", "build")
    missing = [key for key in required if not vals[key]]
    labels = {"total": "总投资", "central": "中央资金", "other": "其他费用", "reserve": "预备费", "build": "建安费"}
    detail = [{"name": f"{labels[k]}={vals[k]['value'] if vals[k] else '未提取'}", "ok": bool(vals[k]),
               "page": vals[k]["page"] if vals[k] else None} for k in vals]
    evidence = [v for v in vals.values() if v]
    if missing:
        return _special_result("manual", "缺少%s，不能将缺失值按0自动判定。" % "、".join(labels[k] for k in missing), detail, evidence)
    reserve = vals["reserve"]["value"]
    left = vals["total"]["value"] - vals["central"]["value"]
    right = vals["other"]["value"] + reserve
    good_front = left > right
    good_build = vals["build"]["value"] > vals["central"]["value"]
    detail.extend([
        {"name": f"总投资-中央={left} ＞ 其他费+预备费={right}", "ok": good_front, "page": vals["total"]["page"]},
        {"name": f"建安费={vals['build']['value']} ＞ 中央={vals['central']['value']}", "ok": good_build, "page": vals["build"]["page"]},
    ])
    if not (good_front and good_build):
        return _special_result("fail", "前期费用控制的不等式未满足（按严格大于判断）。", detail, evidence)
    return _special_result("pass", "两项严格不等式均满足。", detail, evidence)


if __name__ == "__main__":
    import sys

    rid = sys.argv[1] if len(sys.argv) > 1 else sorted(os.listdir(OUT_ROOT))[-1]
    out = run(rid)
    print(json.dumps(out["summary"], ensure_ascii=False))
    for x in out["items"]:
        print(x["id"], x["status"], x["score"], x["ok"], "/", x["total"], x["title"])

def veto_conclusion(data):
    import copy, pre_presentation, rule_config
    return pre_presentation.veto_overview([
        pre_presentation.apply(copy.deepcopy(i)) for i in data['items'] if pre_presentation.is_veto(i)],rule_config.ordered_rule_ids(category='否决',only_enabled=True))

def apply_adjust(data, adj):
    """人工改分/改状态：覆盖脚本与 AI 结果，保留原值。"""
    for it in data["items"]:
        a = adj.get(it["id"])
        if not a:
            continue
        if a.get('rule_fingerprint'):
            import preaudit_ai
            if a['rule_fingerprint'] != preaudit_ai.pre_fingerprint(it['id']):continue
        it["orig"] = {"status": it["status"], "score": it.get("score")}
        if a.get("status"):
            it["status"] = a["status"]
        category = it.get("cat") or it.get("category")
        if category == "打分":
            if it["status"] in ("manual", "external") or a.get("score") is None:
                if it['id'] not in ('S12','S13','S14') or it.get('score') is None:
                    it.update(score=None, score_pending=True, known_score=0, pending_points=it["points"])
            else:
                it.update(score=a["score"], score_pending=False)
                it.pop("pending_points", None)
                it.pop("known_score", None)
        if a.get("reason"):
            it["reason"] = (it.get("reason", "").rstrip("。") + "。人工调整（" + (a.get("ts") or "") + "）：" + a["reason"])
        it["adjusted"] = True
        if category=='否决':it['need_human']=it['status'] not in ('pass','fail')
        if it.get('table_review') and a.get('source')=='表格专项人工终审':
            it['need_human']=it['status']=='manual'
            it['score_pending']=it['status']=='manual'
        it["adjust_reason"] = a.get("reason") or ""
        it['human_review_record']={k:a[k] for k in ('reviewer','ts','external_reference','reason','status','score','initial_status') if k in a}
        it['manual_record']=it['human_review_record']
        it['initial_status']=a.get('initial_status',it['orig']['status'])
    res = data["items"]
    veto = [x for x in res if (x.get("cat") or x.get("category")) == "否决"]
    data.setdefault("summary",{}).update({
        "veto_fail": sum(1 for x in veto if x["status"] == "fail"),
        "veto_pass": sum(1 for x in veto if x["status"] == "pass"),
        "veto_partial": sum(1 for x in veto if x["status"] == "partial"),
        "veto_external": sum(1 for x in veto if x["status"] == "external"),
        **legacy_veto.points_summary(res),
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


