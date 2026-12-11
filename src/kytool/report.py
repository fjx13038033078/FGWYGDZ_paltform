# -*- coding: utf-8 -*-
"""呈现层：把判定结果渲染成一页评分表。

呈现原则：
1. 结论与依据同屏——任何一个分数都能在右边看到原文和页码；
2. 不确定的东西不装确定——待核规则单独成色，并说明缺什么；
3. 否决项没判完就不给"通过"结论，避免误读。
"""
from __future__ import annotations

import html
import json
import os
from typing import Any


STATE_LABEL = {
    "auto": "脚本判定",
    "auto_review": "脚本初判·待复核",
    "need_ai": "待 AI 判定",
    "need_external": "缺外部材料",
    "need_human": "规则未锁定",
    "need_data": "数据不全",
}

STATE_HINT = {
    "auto": "由脚本按 rulebook 档位确定性计算，可复核后直接采信",
    "auto_review": "脚本已按关键词给出初判，但涉及语义判断，建议复核",
    "need_ai": "本版未接入 AI 判定，已附候选原文块",
    "need_external": "需要报告之外的材料（批复、用地、环评、调度数据等）",
    "need_human": "规则为 draft，档位细则尚未人工锁定",
    "need_data": "公式所需数据未能从原文完整抽取",
}


def esc(s: Any) -> str:
    return html.escape(str(s if s is not None else ""))


def _fmt(v: float | None) -> str:
    if v is None:
        return "—"
    return f"{v:g}"


# ---------------------------------------------------------------- 片段

def _badge(state: str) -> str:
    return f'<span class="badge {esc(state)}">{esc(STATE_LABEL.get(state, state))}</span>'


def _evidence(e: dict, viewer: str | None) -> str:
    page = f"p{e['page_pdf']}" + (f"/d{e['page_doc']}" if e.get("page_doc") else "")
    link = ""
    if viewer and e.get("block_id"):
        link = (f'<a class="jump" href="{esc(viewer)}#{esc(e["block_id"])}" '
                f'title="在原文中查看">→原文</a>')
    note = f'<span class="ev-note">{esc(e["note"])}</span>' if e.get("note") else ""
    return (f'<div class="ev"><div class="ev-head">'
            f'<span class="ev-id">{esc(e["block_id"])}</span>'
            f'<span class="ev-page">{esc(page)}</span>{note}{link}</div>'
            f'<blockquote>{esc(e["quote"])}</blockquote></div>')


def _subitems_table(subs: list[dict]) -> str:
    if not subs:
        return ""
    rows = []
    for s in subs:
        mark = "✓" if s["ok"] else "✗"
        cls = "ok" if s["ok"] else "no"
        amt = f'{s["got"]:g}/{s["full"]:g}' if s["full"] else "—"
        rows.append(
            f'<tr class="{cls}"><td class="m">{mark}</td>'
            f'<td>{esc(s["label"])}</td>'
            f'<td class="num">{esc(amt)}</td>'
            f'<td class="nt">{esc(s["note"])}</td></tr>')
    return ('<table class="subs"><thead><tr><th></th><th>判定项 / 具体问题</th>'
            '<th class="num">分值</th><th>依据</th></tr></thead><tbody>'
            + "".join(rows) + "</tbody></table>")


def _rule_body(f: dict, viewer: str | None) -> str:
    parts = ['<div class="rbody">']
    if f.get("subitems"):
        parts.append("<h4>逐项判定</h4>")
        parts.append(_subitems_table(f["subitems"]))
    if f.get("evidence"):
        parts.append("<h4>原文依据</h4>")
        parts += [_evidence(e, viewer) for e in f["evidence"]]
    if f.get("notes"):
        parts.append("<h4>提示</h4><ul class=\"notes\">")
        parts += [f"<li>{esc(x)}</li>" for x in f["notes"]]
        parts.append("</ul>")
    if f.get("basis"):
        parts.append("<h4>政策依据</h4><div class=\"basis\">"
                     + "".join(f'<span>{esc(b)}</span>' for b in f["basis"]) + "</div>")
    if f.get("trigger"):
        parts.append(f'<h4>评分准则原文</h4><p class="trigger">{esc(f["trigger"])}</p>')
    if f.get("formula"):
        parts.append(f'<p class="formula">公式：{esc(f["formula"])}</p>')
    if f.get("pending_reason"):
        parts.append(f'<p class="pending-reason">待核原因：{esc(f["pending_reason"])}</p>')
    parts.append("</div>")
    return "".join(parts)


