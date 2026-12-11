"""规则驱动的子项打分引擎（面向 S1-Sn 及自定义评分规则）。

彻底取代 legacy_veto.py 中写死的关键词满分/半血/0分三档逻辑：
- 所有分值、子评分点（score_parts）、关键词、范围限定、造价/工资基准均来自 rule_config.load()；
- 每个子项独立取证、独立计分并附原文页码与摘录；
- 支持用户新增/停用/调整分值并在沙盒中一键试跑对比。
"""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

import rule_config
import veto_evidence as ve
import scan_precheck
import chapter_scoring
import labor_survey


def _flat(text: Any) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _page_set_for_volume(vols: dict[str, Any], vol_key: str) -> set[int]:
    v = (vols or {}).get(vol_key) or {}
    out: set[int] = set()
    for rng in v.get("pages") or []:
        if isinstance(rng, (list, tuple)) and len(rng) == 2:
            out.update(range(int(rng[0]), int(rng[1]) + 1))
    return out


def _scan_pages_in_range(blocks: list[dict], max_page: int = 30) -> list[int]:
    pages = set()
    for b in blocks:
        p = b.get("page_pdf") or 0
        if 1 <= p <= max_page and (b.get("type") == "image" or any(str(f).startswith("scan") for f in (b.get("flags") or []))):
            pages.add(p)
    return sorted(pages)


def _find_chapter_blocks(blocks: list[dict], aliases: list[str]) -> tuple[dict | None, list[dict]]:
    return chapter_scoring.find_chapter(blocks, aliases)


def _select_scope_blocks(blocks: list[dict], scope: str, vols: dict[str, Any], chapter_blocks: list[dict]) -> tuple[list[dict], bool]:
    """返回 (目标范围内的块列表, 是否存在扫描页未覆盖提示)。"""
    if scope == "chapter":
        return (chapter_blocks, False)
    if scope == "tables":
        return ([b for b in blocks if b.get("type") == "table"], False)
    if scope in ("ky_pf", "cs_pf", "yongdi", "huanping", "qita", "approval"):
        keys = ["ky_pf", "cs_pf"] if scope == "approval" else [scope]
        pages: set[int] = set()
        for k in keys:
            pages |= _page_set_for_volume(vols, k)
        if pages:
            return ([b for b in blocks if b.get("page_pdf") in pages], False)
        # 卷目录未识别时，在文档前 30 页（或尾部 20 页）中找对应文本块，并标记前置扫描页情况
        max_p = max((b.get("page_pdf") or 0 for b in blocks), default=0)
        front_tail = [b for b in blocks if (b.get("page_pdf") or 0) <= 35 or (b.get("page_pdf") or 0) >= max(1, max_p - 20)]
        has_front_scans = len(_scan_pages_in_range(blocks, 30)) >= 3
        return (front_tail, has_front_scans)
    return ([b for b in blocks if not ve.policy(b)], False)


_CLAUSE_BREAK = re.compile(r"[，,。；;！？!?]|但是|而是|但已|现已")
_NON_ASSERTED_LEFT = re.compile(r"(?:(?:尚?未(?:明确|确定|落实|制定|约定|提供|安排|采用|实行|建立|办理|取得)|是否|尚待(?:明确|确定)|不(?:再)?(?:采用|实行|安排|办理|使用)|不得|禁止|没有|不予|暂不)[^，。；]{0,16}|(?:不|未)(?:由|通过)?)$")
_NON_ASSERTED_RIGHT = re.compile(r"^(?:的(?:安排|方案|方式|事项))?(?:尚未|未曾|未(?:明确|确定|落实|提供|办理)|待定|暂未|有待|不明确|不确定)")


def _search_terms(blocks: list[dict], terms: list[str], exclude_policy: bool = True, uncertain=None) -> tuple[list[str], list[dict]]:
    """在块列表中查找关键词命中，返回 (命中的词列表, 证据列表)。"""
    hits: list[str] = []
    ev: list[dict] = []
    seen_pages: set[tuple[str, int]] = set()
    for term in terms:
        ft = _flat(term)
        if not ft:
            continue
        for b in blocks:
            if exclude_policy and ve.policy(b):
                continue
            raw = ve.text(b)
            flat = _flat(raw)
            if ft not in flat:
                continue
            found = False
            for clause in _CLAUSE_BREAK.split(raw):
                compact = _flat(clause)
                for m in re.finditer(re.escape(ft),compact):
                    if (_NON_ASSERTED_LEFT.search(compact[:m.start()]) or
                            _NON_ASSERTED_RIGHT.match(compact[m.end():])):
                        if uncertain is not None and len(uncertain)<6:
                            ref={"page":b.get("page_pdf"),"block_id":b.get("block_id"),"quote":compact[max(0,m.start()-24):m.end()+56]}
                            if ref not in uncertain:uncertain.append(ref)
                        continue
                    found = True
                    snippet = compact[max(0,m.start()-24):m.end()+56]
                    break
                if found:break
            if found:
                if term not in hits:
                    hits.append(term)
                pg = b.get("page_pdf") or 0
                if (term, pg) not in seen_pages and len(ev) < 6:
                    seen_pages.add((term, pg))
                    ev.append({"page": pg, "block_id": b.get("block_id"), "quote": snippet})
                break
    return hits, ev


def _table_rows_text(blocks: list[dict]):
    for b in blocks:
        if b.get("type") != "table":
            continue
        t = b.get("table") or {}
        hdr = [str(x or "") for x in (t.get("header") or [])]
        cells = t.get("cells") or []
        yield b, hdr, cells


