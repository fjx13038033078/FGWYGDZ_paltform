# -*- coding: utf-8 -*-
"""对话式规则修改与自动填表引擎（rule_chat.py）。

支持两种模式无缝协同：
1. 确定性快速解析器：毫秒级响应常见分值、子项细则、阈值、造价红线、启停、关键词与提示词修改（离线/无 Key 也可用）。
2. 已配置大模型智能填表：对复杂自然语言指令调用当前服务端已配置的 AI 接口，生成结构化表单操作 ops 并经 rule_config.validate() 严格校验。
"""
import copy
import json
import re
import unicodedata
from typing import Any, Dict, List, Tuple

import rule_config


THRESHOLD_PATTERNS: List[Tuple[str, str, str]] = [
    (r"(?:中央资金|中央补助|专项资金).{0,6}(?:上限|最高|不超过)", "central_fund_max_wan", "申请中央资金上限（万元）"),
    (r"(?:中央资金|中央补助|专项资金).{0,6}(?:下限|最低|不低于|不少于)", "central_fund_min_wan", "申请中央资金下限（万元）"),
    (r"(?:劳务报酬|务工报酬).{0,8}(?:比例|占比|下限|最低|不低于)", "wage_ratio_min_percent", "劳务报酬占中央资金最低比例（%）"),
    (r"(?:建安|工程费).{0,8}(?:比例|占比|上限|最高|不超过)", "central_to_build_max_percent", "无财评时中央占建安上限（%）"),
    (r"(?:金额|资金).{0,6}(?:容差|差额|误差)", "amount_tolerance_wan", "金额比对允许差额（万元）"),
    (r"(?:测算|计算).{0,6}(?:偏差|误差|容差)", "calculation_deviation_percent", "测算允许偏差（%）"),
    (r"(?:公示).{0,6}(?:天数|期限|最短|不少于)", "public_notice_min_days", "最短公示期限（天）"),
    (r"(?:否定语境|排除窗口).{0,6}(?:窗口|字符|字数)", "negative_context_window_chars", "否定语境检查窗口（字符）"),
]

_RULE_REF = re.compile(r"(?<![a-z0-9-])([sv]\d+)(?:\s*-\s*(\d+))?(?![a-z0-9-])", re.I)
_RULE_AI_PROMPT = re.compile(
    r"(?:修改|设置|更新)?\s*([SV]\d+)\s*(?:的)?\s*AI\s*(?:复核)?提示词(?:改为|设为|更新为|为)?[：:\s]+(.+)$",
    re.I,
)
_HIT_FIELD = r"(?:命中\s*)?关键[词字](?!组)|命中词"
_OTHER_KEYWORD_FIELD = r"关键词组|章(?:节)?别名|必备短语|必备关键词|(?:扣分(?:风险)?|风险|惩罚)(?:关键词|词)|图纸取证关键词"
_APPEND = r"添加|增加|新增|加上|补充|追加|增补|补上|扩充|丰富"
_CONTEXTUAL_APPEND = (
    r"(?:(?:这里|这组|该项|这项)(?:太少了)?[，,]?\s*)?(?:请|帮我)?(?:再|继续|进一步)?"
    r"(?:补充|补词|扩充|丰富)(?:一下|一点|一些|几个)?[。！!]*"
)
_APPEND_TO_FIELD = rf"(?:{_APPEND})\s*(?:{_HIT_FIELD})"
_FIELD_THEN_APPEND = rf"(?:{_HIT_FIELD})\s*(?:请\s*)?(?:{_APPEND})"
_EXPLICIT_TERMS = re.compile(
    rf"(?:{_APPEND_TO_FIELD}|{_FIELD_THEN_APPEND}|(?:{_HIT_FIELD}))\s*[:：]\s*(?P<terms>.*)$"
    rf"|(?:{_APPEND_TO_FIELD}|{_FIELD_THEN_APPEND})[^\S\n]+(?P<bare>.*)$",
    re.S,
)


def _num(val: str) -> float:
    f = float(val)
    return int(f) if f.is_integer() else round(f, 4)


def _rule_refs(text: str) -> set[tuple[str, str]]:
    return {(rid.upper(), f"{rid.upper()}-{part}" if part else "") for rid, part in _RULE_REF.findall(text)}


