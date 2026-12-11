# -*- coding: utf-8 -*-
"""问题层：现场拆解出来的"具体问题"，是判定与计分的最小单元。

分工（这是整套工具的分界线，不要混）：

    rulebook    = 评分准则。规定一条规则满分多少、什么档位、依据什么文件。
    questions   = 现场问题。把一条规则拆成若干"看一眼就能回答"的具体问题。
    judge       = 判定。每个问题怎么答：脚本查原文 / AI 读章节 / 人工勾。
    evaluate    = 计分。问题答完，按权重折算成规则分；分档仍由 rulebook 说了算。

为什么要这么分：
1. 问题可以一直加、一直改，不用动代码——现场想到什么问题就补什么问题；
2. 问题只产出"是 / 部分 / 否 / 说不清"，不产出分数，分数由准则的满分乘以
   问题达成率算出来，避免 AI 或人工随手给分；
3. 一条规则下所有问题权重归一，规则改满分时只改 rulebook，问题不用动。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

# 问题判定的四种结论。unknown 不等于 no——原文里没找到，可能只是没写，
# 也可能是抽取漏了、或者要外部材料，所以按"说不清"处理，不判 0 分。
LEVELS = ("yes", "partial", "no", "unknown")

# 判定方式
JUDGE_TYPES = ("script", "ai", "manual")

# 脚本判据种类。每种都对应一个确定性的原文检索动作。
SCRIPT_KINDS = (
    "chapter_exists",     # 是否存在标题含关键词的章/节
    "keyword",            # 指定范围内是否出现关键词
    "regex",              # 指定范围内是否匹配正则
    "table_title",        # 是否存在表题含关键词的表
    "table_header",       # 某张表的表头是否含关键词
    "table_cell",         # 某张表的单元格里是否出现关键词
    "number",             # 原文（正文或表格）里是否出现指定数字
)

DEFAULT_LEVELS = {"yes": 1.0, "partial": 0.5, "no": 0.0}


@dataclass
class Judge:
    """一个问题的判定方式。"""

    type: str = "script"
    kind: str = ""
    kw: list[str] = field(default_factory=list)
    scope: dict[str, Any] = field(default_factory=dict)
    pattern: str = ""
    min_hits: int = 1
    value: Any = None
    prompt: str = ""
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "kind": self.kind, "kw": self.kw,
                "scope": self.scope, "pattern": self.pattern,
                "min_hits": self.min_hits, "value": self.value,
                "prompt": self.prompt}


@dataclass
class Question:
    id: str
    rule_id: str
    ask: str                       # 人话问法，现场/复核时看这一句
    weight: float = 1.0            # 规则内权重，最后归一化，不是分数
    required: bool = False         # 必要条件：判 no 则该规则直接 0 分
    judge: Judge = field(default_factory=Judge)
    levels: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_LEVELS))
    note: str = ""
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "rule_id": self.rule_id, "ask": self.ask,
            "weight": self.weight, "required": self.required,
            "judge": self.judge.to_dict(), "levels": self.levels,
            "note": self.note,
        }


@dataclass
class QuestionSet:
    qid: str
    version: str
    rulebook_ref: str
    meta: dict[str, Any]
    rules: dict[str, list[Question]]     # rule_id -> questions（保持文件顺序）

    @property
    def all_questions(self) -> list[Question]:
        out: list[Question] = []
        for qs in self.rules.values():
            out.extend(qs)
        return out

    def of(self, rule_id: str) -> list[Question]:
        return self.rules.get(rule_id, [])

    def covered_rules(self) -> set[str]:
        return set(self.rules)

    def to_dict(self) -> dict[str, Any]:
        return {
            "questionnaire": {
                "meta": self.meta,
                "rules": {rid: [q.to_dict() for q in qs] for rid, qs in self.rules.items()},
            }
        }


# ---------------------------------------------------------------- 加载

def _judge_of(raw: dict[str, Any] | None) -> Judge:
    j = raw or {}
    jtype = (j.get("type") or "script").lower()
    # 简写：{"kw": [...]} 直接当 keyword 判据
    kind = j.get("kind") or ("keyword" if j.get("kw") and not j.get("kind") else "")
    return Judge(
        type=jtype,
        kind=(kind or "").lower(),
        kw=[str(x) for x in (j.get("kw") or [])],
        scope=j.get("scope") or {},
        pattern=j.get("pattern") or "",
        min_hits=int(j.get("min_hits") or 1),
        value=j.get("value"),
        prompt=j.get("prompt") or "",
        raw=j,
    )


def load(path: str) -> QuestionSet:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    q = data.get("questionnaire", data)
    meta = q.get("meta", {}) or {}
    rules_raw = q.get("rules", {}) or {}

    rules: dict[str, list[Question]] = {}
    # 支持两种写法：{"S11": [问, 问]} 或 {"S11": {"questions": [...]}}
    for rid, items in rules_raw.items():
        if isinstance(items, dict):
            items = items.get("questions", []) or []
        bucket: list[Question] = []
        for i, it in enumerate(items):
            qid = it.get("id") or f"{rid}-Q{i + 1:02d}"
            bucket.append(Question(
                id=qid,
                rule_id=it.get("rule_id") or rid,
                ask=it.get("ask", ""),
                weight=float(it.get("weight", 1) or 1),
                required=bool(it.get("required", False)),
                judge=_judge_of(it.get("judge")),
                levels={**DEFAULT_LEVELS, **(it.get("levels") or {})},
                note=it.get("note", "") or "",
                raw=it,
            ))
        rules[rid] = bucket

    return QuestionSet(
        qid=meta.get("id", ""),
        version=meta.get("version", ""),
        rulebook_ref=meta.get("rulebook", ""),
        meta=meta,
        rules=rules,
    )


# ---------------------------------------------------------------- 校验

def validate(qset: QuestionSet, rulebook) -> dict[str, Any]:
    """问题库自检。返回问题清单，供人在提交前修正。

    检查项都是"填错就会算错分"的实际风险，不是形式主义：
    规则 id 写错 → 该问题永远不生效；权重全 0 → 除零；问题 id 重复 → 分不清
    哪条判定了；覆盖不到规则 → 那条规则悄悄退回待核。
    """
    issues: list[dict[str, str]] = []
    seen: set[str] = set()
    known_rules = rulebook.by_id if rulebook else {}

    for rid, qs in qset.rules.items():
        if known_rules and rid not in known_rules:
            issues.append({"level": "error", "where": rid,
                           "msg": f"rulebook 里没有规则 {rid}，该组问题不会生效"})
        if not qs:
            issues.append({"level": "warn", "where": rid, "msg": "该规则下没有问题"})
            continue
        total_w = sum(q.weight for q in qs)
        if total_w <= 0:
            issues.append({"level": "error", "where": rid, "msg": "权重之和为 0，无法折算分数"})
        for q in qs:
            if q.id in seen:
                issues.append({"level": "error", "where": q.id, "msg": "问题 id 重复"})
            seen.add(q.id)
            if not q.ask.strip():
                issues.append({"level": "warn", "where": q.id, "msg": "缺少 ask（人话问法）"})
            if q.weight <= 0:
                issues.append({"level": "warn", "where": q.id, "msg": "权重 ≤ 0，该问题不影响分数"})
            j = q.judge
            if j.type not in JUDGE_TYPES:
                issues.append({"level": "error", "where": q.id,
                               "msg": f"judge.type={j.type} 不认识，应为 {JUDGE_TYPES}"})
            elif j.type == "script":
                if j.kind not in SCRIPT_KINDS:
                    issues.append({"level": "error", "where": q.id,
                                   "msg": f"judge.kind={j.kind} 不认识，应为 {SCRIPT_KINDS}"})
                if j.kind in ("keyword", "chapter_exists", "table_title", "table_header",
                              "table_cell") and not j.kw:
                    issues.append({"level": "error", "where": q.id, "msg": f"{j.kind} 判据缺少 kw"})
                if j.kind == "regex" and not j.pattern:
                    issues.append({"level": "error", "where": q.id, "msg": "regex 判据缺少 pattern"})
                if j.kind == "number" and j.value is None:
                    issues.append({"level": "error", "where": q.id, "msg": "number 判据缺少 value"})
            elif j.type == "ai" and not (j.prompt or q.ask):
                issues.append({"level": "warn", "where": q.id, "msg": "AI 判据没有 prompt"})

    # 覆盖度：rulebook 里有、问题库里没有的规则
    if known_rules:
        missing = [rid for rid in known_rules if rid not in qset.rules]
        if missing:
            issues.append({"level": "info", "where": ",".join(missing),
                           "msg": f"{len(missing)} 条规则未被问题库覆盖，将退回内置判定或待核"})

    errors = [i for i in issues if i["level"] == "error"]
    return {
        "ok": not errors,
        "counts": {"questions": len(qset.all_questions), "rules": len(qset.rules),
                   "error": len(errors),
                   "warn": sum(1 for i in issues if i["level"] == "warn")},
        "issues": issues,
    }