def _eval_part(
    part: dict[str, Any],
    blocks: list[dict],
    vols: dict[str, Any],
    chapter_info: dict | None,
    chapter_blocks: list[dict],
    ctx: dict[str, Any],
) -> dict[str, Any]:
    pts = float(part.get("points") or 0)
    kind = part.get("kind") or "scope_kw"
    scope = part.get("scope") or "full"
    keywords = part.get("keywords") or []
    required_phrases = part.get("required_phrases") or []
    penalty_keywords = part.get("penalty_keywords") or []
    min_hits = int(part.get("min_hits") or 1)
    penalty_pts = float(part.get("penalty_points") or 0)

    def _out(earned: float | None, status: str, reason: str, evidence: list[dict], need_human: bool = False):
        precision = 3 if part["id"].startswith("S12-") else 2
        e_val = None if earned is None else max(0.0, min(pts, round(earned, precision)))
        return {
            "id": part["id"],
            "label": part["label"],
            "kind": kind,
            "max_points": pts,
            "earned": e_val,
            "status": status,
            "reason": reason,
            "evidence": evidence[:5],
            "need_human": need_human,
        }

    if kind not in ("manual","ai_only"):
        import independent_scoring
        result = independent_scoring.evaluate(part,blocks,chapter_blocks,chapter_info,ctx,_out)
        if result is not None:
            return result

    if kind == "manual" or kind == "ai_only":
        return _out(0.0, "manual", "该子项配置为人工/AI 核验，未自动计分。", [], need_human=True)

    if kind == "chapter_exists":
        aliases = keywords or ctx.get("chapter_aliases") or []
        info, cblocks = _find_chapter_blocks(blocks, aliases)
        if not info:
            return _out(0.0, "fail", f"未检出独立专章/专节（别名：{'、'.join(aliases[:4])}）。", [])
        text_chars = sum(len(_flat(b.get("text"))) for b in cblocks if b.get("type") == "text")
        ev = [{"page": info["page"], "block_id": info.get("block_id"), "quote": info["title"]}]
        if text_chars <= len(_flat(info["title"])) and not any(b.get("type") == "table" for b in cblocks):
            return _out(pts * 0.5, "partial", f"定位到标题“{info['title']}”（p{info['page']}），但正文偏短（{text_chars}字），仅计一半分。", ev)
        return _out(pts, "pass", f"已设置专章/专节“{info['title']}”（p{info['page']}，约{text_chars}字）。", ev)

    if kind == "chapter_kw":
        profiled = chapter_scoring.profile_result(part.get("evidence_profile"), part, blocks, chapter_blocks, _out, _search_terms,
                                                  report_blocks=ctx.get("scoring_chapter_source", ()))
        if profiled is not None:
            return profiled
        if not chapter_blocks:
            # 专章未命中时，降级检查全文是否散见（最多给一半分，符合规则 triggers 要求）
            hits, ev = _search_terms(blocks, keywords)
            if len(hits) >= min_hits:
                return _out(pts * 0.3, "partial", f"无独立专章，仅在正文散见：{'、'.join(hits[:4])}，酌减计分。", ev)
            return _out(0.0, "fail", f"无独立专章且未检出核心要素（需含：{'、'.join(keywords[:5])}）。", [])
        hits, ev = _search_terms(chapter_blocks, keywords)
        if len(hits) >= min_hits:
            # 区分“专节系统交代”与“仅顺带提及”：查专章内是否有该要素的独立小节标题或含具体数据/多句论述
            substantive_hits = 0
            for b in chapter_blocks:
                if b.get("type") != "text" or ve.policy(b):
                    continue
                fl = _flat(b.get("text"))
                if any(_flat(k) in fl for k in hits):
                    # 带独立节号/小标题或段落>=80字且含数字/流程词
                    if re.search(r"(?:^[（(][一二三四五六七八九十\d]+[)）]|^\d+\.\d+|^[一二三四五六七八九十]+[、.．])", (b.get("text") or "").strip()):
                        substantive_hits += 2
                    elif len(fl) >= 80:
                        substantive_hits += 1
            ratio = min(1.0, len(hits) / max(1, min_hits))
            if required_phrases:
                req_hits, req_ev = _search_terms(chapter_blocks, required_phrases)
                if not req_hits:
                    return _out(pts * 0.5, "partial", f"专章内命中{'、'.join(hits[:3])}，但缺少关键细化表述（{'、'.join(required_phrases[:3])}）。", ev)
                ev = (ev + req_ev)[:5]
            if substantive_hits < 2:
                return _out(pts * 0.5, "partial", f"专章内仅简要提及{'、'.join(hits[:3])}，未单设专节或未系统展开。", ev)
            return _out(pts * ratio, "pass", f"专章内已系统交代：{'、'.join(hits[:4])}。", ev)
        if hits:
            frac = len(hits) / max(1, min_hits)
            return _out(pts * frac * 0.7, "partial", f"专章内仅部分提及（{'、'.join(hits)}），要素不够系统。", ev)
        # 专章里没写，但在其他章节写了 → 扣分并提示散落
        other_hits, other_ev = _search_terms(blocks, keywords)
        if other_hits:
            return _out(pts * 0.25, "partial", f"该专章内未系统交代，仅散见于其他章节（{'、'.join(other_hits[:3])}，p{other_ev[0]['page']}）。", other_ev)
        return _out(0.0, "fail", f"专章内未交代该要素（需含：{'、'.join(keywords[:4])}）。", [])

    if kind == "volume_kw":
        if scope == "approval":
            import v3_depth
            if "verified_approval_blocks" not in ctx:
                ctx["verified_approval_blocks"] = v3_depth.verified_approval_blocks(blocks, vols)
            scoped, front_scans = ctx["verified_approval_blocks"], False
            if not scoped:
                return _out(None, "manual", "未能定位归属于本项目的批复正文，请核对文号、项目名称及原页后定分；报告中的同名要素不能替代批复。", [], True)
        else:
            scoped, front_scans = _select_scope_blocks(blocks, scope, vols, chapter_blocks)
        hits, ev = _search_terms(scoped, keywords)
        req_hits, req_ev = _search_terms(scoped, required_phrases) if required_phrases else ([], [])
        if not hits and front_scans:
            scan_pgs = _scan_pages_in_range(blocks, 30)
            return _out(
                0.0,
                "manual",
                f"前30页含{len(scan_pgs)}页扫描件（p{scan_pgs[0]}—p{scan_pgs[-1]}）且当前环境未完成OCR，暂未读出{part['label']}文字层，待OCR或人工核原件。",
                [],
                need_human=True,
            )
        if len(hits) >= min_hits:
            if required_phrases and not req_hits:
                return _out(pts * 0.6, "partial", f"已定位相关文件（{'、'.join(hits[:3])}），但缺少必备表述（{'、'.join(required_phrases[:3])}）。", ev)
            return _out(pts, "pass", f"已核出{'、'.join((hits + req_hits)[:4])}。", (ev + req_ev)[:5])
        if hits:
            return _out(pts * 0.5, "partial", f"仅部分满足（命中{'、'.join(hits[:3])}），请核对完整表述。", ev)
        return _out(0.0, "fail", f"在对应要件范围未检出{part['label']}（{'、'.join(keywords[:4])}）。", [])

    if part['id']=='S6-4':
        import table_score_checks
        reason, evidence = table_score_checks.project_labor_ratio(blocks,ctx.get('table_report'),vols)
        return _out(0,'advisory',reason,evidence)

    if kind == "scope_kw":
        scoped, front_scans = _select_scope_blocks(blocks, scope, vols, chapter_blocks)
        uncertain = []
        hits, ev = _search_terms(scoped, keywords, uncertain=uncertain)
        req_hits, req_ev = _search_terms(scoped, required_phrases, uncertain=uncertain) if required_phrases else ([], [])
        pen_hits, pen_ev = _search_terms(scoped, penalty_keywords) if penalty_keywords else ([], [])
        if uncertain and (len(hits)<min_hits or (required_phrases and not req_hits)):
            return {**_out(0, "manual", "相关表述含否定或尚未确定，不能据此认定已落实，须核对原文。", uncertain+ev, True), "earned":None}
        if not hits and front_scans and scope != "full":
            return _out(0.0, "manual", f"对应要件区含未OCR扫描件，暂无法自动确认{part['label']}。", [], need_human=True)
        if len(hits) >= min_hits:
            earned = pts
            notes = [f"已检出{'、'.join(hits[:4])}"]
            if required_phrases and not req_hits:
                earned = min(earned, pts * 0.6)
                notes.append(f"缺少明确表述（{'、'.join(required_phrases[:3])}）")
            if pen_hits:
                ded = penalty_pts if penalty_pts > 0 else pts * 0.35
                earned = max(0.0, earned - ded)
                notes.append(f"存在扣分风险表述（{'、'.join(pen_hits[:3])}，p{pen_ev[0]['page']}）")
                ev = (ev + pen_ev)[:5]
            st = "pass" if earned >= pts - 1e-6 else "partial"
            return _out(earned, st, "；".join(notes) + "。", (ev + req_ev)[:5])
        if hits:
            return _out(pts * (len(hits) / max(1, min_hits)) * 0.6, "partial", f"仅检出部分要素（{'、'.join(hits[:3])}），需补充完善。", ev)
        return _out(0.0, "fail", f"未检出{part['label']}核心内容（{'、'.join(keywords[:4])}）。", [])

    if kind == "table_labor_machine":
        if part["id"]=="S6-1":
            import table_score_checks as checks
            labor, machine, _, _ = checks.work_quantity(ctx.get("table_report"), vols)
            if not labor and not machine:
                return _out(0,"fail","未定位实填的人工或机械工程量／费用行。",[])
            names = "、".join(n for n,found in (("人工",labor),("机械",machine)) if found)
            compatible = {r["quantity_scope"] for r in labor} & {r["quantity_scope"] for r in machine}
            both = bool(compatible)
            if both:
                labor = [r for r in labor if r["quantity_scope"] in compatible]
                machine = [r for r in machine if r["quantity_scope"] in compatible]
            return _out(pts if both else pts/2,"pass" if both else "partial",
                        "工程量或费用表已定位"+names+"实填数值。"+("" if both else
                        "未定位同阶段的两类实填数值。" if labor and machine else "另一类实填数值未定位。"),labor[:2]+machine[:2])
        # 修复 S6 核心 bug：同时检查表头列名与表体工序行（如“人工挖土方”“人工回填”“机械”）
        labor_hits = []
        machine_hits = []
        for b, hdr, cells in _table_rows_text(blocks):
            hdr_flat = _flat("".join(hdr))
            if "人工" in hdr_flat or "劳务" in hdr_flat:
                labor_hits.append({"page": b.get("page_pdf"), "quote": "表头：" + " | ".join(hdr[:6])})
            if "机械" in hdr_flat:
                machine_hits.append({"page": b.get("page_pdf"), "quote": "表头：" + " | ".join(hdr[:6])})
            for row in cells[1:]:
                rtxt = " | ".join(str(c or "").strip() for c in row if str(c or "").strip())
                rflat = _flat(rtxt)
                if re.search(r"人工(?:挖|填|回填|清理|砌|拌|搬运|装卸|运|整形|修筑|夯实|开挖|铺|浇筑|养护|费|工)|劳务工程量|人工工程", rflat):
                    if len(labor_hits) < 6:
                        labor_hits.append({"page": b.get("page_pdf"), "quote": rtxt[:100]})
                if re.search(r"机械(?:挖|填|拌|运|碾压|推土|平整|装|砌|振捣|费|台班|施工)|挖掘机|装载机|压路机|推土机|自卸汽车|搅拌机", rflat):
                    if len(machine_hits) < 6:
                        machine_hits.append({"page": b.get("page_pdf"), "quote": rtxt[:100]})
        if labor_hits and machine_hits:
            return _out(pts, "pass", f"工程量表已分列人工工序（{len(labor_hits)}处）与机械工序（{len(machine_hits)}处）。", (labor_hits[:2] + machine_hits[:2]))
        if labor_hits:
            return _out(pts * 0.6, "partial", "工程量表检出人工工序，但未明确分列机械工程量或机械费用。", labor_hits[:3])
        return _out(0.0, "fail", "未在工程量表表头或工序行中检出人工/机械分列。", [])

    if kind == "table_labor_detail":
        if part["id"]=="S6-2":
            import table_score_checks as checks
            _, _, passed, missing = checks.work_quantity(ctx.get("table_report"))
            if not passed:
                return _out(0,"fail","未定位同一人工工序行里齐全的单位、数量、单价和金额。",missing[:3])
            p = pts*len(passed)/(len(passed)+len(missing))
            return _out(p,"partial" if missing else "pass",
                        f"{len(passed)}条人工工序量价金额齐全"+(f"，{len(missing)}条缺值或合并口径未明确。" if missing else "。"),
                        missing[:3]+passed[:2])
        # 检查含人工工序的表格是否具备 单位/数量/单价/金额（或合价）
        ev = []
        for b, hdr, cells in _table_rows_text(blocks):
            hdr_flat = _flat(" ".join(hdr + [" ".join(str(x or "") for x in r) for r in cells[:2]]))
            has_cols = sum(1 for k in ("单位", "数量", "单价", "金额", "合价", "工程量") if k in hdr_flat) >= 3
            if not has_cols:
                continue
            body_flat = _flat(" ".join(str(c or "") for r in cells[1:40] for c in r))
            if "人工" in body_flat or "劳务" in body_flat:
                ev.append({"page": b.get("page_pdf"), "quote": "表头：" + " | ".join(hdr[:7])})
                if len(ev) >= 3:
                    break
        if ev:
            return _out(pts, "pass", "人工工序表已列示单位、数量、单价、金额等要素。", ev)
        return _out(0.0, "fail", "未在含人工工序的工程量表中检出完整的数量/单价/金额列。", [])

    if kind == "table_machine_sanity":
        import table_score_checks
        status, reason, ev = table_score_checks.machine_sanity(blocks, ctx.get("table_report"))
        result = _out(pts if status == "pass" else 0, status, reason, ev, status == "manual")
        if status == "manual":
            result["earned"] = None
        return result

    if kind == "table_col":
        if part["id"] in ("S7-1","S7-2"):
            import table_score_checks as checks
            groups = checks.budget_structure(blocks, ctx.get("table_report"), vols)
            if not groups:
                return _out(0,"fail","未定位可核验的投资估算、概算或预算表。",[])
            if part["id"]=="S7-1":
                rows = [r for group in groups for r in group["details"]]
                return _out(pts if rows else 0,"pass" if rows else "fail",
                            f"已定位{len(rows)}条带金额的概算分项。" if rows else "概算仅定位到费用大类或汇总行。",
                            [checks._ref(r,"cost") for r in (rows or [g["witness"] for g in groups])[:3]])
            eligible = [g for g in groups if g["witness"]["columns"]["wage"] is not None]
            if not eligible:
                return _out(0,"fail","投资概算表未定位独立劳务报酬金额列。",[checks._ref(g["witness"],"cost") for g in groups[:2]])
            rows = [r for g in eligible for r in g["filled"]]
            totals = [r for g in eligible for r in g["totals"]]
            good = [g for g in eligible if g["agrees"]]
            counts = sum(len(g["wage_eligible"]) for g in eligible)
            earned = pts/3*(1+(len(rows)/counts if counts else 0)+len(good)/len(groups))
            return _out(earned,"pass" if earned>=pts else "partial",
                        f"概算已单列报酬；适用报酬列的分项中，{len(rows)}/{counts}条有有效值，{len(good)}/{len(groups)}张表分项加总与原表合计一致。",
                        [checks._ref(r,"wage") for r in (totals[:2]+rows[:2] or [eligible[0]["witness"]])])
        hits_ev = []
        for b, hdr, cells in _table_rows_text(blocks):
            hdr_flat = _flat(" ".join(hdr) + " " + " ".join(str(x or "") for r in cells[:3] for x in r))
            if any(_flat(kw) in hdr_flat for kw in keywords):
                hits_ev.append({"page": b.get("page_pdf"), "quote": "表头：" + " | ".join(hdr[:7])})
                if len(hits_ev) >= 3:
                    break
        if hits_ev:
            return _out(pts, "pass", f"已在表格表头/子表头检出“{'/'.join(keywords[:3])}”列。", hits_ev)
        return _out(0.0, "fail", f"未在表格中检出“{'/'.join(keywords[:3])}”列。", [])

    if kind == "table_days_sanity":
        tbl = ctx.get("table_report") or {}
        bad = [f for f in tbl.get("findings", []) if f.get("code") in ("DAYS_PRECISION","DAILY_QUANTITY")]
        if bad:
            ev = [{"page": f.get("page"), "quote": str(f.get("message", ""))[:100]} for f in bad[:3]]
            return _out(pts * 0.5, "partial", f"检出{len(bad)}处工日精度或单日工程量异常线索。", ev)
        if part["id"]=="S7-3" and not any(
                t.get("standard_id") in ("T1","T3","T4") and not t.get("placeholder")
                and any(re.search(r"\d",r["values"].get("days","")) and not r.get("total") and not r.get("placeholder")
                        for r in t.get("rows",[])) for t in tbl.get("tables",[])):
            return _out(0,"fail","未定位可核验的工日明细，暂不能完成工日精度或效率检查。",[])
        return _out(pts, "pass", "未检出明显工日小数位异常。", [])

    if kind == "table_cross_check":
        import table_score_checks
        status, reason, ev, extras = table_score_checks.cross_check(blocks, ctx.get("table_report"), vols)
        result = _out(pts if status == "pass" else 0, status, reason, ev, status == "manual")
        if status == "manual":
            result["earned"] = None
        return {**result, **extras}

    if kind == "wage_rate_check":
        bench = rule_config.cost_benchmarks()
        max_wage = float(bench.get("max_daily_wage_yuan", 250))
        req_docs = bench.get("required_cost_docs") or []
        high_rates = []
        used = 0
        wage_blocks = ctx.get("scoring_chapter_source",blocks) if part["id"]=="S8-3" else blocks
        named_rates = []
        if part["id"] == "S8-3":
            import cost_evidence
            named_rates = cost_evidence.wage_rates(wage_blocks)
            used = len(named_rates)
            high_rates.extend({**row["evidence"],"trade":row["trade"],"value":row["value"]}
                              for row in named_rates if row["value"] > max_wage)
        named_values = {row["value"] for row in named_rates if row["trade"] != "未标明工种"}
        for b in wage_blocks:
            if not ve.document_text(b) and b.get("type")!="table":
                continue
            raw = ve.text(b)
            flat = _flat(raw)
            for m in re.finditer(r"(\d{2,4}(?:\.\d+)?)\s*元\s*[/／]\s*(?:工日|人[·•]?日|天)", flat):
                val = float(m.group(1))
                used += 1
                if val > max_wage and val not in named_values:
                    high_rates.append({**ve.ref(b,flat[max(0, m.start()-18):m.end()+18]),"value":val})
        if part.get("advisory_only"):
            exceeding = {(row.get("trade") or "未标明工种", row["value"]): row for row in reversed(high_rates)}
            values = "、".join(f"{trade}{value:g}元/工日" for trade, value in exceeding)
            note = (f"劳务报酬偏高：{values}，高于{max_wage:g}元/工日提示值，建议与当地同工种标准比对。"
                    if exceeding else f"已定位工日标准，未发现高于{max_wage:g}元/工日的记录。"
                    if used else "未定位工日报酬标准。")
            return _out(0, "advisory", note, list(exceeding.values()) or [row["evidence"] for row in named_rates])
        if part["id"]=="S8-3" and not used:
            return _out(0,"fail","未定位有效工日报酬标准，本项初评0分。",[])
        doc_hits, doc_ev = _search_terms(blocks, req_docs, exclude_policy=False) if req_docs else (["无需"], [])
        issues = []
        earned = pts
        ev = []
        if high_rates:
            earned -= pts * 0.6
            exceeding = {(x.get("trade") or "未标明工种",x["value"]):x for x in reversed(high_rates)}
            values = "、".join(f"{trade}{val:g}元/工日" for trade,val in
                               sorted(exceeding,key=lambda entry:-entry[1]))
            issues.append(f"超过{max_wage:g}元/工日上限：{values}")
            ev.extend(exceeding.values())
        if req_docs and not doc_hits:
            earned -= pts * 0.4
            issues.append(f"未检出配置的必查计价文件（{' / '.join(req_docs[:2])}）")
        if issues:
            return _out(max(0.0, earned), "partial" if earned > 0 else "fail", "；".join(issues) + "。", ev)
        return _out(pts, "pass", f"工日发放标准未超配置上限（{max_wage:g}元/工日）且计价依据已检出。", doc_ev[:2])

    if kind == "resident_pop_check":
        return labor_survey.population(blocks, part, _out)

    if kind == "dept_stamp_check":
        return labor_survey.stamp(blocks, ctx.get("survey_scan"), _out, folder=ctx.get("survey_folder"), points=pts)

    if kind == "survey_ledger":
        return labor_survey.survey_organization(blocks, part, _out)

    if kind == "focus_group_income":
        # 专家 S4 核心扣分点：是否分重点群体分别说明增收效果（而非仅写总体人均增收 X 万元）
        groups = ["返乡农民工", "脱贫人口", "脱贫户", "监测对象", "监测户", "低收入", "退役军人", "高校毕业生", "残疾人", "失业人员"]
        group_counts = []
        per_group_income = []
        ev = []
        for b in blocks:
            if ve.policy(b) or b.get("type") != "text":
                continue
            raw = b.get("text") or ""
            for clause in re.split(r"[。；;\n]", raw):
                fl = _flat(clause)
                if not fl:
                    continue
                for g in groups:
                    if re.search(re.escape(g) + r"[^，,。；]{0,10}\d+人", fl) and g not in group_counts:
                        group_counts.append(g)
                    # 同一短句内该群体与“人均增收/增收/年均增收/获得劳务报酬 + 金额”紧密绑定
                    if re.search(re.escape(g) + r"[^，,。；]{0,18}(?:人均增收|人均收入|预计增收|户均增收|增收约?|劳务报酬(?:约|为)?)\d+(?:\.\d+)?\s*(?:万元|元)", fl):
                        if g not in per_group_income:
                            per_group_income.append(g)
                            ev.append({"page": b.get("page_pdf"), "quote": clause.strip()[:120]})
        if len(per_group_income) >= 2:
            return _out(pts, "pass", f"已分重点群体（{'、'.join(per_group_income[:4])}）分别测算并说明增收效果。", ev[:3])
        if len(group_counts) >= 2:
            return _out(pts * 0.3, "partial", f"已列示重点群体人数（{'、'.join(group_counts[:4])}），但未分群体分别说明各重点群体增收效果（仅笼统论述总体人均增收）。", ev[:2])
        return _out(0.0, "fail", "未细分各重点群体务工带动及分类增收效果。", [])

    if kind == "public_notice_check":
        min_days = int(rule_config.threshold("public_notice_min_days", 7))
        hits, ev = _search_terms(blocks, ["公示", "公告"])
        days_found = []
        for b in blocks:
            if ve.policy(b):
                continue
            flat = _flat(ve.text(b))
            for m in re.finditer(r"(?:公示|公告)[^。；\n]{0,30}?(?:不少于|不低于|为期|时间为|期限为)?(\d{1,2})\s*(?:天|日|个工作日)", flat):
                days_found.append((int(m.group(1)), b.get("page_pdf"), m.group(0)))
        detail_hits, _ = _search_terms(blocks, ["公示地点", "村务公开栏", "公示栏", "务工名单", "出勤", "发放明细"])
        if hits and any(d >= min_days for d, _, _ in days_found) and len(detail_hits) >= 2:
            d0 = next((x for x in days_found if x[0] >= min_days))
            return _out(pts, "pass", f"已明确公示内容/地点及时限（{d0[0]}天 ≥ {min_days}天）。", [{"page": d0[1], "quote": d0[2]}] + ev[:1])
        if hits and (days_found or detail_hits):
            return _out(pts * 0.6, "partial", f"已提及公示公告，但公示方式、地点或时限（须≥{min_days}天）不够完整。", ev[:2])
        return _out(0.0, "fail", "未明确务工人员名单、出勤、报酬的公示方式、地点及期限。", [])

    if kind == "v3_consistency_link":
        v3 = ctx.get("v3_result") or {}
        state = v3.get("status")
        checks = [c for c in v3.get("business_checks", []) if c["status"] == ("fail" if state == "fail" else "supported")]
        refs = [e for c in checks for e in c.get("evidence", [])]
        if state == "pass" and refs:
            return _out(pts, "pass", "与V3一致：批复与报告关键数据核对一致。", refs)
        if state == "fail" and refs:
            return _out(0.0, "fail", "与V3联动：" + "；".join(c["title"]+"："+c["reason"] for c in checks), refs)
        return _out(None, "manual", "批复与报告关键数据一致性尚待核实（见V3），该子项暂不计分。", v3.get("evidence", [])[:2], True)

    if kind == "v9_consistency_link":
        v9 = ctx.get("v9_result") or {}
        if v9.get("status") == "fail":
            return _out(0.0, "fail", "承接方式/劳务组织模式前后不一致（见V9）。", v9.get("evidence", [])[:2])
        hits, ev = _search_terms(blocks, keywords or ["竞争性磋商", "竞争性谈判", "招投标", "单一来源", "村民自建"])
        if hits:
            return _out(pts, "pass", f"承接方式明确（{'、'.join(hits[:2])}）且未检出V9冲突。", ev[:2])
        return _out(0.0, "fail", "未明确具体项目承接方式。", [])

    return _out(0.0, "manual", f"未识别的子项判据类型：{kind}。", [], need_human=True)