def _find_part(cfg: dict, rid: str, pid: str) -> tuple[int, dict] | None:
    rule = cfg["rules"].get(rid) or {}
    if rule.get("category", "打分" if rid.startswith("S") else "否决") != "打分":
        return None
    matches = [
        (idx, part) for idx, part in enumerate(rule.get("score_parts") or [])
        if pid and str(part.get("id") or "").strip().upper() == pid
    ]
    return matches[0] if len(matches) == 1 else None


def _keyword_terms(words: Any) -> list[str]:
    if not isinstance(words, list) or not all(isinstance(word, str) for word in words):
        return []
    return list(dict.fromkeys(
        word for raw in words
        if (word := raw.strip(" \t\r\n“”‘’「」『』\"'")) and not re.search(r"[、，,；;。\r\n]", word)
    ))


def _apply_op(cfg: Dict[str, Any], op: Dict[str, Any]) -> Dict[str, Any] | None:
    """将单条结构化表单操作应用到草稿配置，返回变更描述供前端定位与高亮。"""
    action = str(op.get("action") or "").strip()
    rules = cfg.setdefault("rules", {})

    if action == "set_rule_points":
        rid = str(op.get("rule_id") or "").upper()
        if rid not in rules:
            return None
        pts = _num(str(op["points"]))
        before = rules[rid].get("points", 0)
        rules[rid]["points"] = pts
        # 若只有 1 个子项或用户要求同步调整，且子项原合计等于原满分，按比例/等值提示
        return {
            "label": f"{rid}（{rules[rid].get('title', '')}）满分",
            "before": f"{before} 分",
            "after": f"{pts} 分",
            "tab": "scoring" if rid.startswith("S") else "veto",
            "rule_id": rid,
            "selector": f'[data-pts="{rid}"]',
        }

    if action == "set_rule_enabled":
        rid = str(op.get("rule_id") or "").upper()
        if rid not in rules:
            return None
        enabled = bool(op.get("enabled"))
        before = bool(rules[rid].get("enabled", True))
        rules[rid]["enabled"] = enabled
        return {
            "label": f"{rid}（{rules[rid].get('title', '')}）启用状态",
            "before": "启用" if before else "停用",
            "after": "启用" if enabled else "停用",
            "tab": "scoring" if rid.startswith("S") else "veto",
            "rule_id": rid,
            "selector": f'[data-rule-enabled="{rid}"]',
        }

    if action == "set_part_points":
        rid = str(op.get("rule_id") or "").upper()
        pid = str(op.get("part_id") or "").upper()
        label_kw = str(op.get("part_label") or "").strip()
        if rid not in rules:
            return None
        parts = rules[rid].get("score_parts") or []
        idx = -1
        for i, p in enumerate(parts):
            if pid and str(p.get("id", "")).upper() == pid:
                idx = i
                break
            if label_kw and label_kw in str(p.get("label", "")):
                idx = i
                break
        if idx < 0:
            return None
        pts = _num(str(op["points"]))
        before = parts[idx].get("points", 0)
        parts[idx]["points"] = pts
        # 如果勾选自动重算本项满分
        if op.get("sync_rule_points"):
            rules[rid]["points"] = _num(str(sum(float(p.get("points", 0)) for p in parts if p.get("enabled", True))))
        return {
            "label": f"{rid} 子项「{parts[idx].get('label', parts[idx].get('id'))}」分值",
            "before": f"{before} 分",
            "after": f"{pts} 分",
            "tab": "scoring",
            "rule_id": rid,
            "selector": f'[data-p="{rid}|{idx}|points"]',
        }

    if action == "add_score_part":
        rid = str(op.get("rule_id") or "").upper()
        if rid not in rules:
            return None
        parts = rules[rid].setdefault("score_parts", [])
        label = str(op.get("label") or "新增评分点").strip()
        pts = _num(str(op.get("points", 2)))
        kws = op.get("keywords") or [label]
        if isinstance(kws, str):
            kws = [x.strip() for x in re.split(r"[、，,\s]+", kws) if x.strip()]
        idx = len(parts)
        ids = {str(p.get("id") or "").strip().upper() for p in parts}
        number = idx + 1
        while f"{rid}-{number}" in ids:
            number += 1
        parts.append({
            "id": f"{rid}-{number}",
            "label": label,
            "points": pts,
            "kind": str(op.get("kind") or "scope_kw"),
            "scope": str(op.get("scope") or "full"),
            "keywords": kws,
            "required_phrases": [],
            "penalty_keywords": [],
            "min_hits": 1,
            "penalty_points": 0,
            "enabled": True,
            "ai_prompt": str(op.get("ai_prompt") or ""),
        })
        return {
            "label": f"{rid} 新增评分细则「{label}」",
            "before": "无",
            "after": f"{label}（{pts} 分，关键词：{'、'.join(kws)}）",
            "tab": "scoring",
            "rule_id": rid,
            "selector": f'[data-p="{rid}|{idx}|label"]',
        }

    if action == "add_part_keywords":
        rid = str(op.get("rule_id") or "").strip().upper()
        pid = str(op.get("part_id") or "").strip().upper()
        match = _find_part(cfg, rid, pid)
        if match is None:
            return None
        idx, part = match
        before = part.get("keywords") or []
        added = [word for word in _keyword_terms(op.get("keywords")) if word not in before]
        if not added:
            return None
        part["keywords"] = [*before, *added]
        return {
            "label": f"{part['id']}「{part.get('label', '')}」命中关键词",
            "before": "、".join(before) or "空",
            "after": "、".join(part["keywords"]),
            "added": added,
            "tab": "scoring",
            "rule_id": rid,
            "part_id": part["id"],
            "selector": f'[data-pl="{rid}|{idx}|keywords"]',
        }

    if action == "add_rule_keyword_group":
        rid=str(op.get('rule_id') or '').upper();label=str(op.get('group_label') or '').strip()
        if rid not in rules or not label:return None
        groups=rules[rid].setdefault('keyword_groups',[])
        if any(g.get('label')==label for g in groups):return None
        words=_keyword_terms(op.get('keywords',[]))
        if not words:return None
        groups.append(dict(label=label,any=words,script=True,ai=True,example=''))
        idx=len(groups)-1
        return dict(label=rid+' 新增关键词组「'+label+'」',before='不存在',after=label+'：'+('、'.join(words) or '空（待补充）'),
                    tab='veto' if rid.startswith('V') else 'scoring',rule_id=rid,selector=f'[data-kw="{rid}|{idx}"]')

    if action == "add_rule_keyword":
        rid = str(op.get("rule_id") or "").upper()
        if rid not in rules:
            return None
        kws = op.get("keywords") or []
        if isinstance(kws, str):
            kws = [x.strip() for x in re.split(r"[、，,\s]+", kws) if x.strip()]
        kws=_keyword_terms(kws)
        kws=[k for k in kws if not re.search(r'词组名称|关键词组|新增一个|补充关键词|给V\d|把V\d',k,re.I)]
        if not kws:
            return None
        groups = rules[rid].setdefault("keyword_groups", [])
        if not groups:
            groups.append({"label": "对话新增词组", "any": [], "script": True, "ai": True, "example": ""})
        label=op.get('group_label')
        targets=[(i,g) for i,g in enumerate(groups) if g.get('label')==label] if label else [(0,groups[0])]
        if len(targets)!=1:return None
        gi,g0=targets[0]
        before = "、".join(g0.get("any") or [])
        for k in kws:
            if k not in g0["any"]:
                g0["any"].append(k)
        return {
            "label": f"{rid} 关键词组（{g0.get('label', '主词组')}）",
            "before": before or "空",
            "after": "、".join(g0["any"]),
            "tab": "scoring" if rid.startswith("S") else "veto",
            "rule_id": rid,
            "selector": f'[data-kw="{rid}|{gi}"]',
        }

    if action == "set_rule_ai_prompt":
        rid = str(op.get("rule_id") or "").upper()
        if rid not in rules:
            return None
        before = rules[rid].get("ai_prompt", "")
        after = str(op.get("ai_prompt") or "").strip()
        rules[rid]["ai_prompt"] = after
        return {
            "label": f"{rid} AI 复核提示词",
            "before": (before[:28] + "…") if len(before) > 28 else (before or "空"),
            "after": (after[:36] + "…") if len(after) > 36 else after,
            "tab": "scoring" if rid.startswith("S") else "veto",
            "rule_id": rid,
            "selector": f'[data-meta="{rid}|ai_prompt"]',
        }

    if action == "set_threshold":
        key = str(op.get("key") or "")
        th = cfg.setdefault("thresholds", {})
        if key not in th:
            return None
        before = th[key]
        val = _num(str(op["value"]))
        th[key] = val
        label = str(op.get("label") or key)
        return {
            "label": label,
            "before": str(before),
            "after": str(val),
            "tab": "benchmarks",
            "rule_id": "",
            "selector": f'[data-th="{key}"]',
        }

    if action == "set_wage_cap":
        cb = cfg.setdefault("cost_benchmarks", {})
        before = cb.get("max_daily_wage_yuan", 250)
        val = _num(str(op["value"]))
        cb["max_daily_wage_yuan"] = val
        return {
            "label": "工日工资单价预警上限（元/工日）",
            "before": f"{before} 元/工日",
            "after": f"{val} 元/工日",
            "tab": "benchmarks",
            "rule_id": "",
            "selector": '[data-cb="max_daily_wage_yuan"]',
        }

    if action == "add_cost_doc":
        cb = cfg.setdefault("cost_benchmarks", {})
        docs = cb.setdefault("required_cost_docs", [])
        doc_no = str(op.get("doc") or "").strip()
        if not doc_no:
            return None
        before = "、".join(docs)
        if doc_no not in docs:
            docs.append(doc_no)
        return {
            "label": "必查计价依据文件号",
            "before": before or "空",
            "after": "、".join(docs),
            "tab": "benchmarks",
            "rule_id": "",
            "selector": '[data-cb="required_cost_docs"]',
        }

    if action == "set_unit_cap":
        cb = cfg.setdefault("cost_benchmarks", {})
        caps = cb.setdefault("unit_cost_caps", [])
        target_name = str(op.get("name") or "").strip()
        val = _num(str(op["value"]))
        unit = str(op.get("unit") or "").strip()
        idx = -1
        for i, c in enumerate(caps):
            if target_name and (target_name in str(c.get("name", "")) or any(target_name in kw for kw in (c.get("project_keywords") or []))):
                idx = i
                break
        if idx >= 0:
            before = f"{caps[idx].get('max_wan_per_unit')} 万/{caps[idx].get('unit', '')}"
            caps[idx]["max_wan_per_unit"] = val
            if unit:
                caps[idx]["unit"] = unit
            return {
                "label": f"单位造价红线（{caps[idx].get('name')}）",
                "before": before,
                "after": f"{val} 万/{caps[idx].get('unit', '')}",
                "tab": "benchmarks",
                "rule_id": "",
                "selector": f'[data-cap="{idx}|max_wan_per_unit"]',
            }
        idx = len(caps)
        caps.append({
            "name": target_name or "自定义工程",
            "project_keywords": [target_name] if target_name else ["自定义"],
            "max_wan_per_unit": val,
            "unit": unit or "亩",
            "note": "对话助手新增",
        })
        return {
            "label": f"新增单位造价红线（{target_name or '自定义工程'}）",
            "before": "无",
            "after": f"{val} 万/{unit or '亩'}",
            "tab": "benchmarks",
            "rule_id": "",
            "selector": f'[data-cap="{idx}|max_wan_per_unit"]',
        }

    return None


