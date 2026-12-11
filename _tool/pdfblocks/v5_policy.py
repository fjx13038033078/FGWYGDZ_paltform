"""V5 的分项取证。外部名单、地图和附件真实性保留为待核验。"""
import re
from v5_priority import local_address

_VILLAGE = r"[\u4e00-\u9fffA-Za-z0-9]{1,16}村"
_COUNT = r"(\d[\d,，]*)\s*人"
_PLACE = re.compile(
    r"(?:^|[。；，、\n])\s*(?:\d+(?:\.\d+)*[.、]?\s*)?"
    r"(?:项目建设地点|建设地点|项目所在地|项目涉及\d*个?行政村)"
    r"(?:[^\S\n]*[：:]\s*|[^\S\n]*\n[^\S\n]*)([^。；\n]+)"
)


def review(blocks, groups, limit=40):
    rows = [(b.get("page_pdf"), b.get("text") or "") for b in blocks if b.get("type") == "text"]
    sentences = [(p, s.strip()) for p, t in rows for s in re.split(r"[。；\n]", t) if s.strip()]
    groups_by_id = {g["label"].split(" ", 1)[0]: g["any"] if g.get("script", True) else [] for g in groups}

    def evidence(key, defaults):
        terms = groups_by_id.get(key, defaults)
        return [{"page": p, "quote": s[:220]} for p, s in sentences
                if any(term in s for term in terms)][:5]

    def values(pattern, source=sentences):
        found = {}
        for page, sentence in source:
            for m in re.finditer(pattern, sentence):
                value = int(re.sub(r"[,，]", "", m[1]))
                found.setdefault(value, {"page": page, "quote": sentence[:220]})
        return found

    def single(found):
        return next(iter(found)) if len(found) == 1 else None

    sites = []
    county_hints = []
    location_blocks = sorted((b for b in blocks if b.get("type") == "text"), key=lambda b: bool(b.get("ocr_provenance")))
    native_sites = set()
    for block in location_blocks:
        page, text = block.get("page_pdf"), block.get("text") or ""
        for hit in _PLACE.finditer(text):
            for piece in re.split(r"[、,，]|和|及", hit[1]):
                piece = re.sub(r"^(?:项目(?:位于|坐落于|在)|位于|坐落于|为|在)\s*", "", piece.strip())
                piece = local_address(piece)
                match = re.fullmatch(r"(?:(?P<county>[\u4e00-\u9fff]{1,12}?[县市区]))?(?:(?P<town>[\u4e00-\u9fff]{1,12}?(?:乡镇|乡|镇)))?(?P<village>" + _VILLAGE + r")", piece)
                if match:
                    town, village = match["town"], match["village"]
                    if not block.get("ocr_provenance"):
                        native_sites.add((town, village))
                    elif town and not match["county"]:
                        matches = {t for t, v in native_sites if v == village and t and town.endswith(t)}
                        if len(matches) == 1:
                            town = matches.pop()
                    site = (town, village, page)
                    if match["county"] and match["county"] not in county_hints:
                        county_hints.append(match["county"])
                    if not any((t, v) == site[:2] for t, v, _ in sites):
                        sites.append(site)
    names = list(dict.fromkeys(v for _, v, _ in sites))
    planned_source = [(p, sentence) for p, text in rows for sentence in re.split(r"[。；]", text)]
    planned = values(r"(?:计划|拟|预计)\s*(?:吸纳|带动)[^，。；\d]{0,16}" + _COUNT, planned_source)
    village_counts = values(r"涉及\s*(\d+)\s*个(?:行政)?村")
    expected = single(village_counts)
    villages = []
    for name in names:
        scoped = [(p, s) for p, s in sentences if re.search(r"(?:^|[，、：:\s])" + re.escape(name) + r"(?:[，、：:\s]|现|有|的|常住|户籍|净流出|外出务工)", s)
                  and len(re.findall(_VILLAGE, s)) == 1]
        resident = values(r"常住人口\s*(?:为|有|共|约|[：:])?\s*" + _COUNT, scoped)
        household = values(r"户籍人口\s*(?:为|有|共|约|[：:])?\s*" + _COUNT, scoped)
        outflow = values(r"净流出人口\s*(?:为|有|共|约|[：:])?\s*" + _COUNT, scoped)
        workers = values(r"外出务工人口(?:总数)?\s*(?:为|有|共|约|[：:])?\s*" + _COUNT, scoped)
        pop, registered = single(resident), single(household)
        net, away = single(outflow), single(workers)
        net_ratio = 100 * net / registered if registered and net is not None else None
        away_ratio = 100 * away / pop if pop and away is not None else None
        villages.append({"name": name, "resident": pop, "resident_values": list(resident),
                         "population_evidence": list(resident.values()),
                         "household": registered, "net_outflow": net, "away_workers": away,
                         "net_ratio": round(net_ratio, 2) if net_ratio is not None else None,
                         "away_ratio": round(away_ratio, 2) if away_ratio is not None else None,
                         "net_over_limit": net_ratio > limit if net_ratio is not None else None,
                         "away_over_limit": away_ratio > limit if away_ratio is not None else None,
                         "relocation_hint": next((s[:150] for _, s in scoped if re.search(r"搬迁撤并|撤并类村庄", s)), "")})

    duplicate_names = len({(t, v) for t, v, _ in sites if t}) > len(names)
    complete = bool(villages and expected == len(names) and not duplicate_names
                    and all(v["resident"] is not None for v in villages))
    total = sum(v["resident"] for v in villages) if complete else None
    jobs = single(planned)
    if total is None or jobs is None:
        pop_status, pop_reason = "manual", "村名清单、逐村常住人口或计划用工人数未核齐，暂不合计。"
    elif total == jobs:
        pop_status, pop_reason = "fail", "常住人口与计划吸纳人数相等，未满足严格大于的要求。"
    elif total < jobs:
        pop_status, pop_reason = "fail", f"已核齐项目村常住人口 {total} 人，少于计划吸纳 {jobs} 人。"
    else:
        pop_status, pop_reason = "pass", f"已核齐项目村常住人口 {total} 人，大于计划吸纳 {jobs} 人。"

    towns = sorted({town for town, _, _ in sites if town})
    towns_complete = bool(expected == len(names) and sites and all(t for t, _, _ in sites))
    disaster = evidence("5-4", ["受灾", "灾情", "灾前", "灾后", "应急管理", "救助应急响应"])
    priority = evidence("5-1", ["重点帮扶县", "行政区划代码", "四级响应", "救助应急响应"])
    supplements = evidence("5-5", ["净流出", "户籍人口", "搬迁撤并", "撤并类村庄"])
    empty = evidence("5-6", ["空心村", "外出务工人口"])
    def item(id_, title, status, reason, ev=()):
        return {"id": id_, "title": title, "status": status, "reason": reason, "evidence": list(ev)}
    return {
        "items": [
            item("5-1", "重点地区", "external", "核对国家／省级重点帮扶县名单和近三年国家四级及以上救助应急响应记录；正文自述只作线索。", priority),
            item("5-2", "项目村人口与计划用工", pop_status, pop_reason, planned.values()),
            item("5-3", "建设地点与相邻性", "pass" if towns_complete and len(towns) == 1 else "external" if len(towns) >= 2 else "manual",
                 "项目村已列齐且均在同一乡镇。" if towns_complete and len(towns) == 1 else
                 "检出多个乡镇，须按行政边界核对相邻性。" if len(towns) >= 2 else "地点清单或乡镇归属未核齐。"),
            item("5-4", "受灾材料", "manual" if disaster else "skip",
                 "已找到受灾或响应线索，核查受灾叙述、应急部门材料的级别／时间／机关、灾前灾后对比。" if disaster else
                 "当前文本未检出受灾线索，暂未触发；扫描附件仍需核验。", disaster),
            item("5-5", "净流出与搬迁撤并", "advisory", f"分别查看净流出人口÷户籍人口是否超过{limit:g}%，以及是否列入搬迁撤并分类。仅提示。", supplements),
            item("5-6", "空心村辅助口径", "advisory", f"分别查看外出务工人口÷常住人口是否超过{limit:g}%。缺数据不判定，仅提示。", empty),
        ],
        "villages": villages, "sites": [{"town": t, "village": v, "page": p} for t, v, p in sites],
        "county_hints": county_hints, "towns": towns, "declared_village_count": expected,
        "declared_village_counts": sorted(village_counts),
        "region_codes": sorted({m[1] for _, s in sentences
                                for m in re.finditer(r"行政区划代码\s*[：:]?\s*(\d{6})(?!\d)", s)}),
        "resident_total": total, "planned_workers": jobs, "planned_values": list(planned),
        "hollow_percent": limit,
    }