def _scoring_scan_identities(blocks, vols, candidates):
    from v3_depth import _report_project_names

    volumes = ve.volume_map(vols)
    report_pages = _page_set_for_volume(volumes,"ky_text") or _page_set_for_volume(volumes,"cs_design")
    if not report_pages:
        return candidates
    names = _report_project_names([b for b in blocks if b.get("page_pdf") in report_pages])
    if len(names) != 1:
        return candidates
    name = next(iter(names))
    titles = {}
    for b in candidates:
        if b.get("page_pdf") != b.get("title_page"):
            continue
        head = re.split(r"[：:。；]",_flat(ve.text(b)),maxsplit=1)[0][:220]
        same = name in head
        if b.get("material_kind")=="land" and "自然资源局" in head:
            same |= name.replace("基础设施建设项目","基础设施改造建设项目") in head
        if same:
            titles[b["title_page"],b.get("material_kind")] = True
    return [dict(b,identity="full_name") if (
                titles.get((b.get("title_page"),b.get("material_kind")))
                or (b.get("material_kind") in ("land", "environment", "other")
                    and name in _flat(ve.text(b)))) else b
            for b in candidates]


def evaluate_scoring_item(
    blocks: list[dict],
    item_cfg: dict[str, Any],
    vols: dict[str, Any],
    ctx: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """按 rule_config 中定义的 score_parts 逐子项评估一条打分项（S1-Sn）。"""
    ctx = dict(ctx or {})
    ctx["volumes"] = vols
    rid = item_cfg["id"]
    if rid in ("S12","S13","S14") and ctx.get("scan_candidates"):
        ctx["scan_candidates"] = _scoring_scan_identities(blocks, vols, ctx["scan_candidates"])
    max_points = float(item_cfg.get("points") or 0)
    parts = [p for p in (item_cfg.get("score_parts") or []) if p.get("enabled", True)]
    chapter_aliases = list(dict.fromkeys([*(item_cfg.get("chapter_aliases") or []),
        *(k for p in parts if p.get("kind")=="chapter_exists" for k in (p.get("keywords") or []))]))
    ctx["chapter_aliases"] = chapter_aliases
    chapter_source = blocks
    if rid in ("S2", "S15"):
        ctx["organization_sources"] = [
            (name, [b for b in blocks if b.get("page_pdf") in pages])
            for key, name in (("ky_text", "可研正文"), ("cs_design", "初设正文"))
            if (pages := _page_set_for_volume(ve.volume_map(vols), key))
        ]
    if rid in ("S1","S4","S5","S8","S9","S10","S11"):
        report_pages = _page_set_for_volume(vols,"ky_text")
        if report_pages:
            chapter_source = [b for b in blocks if b.get("page_pdf") in report_pages]
    ctx["scoring_chapter_source"] = chapter_source
    chap_info, chap_blocks = _find_chapter_blocks(chapter_source, chapter_aliases) if chapter_aliases else (None, [])

    # 若用户未配置 score_parts，回退到 keyword_groups 按组比例打分（兼容自定义简化规则）
    if not parts:
        groups = [g for g in (item_cfg.get("keyword_groups") or []) if g.get("script", True)]
        if not groups:
            return {
                "ok": 0, "total": 0, "status": "manual", "score": 0,
                "detail": [], "evidence": [], "sub_results": [],
                "reason": "该规则未配置子评分点或脚本关键词，需人工/AI 评分。",
                "need_human": True,
                "segs": {"data": [], "rules": [item_cfg.get("logic") or ""], "concl": "待人工/AI 评分", "kind": "mid"},
            }
        per_pt = max_points / len(groups)
        parts = [
            {"id": f"{rid}-G{i+1}", "label": g.get("label") or f"要素{i+1}", "points": round(per_pt, 2),
             "kind": "scope_kw", "scope": "full", "keywords": g.get("any") or [], "enabled": True}
            for i, g in enumerate(groups)
        ]

    sub_results = []
    evidence = []
    detail = []
    raw_earned = Decimal(0)
    parts_cap = sum(float(p.get("points") or 0) for p in parts)

    for p in parts:
        import independent_scoring
        sr = independent_scoring.applicability(p,blocks)
        if sr is None and rid == "S14" and p.get("id") == "S14-1":
            import payment_proof
            sr = payment_proof.score({**p,'_require_fund_amount':False}, blocks, vols, ctx)
        if sr is None:
            sr = _eval_part(p, blocks, vols, chap_info, chap_blocks, ctx)
        if rid in ("S3","S4","S5","S6","S7","S8") and sr["earned"] is None:
            sr.update(earned=0.0,status="fail",provisional_score=True)
            sr["reason"] = sr["reason"].replace("本子项待核，不预设分数。","").replace("本子项待定。","")
            sr["reason"] += "未取得可计分依据，初评0分。"
        if rid in ("S12","S13","S14") and sr["earned"] is None:
            if sr["status"] == "not_applicable":
                sr.update(earned=sr["max_points"],need_human=False)
                sr["reason"] += " 本条件未触发，保留本项分值。"
            else:
                sr.update(earned=0.0,status="fail",provisional_score=True)
                sr["reason"] = sr["reason"].replace("请核该文件原件、签章及相应条款后定分。","")
                sr["reason"] = sr["reason"].replace("待核后定分。","")
                sr["reason"] += " 按当前材料计0分，补证或人工确认后可更新。"
        if p['id']=='S14-1':
            sr['display_reason'] = ('已定位本项目简化或合并审批决定。' if sr['status']=='pass' else
                                    '项目明确按常规程序办理。' if sr['status']=='not_applicable' else
                                    '未定位本项目简化或合并审批决定。已定位的单项免办材料见原文。'
                                    if '单项手续' in sr['reason'] else '未定位本项目简化或合并审批决定。')
        sub_results.append(sr)
        raw_earned += Decimal(str(sr["earned"] or 0))
        earned_text = "待定" if sr["earned"] is None else f"{sr['earned']:g}"
        detail.append({
            "id": sr["id"],
            "name": f"{sr['label']}（不计分）：{sr['reason']}" if sr["status"] == "advisory"
                    else f"{sr['label']}（{earned_text}/{sr['max_points']:g}分）：{sr['reason']}",
            "ok": True if sr["status"] == "pass" else (False if sr["status"] == "fail" else None),
            "page": sr["evidence"][0]["page"] if sr["evidence"] else None,
        })
        for e in sr["evidence"]:
            if len(evidence) < 12:
                evidence.append(e)

    # 若子项分值之和与规则满分不同，按规则满分比例归一，确保总分不超过满分
    if parts_cap > 0 and abs(parts_cap - max_points) > 1e-6:
        scaled = raw_earned * Decimal(str(max_points)) / Decimal(str(parts_cap))
    else:
        scaled = raw_earned

    score = max(0, min(max_points, float(scaled)))

    scored = [s for s in sub_results if s["status"] != "advisory"]
    pending_points = sum(s["max_points"] for s in sub_results if s["earned"] is None)
    if pending_points:
        pending_points = round(pending_points * max_points / parts_cap, 2)
        reason = f"有{pending_points:g}分待人工核对依据后评定。"+ " ".join(s["reason"] for s in sub_results if s["earned"] is None)
        return {"ok":sum(s["status"]=="pass" for s in sub_results),"total":len(sub_results),
                "status":"manual", "score":None, "score_pending":True, "known_score":score,
                "pending_points":pending_points, "detail":detail, "evidence":evidence, "sub_results":sub_results,
                "need_human":True,"reason":reason, "segs":{"data":[{"t":d["name"],"p":d["page"]} for d in detail],
                "rules":["待核依据不能当作已落实或缺件，子项不预设分数。"],"concl":"待核后定分","kind":"mid"}}

    all_pass = all(s["status"] in ("pass", "not_applicable") for s in scored)
    all_fail = bool(scored) and all(s["status"] == "fail" for s in scored)
    any_manual = any(s["need_human"] or s["status"] == "manual" for s in sub_results) and rid not in ("S12","S13","S14")

    if all_pass and score >= max_points - 1e-6:
        status = "pass"
    elif all_fail and score == 0:
        status = "fail"
    elif any_manual and score == 0:
        status = "manual"
    else:
        status = "partial" if score < max_points else "pass"

    deductions = [f"{s['label']}({s['earned']:g}/{s['max_points']:g}分)：{s['reason']}" for s in sub_results if s["earned"] < s["max_points"] - 1e-6]
    if deductions:
        reason = f"得分 {score}/{max_points:g}。" + " ".join(deductions[:4])
    else:
        reason = f"全部 {len(scored)} 项评分细则均满足（{score}/{max_points:g}分）。"

    segs = {
        "data": [{"t": d["name"], "p": d["page"], **({"miss": True} if d["ok"] is False else {})} for d in detail],
        "rules": [f"子项加权计分（共 {len(scored)} 项，满分 {max_points:g} 分）"],
        "concl": f"{'通过' if status == 'pass' else '部分符合' if status == 'partial' else '待核' if status == 'manual' else '不通过'}（{score}/{max_points:g}分）",
        "kind": "ok" if status == "pass" else ("bad" if status == "fail" else "mid"),
    }
    return {
        "ok": sum(1 for s in sub_results if s["status"] == "pass"),
        "total": len(scored),
        "status": status,
        "score": score,
        "raw_score": float(scaled if rid in ("S12","S13","S14") else round(scaled, 2)),
        "detail": detail,
        "evidence": evidence,
        "sub_results": sub_results,
        "reason": reason,
        "need_human": any_manual,
        "segs": segs,
    }


def evaluate_custom_veto_item(blocks: list[dict], item_cfg: dict[str, Any], vols: dict[str, Any]) -> dict[str, Any]:
    """支持用户在规则页新增 V11+ 自定义否决项时的通用安全执行器。"""
    groups = [g for g in (item_cfg.get("keyword_groups") or []) if g.get("script", True)]
    if not groups:
        return {
            "ok": 0, "total": 0, "status": "manual", "score": 0,
            "detail": [], "evidence": [], "need_human": True,
            "reason": "自定义否决项未配置脚本关键词组，需 AI/人工核验。",
            "segs": {"data": [], "rules": [item_cfg.get("logic") or ""], "concl": "待人工核验", "kind": "mid"},
        }
    detail, ev = [], []
    hit_groups = 0
    for g in groups:
        hits, g_ev = _search_terms(blocks, g.get("any") or [])
        if hits:
            hit_groups += 1
            ev.extend(g_ev[:2])
        detail.append({
            "name": f"{g.get('label', '关键词组')}：{'命中 ' + '、'.join(hits[:3]) if hits else '未检出'}",
            "ok": bool(hits),
            "page": g_ev[0]["page"] if g_ev else None,
        })
    fail_mode = item_cfg.get("fail_mode") or "manual"
    if hit_groups == len(groups):
        status = "pass"
        reason = f"全部 {len(groups)} 组要件线索已检出，仍建议核对原文。"
    elif hit_groups == 0 and fail_mode == "fail":
        status = "fail"
        reason = f"全部 {len(groups)} 组要件线索均未检出，触发否决候选。"
    else:
        status = "manual"
        reason = f"命中 {hit_groups}/{len(groups)} 组线索，转人工/AI 复核。"
    return {
        "ok": hit_groups, "total": len(groups), "status": status, "score": 0,
        "detail": detail, "evidence": ev[:6], "need_human": status != "pass",
        "reason": reason,
        "segs": {"data": [{"t": d["name"], "p": d["page"]} for d in detail], "rules": [item_cfg.get("logic") or ""], "concl": status, "kind": "ok" if status == "pass" else ("bad" if status == "fail" else "mid")},
    }