def _parse_deterministic_ops(message: str, cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """从中文自然语言指令中提取高置信度的确定性表单修改操作。"""
    msg = message.strip()
    ops: List[Dict[str, Any]] = []

    # 1. 子项分值修改：如 "S1-1 改为 4 分" / "把 S6-2 调成 5 分"
    for m in re.finditer(r"([Ss]\d+-\d+)\s*(?:的)?(?:分值|满分|分数)?\s*(?:改为|改成|设为|调为|调成|调整为|=|：|:)\s*(\d+(?:\.\d+)?)\s*分?", msg):
        pid = m.group(1).upper()
        rid = pid.split("-")[0]
        ops.append({"action": "set_part_points", "rule_id": rid, "part_id": pid, "points": float(m.group(2))})

    # 2. 新增评分细则子项：如 "给 S8 增加一个评分细则：核查市场询价单，占 2 分"
    m_add = re.search(
        r"(?:给|在|为)?\s*([Ss]\d+)\s*(?:增加|新增|添加|加上)(?:一个|一条)?(?:子项|评分细则|评分点|子评分点)?[：:\s]*([^，,。；;\n]+?)(?:[，,\s]*(?:占|为|分值|给)?\s*(\d+(?:\.\d+)?)\s*分)?(?:[。；;\n]|$)",
        msg,
    )
    if m_add and not re.search(r"关键词", msg):
        rid = m_add.group(1).upper()
        raw_lbl = m_add.group(2).strip()
        pts = float(m_add.group(3)) if m_add.group(3) else 2.0
        # 清理尾部残留的“占2分”
        raw_lbl = re.sub(r"(?:占|给|为)?\s*\d+(?:\.\d+)?\s*分$", "", raw_lbl).strip(" ：:，,")
        if raw_lbl:
            ops.append({"action": "add_score_part", "rule_id": rid, "label": raw_lbl, "points": pts})

    # 3. 规则总分修改：如 "把 S1 满分改为 12 分，S5 改为 8 分" / "S1=12分"
    for m in re.finditer(r"(?<![A-Za-z0-9-])([Ss]\d+)(?!-\d)\s*(?:的)?(?:满分|分值|总分|权重|分数)?\s*(?:改为|改成|设为|调为|调成|调整为|=)\s*(\d+(?:\.\d+)?)\s*分?", msg):
        ops.append({"action": "set_rule_points", "rule_id": m.group(1).upper(), "points": float(m.group(2))})

    # 4. 启用 / 停用规则：如 "停用 S14" / "关闭 V9" / "启用 S13"
    for m in re.finditer(r"(停用|禁用|关闭|取消启用)\s*([SsVv]\d+)", msg):
        ops.append({"action": "set_rule_enabled", "rule_id": m.group(2).upper(), "enabled": False})
    for m in re.finditer(r"(启用|开启|恢复)\s*([SsVv]\d+)", msg):
        ops.append({"action": "set_rule_enabled", "rule_id": m.group(2).upper(), "enabled": True})

    # 5. 添加关键词：如 "给 V6 添加关键词 涵洞、机耕道"
    m_kw = re.search(r"(?:给|为|在)\s*([SsVv]\d+)\s*(?:添加|增加|新增|加上|补充)关键词(?:组)?[：:\s]*([^\n。；;]+)", msg)
    if m_kw:
        kws = [x.strip("“”\"' ") for x in re.split(r"[、，,\s]+", m_kw.group(2)) if x.strip("“”\"' ")]
        if kws:
            ops.append({"action": "add_rule_keyword", "rule_id": m_kw.group(1).upper(), "keywords": kws})

    # 6. 修改 AI 提示词：如 "修改 S8 的 AI 提示词为：..."
    m_pr = _RULE_AI_PROMPT.search(msg)
    if m_pr:
        ops.append({"action": "set_rule_ai_prompt", "rule_id": m_pr.group(1).upper(), "ai_prompt": m_pr.group(2).strip()})

    # 7. 工日工资单价上限：如 "工日工资上限改为 220 元" / "工日单价调到 200"
    m_wage = re.search(r"(?:工日(?:工资|单价|标准)?|人工单价).{0,10}(?:上限|红线|最高|改为|改成|调到|调为|设为)\D{0,4}(\d+(?:\.\d+)?)\s*(?:元)?", msg)
    if m_wage:
        ops.append({"action": "set_wage_cap", "value": float(m_wage.group(1))})

    # 8. 必查计价文件号：如 "必查计价文件加上 晋建科字[2026]1号"
    m_doc = re.search(r"(?:计价文件|文件号|定额文件).{0,8}(?:加上|增加|新增|添加|补充)[：:\s]*([^\s，,。；;]+)", msg)
    if m_doc:
        ops.append({"action": "add_cost_doc", "doc": m_doc.group(1).strip("“”\"'")})

    # 9. 单位造价红线：如 "土地整理造价上限改成 0.25 万/亩"（使用 finditer 避免被前文的“工日单价”短路）
    for m_cap in re.finditer(r"([\u4e00-\u9fa5]{2,8}?)(?:单位)?(?:造价|单价|投资)\s*(?:上限|红线)?\s*(?:改为|改成|调为|调成|调到|设为|=)\s*(\d+(?:\.\d+)?)\s*(?:万(?:元)?[/／]([\u4e00-\u9fa5]+))?", msg):
        cname = m_cap.group(1)
        if any(skip in cname for skip in ("工日", "中央", "人工", "劳务")):
            continue
        ops.append({"action": "set_unit_cap", "name": cname, "value": float(m_cap.group(2)), "unit": m_cap.group(3) or ""})

    # 10. 数值阈值：如 "中央资金上限改成 1000 万" / "劳务报酬比例改成 35%"
    for pat, key, label in THRESHOLD_PATTERNS:
        m_th = re.search(pat + r".{0,8}?(?:改为|改成|设为|调到|调为|调成|调整为|=|：|:)?\s*(\d+(?:\.\d+)?)", msg)
        if m_th:
            ops.append({"action": "set_threshold", "key": key, "label": label, "value": float(m_th.group(1))})

    return ops


def _resolve_keyword_part(text: str, cfg: dict, selected: Any) -> tuple[str, str, dict] | None:
    """只以编号、现有名称或显式选中的字段定位；不让模型猜目标。"""
    def name_key(value: Any) -> str:
        return re.sub(r"[\W_]+", "", str(value or "")).casefold()

    def mentioned(value: Any) -> bool:
        name = name_key(value)
        return len(name) >= 4 and name in normalized

    normalized = name_key(text)
    refs = _rule_refs(unicodedata.normalize("NFKC", text))
    rule_ids = {rid for rid, _ in refs}
    part_refs = {(rid, pid) for rid, pid in refs if pid}
    for rid, rule in cfg["rules"].items():
        if mentioned(rule.get("title")):
            rule_ids.add(rid)
        for part in rule.get("score_parts") or []:
            if mentioned(part.get("label")):
                part_refs.add((rid, str(part.get("id") or "").strip().upper()))
    rule_ids.update(rid for rid, _ in part_refs)
    if not rule_ids:
        rule_ids = {
            rid for rid, rule in cfg["rules"].items()
            if any(mentioned(alias) for alias in rule.get("chapter_aliases") or [])
        }

    if selected is not None:
        if not isinstance(selected, dict):
            return None
        rid = str(selected.get("rule_id") or "").strip().upper()
        pid = str(selected.get("part_id") or "").strip().upper()
        if rule_ids - {rid} or part_refs - {(rid, pid)}:
            return None
    elif len(rule_ids) != 1 or len(part_refs) > 1:
        return None
    elif part_refs:
        rid, pid = next(iter(part_refs))
    else:
        rid = next(iter(rule_ids))
        parts = cfg["rules"].get(rid, {}).get("score_parts") or []
        # “设置…专章所涉及的命中关键词”指向存在性子项；“专章里的某个要素”则不能猜。
        if len(parts) > 1 and re.search(
            rf"(?:设置|设立|单设|是否有)[^，,。；;\n]{{1,48}}?(?:专章|专节)[”’」』\"]?"
            rf"\s*(?:所涉及的|涉及的|对应的|相关的|的)?\s*(?:{_APPEND})?\s*(?:{_HIT_FIELD})",
            text,
        ):
            parts = [part for part in parts if part.get("kind") == "chapter_exists"]
        if len(parts) != 1:
            return None
        pid = str(parts[0].get("id") or "").strip().upper()

    match = _find_part(cfg, rid, pid)
    return (rid, pid, match[1]) if match is not None else None


def _request_model_json(messages: list[dict]) -> dict:
    import audit_ai

    settings = audit_ai.ai_settings()
    body = {"model": settings["model"], "messages": messages, "temperature": 0.1}
    resp = audit_ai.request_ai(settings, body, timeout=45)
    raw = resp["choices"][0]["message"]["content"].strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.S).strip()
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("模型答复不是 JSON 对象")
    return parsed


