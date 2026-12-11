"""把正式评审Excel导入 review_rules.json。

Excel是业务规则的维护入口；代码只保留判据类型与安全边界。导入会更新规则说明、
分值、关键词、提取字段、触发条件、锚点、逻辑、依据和复核风险。
"""
from __future__ import annotations

import argparse
import io
import os
import re
from datetime import date
from typing import Any

import rule_config


COLUMN_MAP = {
    "E": "description",
    "H": "score_breakdown",
    "I": "extract_fields",
    "K": "triggers",
    "L": "anchors",
    "M": "logic",
    "N": "basis",
    "O": "risks",
}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _split_terms(text: str) -> list[str]:
    terms = re.split(r"[｜|、，,；;\n]+", text)
    out = []
    for term in terms:
        term = re.sub(r"^\d+[.、]\s*", "", term.strip())
        if term and term not in out:
            out.append(term)
    return out


def parse_keyword_groups(value: Any, default_label: str) -> list[dict[str, Any]]:
    text = _text(value)
    if not text:
        return []
    groups = []
    loose = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        match = re.match(r"^([^：:]{1,20})[：:]\s*(.+)$", line)
        if match:
            terms = _split_terms(match.group(2))
            if terms:
                groups.append({"label": match.group(1).strip(), "any": terms})
        else:
            loose.extend(_split_terms(line))
    loose = list(dict.fromkeys(loose))
    if loose:
        groups.append({"label": default_label or "关键词", "any": loose})
    return groups


def parse_score_parts(value: Any, total: int, existing: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """从“S1｜10分｜专章存在4分｜务工需求说明1.5｜…”提取可维护的分项权重，并尽量保留既有执行属性。"""
    text = _text(value)
    if not text or total <= 0:
        return list(existing or [])
    by_label = {str(p.get("label", "")).strip(): p for p in (existing or []) if isinstance(p, dict)}
    parts = []
    for segment in re.split(r"[｜|\n]+", text):
        segment = segment.strip()
        if not segment or re.fullmatch(r"[VS]\d+", segment, re.I):
            continue
        if re.fullmatch(r"\d+(?:\.\d+)?\s*分", segment):
            continue
        match = re.search(r"(.+?)[：:]?\s*(\d+(?:\.\d+)?)\s*分?$", segment)
        if not match:
            continue
        label = re.sub(r"^[VS]\d+\s*", "", match.group(1)).strip(" ：:")
        if not label or re.fullmatch(r"\d+", label):
            continue
        points = float(match.group(2))
        if points <= total:
            prev = dict(by_label.get(label) or {})
            prev.update({
                "label": label,
                "points": int(points) if points.is_integer() else round(points, 2),
            })
            parts.append(prev)
    return parts or list(existing or [])


def _load_workbook(source):
    try:
        import openpyxl
    except ImportError as exc:
        raise RuntimeError("导入Excel需要 openpyxl；请按使用说明安装项目依赖") from exc
    if isinstance(source, (bytes, bytearray)):
        return openpyxl.load_workbook(io.BytesIO(source), data_only=False)
    return openpyxl.load_workbook(source, data_only=False)


def import_workbook(source, filename: str | None = None, base: dict[str, Any] | None = None) -> dict[str, Any]:
    wb = _load_workbook(source)
    if "Sheet1" not in wb.sheetnames:
        raise ValueError("未找到规则主表 Sheet1")
    ws = wb["Sheet1"]
    config = base or rule_config.load()
    config = rule_config.validate(config)
    found = []
    current_group = ""
    for start, end, category, prefix in ((3, 12, "否决", "V"),):
        current_group = ""
        for row in range(start, end + 1):
            group_value = _text(ws[f"B{row}"].value)
            if group_value:
                current_group = re.sub(r"\s*[（(]\d+项[）)]\s*", "", group_value).replace("\n", "")
            score_text = _text(ws[f"H{row}"].value)
            match = re.search(r"\b([VS]\d+)\b", score_text, re.I)
            rule_id = match.group(1).upper() if match else f"{prefix}{row - start + 1}"
            if rule_id not in config["rules"]:
                raise ValueError(f"Excel出现未知规则编号 {rule_id}（第{row}行）")
            title = _text(ws[f"C{row}"].value)
            rule = config["rules"][rule_id]
            rule.update({
                "category": category,
                "group": current_group,
                "title": title,
                "source_row": row,
            })
            points = ws[f"F{row}"].value
            if category == "打分":
                try:
                    rule["points"] = int(float(points))
                except (TypeError, ValueError):
                    p_match = re.search(r"(\d+(?:\.\d+)?)分", score_text)
                    if not p_match:
                        raise ValueError(f"{rule_id} 缺少分值（第{row}行）")
                    rule["points"] = int(float(p_match.group(1)))
            else:
                rule["points"] = 0
            for column, key in COLUMN_MAP.items():
                rule[key] = _text(ws[f"{column}{row}"].value)
            rule.pop("score_parts", None)
            groups = parse_keyword_groups(ws[f"J{row}"].value, title)
            if groups:
                rule["keyword_groups"] = groups
            found.append(rule_id)
    expected = set(config["rules"])
    missing = sorted(expected - set(found))
    duplicated = sorted({rid for rid in found if found.count(rid) > 1})
    if missing or duplicated:
        raise ValueError("规则编号不完整：缺少=%s，重复=%s" % (missing, duplicated))
    config["updated_at"] = date.today().isoformat()
    config["source_workbook"] = filename or (os.path.basename(source) if isinstance(source, str) else "uploaded.xlsx")
    return rule_config.validate(config)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="导入正式评审Excel并更新规则配置")
    parser.add_argument("xlsx")
    parser.add_argument("--check", action="store_true", help="只校验，不写入")
    args = parser.parse_args(argv)
    config = import_workbook(args.xlsx)
    if not args.check:
        rule_config.save(config)
    print("规则校验通过：%d项，来源=%s" % (len(config["rules"]), config.get("source_workbook")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
