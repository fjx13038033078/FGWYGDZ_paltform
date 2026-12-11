# -*- coding: utf-8 -*-
"""判定层：把一个问题（Question）答出来。

只有四种答案：yes / partial / no / unknown。
unknown 的语义很关键——"原文里没检索到"不等于"报告没写"，
可能是抽取漏了、可能是这一节在扫描件里、也可能要外部材料。
所以 unknown 一律不判 0 分，转待核，由人确认。

脚本判据只做确定性检索：查标题、查关键词、查表头、查数字。
凡是要"读懂意思才能答"的，一律留给 AI 或人工，不硬猜。
"""
from __future__ import annotations

import re
from typing import Any

from .evaluate import Ctx, hit_kw, n, sentences

_CN_NUM = "一二三四五六七八九十百零"


def _cn2int(s: str) -> int | None:
    """把『八』『十三』这类中文数字转成 int；纯数字直接返回。"""
    s = (s or "").strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    digit = {c: i for i, c in enumerate("零一二三四五六七八九")}
    if s == "十":
        return 10
    total = 0
    if "十" in s:
        left, _, right = s.partition("十")
        tens = digit.get(left, 1) if left else 1
        total = tens * 10 + (digit.get(right, 0) if right else 0)
    else:
        for c in s:
            total = total * 10 + digit.get(c, 0)
    return total or None


def _btext(b: dict) -> str:
    """块的全文：文本块取 text，表格块把单元格拼起来。"""
    if b.get("type") == "table":
        t = b.get("table") or {}
        rows = ["\t".join(str(c or "") for c in r) for r in (t.get("cells") or [])]
        return (b.get("text") or "") + "\n" + "\n".join(rows)
    return b.get("text") or ""


# ---------------------------------------------------------------- 范围

def scope_blocks(ctx: Ctx, scope: dict[str, Any] | None) -> list[dict]:
    """把 scope 解析成块列表。多个条件之间是 AND。

    scope 写法：
        {"all": true}                     全文（默认）
        {"chapter": ["劳务报酬发放"]}      章节标题含任一词的章/节（含子节）
        {"chapter_no": "8"}              第 8 章
        {"section": "8.2"}               第 8.2 节
        {"page": [69, 71]}               物理页区间（含端点）
    """
    scope = scope or {}
    if not scope or scope.get("all"):
        return ctx.blocks

    out = ctx.blocks

    if scope.get("page"):
        lo, hi = (scope["page"] + [scope["page"][0]])[:2]
        out = [b for b in out if lo <= (b.get("page_pdf") or 0) <= hi]

    if scope.get("chapter"):
        kws = [n(k) for k in scope["chapter"]]
        out = [b for b in out
               if any(any(k in n(p) for k in kws) for p in (b.get("chapter_path") or []))]

    if scope.get("chapter_no") is not None:
        want = _cn2int(str(scope["chapter_no"]))
        def _ok(b: dict) -> bool:
            path = b.get("chapter_path") or []
            if not path:
                return False
            m = re.match(rf"^第\s*([{_CN_NUM}\d]+)\s*章", path[0])
            if m:
                return _cn2int(m.group(1)) == want
            m2 = re.match(r"^(\d{1,2})", path[0])
            return bool(m2) and int(m2.group(1)) == want
        out = [b for b in out if _ok(b)]

    if scope.get("section"):
        want = n(str(scope["section"]))
        out = [b for b in out
               if any(n(p).startswith(want) for p in (b.get("chapter_path") or []))]

    return out


def _scope_text(blocks: list[dict]) -> str:
    return "\n".join(_btext(b) for b in blocks)


# ---------------------------------------------------------------- 判据

def _yes(ev: list[dict], detail: str) -> dict:
    return {"level": "yes", "evidence": ev, "detail": detail}


def _no(detail: str) -> dict:
    return {"level": "no", "evidence": [], "detail": detail}


def _partial(hits: list[str], need: int, ev: list[dict]) -> dict:
    return {"level": "partial", "evidence": ev,
            "detail": f"只命中 {len(hits)}/{need} 个要素：{'、'.join(hits)}"}


def _kw_evidence(ctx: Ctx, blocks: list[dict], kws: list[str], limit: int = 3) -> list[dict]:
    """按句抽证据：优先给包含关键词的那一句，而不是整个块。"""
    ev: list[dict] = []
    for b in blocks:
        if b.get("type") != "text":
            continue
        for s in sentences(b.get("text", "")):
            if hit_kw(s, kws) and len(s) >= 6:
                ev.append(ctx.ev(b, quote=s))
                break
        if len(ev) >= limit:
            break
    if not ev:  # 全是表格的章节，退回整块
        for b in blocks[:limit]:
            ev.append(ctx.ev(b))
    return ev


def _judge_chapter_exists(ctx: Ctx, q, j) -> dict:
    kws = [n(k) for k in j.kw]
    for c in ctx._flat:
        t = n(c["title"])
        if any(k in t for k in kws):
            tb = ctx.title_block(c["title"])
            ev = [ctx.ev(tb, f"第 {c['level']} 级标题", quote=c["title"])] if tb else []
            return _yes(ev, f"命中标题：{c['title']}（p{c['page_pdf']}）")
    return _no(f"未找到标题含 {'、'.join(j.kw)} 的章或节")