def _suggest_part_keywords(message: str, rule: dict, part: dict) -> list[str]:
    """模型只提供词，不提供表单操作、目标或变更说明。"""
    context = {
        "规则": rule.get("title"),
        "子项": part.get("label"),
        "检查类型": part.get("kind"),
        "检查范围": part.get("scope"),
        "已有命中关键词": part.get("keywords", []),
        "用户需求": message,
    }
    if part.get("kind") == "chapter_exists":
        context["现有章节别名"] = rule.get("chapter_aliases", [])
    result = _request_model_json([
        {"role": "system", "content": (
            '为以工代赈规则表单中已经锁定的子项补充少量命中关键词。只返回 JSON {"keywords":["词一","词二"]}。'
            "只给能识别同一检查要素的表达，不要重复已有词，不要输出解释、目标或其他操作，也不要添加泛词。"
            "如果检查类型是 chapter_exists，给可作为同一主题专章/专节标题的常见变体，"
            "不要给专章正文里的合同、考勤、报酬发放等内容词。没有合适的词时返回空数组。"
        )},
        {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
    ])
    return [word for word in _keyword_terms(result.get("keywords")) if len(word) <= 80][:8]


def _prepare_part_keyword_op(message: str, cfg: dict, selected: Any) -> tuple[dict | None, str, str] | None:
    """拦截子项补词请求。未锁定子项时，禁止回退到通用模型去猜。"""
    if selected is None and _RULE_AI_PROMPT.match(message):
        return None  # AI 提示词正文中出现“关键词”不表示在改关键词字段。
    match = _EXPLICIT_TERMS.search(message)
    target_text = message[:match.start(match.lastgroup)] if match else message
    has_field = re.search(_HIT_FIELD, target_text)
    has_append = re.search(rf"{_APPEND}|补词", target_text)
    contextual = re.fullmatch(_CONTEXTUAL_APPEND, target_text)
    refs = _rule_refs(unicodedata.normalize("NFKC", target_text))
    if re.search(_OTHER_KEYWORD_FIELD, target_text) and (selected is not None or has_field or any(pid for _, pid in refs)):
        return None, "没有修改草稿。这个入口只补充子项的命中关键词；其他字段请在左侧分别修改。", "rule_parser"
    if not has_field and not contextual:
        if selected is None:
            return None
        return None, "没有修改草稿。你已选中子项的补词目标；修改其他字段前请先清除选择。", "rule_parser"

    # 兼容旧入口：否决规则和没有子项的旧评分规则仍可用“给 V6 添加关键词 …”。
    prefix = target_text[:match.start()] if match else ""
    mentioned_group = re.search(r"(?:^|[^a-z0-9-])([SV]\d+)\s*$", prefix, re.I)
    group_only = (
        not (cfg["rules"].get(mentioned_group.group(1).upper()) or {}).get("score_parts") if mentioned_group
        else bool(refs) and all(not pid and not (cfg["rules"].get(rid) or {}).get("score_parts") for rid, pid in refs)
    )
    if selected is None and group_only and not re.search(r"命中\s*关键[词字]|命中词", target_text):
        return None
    if not has_append or re.search(
        rf"删除|移除|清空|替换|改为|改成|(?:如何|怎么|是否需要|不要|不用|无需|不必|别)\s*(?:{_APPEND}|补词)|[吗么][？?]?$",
        target_text,
    ):
        return None, "没有修改草稿。对话补词只追加命中关键词；可说「给 S1-1 补充命中关键词：词一、词二」。", "rule_parser"

    target = _resolve_keyword_part(target_text, cfg, selected)
    if target is None:
        return None, (
            "没有修改草稿：无法确认唯一的子评分项，或指令与已选目标冲突。"
            "请点击对应「命中关键词」旁的「对话补词」，或清除当前选择后在指令里写明子项编号（如 S1-1）。"
        ), "rule_parser"
    rid, pid, part = target

    engine = "rule_parser"
    values = match.group(match.lastgroup).strip() if match else ""
    if match and re.search(r"[，,；;。\n]\s*(?:再|然后|并且|同时|顺便|给\s*[SV]\d|停用|启用|把\s*[SV]\d)", values, re.I):
        return None, f"请将 {pid} 的补词与其他修改分开发送，本次未修改草稿。", "rule_parser"
    if match and not (match.group("bare") is not None and re.match(r"帮我|请|太少|再|一些|吧|吗|么", values)):
        terms = _keyword_terms(re.split(r"[、，,；;。\n]+", values))
    else:
        engine = "ai_model"
        try:
            terms = _suggest_part_keywords(message, cfg["rules"][rid], part)
        except Exception:  # 网络、模型配置或模型答复异常
            return None, f"已定位到 {pid} 的命中关键词，但暂时无法获取 AI 建议。草稿未修改，可在指令里直接列出要补充的词。", engine

    added = [word for word in terms if word not in (part.get("keywords") or [])]
    if not added:
        return None, f"{pid} 没有可追加的新词，草稿未修改。", engine
    return {"action": "add_part_keywords", "rule_id": rid, "part_id": pid, "keywords": added}, "", engine


def _call_llm_for_ops(message: str, cfg: Dict[str, Any], history: List[Dict[str, str]]) -> Tuple[List[Dict[str, Any]], str]:
    """当确定性规则无法覆盖复杂自然语言时，调用当前已配置的 AI 模型生成表单操作 JSON。"""
    compact_rules = []
    for rid, r in cfg["rules"].items():
        compact_rules.append({
            "id": rid,
            "cat": r.get("category"),
            "title": r.get("title"),
            "points": r.get("points", 0),
            "enabled": r.get("enabled", True),
            "parts": [{"id": p.get("id"), "label": p.get("label"), "points": p.get("points")} for p in (r.get("score_parts") or [])],
        })
    context = {
        "thresholds": cfg.get("thresholds", {}),
        "cost_benchmarks": cfg.get("cost_benchmarks", {}),
        "rules": compact_rules,
    }
    system_prompt = (
        "你是发改委以工代赈评审系统的『规则表单填空助手』。\n"
        "根据用户的中文自然语言要求，输出严格 JSON，把用户意图转成具体的表单填充操作（ops）。\n"
        "支持的操作类型：\n"
        '1. {"action":"set_rule_points","rule_id":"S1","points":12}\n'
        '2. {"action":"set_rule_enabled","rule_id":"S14","enabled":false}\n'
        '3. {"action":"set_part_points","rule_id":"S1","part_id":"S1-1","points":4,"sync_rule_points":false}\n'
        '4. {"action":"add_score_part","rule_id":"S8","label":"核查市场询价单","points":2,"keywords":["询价单","市场价"]}\n'
        '5. {"action":"add_rule_keyword","rule_id":"V6","keywords":["涵洞"]}（仅规则级关键词组，且用户明确给出规则编号时）\n'
        '6. {"action":"set_rule_ai_prompt","rule_id":"S8","ai_prompt":"..."}\n'
        '7. {"action":"set_threshold","key":"central_fund_max_wan","value":1000,"label":"申请中央资金上限（万元）"}\n'
        '8. {"action":"set_wage_cap","value":220}\n'
        '9. {"action":"add_cost_doc","doc":"晋建科字[2026]1号"}\n'
        '10. {"action":"set_unit_cap","name":"土地整理","value":0.25,"unit":"亩"}\n'
        '输出格式必须是纯 JSON 对象：{"reply":"简洁说明已为您填入哪些表单字段及总分变化","ops":[...]}\n'
        "如果用户只是询问规则含义而不是要求修改，ops 填空数组并在 reply 中直接解答。"
    )
    messages = [{"role": "system", "content": system_prompt}]
    for h in (history or [])[-4:]:
        role = h.get("role")
        content = str(h.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content[:600]})
    messages.append({
        "role": "user",
        "content": f"当前规则配置摘要：\n{json.dumps(context, ensure_ascii=False)}\n\n用户指令：{message}",
    })

    parsed = _request_model_json(messages)
    return list(parsed.get("ops") or []), str(parsed.get("reply") or "")