def _rule_row(f: dict, viewer: str | None, open_default: bool = False) -> str:
    state = f["state"]
    judged = f["score"] is not None
    score = (f'{_fmt(f["score"])}<span class="of">/{_fmt(f["max_score"])}</span>'
             if judged else f'<span class="of">待核 · 满分 {_fmt(f["max_score"])}</span>')
    cls = "rule " + ("judged" if judged else "pending") + (" veto" if f["kind"] == "veto" else "")
    if f["status"] == "draft":
        cls += " draft"
    return (
        f'<details class="{cls}" data-state="{esc(state)}" data-id="{esc(f["rule_id"])}"'
        f'{" open" if open_default else ""}>'
        f'<summary>'
        f'<span class="rid">{esc(f["rule_id"])}</span>'
        f'<span class="rname">{esc(f["name"])}'
        + ('<span class="tag-draft">draft</span>' if f["status"] == "draft" else "")
        + f'</span>'
        f'{_badge(state)}'
        f'<span class="rscore">{score}</span>'
        f'<span class="rverdict">{esc(f["verdict"])}</span>'
        f'<span class="caret">▾</span>'
        f'</summary>'
        f'{_rule_body(f, viewer)}'
        f'</details>'
    )


def _veto_strip(vetos: list[dict], viewer: str | None) -> str:
    if not vetos:
        return ""
    rows = []
    for f in vetos:
        rows.append(_rule_row(f, viewer))
    done = [f for f in vetos if f["score"] is not None]
    head = (f'<div class="veto-warn">⚠ 否决项 {len(done)}/{len(vetos)} 已判定。'
            f'否决项全部为待核时，本页评分仅为<b>示意结果</b>，不能作为评审结论。</div>')
    return ('<section class="card"><h2>一票否决项 <span class="sub">A1–A5 · 命中即否决</span></h2>'
            + head + "".join(rows) + "</section>")


# ---------------------------------------------------------------- 主渲染

