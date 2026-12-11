"""可热更新的提前批评审规则配置。

规则维护人员只需要修改 rules/review_rules.json，或使用网页规则编辑器。
保存采用同目录临时文件替换，并保留一个 .bak 备份。
支持线程局部沙盒覆写（override），供“修改前/修改后一键试跑对比”使用而不影响正式配置。
"""
from __future__ import annotations

import contextlib
import copy
import json
import os
import re
import shutil
import threading
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "rules", "review_rules.json")
_CACHE: dict[str, Any] | None = None
_MTIME: float | None = None
_LOCAL = threading.local()

VALID_PART_KINDS = {
    "chapter_exists",
    "chapter_kw",
    "scope_kw",
    "volume_kw",
    "table_labor_machine",
    "table_labor_detail",
    "table_machine_sanity",
    "table_col",
    "table_days_sanity",
    "table_cross_check",
    "wage_rate_check",
    "focus_group_income",
    "resident_pop_check",
    "dept_stamp_check",
    "survey_ledger",
    "public_notice_check",
    "v3_consistency_link",
    "v9_consistency_link",
    "manual",
    "ai_only",
}

DEFAULT_COST_BENCHMARKS = {
    "required_cost_docs": ["晋建科字[2025]154号", "晋建科字〔2025〕154号"],
    "max_daily_wage_yuan": 250,
    "unit_cost_caps": [
        {
            "name": "土地整理",
            "project_keywords": ["土地整理", "基本农田", "高标准农田", "平整土地"],
            "max_wan_per_unit": 0.2,
            "unit": "亩",
            "note": "土地整理亩均造价参考上限 0.2 万元/亩",
        }
    ],
}

DEFAULT_SCORING_OPTIONS = {
    "s3_skip_deduction_on_v5_conflict": False,
    "allow_ai_sub_scoring": True,
    "ai_max_chars": 120000,
    "ai_full_chapter": True,
    "ai_full_tables": True,
}


class RuleConfigError(ValueError):
    pass


def _text_list(value: Any, field: str, allow_empty: bool = False) -> list[str]:
    if value is None and allow_empty:
        return []
    if not isinstance(value, list):
        raise RuleConfigError(f"{field} 必须是字符串数组")
    out = []
    for item in value:
        if not isinstance(item, str):
            raise RuleConfigError(f"{field} 只能包含字符串")
        item = item.strip()
        if item and item not in out:
            out.append(item)
    if not allow_empty and not out:
        raise RuleConfigError(f"{field} 不能为空")
    return out


def _validate_score_part(rid: str, index: int, part: Any) -> dict[str, Any]:
    if not isinstance(part, dict) or not str(part.get("label", "")).strip():
        raise RuleConfigError(f"rules.{rid}.score_parts[{index}] 格式错误")
    pts = part.get("points")
    if not isinstance(pts, (int, float)) or isinstance(pts, bool) or pts < 0:
        raise RuleConfigError(f"rules.{rid}.score_parts[{index}].points 必须是非负数字")
    out = dict(part)
    out["id"] = str(part.get("id") or f"{rid}-{index + 1}").strip()
    out["label"] = str(part["label"]).strip()
    out["points"] = int(pts) if float(pts).is_integer() else round(float(pts), 2)
    out["enabled"] = bool(part.get("enabled", True))
    kind = str(part.get("kind") or "scope_kw").strip()
    if kind not in VALID_PART_KINDS:
        kind = "scope_kw"
    out["kind"] = kind
    if "evidence_profile" in part and part["evidence_profile"] not in (
            "", "job_demand", "org_model", "staff_assignment", "worker_safety", "payee", "pay_supervision"):
        raise RuleConfigError(f"rules.{rid}.score_parts[{index}].evidence_profile 不是可用的事实核查方式")
    out["scope"] = str(part.get("scope") or "full").strip()
    out["keywords"] = _text_list(part.get("keywords", []), f"rules.{rid}.score_parts[{index}].keywords", allow_empty=True)
    out["required_phrases"] = _text_list(
        part.get("required_phrases", []), f"rules.{rid}.score_parts[{index}].required_phrases", allow_empty=True
    )
    out["penalty_keywords"] = _text_list(
        part.get("penalty_keywords", []), f"rules.{rid}.score_parts[{index}].penalty_keywords", allow_empty=True
    )
    if "min_hits" in part and part["min_hits"] is not None:
        mh = part["min_hits"]
        if not isinstance(mh, int) or isinstance(mh, bool) or mh < 1:
            raise RuleConfigError(f"rules.{rid}.score_parts[{index}].min_hits 必须是正整数")
        out["min_hits"] = mh
    if "penalty_points" in part and part["penalty_points"] is not None:
        pp = part["penalty_points"]
        if not isinstance(pp, (int, float)) or isinstance(pp, bool) or pp < 0:
            raise RuleConfigError(f"rules.{rid}.score_parts[{index}].penalty_points 必须是非负数字")
        out["penalty_points"] = float(pp)
    if "ai_prompt" in part and part["ai_prompt"] is not None:
        out["ai_prompt"] = str(part["ai_prompt"]).strip()
    return out