def chat_edit(
    message: str,
    draft_config: Dict[str, Any] | None = None,
    history: List[Dict[str, str]] | None = None,
    keyword_target: dict | None = None,
) -> Dict[str, Any]:
    """执行对话式规则修改与自动填表，不直接落盘，返回新草稿与变更列表。"""
    msg = str(message or "").strip()
    if not msg:
        raise ValueError("请输入需要修改的规则指令")

    base = copy.deepcopy(draft_config if isinstance(draft_config, dict) and draft_config.get("rules") else rule_config.load())
    import veto_rule_chat
    veto_request=veto_rule_chat.prepare(msg,base,keyword_target)
    part_request = _prepare_part_keyword_op(msg, base, keyword_target) if veto_request is None else None
    reply = ""
    llm_error = ""

    if veto_request is not None:
        ops,reply,engine=veto_request
    elif part_request is not None:
        op, reply, engine = part_request
        ops = [op] if op else []
    else:
        ops = _parse_deterministic_ops(msg, base)
        engine = "rule_parser"
        if not ops:
            try:
                ops, reply = _call_llm_for_ops(msg, base, history or [])
                engine = "ai_model"
                refs = _rule_refs(unicodedata.normalize("NFKC", msg))
                # 通用模型不能自行把不明确的补词要求写进某个规则的关键词组。
                safe_ops = [
                    op for op in ops if isinstance(op, dict) and op.get("action") != "add_part_keywords"
                    and (
                        op.get("action") != "add_rule_keyword"
                        or ("关键词" in msg and refs == {(str(op.get("rule_id") or "").upper(), "")})
                    )
                ]
                if len(safe_ops) != len(ops):
                    ops = []
                    reply = "没有修改草稿：补词前请明确规则编号和字段；子评分项可直接点击「对话补词」。"
                else:
                    ops = safe_ops
            except Exception as exc:  # noqa: BLE001
                llm_error = str(exc)

    changes: List[Dict[str, Any]] = []
    for op in ops:
        ch = _apply_op(base, op)
        if ch:
            changes.append(ch)

    if changes:
        base = rule_config.validate(base)

    if changes:
        reply = reply or f"已填入 {len(changes)} 项修改。请核对高亮字段并保存。"
    elif not reply:
        hint = "请写明要修改的否决规则或参数，例如：给 V6 添加关键词涵洞，或中央资金上限改为 1000 万元。"
        if llm_error:
            hint += f"\n（当前智能模型兜底暂不可用：{llm_error}）"
        reply = hint

    return {
        "ok": True,
        "engine": engine,
        "reply": reply,
        "changes": changes,
        "config": base,
    }