def build_scorecard(score: dict, out_path: str, viewer_path: str | None = None) -> str:
    doc = score["doc"]
    rb = score["rulebook"]
    sm = score["summary"]
    findings = score["findings"]
    vetos = [f for f in findings if f["kind"] == "veto"]
    scored = [f for f in findings if f["kind"] == "score"]

    viewer = viewer_path
    if viewer and not os.path.exists(os.path.join(os.path.dirname(out_path), viewer)):
        viewer = None

    groups: dict[str, list[dict]] = {}
    for f in scored:
        groups.setdefault(f["group"], []).append(f)

    hit_threshold = sm["optimistic_total"] >= rb["threshold"]
    top_state = ("判断为：达到" if hit_threshold else "判断为：未达")
    concl = (f'{top_state} {rb["threshold"]:g} 分门槛'
             if rb["threshold"] else "rulebook 未设门槛分")

    parts: list[str] = []
    parts.append("""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>评分表 · {esc(doc['file_name'])}</title>
<style>
:root{
  --bg:#f6f7f9; --card:#fff; --line:#e6e8ee; --ink:#1f2430; --dim:#6b7280;
  --green:#16a34a; --blue:#2563eb; --amber:#d97706; --red:#dc2626; --violet:#7c3aed; --cyan:#0891b2;
}
*{box-sizing:border-box}
body{margin:0; background:var(--bg); color:var(--ink);
  font:14px/1.65 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
header{padding:22px 28px 14px; background:#fff; border-bottom:1px solid var(--line)}
header h1{margin:0 0 6px; font-size:20px; letter-spacing:.3px}
header .meta{color:var(--dim); font-size:12.5px}
header .meta b{color:var(--ink); font-weight:600}
main{max-width:1180px; margin:18px auto 60px; padding:0 20px}
.card{background:var(--card); border:1px solid var(--line); border-radius:12px;
  padding:18px 20px; margin-bottom:16px}
.card h2{margin:0 0 14px; font-size:15px; display:flex; align-items:baseline; gap:10px}
.card h2 .sub{font-size:12px; color:var(--dim); font-weight:400}

.hero{display:grid; grid-template-columns:200px 1fr; gap:22px; align-items:center}
.big{font-size:52px; font-weight:700; line-height:1; letter-spacing:-1px}
.big span{font-size:18px; color:var(--dim); font-weight:500}
.hero-note{font-size:12px; color:var(--dim); margin-top:4px}
.kpis{display:flex; flex-wrap:wrap; gap:10px}
.kpi{background:#f8fafc; border:1px solid var(--line); border-radius:10px;
  padding:10px 14px; min-width:130px}
.kpi .k{font-size:11.5px; color:var(--dim)}
.kpi .v{font-size:17px; font-weight:600; margin-top:2px}
.kpi .v small{font-size:12px; color:var(--dim); font-weight:400}
.concl{margin-top:12px; padding:10px 14px; border-radius:10px; font-size:13px;
  background:#f0f9ff; border:1px solid #bae6fd}
.concl.warn{background:#fff7ed; border-color:#fed7aa}

.veto-warn{background:#fef2f2; border:1px solid #fecaca; color:#991b1b;
  padding:9px 12px; border-radius:9px; font-size:12.5px; margin-bottom:12px}

table.grp{width:100%; border-collapse:collapse; margin-bottom:4px}
table.grp thead th{text-align:left; font-size:12px; color:var(--dim); font-weight:500;
  padding:6px 8px; border-bottom:1px solid var(--line)}
table.grp td{padding:8px; border-bottom:1px solid #f0f1f5; vertical-align:top}
table.grp td.num,table.grp th.num{text-align:right; white-space:nowrap}

.badge{display:inline-block; padding:1px 8px; border-radius:20px; font-size:11px;
  line-height:1.7; white-space:nowrap; border:1px solid transparent}
.badge.auto{background:#ecfdf5; color:var(--green); border-color:#bbf7d0}
.badge.auto_review{background:#eff6ff; color:var(--blue); border-color:#bfdbfe}
.badge.need_ai{background:#fffbeb; color:var(--amber); border-color:#fde68a}
.badge.need_external{background:#fef2f2; color:var(--red); border-color:#fecaca}
.badge.need_human{background:#f5f3ff; color:var(--violet); border-color:#ddd6fe}
.badge.need_data{background:#ecfeff; color:var(--cyan); border-color:#a5f3fc}

details.rule{border:1px solid var(--line); border-radius:10px; margin-bottom:8px;
  background:#fff; overflow:hidden}
details.rule summary{display:flex; align-items:center; gap:10px; padding:10px 12px;
  cursor:pointer; list-style:none; flex-wrap:wrap}
details.rule summary::-webkit-details-marker{display:none}
details.rule[open]{border-color:#cfd8e8; box-shadow:0 1px 8px rgba(20,40,80,.06)}
details.rule.pending{background:#fcfcfd}
.rid{font-family:ui-monospace,Consolas,monospace; font-size:12px; color:#475569;
  background:#f1f5f9; border-radius:5px; padding:1px 7px; min-width:34px; text-align:center}
.rname{font-weight:600; font-size:13.5px}
.tag-draft{font-size:10px; color:var(--violet); border:1px dashed #c4b5fd;
  border-radius:4px; padding:0 4px; margin-left:6px; vertical-align:1px}
.rscore{margin-left:auto; font-weight:700; font-size:14px; white-space:nowrap}
.rscore .of{font-weight:400; color:var(--dim); font-size:12px}
.rverdict{flex-basis:100%; color:var(--dim); font-size:12.5px; padding-left:44px}
.caret{color:#94a3b8; font-size:11px}
details.rule[open] .caret{transform:rotate(180deg)}

.rbody{padding:4px 14px 14px; border-top:1px dashed var(--line)}
.rbody h4{margin:14px 0 8px; font-size:12.5px; color:#334155}
table.subs{width:100%; border-collapse:collapse; font-size:13px}
table.subs th{text-align:left; font-size:11.5px; color:var(--dim); font-weight:500;
  padding:4px 6px; border-bottom:1px solid var(--line)}
table.subs td{padding:5px 6px; border-bottom:1px solid #f4f5f8}
table.subs tr.no td.m{color:var(--red)}
table.subs tr.ok td.m{color:var(--green)}
table.subs td.m{width:18px; text-align:center; font-weight:700}
table.subs td.num{text-align:right; white-space:nowrap; font-variant-numeric:tabular-nums}
table.subs td.nt{color:var(--dim); font-size:12px}
.ev{border-left:3px solid #dbe3f0; padding:2px 0 2px 12px; margin:8px 0}
.ev-head{font-size:11.5px; color:var(--dim); display:flex; gap:10px; align-items:center; flex-wrap:wrap}
.ev-id{font-family:ui-monospace,Consolas,monospace; color:#475569}
.ev-note{color:#334155}
.jump{margin-left:auto; color:var(--blue); text-decoration:none; font-size:11.5px}
.jump:hover{text-decoration:underline}
blockquote{margin:4px 0 0; padding:6px 10px; background:#f8fafc; border-radius:6px;
  font-size:12.5px; color:#334155}
ul.notes{margin:6px 0; padding-left:18px; color:var(--dim); font-size:12.5px}
.basis{display:flex; flex-wrap:wrap; gap:6px}
.basis span{background:#f1f5f9; border-radius:5px; padding:1px 8px; font-size:11.5px; color:#475569}
p.trigger{margin:4px 0; font-size:12.5px; color:#334155; background:#fffbeb;
  border-left:3px solid #fde68a; padding:6px 10px; border-radius:0 6px 6px 0}
p.formula{font-size:12px; color:var(--dim)}
p.pending-reason{font-size:12px; color:#b45309}

.toolbar{display:flex; gap:8px; flex-wrap:wrap; margin-bottom:12px}
.toolbar button{border:1px solid var(--line); background:#fff; border-radius:20px;
  padding:5px 14px; font-size:12.5px; cursor:pointer; color:#334155}
.toolbar button.on{background:#1f2937; color:#fff; border-color:#1f2937}
.pending-list{display:flex; flex-direction:column; gap:6px}
.pending-item{display:flex; gap:10px; align-items:baseline; padding:7px 10px;
  background:#fcfcfd; border:1px solid var(--line); border-radius:8px; font-size:12.5px}
.pending-item .why{color:var(--dim)}
footer{color:var(--dim); font-size:12px; padding:8px 20px 40px; max-width:1180px; margin:0 auto}
footer ul{margin:6px 0 0; padding-left:18px}
@media (max-width:720px){
  .hero{grid-template-columns:1fr}
  .rverdict{padding-left:0}
}
</style></head><body>""")

    # ---- 头部
    q = score.get("questionnaire") or {}
    qmeta = (f' · 问题库 <b>{esc(q["id"])} {esc(q["version"])}</b>'
             f'（{esc(q.get("questions", ""))} 个问题）' if q else "")
    parts.append(f"""<header>
  <h1>{esc(doc['file_name'])}</h1>
  <div class="meta">
    页数 <b>{esc(doc['page_count'])}</b> ·
    块 <b>{esc(doc['blocks'])}</b> ·
    表 <b>{esc(doc['tables'])}</b> ·
    章节 <b>{esc(doc['chapters'])}</b> ·
    准则版本 <b>{esc(rb['id'])} {esc(rb['version'])}</b>{qmeta} ·
    生成于 {esc(score.get('generated_at', ''))}
  </div>
</header><main>""")

    # ---- 总分
    cls = "concl" if hit_threshold else "concl warn"
    parts.append(f"""<section class="card hero-card">
  <h2>评分总览</h2>
  <div class="hero">
    <div>
      <div class="big">{_fmt(sm['optimistic_total'])}<span>/{_fmt(sm['total'])}</span></div>
      <div class="hero-note">推定总分（待核项按满分计入）</div>
    </div>
    <div>
      <div class="kpis">
        <div class="kpi"><div class="k">已判定实得</div>
          <div class="v">{_fmt(sm['judged_score'])} <small>分 · {sm['judged_count']} 条</small></div></div>
        <div class="kpi"><div class="k">待核（按满分暂计）</div>
          <div class="v">{_fmt(sm['pending_max'])} <small>分 · {sm['pending_count']} 条</small></div></div>
        <div class="kpi"><div class="k">已判得分率</div>
          <div class="v">{sm['rate']:g}<small>%</small></div></div>
        <div class="kpi"><div class="k">门槛</div>
          <div class="v">{_fmt(rb['threshold'])} <small>分</small></div></div>
      </div>
      <div class="{cls}">
        按准则门槛判断：<b>{esc(concl)}</b>。
        但否决项与 {sm['pending_count']} 条待核规则尚未判定，
        该结论为<b>推定值</b>，需补齐后复核。
      </div>
    </div>
  </div>
</section>""")

    # ---- 否决项
    parts.append(_veto_strip(vetos, viewer))

    # ---- 分组评分
    parts.append('<section class="card"><h2>评分明细 '
                 '<span class="sub">点击任意一行展开依据</span></h2>'
                 '<div class="toolbar">'
                 '<button data-filter="all" class="on">全部</button>'
                 '<button data-filter="judged">已判定</button>'
                 '<button data-filter="pending">待核</button>'
                 '</div>')
    for gname, items in groups.items():
        gmax = sum(i["max_score"] for i in items)
        ggot = sum(i["score"] or 0 for i in items if i["score"] is not None)
        gpend = sum(1 for i in items if i["score"] is None)
        pend = f'<span class="sub">待核 {gpend} 项</span>' if gpend else ""
        parts.append(
            f'<h3 class="grp-h">{esc(gname)}'
            f'<span class="grp-s">{ggot:g} / {gmax:g}</span>{pend}</h3>')
        parts.append("".join(_rule_row(i, viewer) for i in items))
    parts.append("</section>")

    # ---- 待核清单
    pend_items = [f for f in scored if f["score"] is None]
    if pend_items:
        by_state: dict[str, list[dict]] = {}
        for f in pend_items:
            by_state.setdefault(f["state"], []).append(f)
        parts.append('<section class="card"><h2>待核清单 '
                     f'<span class="sub">{len(pend_items)} 条 · 合计 {_fmt(sm["pending_max"])} 分</span></h2>')
        for st, items in by_state.items():
            parts.append(f'<h3 class="grp-h">{esc(STATE_LABEL.get(st, st))}'
                         f'<span class="grp-s">{len(items)} 条 · '
                         f'{sum(i["max_score"] for i in items):g} 分</span></h3>')
            parts.append(f'<p class="hint">{esc(STATE_HINT.get(st, ""))}</p>')
            parts.append('<div class="pending-list">')
            for f in items:
                parts.append(
                    f'<div class="pending-item"><span class="rid">{esc(f["rule_id"])}</span>'
                    f'<span><b>{esc(f["name"])}</b> '
                    f'<span class="why">{esc(f["pending_reason"])}</span></span>'
                    f'<span class="rscore">{_fmt(f["max_score"])} 分</span></div>')
            parts.append("</div>")
        parts.append("</section>")

    # ---- 口径
    parts.append(f"""<footer>
  <b>本页怎么算出来的</b>
  <ul>
    <li>分值、档位、政策依据全部来自 <code>{esc(rb['id'])} {esc(rb['version'])}</code>，
        代码里不写死任何分数；</li>
    <li>脚本判定的规则：S2 / S6 / S7 / S8 / S10 / S11 / S12 / S14 / S16 共 9 条，
        每条都能点回原文块（block_id + 物理页 + 印刷页）；</li>
    <li>待核的 {sm['pending_count']} 条按准则"缺输入不判 0"原则处理：
        暂按满分计入推定总分，同时单列在待核清单，不作为得分采信；</li>
    <li>否决项未判定时，任何"达标"结论都不成立。</li>
  </ul>
</footer>
<script>
document.querySelectorAll('.toolbar button').forEach(btn => {{
  btn.addEventListener('click', () => {{
    document.querySelectorAll('.toolbar button').forEach(b => b.classList.remove('on'));
    btn.classList.add('on');
    const f = btn.dataset.filter;
    document.querySelectorAll('details.rule').forEach(d => {{
      if (!d.classList.contains('judged')) return;  // 否决项区不参与过滤
      d.style.display = (f === 'all' || (f === 'judged' && d.classList.contains('judged'))
        || (f === 'pending' && d.classList.contains('pending'))) ? '' : 'none';
    }});
  }});
}});
</script>
</main></body></html>""")

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("".join(parts))
    return out_path


def export_json(score: dict, out_path: str) -> str:
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(score, f, ensure_ascii=False, indent=1)
    return out_path
