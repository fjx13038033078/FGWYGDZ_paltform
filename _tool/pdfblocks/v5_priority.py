"""按项目行政区划核查名单和近三年国家救灾应急响应。"""
from datetime import date
import re

import veto_evidence as ve


# 名单按本轮提供的脱贫县口径。照片列出的帮扶县已在这两个集合中。
NATIONAL = frozenset("""娄烦县 浑源县 阳高县 灵丘县 天镇县 广灵县 云州区 右玉县 河曲县
保德县 五寨县 神池县 偏关县 五台县 繁峙县 静乐县 代县 岢岚县 宁武县
临县 兴县 石楼县 岚县 方山县 中阳县 和顺县 左权县 壶关县 武乡县 平顺县
吉县 永和县 隰县 大宁县 汾西县 平陆县""".split())
PROVINCIAL = frozenset("""阳曲县 平鲁区 山阴县 离石区 柳林县 交口县 交城县 昔阳县 榆社县
沁源县 沁县 沁水县 陵川县 安泽县 乡宁县 浮山县 古县 蒲县 万荣县 夏县 垣曲县 闻喜县""".split())
_ALIASES = {"大同县": "云州区", "离石市": "离石区"}
_CITIES = r"(?:太原|大同|阳泉|长治|晋城|朔州|晋中|运城|忻州|临汾|吕梁)市"
_COUNTY = re.compile(r"^([\u4e00-\u9fff]{1,8}?(?:县|区|市))")
_PROJECT = re.compile(r"(?:项目名称|(?:项目)?建设地点|项目所在地)[：:]?(?:位于|在)?"
                      r"([^。；;，,、\n]{2,130})")
_DATE = re.compile(r"(20\d{2})\s*(?:年|[./-])\s*(\d{1,2})\s*(?:月|[./-])\s*(\d{1,2})\s*日?")
_AUTHORITY = re.compile(r"国家防灾减灾救灾委员会|国家减灾委员会|应急管理部|国家防汛抗旱总指挥部")
_RESPONSE = re.compile(r"(?:启动|提升为|调整为)[^。；]{0,75}"
                       r"(?:[一二三四1234ⅠⅡⅢⅣ]|I{1,3}|IV)级[^。；]{0,18}(?:救灾|救助|应急|响应)")
_DOCUMENT = re.compile(r"(?:〔|\[)20\d{2}(?:〕|\])\d+号|关于[^。；]{2,100}(?:通知|决定)")


def _canonical(name):
    return _ALIASES.get(name, name)


def local_address(value):
    return re.sub(r"^(?:山西省)?(?:" + _CITIES + r")?", "", value)


def _county_from(value):
    raw = local_address(re.sub(r"[\s：:]", "", value))
    match = _COUNTY.match(raw)
    if match and match[1] not in ("乡镇人民政府", "项目区", "项目县", "本县", "该县", "某县", "县城区"):
        return _canonical(match[1])
    return None


def _project_counties(blocks):
    locations = {}
    named = {}
    for block in blocks:
        if block.get("type") == "table" and not (ve.policy(block) or block.get("review_candidate")
                                                or block.get("evidence_status") == "ocr_pending"):
            for row_number, row in enumerate((block.get("table") or {}).get("cells") or [], 1):
                for label, value in zip(row, row[1:]):
                    label = re.sub(r"[\s：:]", "", str(label or ""))
                    if label not in ("项目名称", "项目建设地点", "建设地点", "项目所在地"):
                        continue
                    county = _county_from(str(value or ""))
                    if county:
                        target = named if label == "项目名称" else locations
                        target.setdefault(county, dict(ve.ref(block, f"{label}：{value}"), row=row_number))
        if not ve.document_text(block):
            continue
        raw = ve.text(block)
        for hit in _PROJECT.finditer(raw):
            county = _county_from(hit[1])
            if county:
                target = named if hit[0].startswith("项目名称") else locations
                target.setdefault(county, ve.ref(block, hit[0]))
    return locations or named


def _response_date(match):
    try:
        return date(*(int(value) for value in match.groups()))
    except ValueError:
        return None


def _recent_responses(blocks, counties, today):
    try:
        cutoff = today.replace(year=today.year - 3)
    except ValueError:  # 闰日按目标年份的 2 月末计算。
        cutoff = today.replace(year=today.year - 3, day=28)
    matches = {}
    for block in blocks:
        if not ve.document_text(block):
            continue
        raw = ve.text(block)
        flat = re.sub(r"\s+", "", raw)
        if not _AUTHORITY.search(flat) or not _DOCUMENT.search(flat):
            continue
        document_dates = {_response_date(hit) for hit in _DATE.finditer(flat)} - {None}
        for sentence in re.split(r"[。；]", flat):
            if not _RESPONSE.search(sentence) or re.search(r"拟启动|建议启动|未启动|演练|省级响应|市级响应|申请启动", sentence):
                continue
            if not (_AUTHORITY.search(sentence) or re.search(r"启动国家|国家[^，。；]{0,20}(?:启动|响应)", sentence)):
                continue
            dates = ({_response_date(hit) for hit in _DATE.finditer(sentence)} - {None}) or document_dates
            if len(dates) != 1:
                continue
            issued = next(iter(dates))
            if not cutoff <= issued <= today:
                continue
            for county in counties:
                names = [county] + [alias for alias, current in _ALIASES.items() if current == county]
                target = r"(?:针对|向|对|覆盖|涉及|范围包括|范围为)[^。；]{0,100}(?:" + "|".join(map(re.escape, names)) + ")"
                if re.search(target, sentence) and not re.search(r"不涉及|不包括|不适用|不含|未覆盖", sentence):
                    matches.setdefault(county, (issued, ve.ref(block, sentence if _DATE.search(sentence) else raw)))
    return matches


def check(project_blocks, response_blocks, leads=(), today=None):
    locations = _project_counties(project_blocks)
    today = today or date.today()
    unresolved = [county for county in locations if county not in NATIONAL | PROVINCIAL]
    responses = _recent_responses(response_blocks, unresolved, today) if unresolved else {}
    evidence = list(locations.values())
    parts = []
    for county in locations:
        if county in NATIONAL or county in PROVINCIAL:
            level = "国家级" if county in NATIONAL else "省级"
            parts.append(f"{county}命中本轮{level}脱贫县名单")
        elif county in responses:
            issued, ref = responses[county]
            parts.append(f"{county}有近三年国家四级及以上救灾应急响应依据（{issued.isoformat()}）")
            evidence.append(ref)
        else:
            parts.append(f"{county}未命中本轮名单，待查近三年国家救灾应急响应是否覆盖该县")
    verified = bool(locations) and all(county in responses for county in unresolved)
    if not parts:
        parts.append("尚未从项目名称或建设地点确认所属县（市、区），须先核实行政区划，再核对名单和受灾记录")
    if not verified:
        evidence.extend(leads)
    return dict(status="pass" if verified else "external", reason="；".join(parts) + "。", evidence=evidence)
