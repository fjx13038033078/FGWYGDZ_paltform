# -*- coding: utf-8 -*-
"""判定层：把规则落到具体文档上，产出可追溯的 Finding。

一条 Finding 只回答三件事：
1. 这条规则在这个文档上得几分（或为什么判不了）；
2. 依据原文的哪一块、哪一句（block_id + 页码 + 引文）；
3. 这条结论可信到什么程度（auto / auto_review / need_*）。

原则：
- 分数由脚本按规则里的档位算，AI 只提供"要素是否具备"与引文；
- 判不了不写 0，写 need_* 并说清缺什么；
- 每条结论都必须能点回原文，没有引文的结论不成立。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .rules import Rule, Rulebook


# ---------------------------------------------------------------- 工具

_WS = re.compile(r"[ \t\u3000]+")
_NL = re.compile(r"\s*\n\s*")


def n(s: str) -> str:
    """规范化：去掉所有空白与全角空格，用于包含匹配。"""
    return re.sub(r"\s+", "", s or "")


def clean_quote(s: str, limit: int = 220) -> str:
    t = _NL.sub(" ", s or "")
    t = _WS.sub(" ", t).strip()
    return t[:limit] + ("…" if len(t) > limit else "")


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。；！？])|\n", text or "")
    return [p.strip() for p in parts if p.strip()]


def hit_kw(text: str, kws: list[str]) -> list[str]:
    t = n(text)
    return [k for k in kws if n(k) in t]


# ---------------------------------------------------------------- 上下文

class Ctx:
    """一份文档的检索视图：块、章节、页、表。"""

    def __init__(self, data: dict[str, Any]):
        self.data = data
        self.meta = data.get("meta", {})
        self.blocks = data.get("blocks", []) or []
        self.chapters = data.get("chapters", []) or []
        self.pages = data.get("pages", []) or []
        self.texts = [b for b in self.blocks if b.get("type") == "text"]
        self.tables = [b for b in self.blocks if b.get("type") == "table"]
        self._flat = list(self._walk(self.chapters))
        self._next_page: dict[int, int] = {}
        for i, c in enumerate(self._flat):
            nxt = next((x for x in self._flat[i + 1:] if x["level"] <= 1), None)
            self._next_page[c["page_pdf"]] = nxt["page_pdf"] if nxt else 10 ** 6

    @staticmethod
    def _walk(items, depth: int = 0):
        for it in items:
            yield {
                "level": it.get("level", depth + 1),
                "title": it.get("title", "") or "",
                "page_pdf": it.get("page_pdf", 0) or 0,
                "page_doc": it.get("page_doc"),
                "depth": depth,
            }
            yield from Ctx._walk(it.get("children", []) or [], depth + 1)

    # -- 章节 ------------------------------------------------------
    def find_chapter(self, kws: list[str], level: int = 1) -> dict | None:
        keys = [n(k) for k in kws]
        pool = [c for c in self._flat if c["level"] == level] or self._flat
        for c in pool:
            t = n(c["title"])
            if c["page_pdf"] and any(k in t for k in keys):
                return c
        return None

    def chapter_blocks(self, title: str, types: tuple[str, ...] = ("text", "table")) -> list[dict]:
        """某章范围内的块：优先按 chapter_path，缺失时按页区间兜底。"""
        out = [b for b in self.blocks
               if b.get("type") in types and b.get("chapter_path")
               and b["chapter_path"][0] == title]
        if out:
            return out
        ch = next((c for c in self._flat if c["title"] == title), None)
        if not ch:
            return []
        lo, hi = ch["page_pdf"], self._next_page.get(ch["page_pdf"], 10 ** 6)
        return [b for b in self.blocks if b.get("type") in types and lo <= b["page_pdf"] < hi]

    def chapter_text(self, title: str) -> str:
        return "\n".join(b.get("text", "") for b in self.chapter_blocks(title, ("text",)))

    def title_block(self, title: str) -> dict | None:
        t = n(title)
        best = None
        for b in self.texts:
            nb = n(b.get("text", ""))
            if not nb or len(nb) > 80:
                continue
            if nb == t or (t in nb and len(nb) - len(t) <= 6):
                if best is None or b["page_pdf"] < best["page_pdf"]:
                    best = b
        return best

    # -- 表格 ------------------------------------------------------
    def table_title(self, tb: dict) -> str:
        """表格上方最近的短文本块，通常是表题。"""
        pg = tb["page_pdf"]
        y0 = tb["bbox"][1]
        cands = [b for b in self.texts
                 if b["page_pdf"] == pg and b["bbox"][3] <= y0 + 2
                 and y0 - b["bbox"][3] < 60]
        chosen = ""
        for b in sorted(cands, key=lambda x: -x["bbox"][3]):
            t = b.get("text", "").strip()
            if not t or len(t) > 70:
                continue
            chosen = clean_quote(t, 70)
            if "表" in t:
                break
        return chosen

    def header_text(self, tb: dict) -> str:
        hdr = (tb.get("table") or {}).get("header") or []
        return " | ".join(h for h in hdr if h)

    # -- 证据 ------------------------------------------------------
    def ev(self, b: dict, note: str = "", quote: str | None = None) -> dict:
        return {
            "block_id": b.get("block_id", ""),
            "page_pdf": b.get("page_pdf"),
            "page_doc": b.get("page_doc"),
            "chapter": (b.get("chapter_path") or [""])[-1],
            "quote": clean_quote(quote if quote is not None else b.get("text", "")),
            "note": note,
        }

    def quote_hits(self, kws: list[str], limit: int = 4,
                   blocks: list[dict] | None = None) -> list[dict]:
        """按句抽引文：找出含关键词的句子，比整块摘录更精准。"""
        out: list[dict] = []
        for b in (blocks if blocks is not None else self.texts):
            if b.get("type") != "text":
                continue
            for s in sentences(b.get("text", "")):
                if hit_kw(s, kws) and len(s) >= 6:
                    out.append(self.ev(b, quote=s))
                    break
            if len(out) >= limit:
                break
        return out


# ---------------------------------------------------------------- 结果结构

@dataclass
class Finding:
    rule_id: str
    name: str
    group: str
    kind: str
    max_score: float
    type: str
    status: str
    engine: str
    state: str = "need_ai"          # auto / auto_review / need_ai / need_external / need_human / need_data
    score: float | None = None
    verdict: str = ""
    subitems: list[dict] = field(default_factory=list)
    evidence: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    basis: list[str] = field(default_factory=list)
    formula: str = ""
    trigger: str = ""
    pending_reason: str = ""

    @property
    def judged(self) -> bool:
        return self.score is not None

    @property
    def needs(self) -> bool:
        return self.state.startswith("need_")

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def _mk(rule: Rule) -> Finding:
    return Finding(
        rule_id=rule.id, name=rule.name, group=rule.group, kind=rule.kind,
        max_score=rule.max_score, type=rule.type, status=rule.status,
        engine=rule.engine, basis=rule.basis, formula=rule.formula,
        trigger=rule.trigger,
    )


def _pending(f: Finding, state: str, reason: str, ev=None) -> Finding:
    f.state = state
    f.pending_reason = reason
    f.verdict = reason
    f.evidence = ev or []
    return f


def _sub(label: str, got: float, full: float, ok: bool, note: str = "") -> dict:
    return {"label": label, "got": got, "full": full, "ok": ok, "note": note}


# ---------------------------------------------------------------- 探针
# 检索探针只用来"把原文捞出来给人/AI 看"，不参与算分。
# 真正的分值判定在各自 evaluator 里，档位全部来自 rulebook JSON。
PROBES: dict[str, list[str]] = {
    "A2": ["造价", "单价", "万元", "元/㎡", "元/平方米", "概算", "估算"],
    "A3": ["资金投向", "不得用于", "严禁用于", "绿化", "景观", "楼堂馆所"],
    "A4": ["招标", "发包", "采购", "自建", "理事会", "承接方式", "劳务合作社"],
    "A5": ["公益性岗位", "产业运营", "资产折股", "量化分红", "三年务工收入"],
    "S1": ["批复", "立项", "同意", "资金申请"],
    "S3": ["承接方式", "劳务组织模式", "村民自建", "劳务合作社", "新型建设主体"],
    "S4": ["劳动力", "摸底", "调查表", "务工技能", "务工意愿", "劳务合作社"],
    "S5": ["脱贫人口", "监测对象", "易地搬迁", "重点群体", "增收"],
    "S9": ["劳务报酬标准", "工日", "测算", "发放额度"],
    "S13": ["用地", "环评", "稳评", "承诺函", "前期手续"],
    "S15": ["公益性岗位", "折股", "分红", "赈济模式", "资产收益"],
}


# ---------------------------------------------------------------- 判定器

def s2(ctx: Ctx, rule: Rule) -> Finding:
    """群众务工组织专章：检索章/节标题。"""
    f = _mk(rule)
    kws = ["群众务工组织", "务工组织", "群众务工"]
    ch = ctx.find_chapter(kws)
    if not ch:
        f.state, f.score = "auto", 0.0
        f.verdict = "未找到『群众务工组织』章或节，本项 0 分。"
        f.notes.append("检索范围：章节标题（含目录合并后的标题树）。")
        return f
    f.state, f.score = "auto", rule.max_score
    tb = ctx.title_block(ch["title"])
    f.evidence = [ctx.ev(tb, "章标题", quote=ch["title"])] if tb else []
    f.subitems = [_sub("设置『群众务工组织』专章/专节", rule.max_score, rule.max_score, True,
                       f"命中：{ch['title']}（p{ch['page_pdf']}）")]
    f.verdict = f"命中专章『{ch['title']}』（p{ch['page_pdf']}），本项 {rule.max_score:g} 分。"
    return f


def s10(ctx: Ctx, rule: Rule) -> Finding:
    """劳务报酬发放专章。"""
    f = _mk(rule)
    ch = ctx.find_chapter(["劳务报酬发放"])
    if not ch:
        f.state, f.score = "auto", 0.0
        f.verdict = "未找到『劳务报酬发放』章或节，本项 0 分。"
        return f
    f.state, f.score = "auto", rule.max_score
    tb = ctx.title_block(ch["title"])
    f.evidence = [ctx.ev(tb, "章标题", quote=ch["title"])] if tb else []
    f.subitems = [_sub("设置『劳务报酬发放』专章/专节", rule.max_score, rule.max_score, True,
                       f"命中：{ch['title']}（p{ch['page_pdf']}）")]
    f.verdict = f"命中专章『{ch['title']}』（p{ch['page_pdf']}），本项 {rule.max_score:g} 分。"
    return f


def s7(ctx: Ctx, rule: Rule) -> Finding:
    """区分劳务/机械工程量：看章节标题与第六章正文。"""
    f = _mk(rule)
    labor = ["劳务工程量", "人工工程量"]
    mech = ["机械工程量", "机械设备工程量"]
    chs = [c for c in ctx._flat if c["level"] <= 2
           and any(n(k) in n(c["title"]) for k in labor + mech)]

    hit_l = [c for c in chs if any(n(k) in n(c["title"]) for k in labor)]
    hit_m = [c for c in chs if any(n(k) in n(c["title"]) for k in mech)]
    if hit_l and hit_m:
        f.state, f.score = "auto", rule.max_score
        tb = ctx.title_block(hit_l[0]["title"]) or ctx.title_block(hit_m[0]["title"])
        f.evidence = [ctx.ev(tb, "节标题", quote=hit_l[0]["title"])] if tb else []
        same = hit_l[0]["title"] == hit_m[0]["title"]
        f.subitems = [
            _sub("劳务工程量", 0.5, 0.5, True, f"{hit_l[0]['title']}（p{hit_l[0]['page_pdf']}）"),
            _sub("机械工程量", 0.5, 0.5, True,
                 f"{hit_m[0]['title']}（p{hit_m[0]['page_pdf']}）" if not same else "与劳务工程量同一节标题内并列"),
        ]
        f.verdict = (f"第六章标题已并列『劳务工程量』与『机械工程量』"
                     f"（{hit_l[0]['title']}，p{hit_l[0]['page_pdf']}），本项 {rule.max_score:g} 分。")
        return f

    # 标题没区分，退到正文/表头检索
    ch6 = ctx.find_chapter(["用工需求", "劳务报酬测算"])
    body = ctx.chapter_text(ch6["title"]) if ch6 else ""
    ok = bool(hit_kw(body, labor)) and bool(hit_kw(body, mech))
    f.state = "auto"
    f.score = rule.max_score if ok else 0.0
    f.subitems = [
        _sub("劳务工程量", 1, 1, bool(hit_kw(body, labor)), "正文命中" if hit_kw(body, labor) else "未命中"),
        _sub("机械工程量", 1, 1, bool(hit_kw(body, mech)), "正文命中" if hit_kw(body, mech) else "未命中"),
    ]
    f.evidence = ctx.quote_hits(labor + mech, limit=3, blocks=ctx.chapter_blocks(ch6["title"])) if ch6 else []
    f.verdict = ("第六章正文区分了劳务与机械工程量" if ok else "第六章未见明确的劳务/机械工程量区分口径") + \
                f"，本项 {f.score:g} 分。"
    return f


def s8(ctx: Ctx, rule: Rule) -> Finding:
    """概算表劳务报酬单列：找第五章概算表的列头。"""
    f = _mk(rule)
    ch5 = ctx.find_chapter(["总投资及资金筹措", "总投资", "资金筹措"])
    pool = ctx.chapter_blocks(ch5["title"], ("table",)) if ch5 else ctx.tables
    if not pool:
        f.state, f.score = "auto", 0.0
        f.verdict = "未在『总投资及资金筹措』章内找到投资概算（预算）表，本项 0 分。"
        return f

    best, best_cols = None, []
    for tb in pool:
        cols = (tb.get("table") or {}).get("header") or []
        joined = " | ".join(c for c in cols if c)
        if hit_kw(joined, ["劳务报酬"]):
            best, best_cols = tb, cols
            break

    if best is None:
        f.state, f.score = "auto", 0.0
        f.verdict = "概算表存在，但表内未单列『劳务报酬金额』，本项 0 分。"
        f.evidence = [ctx.ev(pool[0], "概算表表头", quote=ctx.header_text(pool[0]))]
        return f

    f.state, f.score = "auto", rule.max_score
    cols = [c for c in best_cols if hit_kw(c, ["劳务报酬"])]
    f.subitems = [_sub("概算表单列『劳务报酬金额』", rule.max_score, rule.max_score, True,
                       "列头：" + "；".join(clean_quote(c, 40) for c in cols))]
    f.evidence = [ctx.ev(best, "概算表表头含劳务报酬列", quote=ctx.header_text(best))]
    # 补一条数据行，证明该列有值而非空表头
    cells = (best.get("table") or {}).get("cells") or []
    for row in cells[1:4]:
        vals = [c for c in row if c and re.search(r"\d", c)]
        if len(vals) >= 3:
            f.evidence.append(ctx.ev(best, "该列有实际数据", quote=" | ".join(row)))
            break
    f.verdict = f"概算表已单列劳务报酬金额（{clean_quote(cols[0], 30) if cols else ''}），本项 {rule.max_score:g} 分。"
    return f


def s6(ctx: Ctx, rule: Rule) -> Finding:
    """用工需求和劳务报酬测算专章 + 三表齐备。"""
    f = _mk(rule)
    ch = ctx.find_chapter(["用工需求", "劳务报酬测算"])
    if not ch:
        f.state, f.score = "auto", 0.0
        f.verdict = "未找到『用工需求和劳务报酬测算』专章，本项 0 分。"
        return f

    subs = [_sub("设置测算专章", 1, 1, True, f"{ch['title']}（p{ch['page_pdf']}）")]
    ev = []
    tb = ctx.title_block(ch["title"])
    if tb:
        ev.append(ctx.ev(tb, "章标题", quote=ch["title"]))

    # 三表：①投资概算表 ②主要工程量测算表 ③用工需求及劳务报酬测算表
    ch5 = ctx.find_chapter(["总投资及资金筹措", "总投资"])
    has1 = bool(ctx.chapter_blocks(ch5["title"], ("table",))) if ch5 else False
    t2 = t3 = None
    for t in ctx.tables:
        title = ctx.table_title(t)
        if not title:
            continue
        if t2 is None and hit_kw(title, ["工程量测算表", "工程量表"]):
            t2 = (t, title)
        if t3 is None and hit_kw(title, ["用工"]) and hit_kw(title, ["测算表"]):
            t3 = (t, title)

    missing = []
    if not has1:
        missing.append("项目投资概算表")
    if not t2:
        missing.append("主要工程量测算表")
    if not t3:
        missing.append("用工需求及劳务报酬测算表")

    for ok, label, item in (
        (has1, "①项目投资概算表", None),
        (bool(t2), "②主要工程量测算表", t2),
        (bool(t3), "③用工需求及劳务报酬测算表", t3),
    ):
        note = ""
        if item:
            note = f"{item[1]}（p{item[0]['page_pdf']}）"
            ev.append(ctx.ev(item[0], label, quote=item[1]))
        elif ok and ch5:
            notes5 = ctx.chapter_blocks(ch5["title"], ("table",))
            note = f"第五章内表格 p{notes5[0]['page_pdf']}" if notes5 else ""
            if notes5:
                ev.append(ctx.ev(notes5[0], label, quote=ctx.header_text(notes5[0])))
        subs.append(_sub(label, 1, 1, ok, note))

    # 专章 5 分制：三表齐备给满，缺一张扣 2 分，扣到 0 为止
    if not missing:
        score = rule.max_score
        verdict = f"测算专章存在（p{ch['page_pdf']}），三张测算表齐备。"
    else:
        score = max(0.0, rule.max_score - 2.0 * len(missing))
        verdict = ("测算专章存在，但缺少：" + "、".join(missing) +
                   f"，按缺表扣分，本项 {score:g}/{rule.max_score:g} 分。")
        f.notes.append("扣分规则取自 rulebook：缺一张扣 1~2 分，此处取上限 2 分。")
    f.state, f.score = "auto", score
    f.subitems = subs
    f.evidence = ev
    f.verdict = verdict
    return f


def s11(ctx: Ctx, rule: Rule) -> Finding:
    """发放主体与发放方式。主体 3 分 + 方式 2 分。"""
    f = _mk(rule)
    ch = ctx.find_chapter(["劳务报酬发放"])
    blocks = ctx.chapter_blocks(ch["title"], ("text",)) if ch else []
    body = "\n".join(b.get("text", "") for b in blocks)

    subject_kw = ["县财政局", "乡镇财政所", "财政局", "财政所", "项目实施单位", "项目业主单位", "乡镇政府"]
    way_kw = ["银行转账", "银行卡", "一卡通", "现金发放", "现金形式"]
    cycle_kw = ["发放周期", "不超过1个月", "不超过一个月", "按月"]

    s_hit = hit_kw(body, subject_kw)
    w_hit = hit_kw(body, way_kw)
    c_hit = hit_kw(body, cycle_kw)

    has_subject = bool(s_hit)
    has_way = bool(w_hit)

    # 主体分：规则给 3 分，这里按"是否点名了发放主体"二值判
    sub_s = 3.0 if has_subject else 0.0
    sub_w = 2.0 if has_way else 0.0
    score = sub_s + sub_w

    ev = []
    for kws, note in ((subject_kw, "发放主体"), (way_kw, "发放方式"), (cycle_kw, "发放周期")):
        if hit_kw(body, kws):
            for b in blocks:
                s = next((x for x in sentences(b.get("text", "")) if hit_kw(x, kws)), None)
                if s:
                    ev.append(ctx.ev(b, note, quote=s))
                    break

    f.state = "auto_review"
    f.score = score
    f.subitems = [
        _sub("发放主体明确", sub_s, 3, has_subject,
             "命中：" + "、".join(s_hit[:2]) if s_hit else "未点名发放主体"),
        _sub("发放方式明确", sub_w, 2, has_way,
             "命中：" + "、".join(w_hit[:2]) if w_hit else "未明确发放方式"),
        _sub("发放周期", 0, 0, bool(c_hit),
             "命中：" + "、".join(c_hit[:2]) if c_hit else "未提及周期（不计分，供复核）"),
    ]
    f.evidence = ev
    f.verdict = (f"第八章明确发放主体（{'、'.join(s_hit[:3])}）与发放方式（{'、'.join(w_hit[:3])}），"
                 f"本项 {score:g}/{rule.max_score:g} 分。") if has_subject or has_way else \
                "第八章未明确发放主体与方式，本项 0 分。"
    f.notes.append("脚本按关键词定位主体/方式，属初判；『主体是否为规则要求的财政局/财政所』需 AI 或人工确认。")
    return f


def s12(ctx: Ctx, rule: Rule) -> Finding:
    """发放监督管理安排：四要素齐备度。"""
    f = _mk(rule)
    ch = ctx.find_chapter(["劳务报酬发放"])
    blocks = ctx.chapter_blocks(ch["title"], ("text",)) if ch else []
    body = "\n".join(b.get("text", "") for b in blocks)

    checks = [
        ("监管主体", ["监理单位", "发展改革部门", "发改部门", "项目业主单位"], ["监管", "监督", "验收"]),
        ("公示安排", ["公示", "公开栏", "公示期", "公示牌"], []),
        ("台账管理", ["台账"], []),
        ("核查/追责机制", ["核查", "核实", "验收", "追责", "追究", "禁止", "不予验收"], []),
    ]
    subs, ev, got = [], [], 0
    per = rule.max_score / len(checks)
    for label, kws, kws2 in checks:
        ok = bool(hit_kw(body, kws)) and (not kws2 or bool(hit_kw(body, kws2)))
        if ok:
            got += per
            for b in blocks:
                s = next((x for x in sentences(b.get("text", "")) if hit_kw(x, kws)), None)
                if s:
                    ev.append(ctx.ev(b, label, quote=s))
                    break
        subs.append(_sub(label, per if ok else 0, per, ok,
                         "命中：" + "、".join(hit_kw(body, kws)[:3]) if ok else "未检出"))

    f.state = "auto_review"
    f.score = round(got, 2)
    f.subitems = subs
    f.evidence = ev
    hit_n = sum(1 for s in subs if s["ok"])
    if hit_n == len(checks):
        f.verdict = f"监督管理四要素齐备（{hit_n}/{len(checks)}），本项 {f.score:g}/{rule.max_score:g} 分。"
    elif hit_n:
        f.verdict = f"监督管理要素 {hit_n}/{len(checks)} 项，按要素比例给出 {f.score:g}/{rule.max_score:g} 分（规则为『有/无』整体判定，缺要素时需人工确认是否降为 0）。"
    else:
        f.verdict = "未检出监督管理安排，本项 0 分。"
    f.notes.append("规则原文是『有明确安排→5 分，无→0 分』，脚本按要素齐备度给分，属初判，需复核。")
    return f


def s14(ctx: Ctx, rule: Rule) -> Finding:
    """劳动技能培训专章：专章 1 + 人数 2 + 方式 2。"""
    f = _mk(rule)
    ch = ctx.find_chapter(["劳动技能培训", "技能培训"])
    if not ch:
        f.state, f.score = "auto", 0.0
        f.verdict = "未找到『劳动技能培训』章或节，本项 0 分。"
        return f

    body = ctx.chapter_text(ch["title"])
    blocks = ctx.chapter_blocks(ch["title"], ("text",))
    ev = []
    tb = ctx.title_block(ch["title"])
    if tb:
        ev.append(ctx.ev(tb, "章标题", quote=ch["title"]))

    # 人数：x人 + 培训
    m = re.search(r"(?:培训|组织)[^。；]{0,20}?(\d{1,4})\s*人", body) or \
        re.search(r"(\d{1,4})\s*人[^。；]{0,10}?(?:培训|参训)", body)
    has_num = bool(m)
    if has_num:
        for b in blocks:
            s = next((x for x in sentences(b.get("text", "")) if re.search(r"\d{1,4}\s*人", x)), None)
            if s:
                ev.append(ctx.ev(b, "培训人数", quote=s))
                break

    way_kw = ["培训方式", "集中上课", "以工代训", "以工带训", "岗前培训", "实践培训",
              "集中培训", "授课", "多媒体", "班前"]
    w_hit = hit_kw(body, way_kw)
    has_way = len(w_hit) >= 1
    if has_way:
        for b in blocks:
            s = next((x for x in sentences(b.get("text", "")) if hit_kw(x, way_kw)), None)
            if s:
                ev.append(ctx.ev(b, "培训方式", quote=s))
                break

    score = 1.0 + (2.0 if has_num else 0.0) + (2.0 if has_way else 0.0)
    f.state, f.score = "auto", score
    f.subitems = [
        _sub("设置『劳动技能培训』专章/专节", 1, 1, True, f"{ch['title']}（p{ch['page_pdf']}）"),
        _sub("明确培训人员数量", 2 if has_num else 0, 2, has_num,
             f"原文：{clean_quote(m.group(0), 30)}" if m else "未找到培训人数"),
        _sub("明确培训方式", 2 if has_way else 0, 2, has_way, "命中：" + "、".join(w_hit[:4]) if w_hit else "未找到培训方式"),
    ]
    f.evidence = ev
    f.verdict = f"培训专章存在（p{ch['page_pdf']}），人数{'明确' if has_num else '缺失'}、方式{'明确' if has_way else '缺失'}，本项 {score:g}/{rule.max_score:g} 分。"
    if "安全" in body and not any(k in body for k in ("技能", "技术", "操作")):
        f.notes.append("规则提示：不得以安全知识培训代替就业技能培训，本章安全类表述较多，建议复核。")
    return f


def s16(ctx: Ctx, rule: Rule) -> Finding:
    """每百万投资带动务工人数：抽取四个数 → 勾稽 → 折算 → 分档。

    抽不全就转 need_data 并把已抽到的数和缺口列清楚，绝不猜。
    """
    f = _mk(rule)
    # 取数范围必须含表格单元格：关键数字（工日、天数）大多只在表里
    parts = [b.get("text", "") for b in ctx.texts]
    for tb in ctx.tables:
        for row in ((tb.get("table") or {}).get("cells") or []):
            parts.append(" ".join(c for c in row if c))
    full = "\n".join(parts)
    full_n = n(full)

    # 1) 带动务工人数
    people = None
    for pat in (r"务工人员\s*(\d{1,5})\s*人", r"务工人数\s*(\d{1,5})\s*人",
                r"带动[^。；]{0,12}?(\d{1,5})\s*人", r"吸纳[^。；]{0,12}?(\d{1,5})\s*人"):
        m = re.search(pat, full_n)
        if m:
            people = int(m.group(1))
            break

    # 2) 总用工工日
    days_total = None
    for tb in ctx.tables:
        cols = (tb.get("table") or {}).get("header") or []
        if any("工日" in c for c in cols):
            idx = next(i for i, c in enumerate(cols) if "工日" in c)
            best = 0
            for row in ((tb.get("table") or {}).get("cells") or [])[1:]:
                if idx < len(row) and re.fullmatch(r"\d{2,7}", (row[idx] or "").strip()):
                    best = max(best, int(row[idx].strip()))
            if best:
                days_total = best
                break
    if days_total is None:
        m = re.search(r"总用工\s*(\d{3,7})\s*工日", full_n)
        days_total = int(m.group(1)) if m else None

    # 3) 平均务工天数（口径：用工时间/计划务工天数，多在测算表备注列）
    avg_days = None
    m = re.search(r"平均务工天数\s*(\d{1,3})\s*天", full_n) or \
        re.search(r"用工时间\s*(\d{1,3})\s*天", full_n) or \
        re.search(r"计划务工\s*(\d{1,3})\s*天", full_n) or \
        re.search(r"预计务工\s*(\d{1,3})\s*天", full_n)
    if m:
        avg_days = int(m.group(1))
    avg_src = m.group(0) if m else ""

    # 4) 投资额
    invest, invest_kind = None, ""
    for pat, kind in ((r"中央(?:预算内)?投资\s*(\d+(?:\.\d+)?)\s*万元", "中央投资"),
                      (r"中央资金\s*(\d+(?:\.\d+)?)\s*万元", "中央资金"),
                      (r"省级资金\s*(\d+(?:\.\d+)?)\s*万元", "省级资金"),
                      (r"申请[^。；]{0,14}?(\d+(?:\.\d+)?)\s*万元", "申请资金")):
        m = re.search(pat, full_n)
        if m:
            invest, invest_kind = float(m.group(1)), kind
            break

    found = {"带动务工人数": people, "总用工工日": days_total,
             "平均务工天数": avg_days, f"投资额（{invest_kind or '未识别口径'}）": invest}
    f.subitems = [_sub(k, 1, 1, v is not None, str(v) if v is not None else "未抽到")
                  for k, v in found.items()]

    missing = [k for k, v in found.items() if v is None]
    if missing:
        f.state = "need_data"
        f.pending_reason = "公式所需数据未齐：" + "、".join(missing)
        f.verdict = f"无法计算：缺 {('、'.join(missing))}。已抽出 {', '.join(f'{k}={v}' for k, v in found.items() if v is not None) or '无'}。"
        f.evidence = ctx.quote_hits(["务工人员", "工日", "万元"], limit=3)
        return f

    calc_people = days_total / avg_days
    per_million = calc_people / invest * 100

    # 分档：≥40→10；30–40→7；20–30→4；<20→0（边界取低档）
    if per_million >= 40:
        score = 10.0
    elif per_million >= 30:
        score = 7.0
    elif per_million >= 20:
        score = 4.0
    else:
        score = 0.0

    f.state = "auto"
    f.score = score
    f.subitems += [
        _sub("勾稽人数 = 工日 ÷ 平均天数", round(calc_people, 1), 0, True,
             f"{days_total} ÷ {avg_days} = {calc_people:.1f} 人（报告值 {people} 人）"),
        _sub("每百万带动人数", round(per_million, 1), 0, True,
             f"{calc_people:.1f} ÷ {invest:g} × 100 = {per_million:.1f} 人"),
        _sub("分档", score, rule.max_score, True,
             "≥40→10 / 30–40→7 / 20–30→4 / <20→0"),
    ]
    f.evidence = ctx.quote_hits(["务工人员", "工日", "万元"], limit=4)
    f.verdict = (f"按勾稽数 {calc_people:.1f} 人折算，每百万{invest_kind}带动 {per_million:.1f} 人，"
                 f"落在 {score:g} 分档。")
    if people and abs(people - calc_people) / calc_people > 0.05:
        f.notes.append(f"报告人数 {people} 人与勾稽数 {calc_people:.1f} 人相差 "
                       f"{abs(people - calc_people) / calc_people:.1%}，规则要求以勾稽数为准，需在问题清单中注明。")
    if invest_kind != "中央投资":
        f.notes.append(f"投资额抽到的是『{invest_kind}』，rulebook 口径为中央投资额；"
                       f"若按省级资金口径应改用专家表 35/30/25 档，需人工确认口径后再定档。")
    return f


# ---------------------------------------------------------------- 待核

def _pending_rule(ctx: Ctx, rule: Rule) -> Finding:
    f = _mk(rule)
    kw = PROBES.get(rule.id, [])
    ev = ctx.quote_hits(kw, limit=3) if kw else []

    if rule.engine == "external":
        f.state = "need_external"
        f.pending_reason = "需要报告之外的材料（批复/用地/环评/承诺函/调度数据），本工具未接入"
        f.verdict = "待核：缺少外部材料，不计 0 分"
    elif rule.engine == "human":
        f.state = "need_human"
        f.pending_reason = "规则本身为 draft，档位细则待人工锁定" + (f"（{rule.note}）" if rule.note else "")
        f.verdict = "待核：规则未锁定，暂不判分"
    else:
        f.state = "need_ai"
        f.pending_reason = "需语义判定（AI 环节），本版仅提供候选原文"
        f.verdict = "待核：需 AI 语义判定"
    f.evidence = ev
    f.notes.append("已附候选原文块，供 AI/人工复核时直接引用。")
    return f


# ---------------------------------------------------------------- 入口

_DISPATCH = {
    "S2": s2, "S6": s6, "S7": s7, "S8": s8, "S10": s10,
    "S11": s11, "S12": s12, "S14": s14, "S16": s16,
}


def evaluate(data: dict, rulebook: Rulebook, qset=None) -> dict[str, Any]:
    ctx = Ctx(data)
    findings: list[Finding] = []

    for rule in rulebook.veto:
        findings.append(_pending_rule(ctx, rule))

    for rule in rulebook.scoring:
        qs = qset.of(rule.id) if qset is not None else []
        if qs:
            # 问题库覆盖了这条规则：按问题逐条答，再折算规则分。
            try:
                findings.append(eval_rule_questions(ctx, rule, qs))
            except Exception as e:
                f = _mk(rule)
                f.state = "need_human"
                f.pending_reason = f"问题判定异常：{type(e).__name__}: {e}"
                f.verdict = "待核：问题判定失败"
                findings.append(f)
            continue
        fn = _DISPATCH.get(rule.id)
        if fn is None:
            findings.append(_pending_rule(ctx, rule))
            continue
        try:
            findings.append(fn(ctx, rule))
        except Exception as e:  # 单条规则失败不能拖垮整份评分表
            f = _mk(rule)
            f.state = "need_human"
            f.pending_reason = f"判定器异常：{type(e).__name__}: {e}"
            f.verdict = "待核：脚本判定失败"
            findings.append(f)

    result = {
        "doc": {
            "file_name": ctx.meta.get("file_name", ""),
            "page_count": ctx.meta.get("page_count"),
            "chapters": len(ctx._flat),
            "blocks": len(ctx.blocks),
            "tables": len(ctx.tables),
        },
        "rulebook": {
            "id": rulebook.rulebook_id, "version": rulebook.version,
            "total": rulebook.total_scores, "threshold": rulebook.threshold,
        },
        "findings": [f.to_dict() for f in findings],
        "summary": summarize(findings, rulebook),
    }
    if qset is not None:
        result["questionnaire"] = {
            "id": qset.qid, "version": qset.version,
            "questions": len(qset.all_questions), "rules": len(qset.rules),
        }
    return result


# ---------------------------------------------------------------- 问题驱动
#
# 一条规则拆成 N 个具体问题后，分数由问题达成率折算：
#     规则分 = 规则满分 × Σ(问题权重 × 达成系数) / Σ(问题权重)
# 达成系数由问题答案决定（yes=1、partial=0.5、no=0），全部可在问题库里改。
# 这样问题怎么拆、拆几条，都不影响这条规则的满分——满分永远由 rulebook 决定。

def eval_rule_questions(ctx: Ctx, rule: Rule, qs: list) -> Finding:
    """按问题库判一条规则。"""
    from . import judge as _judge   # 延迟导入，避免与 judge 模块循环依赖

    f = _mk(rule)
    total_w = sum(q.weight for q in qs) or 1.0
    unit = rule.max_score / total_w      # 单位权重折合多少分

    subs: list[dict] = []
    evs: list[dict] = []
    known_w = 0.0
    got = 0.0
    need_state = ""
    reasons: list[str] = []
    required_failed: list[str] = []
    yes_cnt = partial_cnt = no_cnt = 0

    for q in qs:
        r = _judge.run_judge(ctx, q)
        lvl = r.get("level", "unknown")
        detail = r.get("detail", "")

        if lvl == "unknown":
            need_state = need_state or r.get("state") or "need_human"
            why = r.get("reason") or "原文未检索到该项，需人工确认是否确未编写"
            reasons.append(f"{q.id}「{q.ask}」—— {why}")
            subs.append(_sub(q.ask, 0.0, round(q.weight * unit, 2), False, "待核"))
            evs.extend(r.get("evidence") or [])
            continue

        val = float(q.levels.get(lvl, 0.0))
        known_w += q.weight
        got += val * q.weight
        if lvl == "yes":
            yes_cnt += 1
        elif lvl == "partial":
            partial_cnt += 1
        else:
            no_cnt += 1
        if q.required and lvl == "no":
            required_failed.append(q.id)
        subs.append(_sub(q.ask, round(q.weight * unit * val, 2),
                         round(q.weight * unit, 2), lvl == "yes",
                         {"yes": "满足", "partial": "部分满足", "no": "不满足"}.get(lvl, lvl)
                         + (f"：{detail}" if detail else "")))
        evs.extend(r.get("evidence") or [])

    # 证据去重（同一块被多个问题命中时只留一条）
    seen: set[str] = set()
    uniq: list[dict] = []
    for e in evs:
        k = e.get("block_id", "") + "|" + (e.get("quote") or "")[:40]
        if k not in seen:
            seen.add(k)
            uniq.append(e)
    f.evidence = uniq[:8]
    f.subitems = subs

    head = f"{len(qs)} 个问题：满足 {yes_cnt}"
    if partial_cnt:
        head += f"、部分 {partial_cnt}"
    if no_cnt:
        head += f"、不满足 {no_cnt}"
    if need_state:
        head += f"、待核 {len(reasons)}"

    if required_failed:
        f.state = "auto"
        f.score = 0.0
        f.verdict = (f"必要问题不满足（{','.join(required_failed)}），本项 0 分。"
                     f"（{head}）")
        return f

    if need_state:
        f.state = need_state
        f.score = None
        f.pending_reason = "；".join(reasons[:3])
        known_part = rule.max_score * got / total_w
        f.verdict = f"待核：{head}（已判部分折合 {known_part:g}/{rule.max_score:g} 分）"
        if len(reasons) > 3:
            f.notes.append(f"另有 {len(reasons) - 3} 个问题待核，见问题清单。")
        return f

    score = round(rule.max_score * got / total_w, 2)
    f.state = "auto"
    f.score = score
    f.verdict = f"{head}，折算 {score:g}/{rule.max_score:g} 分。"
    if score < rule.max_score:
        f.notes.append(f"未拿满分：{no_cnt + partial_cnt} 个问题未完全满足，见逐项判定。")
    return f


def summarize(findings: list[Finding], rulebook: Rulebook) -> dict[str, Any]:
    scored = [f for f in findings if f.kind == "score"]
    judged = [f for f in scored if f.judged]
    pending = [f for f in scored if not f.judged]
    got = sum(f.score or 0 for f in judged)
    pending_max = sum(f.max_score for f in pending)
    total = sum(f.max_score for f in scored) or rulebook.total_scores

    groups: dict[str, dict] = {}
    for f in scored:
        g = groups.setdefault(f.group, {"group": f.group, "max": 0, "got": 0,
                                        "judged": 0, "pending": 0})
        g["max"] += f.max_score
        if f.judged:
            g["got"] += f.score or 0
            g["judged"] += 1
        else:
            g["pending"] += 1

    return {
        "total": total,
        "judged_score": round(got, 2),
        "judged_count": len(judged),
        "pending_count": len(pending),
        "pending_max": pending_max,
        "optimistic_total": round(got + pending_max, 2),
        "rate": round(got / total * 100, 1) if total else 0,
        "groups": list(groups.values()),
        "veto_count": sum(1 for f in findings if f.kind == "veto"),
        "veto_pending": sum(1 for f in findings if f.kind == "veto" and f.needs),
    }