def _judge_keyword(ctx: Ctx, q, j) -> dict:
    blocks = scope_blocks(ctx, j.scope)
    text = _scope_text(blocks)
    hits = hit_kw(text, j.kw)
    need = max(1, j.min_hits)
    if len(hits) >= need:
        ev = _kw_evidence(ctx, blocks, j.kw)
        return _yes(ev, f"命中 {len(hits)} 个要素：{'、'.join(hits)}")
    if hits:
        return _partial(hits, need, _kw_evidence(ctx, blocks, j.kw))
    return _no(f"检索范围内未出现 {'、'.join(j.kw)}")


def _judge_regex(ctx: Ctx, q, j) -> dict:
    blocks = scope_blocks(ctx, j.scope)
    text = _scope_text(blocks)
    m = re.search(j.pattern, text)
    if not m:
        return _no(f"未匹配 {j.pattern}")
    for b in blocks:
        if re.search(j.pattern, _btext(b)):
            return _yes([ctx.ev(b)], f"匹配：{m.group(0)[:40]}")
    return _no(f"未匹配 {j.pattern}")


def _judge_table_title(ctx: Ctx, q, j) -> dict:
    kws = [n(k) for k in j.kw]
    for tb in ctx.tables:
        title = n(ctx.table_title(tb))
        if title and any(k in title for k in kws):
            return _yes([ctx.ev(tb, "表格", quote=ctx.table_title(tb))],
                        f"表题：{ctx.table_title(tb)}（p{tb['page_pdf']}）")
    return _no(f"未找到表题含 {'、'.join(j.kw)} 的表格")


def _judge_table_header(ctx: Ctx, q, j) -> dict:
    kws = [n(k) for k in j.kw]
    best_hits: list[str] = []
    best_ev: list[dict] = []
    for tb in ctx.tables:
        header = (tb.get("table") or {}).get("header") or []
        hdr = "\t".join(str(h) for h in header)
        hits = hit_kw(hdr, j.kw)
        if len(hits) > len(best_hits):
            best_hits = hits
            best_ev = [ctx.ev(tb, "表头", quote=ctx.header_text(tb))]
    need = max(1, j.min_hits)
    if len(best_hits) >= need:
        return _yes(best_ev, f"表头命中 {len(best_hits)} 个要素：{'、'.join(best_hits)}")
    if best_hits:
        return _partial(best_hits, need, best_ev)
    return _no(f"未找到表头含 {'、'.join(j.kw)} 的表格")


def _judge_table_cell(ctx: Ctx, q, j) -> dict:
    for tb in ctx.tables:
        text = _scope_text([tb])
        hits = hit_kw(text, j.kw)
        if hits:
            return _yes([ctx.ev(tb, "表格内容")], f"表内命中：{'、'.join(hits)}")
    return _no(f"表格内未出现 {'、'.join(j.kw)}")


def _numbers_in(text: str) -> list[float]:
    return [float(x) for x in re.findall(r"\d+(?:\.\d+)?", text or "")]


def _judge_number(ctx: Ctx, q, j) -> dict:
    want = j.value
    try:
        want = float(want)
    except (TypeError, ValueError):
        return {"level": "unknown", "evidence": [],
                "detail": f"number 判据的 value 不是数字：{j.value!r}"}
    blocks = scope_blocks(ctx, j.scope)
    text = _scope_text(blocks)
    tol = max(0.005, abs(want) * 0.005)   # 允许 0.5% 的写法误差
    for v in _numbers_in(text):
        if abs(v - want) <= tol:
            for b in blocks:
                if any(abs(x - want) <= tol for x in _numbers_in(_btext(b))):
                    return _yes([ctx.ev(b)], f"原文出现 {want:g}")
    return _no(f"原文未出现 {want:g}")


_HANDLERS = {
    "chapter_exists": _judge_chapter_exists,
    "keyword": _judge_keyword,
    "regex": _judge_regex,
    "table_title": _judge_table_title,
    "table_header": _judge_table_header,
    "table_cell": _judge_table_cell,
    "number": _judge_number,
}


# ---------------------------------------------------------------- 入口

def run_judge(ctx: Ctx, q) -> dict[str, Any]:
    """答一个问题。返回 level / evidence / detail / note。"""
    j = q.judge
    if j.type in ("ai", "manual"):
        return {
            "level": "unknown",
            "evidence": [],
            "detail": "",
            "state": "need_ai" if j.type == "ai" else "need_human",
            "reason": ("需 AI 语义判定：" + (j.prompt or q.ask)) if j.type == "ai"
                      else "需人工现场确认",
        }

    handler = _HANDLERS.get(j.kind)
    if handler is None:
        return {"level": "unknown", "evidence": [], "detail": "",
                "state": "need_human", "reason": f"未实现的判据 {j.kind}"}

    try:
        r = handler(ctx, q, j)
    except Exception as e:  # 单个判据炸了不能影响整张评分表
        return {"level": "unknown", "evidence": [], "detail": "",
                "state": "need_human", "reason": f"判据异常 {type(e).__name__}: {e}"}

    r.setdefault("state", "auto")
    r.setdefault("reason", "")
    return r
