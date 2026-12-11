# -*- coding: utf-8 -*-
"""规则层：把 rulebook JSON 加载成统一的 Rule 结构。

设计原则：
1. 分值、档位、条文、依据全部来自外部 JSON，代码里不写死任何数字。
   政策一变，只换 JSON，不动判定逻辑。
2. 规则自带 status（locked / draft）与 external（是否依赖外部材料），
   这两项决定它能不能自动判、判完要不要人复核，而不是由代码猜。
3. 判定方式（脚本 / AI / 人工）是规则的属性，挂在 `engine` 字段上，
   由 JSON 的 `judge` 键显式声明，缺省按复杂度与 status 推断。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any


# 判定引擎：脚本确定性 / 脚本初判待复核 / 需语义理解 / 需外部材料 / 需人工定案
ENGINES = ("script", "script_review", "ai", "external", "human")


@dataclass
class Rule:
    id: str
    name: str
    group: str
    max_score: float
    kind: str                 # veto / score
    type: str                 # 是/否、分项赋分、逐点赋分、公式+分档……
    status: str               # locked / draft
    trigger: str
    input: str
    logic: list[str]
    basis: list[str]
    complexity: str
    note: str = ""
    formula: str = ""
    external: bool = False
    engine: str = "ai"        # 见 ENGINES
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def is_veto(self) -> bool:
        return self.kind == "veto"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "group": self.group,
            "max": self.max_score, "kind": self.kind, "type": self.type,
            "status": self.status, "engine": self.engine,
            "external": self.external, "basis": self.basis,
            "complexity": self.complexity, "note": self.note,
            "formula": self.formula, "trigger": self.trigger,
            "logic": self.logic, "input": self.input,
        }


@dataclass
class Rulebook:
    rulebook_id: str
    version: str
    total_scores: float
    threshold: float
    veto: list[Rule]
    scoring: list[Rule]
    lock_summary: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def all_rules(self) -> list[Rule]:
        return self.veto + self.scoring

    @property
    def by_id(self) -> dict[str, Rule]:
        return {r.id: r for r in self.all_rules}

    def groups(self) -> list[tuple[str, list[Rule]]]:
        """按 rulebook 中出现顺序分组，保留每组满分。"""
        order: list[str] = []
        bucket: dict[str, list[Rule]] = {}
        for r in self.scoring:
            if r.group not in bucket:
                order.append(r.group)
                bucket[r.group] = []
            bucket[r.group].append(r)
        return [(g, bucket[g]) for g in order]


# ---------------------------------------------------------------- 加载

# 判定引擎推断：这些 id 由脚本确定性判定，其余按复杂度/状态归入语义或人工。
_SCRIPT_RULES = {
    "S2": "script",          # 章节标题检索
    "S6": "script",          # 专章 + 三表齐备
    "S7": "script",          # 章节标题 + 表头
    "S8": "script",          # 表头列检索
    "S10": "script",         # 章节标题检索
    "S14": "script",         # 专章 + 人数 + 方式
    "S11": "script_review",  # 主体/方式，需理解"谁发钱"
    "S12": "script_review",  # 监管要素齐备度
    "S16": "script",         # 公式确定性计算
    "S4": "script_review",   # 逐点要素，全面性留人工
}


def _engine_of(rid: str, external: bool, status: str) -> str:
    if external:
        return "external"
    if status == "draft" and rid not in _SCRIPT_RULES:
        return "human"
    return _SCRIPT_RULES.get(rid, "ai")


def _num(v, default: float = 0.0) -> float:
    """rulebook 里有的字段是说明文字（如『总分 80 分及以上…』），取其中第一个数字。"""
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        m = re.search(r"-?\d+(?:\.\d+)?", v)
        if m:
            return float(m.group(0))
    return default


def load(path: str) -> Rulebook:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    rb = data.get("rulebook", data)
    meta = rb.get("meta", {})
    lock = rb.get("lock_summary", {}) or {}
    pending = " ".join(lock.get("pending_external", []) or [])

    veto: list[Rule] = []
    veto_src = rb.get("veto", {}) or {}
    veto_items = veto_src.items() if isinstance(veto_src, dict) else [(v.get("id"), v) for v in veto_src]
    for key, v in veto_items:
        vid = v.get("id") or key or ""
        ext = bool(v.get("external_data_required")) or vid in pending
        veto.append(Rule(
            id=vid,
            name=v.get("name", ""),
            group="否决项",
            max_score=float(v.get("max", 0) or 0),
            kind="veto",
            type=v.get("type", ""),
            status=v.get("status", ""),
            trigger=v.get("trigger_desc", ""),
            input=v.get("input", ""),
            logic=list(v.get("logic", []) or []),
            basis=list(v.get("basis", []) or []),
            complexity=v.get("complexity", ""),
            note=v.get("note", "") or "",
            external=ext,
            engine=_engine_of(vid, ext, v.get("status", "")),
            raw=v,
        ))

    scoring: list[Rule] = []
    scoring_src = rb.get("scoring", {}) or {}
    scoring_items = (scoring_src.items() if isinstance(scoring_src, dict)
                     else [(f"S{s.get('no')}", s) for s in scoring_src])
    for key, s in scoring_items:
        rid = s.get("no")
        rid = f"S{rid}" if rid is not None else str(key)
        ext = rid in pending
        scoring.append(Rule(
            id=rid,
            name=s.get("name", ""),
            group=s.get("group", ""),
            max_score=float(s.get("max", 0) or 0),
            kind="score",
            type=s.get("type", ""),
            status=s.get("status", ""),
            trigger=s.get("trigger", ""),
            input=s.get("input", ""),
            logic=list(s.get("logic", []) or []),
            basis=list(s.get("basis", []) or []),
            complexity=s.get("complexity", ""),
            note=s.get("note", "") or "",
            formula=s.get("formula", "") or "",
            external=ext,
            engine=_engine_of(rid, ext, s.get("status", "")),
            raw=s,
        ))

    return Rulebook(
        rulebook_id=meta.get("rulebook_id", ""),
        version=meta.get("version", ""),
        total_scores=_num(meta.get("total_scores", 100), 100.0),
        threshold=_num(meta.get("threshold", 0), 0.0),
        veto=veto,
        scoring=scoring,
        lock_summary=lock,
        raw=rb,
    )
