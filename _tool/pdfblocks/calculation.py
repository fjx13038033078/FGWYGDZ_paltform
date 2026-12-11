"""测算过程依据与独立复算。

输出不是一个“命中/未命中”，而是一条可追溯记录：输入、单位、原文页码、
公式、复算值、申报值、偏差和依据词。该模块不替代专家判断。
"""
from __future__ import annotations

import math
import re
from typing import Any

import rule_config

NUM = r"([0-9][0-9,]*\.?[0-9]*)"


def _number(value: str | float | int | None) -> float | None:
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _close(actual: float, expected: float, tolerance_percent: float) -> tuple[bool, float]:
    if expected == 0:
        deviation = 0.0 if actual == 0 else math.inf
    else:
        deviation = (actual - expected) / abs(expected) * 100
    return abs(deviation) <= tolerance_percent, deviation


def _fact_value(facts: dict[str, Any], key: str) -> tuple[float | None, dict[str, Any] | None]:
    raw = facts.get(key)
    if isinstance(raw, list):
        raw = raw[0] if raw else None
    if not isinstance(raw, dict):
        return None, None
    return _number(raw.get("value")), raw


def _source_rows(blocks: list[dict[str, Any]], tables: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    rows = []
    for block in blocks:
        if block.get("type") != "text":
            continue
        text = re.sub(r"\s+", "", block.get("text") or "")
        if text:
            rows.append({"page": block.get("page_pdf"), "quote": text[:500], "source": "正文"})
    for table in tables or []:
        for row in table.get("rows") or []:
            text = "|".join(str(x or "") for x in row.get("cells") or [])
            text = re.sub(r"\s+", "", text)
            if text:
                rows.append({"page": table.get("page"), "quote": text[:500], "source": "表格"})
    return rows


def _trace(
    code: str,
    label: str,
    formula: str,
    inputs: list[dict[str, Any]],
    calculated: float | None,
    calculated_unit: str,
    evidence: list[dict[str, Any]],
    declared: float | None = None,
    declared_unit: str | None = None,
    tolerance_percent: float | None = None,
    basis_hits: list[str] | None = None,
) -> dict[str, Any]:
    missing = [x["name"] for x in inputs if x.get("value") is None]
    status = "incomplete" if missing or calculated is None else "calculated"
    deviation = None
    if status != "incomplete" and declared is not None and tolerance_percent is not None:
        ok, deviation = _close(calculated, declared, tolerance_percent)
        status = "pass" if ok else "fail"
    return {
        "code": code,
        "label": label,
        "formula": formula,
        "inputs": inputs,
        "calculated": calculated,
        "calculated_unit": calculated_unit,
        "declared": declared,
        "declared_unit": declared_unit or calculated_unit,
        "deviation_percent": deviation,
        "tolerance_percent": tolerance_percent,
        "status": status,
        "missing_inputs": missing,
        "basis_hits": basis_hits or [],
        "evidence": evidence,
    }


def _standard_traces(facts: dict[str, Any]) -> list[dict[str, Any]]:
    tolerance = rule_config.threshold("calculation_deviation_percent", 5)
    central, cen_ev = _fact_value(facts, "central")
    wage, wage_ev = _fact_value(facts, "wage")
    build, build_ev = _fact_value(facts, "build")
    total, total_ev = _fact_value(facts, "total")
    other, other_ev = _fact_value(facts, "other")
    reserve, reserve_ev = _fact_value(facts, "reserve")
    traces = []
    traces.append(_trace(
        "RATIO_WAGE_CENTRAL", "劳务报酬占中央资金比例", "R / X × 100%",
        [{"name": "劳务报酬R", "value": wage, "unit": "万元"},
         {"name": "中央资金X", "value": central, "unit": "万元"}],
        wage / central * 100 if wage is not None and central not in (None, 0) else None,
        "%", [x for x in (wage_ev, cen_ev) if x], tolerance_percent=None,
    ))
    traces.append(_trace(
        "RATIO_CENTRAL_BUILD", "中央资金占建安工程费比例", "X / C × 100%",
        [{"name": "中央资金X", "value": central, "unit": "万元"},
         {"name": "建安工程费C", "value": build, "unit": "万元"}],
        central / build * 100 if central is not None and build not in (None, 0) else None,
        "%", [x for x in (cen_ev, build_ev) if x], tolerance_percent=None,
    ))
    left = total - central if total is not None and central is not None else None
    right = other + reserve if other is not None and reserve is not None else None
    traces.append(_trace(
        "FRONT_COST", "前期费用资金覆盖", "T - X > O + P",
        [{"name": "总投资T", "value": total, "unit": "万元"},
         {"name": "中央资金X", "value": central, "unit": "万元"},
         {"name": "工程建设其他费O", "value": other, "unit": "万元"},
         {"name": "预备费P", "value": reserve, "unit": "万元"}],
        (left - right) if left is not None and right is not None else None,
        "万元差额", [x for x in (total_ev, cen_ev, other_ev, reserve_ev) if x],
    ))
    traces.append(_trace(
        "BUILD_GT_CENTRAL", "建安工程费与中央资金", "C - X > 0",
        [{"name": "建安工程费C", "value": build, "unit": "万元"},
         {"name": "中央资金X", "value": central, "unit": "万元"}],
        build - central if build is not None and central is not None else None,
        "万元差额", [x for x in (build_ev, cen_ev) if x],
    ))
    return traces


def _detail_traces(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    tolerance = rule_config.threshold("calculation_deviation_percent", 5)
    basis_terms = rule_config.load().get("calculation_basis_terms") or []
    traces = []
    seen = set()
    for row in rows:
        text = row["quote"]
        if not any(word in text for word in ("劳务报酬", "务工报酬", "公益岗", "公益性岗位", "分红", "增收")):
            continue
        people_m = re.search(NUM + r"人", text)
        days_m = re.search(NUM + r"(?:个)?工日", text)
        months_m = re.search(NUM + r"个月", text)
        rate_day_m = re.search(NUM + r"元/(?:人[·/]?)?(?:工日|日)", text)
        rate_month_m = re.search(NUM + r"元/(?:人[·/]?)?月", text)
        declared_candidates = list(re.finditer(NUM + r"万元", text))
        if not people_m or not declared_candidates or not (days_m or months_m) or not (rate_day_m or rate_month_m):
            continue
        people = _number(people_m.group(1))
        period_m = days_m or months_m
        period = _number(period_m.group(1))
        rate_m = rate_day_m or rate_month_m
        rate = _number(rate_m.group(1))
        declared = _number(declared_candidates[-1].group(1))
        calculated = people * period * rate / 10000 if None not in (people, period, rate) else None
        period_unit = "工日" if days_m else "月"
        rate_unit = "元/工日" if rate_day_m else "元/人·月"
        signature = (row.get("page"), people, period, rate, declared)
        if signature in seen:
            continue
        seen.add(signature)
        hits = [term for term in basis_terms if term in text]
        traces.append(_trace(
            "DETAIL_WAGE_%d" % (len(traces) + 1),
            "岗位或群体劳务报酬复算", "人数 × 期限 × 标准 ÷ 10000",
            [{"name": "人数", "value": people, "unit": "人"},
             {"name": "期限", "value": period, "unit": period_unit},
             {"name": "标准", "value": rate, "unit": rate_unit}],
            calculated, "万元", [row], declared, "万元", tolerance, hits,
        ))
    return traces


def analyze(
    blocks: list[dict[str, Any]],
    facts: dict[str, Any],
    tables: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    rows = _source_rows(blocks, tables)
    detail = _detail_traces(rows)
    traces = _standard_traces(facts) + detail
    return {
        "rule_version": rule_config.load().get("rule_version"),
        "tolerance_percent": rule_config.threshold("calculation_deviation_percent", 5),
        "traces": traces,
        "detail_count": len(detail),
        "detail_pass": sum(1 for x in detail if x["status"] == "pass"),
        "detail_fail": sum(1 for x in detail if x["status"] == "fail"),
        "detail_without_basis": sum(1 for x in detail if not x["basis_hits"]),
    }