def validate(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise RuleConfigError("规则配置必须是 JSON 对象")
    if data.get("schema_version") != 1:
        raise RuleConfigError("仅支持 schema_version=1")
    ai = data.setdefault("ai", {})
    if not isinstance(ai, dict):
        raise RuleConfigError("ai 必须是对象")
    ai.setdefault("provider", "DeepSeek")
    ai.setdefault("api_url", "https://api.deepseek.com/chat/completions")
    ai.setdefault("model", "deepseek-chat")
    for key in ("provider", "api_url", "model"):
        if not isinstance(ai.get(key), str) or not ai[key].strip():
            raise RuleConfigError(f"ai.{key} 不能为空")
    thresholds = data.get("thresholds")
    if not isinstance(thresholds, dict):
        raise RuleConfigError("thresholds 必须是对象")
    for name, value in thresholds.items():
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise RuleConfigError(f"阈值 {name} 必须是数字")
    aliases = data.get("field_aliases")
    if not isinstance(aliases, dict):
        raise RuleConfigError("field_aliases 必须是对象")
    for key, values in list(aliases.items()):
        aliases[key] = _text_list(values, f"field_aliases.{key}")
    data["negative_context"] = _text_list(data.get("negative_context", []), "negative_context")
    data["calculation_basis_terms"] = _text_list(
        data.get("calculation_basis_terms", []), "calculation_basis_terms"
    )

    # 造价基准配置（V7/S8 可编辑）
    bench = data.get("cost_benchmarks")
    if bench is None:
        bench = copy.deepcopy(DEFAULT_COST_BENCHMARKS)
    if not isinstance(bench, dict):
        raise RuleConfigError("cost_benchmarks 必须是对象")
    bench["required_cost_docs"] = _text_list(
        bench.get("required_cost_docs", DEFAULT_COST_BENCHMARKS["required_cost_docs"]),
        "cost_benchmarks.required_cost_docs",
        allow_empty=True,
    )
    max_wage = bench.get("max_daily_wage_yuan", DEFAULT_COST_BENCHMARKS["max_daily_wage_yuan"])
    if not isinstance(max_wage, (int, float)) or isinstance(max_wage, bool) or max_wage <= 0:
        raise RuleConfigError("cost_benchmarks.max_daily_wage_yuan 必须是正数")
    bench["max_daily_wage_yuan"] = float(max_wage)
    caps = bench.get("unit_cost_caps", DEFAULT_COST_BENCHMARKS["unit_cost_caps"])
    if not isinstance(caps, list):
        raise RuleConfigError("cost_benchmarks.unit_cost_caps 必须是数组")
    valid_caps = []
    for idx, cap in enumerate(caps):
        if not isinstance(cap, dict) or not str(cap.get("name", "")).strip():
            raise RuleConfigError(f"cost_benchmarks.unit_cost_caps[{idx}] 格式错误")
        mv = cap.get("max_wan_per_unit")
        if not isinstance(mv, (int, float)) or isinstance(mv, bool) or mv <= 0:
            raise RuleConfigError(f"cost_benchmarks.unit_cost_caps[{idx}].max_wan_per_unit 必须是正数")
        valid_caps.append({
            "name": str(cap["name"]).strip(),
            "project_keywords": _text_list(cap.get("project_keywords", []), f"unit_cost_caps[{idx}].project_keywords", allow_empty=True),
            "max_wan_per_unit": float(mv),
            "unit": str(cap.get("unit") or "亩").strip(),
            "note": str(cap.get("note") or "").strip(),
        })
    bench["unit_cost_caps"] = valid_caps
    data["cost_benchmarks"] = bench

    # 评分与 AI 全量复核策略选项
    opts = data.get("scoring_options")
    if opts is None:
        opts = {}
    if not isinstance(opts, dict):
        raise RuleConfigError("scoring_options 必须是对象")
    merged_opts = copy.deepcopy(DEFAULT_SCORING_OPTIONS)
    merged_opts.update(opts)
    merged_opts.pop("round_item_scores", None)
    for bkey in ("s3_skip_deduction_on_v5_conflict", "allow_ai_sub_scoring", "ai_full_chapter", "ai_full_tables"):
        merged_opts[bkey] = bool(merged_opts.get(bkey))
    ai_max = merged_opts.get("ai_max_chars", 120000)
    if not isinstance(ai_max, (int, float)) or isinstance(ai_max, bool) or ai_max < 4000:
        raise RuleConfigError("scoring_options.ai_max_chars 必须是 >=4000 的数字")
    merged_opts["ai_max_chars"] = int(ai_max)
    data["scoring_options"] = merged_opts

    rules = data.get("rules")
    if not isinstance(rules, dict) or not rules:
        raise RuleConfigError("rules 不能为空")
    if set(rules) != {f"V{i}" for i in range(1, 11)}:
        raise RuleConfigError("基层自查版只接受 V1–V10，且须保留全部十项配置")
    for rid, rule in rules.items():
        if not re.fullmatch(r"[VS]\d+", rid):
            raise RuleConfigError(f"非法规则编号：{rid}")
        if not isinstance(rule, dict):
            raise RuleConfigError(f"规则 {rid} 必须是对象")
        rule["enabled"] = bool(rule.get("enabled", True))
        rule["ai_enabled"] = bool(rule.get("ai_enabled", True))
        if "category" not in rule or not rule["category"]:
            rule["category"] = "否决" if rid.startswith("V") else "打分"
        if rule["category"] != "否决" or rule.get("points", 0) or rule.get("score_parts"):
            raise RuleConfigError(f"{rid} 只能配置为一票否决项")
        if "points" in rule and rule["points"] is not None:
            pts = rule["points"]
            if not isinstance(pts, (int, float)) or isinstance(pts, bool) or pts < 0:
                raise RuleConfigError(f"rules.{rid}.points 必须是非负数字")
            rule["points"] = int(pts) if float(pts).is_integer() else round(float(pts), 2)
        else:
            rule["points"] = 0
        if "ai_prompt" in rule and rule["ai_prompt"] is not None:
            rule["ai_prompt"] = str(rule["ai_prompt"]).strip()
        if "drawing_terms" in rule:
            rule["drawing_terms"] = _text_list(
                rule["drawing_terms"], f"rules.{rid}.drawing_terms", allow_empty=True
            )
        if "chapter_aliases" in rule:
            rule["chapter_aliases"] = _text_list(
                rule["chapter_aliases"], f"rules.{rid}.chapter_aliases", allow_empty=True
            )
        if "keyword_groups" in rule:
            groups = rule["keyword_groups"]
            if not isinstance(groups, list):
                raise RuleConfigError(f"rules.{rid}.keyword_groups 必须是数组")
            if not groups and not rule.get("score_parts") and not rule.get("chapter_aliases"):
                raise RuleConfigError(f"rules.{rid}.keyword_groups 不能为空")
            for index, group in enumerate(groups):
                if not isinstance(group, dict):
                    raise RuleConfigError(f"rules.{rid}.keyword_groups[{index}] 必须是对象")
                if not isinstance(group.get("label"), str) or not group["label"].strip():
                    raise RuleConfigError(f"rules.{rid}.keyword_groups[{index}].label 不能为空")
                group["any"] = _text_list(group.get("any", []), f"rules.{rid}.keyword_groups[{index}].any")
                group["script"] = bool(group.get("script", True))
                group["ai"] = bool(group.get("ai", True))
                if "example" in group and not isinstance(group["example"], str):
                    raise RuleConfigError(f"rules.{rid}.keyword_groups[{index}].example 必须是文本")
        if "score_parts" in rule:
            if not isinstance(rule["score_parts"], list):
                raise RuleConfigError(f"rules.{rid}.score_parts 必须是数组")
            rule["score_parts"] = [
                _validate_score_part(rid, index, part)
                for index, part in enumerate(rule["score_parts"])
            ]
        if "attachment_conditions" in rule and rule["attachment_conditions"] is not None:
            cond = rule["attachment_conditions"]
            if not isinstance(cond, dict):
                raise RuleConfigError(f"rules.{rid}.attachment_conditions 必须是对象")
            for num_k in ("bridge_width_gt_m", "road_width_gt_m", "slope_height_gt_m", "pipe_diameter_gt_mm", "ditch_width_gte_m", "ditch_depth_gte_m"):
                if num_k in cond and cond[num_k] is not None:
                    if not isinstance(cond[num_k], (int, float)) or isinstance(cond[num_k], bool) or cond[num_k] < 0:
                        raise RuleConfigError(f"rules.{rid}.attachment_conditions.{num_k} 必须是非负数字")
            if "batch_required" in cond:
                cond["batch_required"] = _text_list(cond["batch_required"], f"rules.{rid}.attachment_conditions.batch_required", allow_empty=True)
    data["review_profile"] = {"id": "budget-nine-20261203", "title": "基层一票否决自查",
                              "rule_ids": [f"V{i}" for i in range(1, 11)],
                              "display_ids": {k: k for k in rules}}
    return data


@contextlib.contextmanager
def override(draft_config: dict[str, Any]):
    """线程局部临时覆写规则配置，供沙盒试跑对比使用，不落盘不影响其他请求。"""
    checked = validate(copy.deepcopy(draft_config))
    prev = getattr(_LOCAL, "override_cfg", None)
    _LOCAL.override_cfg = checked
    try:
        yield checked
    finally:
        _LOCAL.override_cfg = prev


def load(force: bool = False) -> dict[str, Any]:
    ov = getattr(_LOCAL, "override_cfg", None)
    if ov is not None:
        return copy.deepcopy(ov)
    global _CACHE, _MTIME
    mtime = os.path.getmtime(CONFIG_PATH)
    if force or _CACHE is None or _MTIME != mtime:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            _CACHE = validate(json.load(fh))
        _MTIME = mtime
    return copy.deepcopy(_CACHE)


def save(data: Any) -> dict[str, Any]:
    global _CACHE, _MTIME
    checked = validate(copy.deepcopy(data))
    tmp = CONFIG_PATH + ".tmp"
    backup = CONFIG_PATH + ".bak"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(checked, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    if os.path.exists(CONFIG_PATH):
        shutil.copy2(CONFIG_PATH, backup)
    os.replace(tmp, CONFIG_PATH)
    _CACHE = None
    _MTIME = None
    return load(force=True)


def threshold(name: str, default: float) -> float:
    value = load().get("thresholds", {}).get(name, default)
    return float(value)


def cost_benchmarks() -> dict[str, Any]:
    return load().get("cost_benchmarks", copy.deepcopy(DEFAULT_COST_BENCHMARKS))


def scoring_options() -> dict[str, Any]:
    return load().get("scoring_options", copy.deepcopy(DEFAULT_SCORING_OPTIONS))


def aliases(key: str, fallback: list[str] | None = None) -> list[str]:
    return load().get("field_aliases", {}).get(key) or list(fallback or [])


def alias_pattern(key: str, fallback: list[str] | None = None) -> str:
    values = sorted(aliases(key, fallback), key=len, reverse=True)
    return "(?:" + "|".join(re.escape(x) for x in values) + ")"


def rule(rule_id: str) -> dict[str, Any]:
    return load().get("rules", {}).get(rule_id, {})


def ordered_rule_ids(category: str | None = None, only_enabled: bool = True) -> list[str]:
    cfg = load()
    rules = cfg.get("rules", {})
    display_ids = (cfg.get("review_profile") or {}).get("display_ids", {})
    out = []
    for rid, cfg in rules.items():
        if only_enabled and not cfg.get("enabled", True):
            continue
        cat = cfg.get("category") or ("否决" if rid.startswith("V") else "打分")
        if category and cat != category:
            continue
        out.append(rid)

    def _sort_key(rid: str):
        m = re.fullmatch(r"([VS])(\d+)", display_ids.get(rid,rid))
        return (0 if rid.startswith("V") else 1, int(m.group(2)) if m else 999, rid)

    return sorted(out, key=_sort_key)


def apply_to_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """用外部配置覆盖内置关键词与分值元数据，保留既有非关键词检查。"""
    cfg_all = load()
    for item in items:
        cfg = cfg_all.get("rules", {}).get(item["id"], {})
        for source, target in (("category", "cat"), ("group", "group"), ("title", "title"), ("points", "points")):
            if source in cfg and cfg[source] not in (None, ""):
                item[target] = cfg[source]
        groups = cfg.get("keyword_groups") or []
        if groups:
            if item["id"] == "V10" and len(groups) == 1:
                terms = groups[0].get("any", [])
                groups = [
                    {"label": "特殊报酬触发", "any": [x for x in terms if any(k in x for k in ("公益", "管护岗", "折股", "收益", "分红"))]},
                    {"label": "测算参数", "any": [x for x in terms if any(k in x for k in ("工资", "用工", "劳动力", "报酬"))]},
                    {"label": "测算过程", "any": list(dict.fromkeys([x for x in terms if "测算" in x] + ["测算过程"]))},
                    {"label": "测算依据", "any": list(dict.fromkeys(cfg_all.get("calculation_basis_terms", []) + ["测算依据"]))},
                ]
                groups = [g for g in groups if g["any"]]
            script_groups = [g for g in groups if g.get("script", True)]
            replacement = {
                "kind": "kwset",
                "groups": [g["any"] for g in script_groups],
                "labels": [g["label"] for g in script_groups],
            }
            old = item.get("checks") or []
            item["checks"] = ([replacement] if script_groups else []) + [c for c in old if c.get("kind") != "kwset"]
        chapters = cfg.get("chapter_aliases") or []
        if chapters:
            old = item.get("checks") or []
            item["checks"] = [
                {"kind": "chapter_any", "keywords": chapters, "label": "／".join(chapters)}
                if c.get("kind") == "chapter" else c
                for c in old
            ]
        item["enabled"] = bool(cfg.get("enabled", True))
        item["rule_version"] = cfg_all.get("rule_version")
        item["policy_basis"] = cfg.get("basis", "")
        item["rule_logic"] = cfg.get("logic", "")
        item["review_risks"] = cfg.get("risks", "")
        item["score_parts"] = cfg.get("score_parts", [])
        item["ai_prompt"] = cfg.get("ai_prompt", "")
    return items
