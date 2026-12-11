"""V5：区分项目村人口、意愿摸底和实际拟吸纳构成。"""
import re

import rule_config
import v5_policy
import v5_priority
import veto_evidence


NUMBER = r"([0-9]+(?:[,，][0-9]{3})*)"
RESIDENT = re.compile(
    r"(?:在村常住户|常住人口|常驻人口|常住户数|常住户)(?:数量|共计|为|共|有|约|[：:])*"
    r"(?:[0-9,，]+户[、,，]?)?" + NUMBER + r"(?:人|口)(?!口)"
)
POVERTY = re.compile(r"脱贫人口[：:为共计]*" + NUMBER + r"户[、,，]?" + NUMBER + r"人")
JOBS = re.compile(
    r"(?:(?:计划|拟|预计|可|将)(?:吸纳|带动)|项目实施期间吸纳|(?:计划)?(?:吸纳务工|带动就业)人数[：:为])"
    r"(?:当地|本地|项目村|项目区|农村|群众|劳动力|劳动者|就业|务工|有(?:劳动力和)?就业意[向愿]的?|"
    r"劳务用工人员|人数|共计|共|为|：|:){0,10}" + NUMBER + r"人(?!次)"
)
GROUP = re.compile(
    r"(脱贫人口(?:和|及|、)防返贫监测对象|返乡农民工|脱贫人口(?:（含易地搬迁脱贫人口）)?|已脱贫人口|脱贫户|防止返贫(?:致贫)?监测对象|防返贫监测(?:对象|户)"
    r"|易地(?:扶贫)?搬迁(?:脱贫)?人口|边缘易致贫户|突发严重困难户"
    r"|其他农村低收入人口|农村低收入人口(?:和城镇相关失业人员)?|低收入人口|城镇相关失业人员"
    r"|家庭经济困难高校毕业生|高校毕业生|未就业退役军人|未就业退役人口|退役军人|轻度残疾人口|残疾人|普通群众|一般户)"
    r"[：:为共约]*?" + NUMBER + r"人(?!次)"
)
# 总人口未必是户籍人口；不要换名当作户籍分母。
HOUSEHOLD = re.compile(r"户籍人口(?:数量|共计|为|共|有|约|[：:])*(?:[0-9,，]+户[、,，]?)?" + NUMBER + r"(?:人|口)(?!口|次)")
TRAINING = re.compile(r"(?:开展)?(?:技能培训|岗前培训|培训当地群众|培训群众|培训人数)[：:为共约]*?" + NUMBER + r"人(?!次)")
SITE = re.compile(
    r"(?:项目建设地点|建设地点)[：:]?(?:(?:项目)?(?:位于|坐落于|为|在))?"
    r"((?:[^。；;，,、]{1,55}?[乡镇])[^。；;，,、]{1,22}?村)"
    r"(?=$|[。；;，,、（(]|[一二三四五六七八九十0-9]+[、.])"
)
INTENT = re.compile(r"有(?:就业|务工)?(?:意向|意愿)(?:的|参与|参加)[^。；;，,\d]{0,42}?" + NUMBER + r"人(?!次)")
NOT_PLAN = re.compile(r"摸底|意愿|意向调查|户籍|培训人数|受访|调查对象|上年度|上一年度|往年|实际已|已完成|假设|例如")
PARTS = re.compile(r"(?:其中|包括|人员构成(?:为)?)[：:,，]?")
ACTION = re.compile(r"^(?:[（(]?\d+[）).、])?(?:其中[：:]?)?(?:带动|吸纳|拟吸纳|计划吸纳)?")


def _int(value):
    return int(value.replace(",", "").replace("，", ""))


def _unique(refs, limit=12):
    return list({(x.get("block_id"), x["page"], x.get("table_row"), x["quote"]): x
                 for x in refs}.values())[:limit]


def _span(block, raw, offsets, start, end):
    return veto_evidence.ref(block, raw[offsets[start]:offsets[end - 1] + 1])


def _flat(value):
    return re.sub(r"\s+", "", str(value or ""))


def _profile_heading(flat, names):
    """A nearby named profile heading may qualify 该村 on the same physical page."""
    m = re.fullmatch(r"(?:\d+[.、]|[（(][一二三四五六七八九十\d]+[）)])?([^。；]{1,28}?[村乡镇县])(?:基本情况|基本概况|概况)", flat)
    if m:
        return next((n for n in names if m[1].endswith(n)), False)
    return None


def _profile_context(flat,names):
    """仅具体村的村情引导句可承接全村；建设地点并列村名不是人口归属。"""
    hits=[(m.start(),name) for name in names for m in re.finditer(re.escape(name)+r'(?=地处|隶属|位于|全村|现有|共有|常住人口|户籍人口)',flat)]
    return max(hits)[1] if hits else None


def _village_before(flat, offset, names, heading):
    """Assign a numeric claim to a declared village, not a town, neighbour or design capacity."""
    if not names:
        return None
    parts = re.split(r"[。；;]", flat[:offset])
    clause = parts[-1]
    nonscope = r"服务人口|设计人口|防护标准|全[县乡镇市区]|全县域|乡镇合计|城乡|全项目区"
    if re.search(nonscope, clause):
        return None
    subject = re.compile(r"(?:^|[，,：:])((?:[\u4e00-\u9fff]{1,24}?[村镇乡县]))"
                         r"(?=常住|常驻|户籍|总人口|现有|共有|始建|位于|的|[，,：:]|$)")
    generic = {"本村", "该村", "全村", "项目村"}
    direct = list(subject.finditer(clause))
    if direct:
        label = direct[-1][1]
        if label not in generic:
            return next((n for n in names if label.endswith(n)), None)
    # “该村户籍……，常住……” can follow a named 村概况; don't let that heading
    # override an explicitly different subject earlier in this paragraph.
    if any(word in clause for word in ("项目村", "全村", "本村", "该村", "村内")):
        earlier = [m[1] for s in parts[:-1] for m in subject.finditer(s) if m[1] not in generic]
        profile=_profile_context(flat[:offset],names)
        if profile and (not earlier or flat[:offset].rfind(profile)>flat[:offset].rfind(earlier[-1])):return profile
        if earlier:
            return next((n for n in names if earlier[-1].endswith(n)), None)
        return heading or (next(iter(names)) if heading is None and len(names) == 1 else None)
    if heading and not any(re.search(nonscope, p) for p in parts[:-1]):
        return heading
    return None


def _project_plan(flat, match, villages):
    prefix = re.split(r"[。；;,，]", flat[:match.start()])[-1]
    if NOT_PLAN.search(prefix) or re.search(r"全[乡镇县市区]|县域|全县域|各村|(?:不再?|未|尚未)$", prefix):
        return False
    village = re.search(r"([\u4e00-\u9fff]{1,18}村)(?:拟|预计)?$", prefix)
    return not village or len(villages) == 1 and (
        village[1] in {"项目村", "该村", "本村", "全村"} or village[1].endswith(next(iter(villages))))


def _add_groups(observation, text, make_ref):
    """Only consume adjoining enumerated parts, stopping at the first change of subject."""
    start = 0
    for piece in re.split(r"([。；;、]|(?<!\d)[,，]|[,，](?!\d))", text):
        pos = start
        start += len(piece)
        if not piece or re.fullmatch(r"[。；;、,，]", piece):
            continue
        action = ACTION.match(piece)
        group = GROUP.match(piece, action.end())
        if not group:
            if re.match(r"^(?:约?可(?:获[取得]|获得)|预计(?:获得|发放)|劳务报酬)", piece):
                continue  # the remuneration cell/phrase between group counts
            break
        name = group[1].split("（", 1)[0]
        name = {"已脱贫人口": "脱贫人口", "防止返贫监测对象": "防返贫监测对象",
                "防止返贫致贫监测对象": "防返贫监测对象"}.get(name, name)
        values = observation["groups"].setdefault(name, {})
        values.setdefault(_int(group[2]), []).append(make_ref(pos + group.start(), pos + group.end()))


def _table_rows(block, tables):
    """Recover headers only via an adjacent, compatible continuation, preserving original row numbers."""
    table = block.get("table") or {}
    cells = table.get("cells") or []
    hblock, seen = block, set()
    while not (hblock.get("table") or {}).get("header"):
        key = (hblock.get("table") or {}).get("continued_from")
        prev = tables.get(key)
        if (not prev or key in seen or prev.get("page_pdf") != (hblock.get("page_pdf") or 0) - 1
                or (prev.get("chapter_path") and hblock.get("chapter_path") and prev["chapter_path"] != hblock["chapter_path"])
                or (prev.get("table") or {}).get("continued_to") not in (None, hblock.get("block_id"))):
            return
        seen.add(key)
        hblock = prev
    headers = [str(x or "") for x in hblock["table"]["header"]]
    for i, row in enumerate(cells, 1):
        if len(row) != len(headers):
            continue
        row = [str(x) if x is not None else "" for x in row]
        yield dict(veto_evidence.ref(block, " | ".join(row)), table_row=i, header=headers,
                   header_page=hblock.get("page_pdf"), header_block_id=hblock.get("block_id"), cells=row)


def _table_facts(block, tables, villages, jobs, observations, population, household):
    for ref in _table_rows(block, tables):
        headers, row = ref["header"], ref["cells"]
        def col(pattern):
            hits = [i for i, x in enumerate(headers) if re.fullmatch(pattern, _flat(x))]
            return hits[0] if len(hits) == 1 else None
        unit = col(r"单位|计量单位")
        village = col(r"(?:行政)?村(?:名|名称)?|项目村")
        if village is not None:
            name = _flat(row[village])
            if name in villages:
                for term, field in (("常住人口", population), ("户籍人口", household)):
                    pos = col(('(?:常住人口|常驻人口)' if term=='常住人口' else term) + r"(?:[（(]人[）)])?")
                    if pos is None:
                        continue
                    # “万/户”等口径不可与人数相混；没有明文单位就暂不采数。
                    raw = _flat(row[pos])
                    if not (raw.endswith("人") or re.search(r"[（(]人[）)]", headers[pos])
                            or unit is not None and _flat(row[unit]) == "人"):
                        continue
                    count = re.fullmatch(NUMBER + r"人?", raw)
                    if count:
                        field.setdefault(name, {}).setdefault(_int(count[1]), []).append(ref)
        qty = col(r"数量|人数(?:[（(]人[）)])?|计划人数|拟吸纳人数")
        label = col(r"项目类别|类别|项目|指标名称|名称|项目名称|项目内容|指标")
        note = col(r"备注|说明|人员构成")
        if None in (qty, label) or unit is None and "人数" not in headers[qty]:
            continue
        if unit is not None and _flat(row[unit]) != "人":
            continue
        job_label = r"(?:(?:本|该)项目)?(?:预计|可|计划|拟)?(?:吸纳|带动)(?:劳动[力者]|务工|就业|人数|群众|人员){1,4}"
        count = re.fullmatch(NUMBER + r"人?", _flat(row[qty]))
        if not count or not re.fullmatch(job_label, _flat(row[label])):
            continue
        if village is not None and _flat(row[village]) not in ("合计", "项目合计") and not (
                len(villages) == 1 and _flat(row[village]) in villages):
            continue
        ref.update(unit="人", remarks=row[note] if note is not None else "")
        obs = dict(planned=_int(count[1]), total_ref=ref, groups={})
        if note is not None and not NOT_PLAN.search(ref["remarks"]):
            _add_groups(obs, _flat(ref["remarks"]), lambda a, z: ref)
        jobs.setdefault(obs["planned"], []).append(ref)
        observations.append(obs)


def _breakdown(observations, planned):
    selected = [o for o in observations if o["planned"] == planned and o["groups"]]
    candidates = {}
    for obs in selected:
        for name, values in obs["groups"].items():
            for value, refs in values.items():
                candidates.setdefault(name, {}).setdefault(value, []).extend(refs)
    counts = {k: next(iter(v)) for k, v in candidates.items() if len(v) == 1}
    parts_sum = None
    if planned is None:
        status = "plan_unresolved"
    elif not selected:
        status = "no_breakdown"
    elif any(len(values) != 1 for values in candidates.values()):
        status = "conflicting"
    elif not any(set(o["groups"]) == set(counts) for o in selected):
        status = "incomplete_sources"  # never create a complete list by pooling unrelated excerpts
    else:
        parts_sum = sum(counts.values())
        status = "matches" if parts_sum == planned else "short" if parts_sum < planned else "over"
    refs = _unique([o["total_ref"] for o in selected if o["total_ref"].get("table_row")] +
                   [e for v in candidates.values() for xs in v.values() for e in xs] +
                   [o["total_ref"] for o in selected], 22)
    return dict(groups=counts, group_sum=parts_sum, balance=status, candidates={
        k: [{"count": n, "evidence": _unique(xs)} for n, xs in v.items()] for k, v in candidates.items()
    }), refs


def evaluate(blocks, vols):
    from current_veto import result
    import v3_sources
    documents=v3_sources.documents(blocks)
    blocks=[b for b in blocks if b.get('role')!='approval_auto_ocr']

    cfg = rule_config.rule("V5")
    volumes = veto_evidence.volume_map(vols)
    report = veto_evidence.pages_of(volumes.get("ky_text"))
    approval = veto_evidence.pages_of(volumes.get("ky_pf"))
    design_approval_pages={b['page_pdf'] for b in documents.get('design',[])} or veto_evidence.pages_of(volumes.get('cs_pf'))
    scoped = [b for b in blocks if not veto_evidence.policy(b) and b.get("type") in ("text", "table")
              and not b.get('review_candidate') and b.get('evidence_status')!='ocr_pending'
              and b.get('page_pdf') not in design_approval_pages
              and (not report or b.get("page_pdf") in report | approval)]
    known={b.get('block_id') for b in scoped}
    scoped.extend(b for b in documents.get('feasibility',[]) if b.get('block_id') not in known)
    base = v5_policy.review(scoped, cfg.get("keyword_groups", []))
    sites, population, household_pop, poverty, jobs, trainings = {}, {}, {}, {}, {}, {}
    villages = {v["village"] for v in base["sites"]}
    expected = base.get("declared_village_count")
    coverage_ok = (len(base["declared_village_counts"]) <= 1
                   and len(villages) == (expected if expected is not None else len(villages)))
    if len({(re.sub(r'^.*[县市区]','',v["town"]), v["village"]) for v in base["sites"] if v["town"]}) > len(villages):
        coverage_ok = False
    observations, willing, willing_observations = [], {}, []
    tables = {b["block_id"]: b for b in scoped if b["type"] == "table" and b.get("block_id")}
    listing, needs_marker, last, heading, heading_at = None, False, None, None, None
    for b in scoped:
        where = (b.get("page_pdf"), tuple(b.get("chapter_path") or ()))
        if b["type"] == "table":
            listing = None
            _table_facts(b, tables, villages, jobs, observations, population, household_pop)
            continue
        raw = veto_evidence.text(b)
        offsets = [i for i, ch in enumerate(raw) if not ch.isspace()]
        flat = "".join(raw[i] for i in offsets)
        def source(start, end):
            return _span(b, raw, offsets, start, end)
        if heading_at != where and not (heading_at and heading_at[0] is not None and where[0]==heading_at[0]+1 and heading_at[1]==where[1]):
            heading = None
        found_heading = _profile_heading(flat, villages)
        if found_heading is not None or b.get("role") == "heading":
            heading, heading_at = found_heading, where
        for m in SITE.finditer(flat):
            if re.match(r"[、，,及和][^。；;]{1,28}村", flat[m.end():]):
                if len(villages) <= 1:
                    coverage_ok = False
                continue
            site=v5_priority.local_address(re.sub(r'^(?:项目)?(?:位于|坐落于|为|在)','',m[1]).lstrip('·．.、'))
            matches = []
            for known_site in base['sites']:
                core=(known_site.get('town') or '')+known_site['village']
                prefix=site[:-len(core)] if core and site.endswith(core) else None
                if prefix is None:
                    continue
                if prefix in ['',*base['county_hints']] or (known_site.get('town') and b.get('ocr_provenance')
                                                           and not re.search(r'[县区市]',prefix)):
                    matches.append(core)
            if matches:
                core=max(matches,key=len)
                county=base['county_hints'][0] if len(base['county_hints'])==1 else ''
                site=county+core
            sites.setdefault(site, []).append(source(*m.span()))
        if listing is not None:
            marker = PARTS.match(flat)
            if last != where or needs_marker and not marker or NOT_PLAN.search(flat):
                listing = None
            else:
                needs_marker = False
                pos = marker.end() if marker else 0
                piece = flat[pos:]
                if piece and GROUP.match(piece, ACTION.match(piece).end()):
                    _add_groups(listing, piece, lambda a, z: source(pos+a, pos+z))
                    if piece.endswith("。"):
                        listing = None
                elif piece or not marker:
                    listing = None
        last = where
        anchors = [m for m in JOBS.finditer(flat) if _project_plan(flat, m, villages)]
        for n, m in enumerate(anchors):
            listing = None
            count = _int(m[1])
            obs = dict(planned=count, total_ref=source(*m.span()), groups={})
            jobs.setdefault(count, []).append(obs["total_ref"])
            observations.append(obs)
            tail = flat[m.end():anchors[n+1].start() if n + 1 < len(anchors) else None]
            marker = PARTS.search(tail, 0, 170)
            if marker and not NOT_PLAN.search(tail[:marker.end()]):
                offset = m.end() + marker.end()
                _add_groups(obs, tail[marker.end():], lambda a, z: source(offset+a, offset+z))
                if marker.end() == len(tail) or obs["groups"] and tail.endswith(("；", ";", "、", "，", ",")):
                    listing, needs_marker = obs, False
            elif not tail.strip("。；;，,"):
                listing, needs_marker = obs, True
        for m in INTENT.finditer(flat):
            if not any(a.start() <= m.start() < a.end() for a in anchors):
                willing.setdefault(_int(m[1]), []).append(source(*m.span()))
                obs=dict(planned=_int(m[1]),total_ref=source(*m.span()),groups={})
                willing_observations.append(obs)
                stop=next((a.start() for a in anchors if a.start()>m.end()),len(flat))
                tail=flat[m.end():stop]
                marker=PARTS.search(tail,0,170)
                if marker:
                    offset=m.end()+marker.end()
                    _add_groups(obs,tail[marker.end():],lambda a,z:source(offset+a,offset+z))
                    if marker.end()==len(tail) or obs['groups'] and tail.endswith(('；',';','、','，',',')):
                        listing,needs_marker=obs,False
        for rx, field in ((RESIDENT, population), (HOUSEHOLD, household_pop), (POVERTY, poverty)):
            for m in rx.finditer(flat):
                name = _village_before(flat, m.start(), villages, heading)
                if name:
                    start = max(flat.rfind(p, 0, m.start()) for p in "。；;") + 1
                    key = (_int(m[1]), _int(m[2])) if rx is POVERTY else _int(m[1])
                    field.setdefault(name, {}).setdefault(key, []).append(source(start, m.end()))
        for m in TRAINING.finditer(flat):
            trainings.setdefault(_int(m[1]), []).append(source(*m.span()))
        context=_profile_context(flat,villages)
        if context:heading,heading_at=context,where

    def check(id_, title, status, reason, refs=()):
        return dict(id=id_, title=title, status=status, reason=reason, evidence=_unique(refs))

    site_names = set(sites)
    if (base.get("declared_village_count") or 0) > len(site_names) or len(base["sites"]) > len(site_names):
        site_names = set()
    total = (sum(next(iter(v)) for v in population.values()) if villages and coverage_ok
             and set(population) == villages and all(len(v) == 1 for v in population.values()) else None)
    residents = [e for nums in population.values() for xs in nums.values() for e in xs]
    household_refs = [e for nums in household_pop.values() for xs in nums.values() for e in xs[:2]]
    planned = next(iter(jobs)) if len(jobs) == 1 else None
    job_refs = [e for xs in jobs.values() for e in xs]
    hh_vals = sorted({n for values in household_pop.values() for n in values}) if len(villages) == 1 else []
    hh_aggregate=(sum(next(iter(v)) for v in household_pop.values()) if villages and coverage_ok
                  and set(household_pop)==villages and all(len(v)==1 for v in household_pop.values()) else None)
    if total is None or planned is None:
        state = "manual"
        if total is None and planned is not None and hh_vals:
            why = f"已检出项目村户籍人口 {'/'.join(str(x) for x in hh_vals[:3])} 人，但报告未明确体现项目村常住人口，无法判断是否大于计划吸纳 {planned} 人。"
        else:
            why = "未核齐同一项目范围的项目村常住人口与计划吸纳人数。"
        if any(len(v) > 1 for v in population.values()) or len(jobs) > 1 or not coverage_ok:
            why += "存在多个候选人数，须先区分行政村、计划版本或统计时点。"
    elif planned == 0:
        state, why = "manual", "文本计划吸纳人数为 0，须核对是否为实际申报计划及其就业带动说明。"
    else:
        state = "pass" if total > planned else "fail"
        hh_prefix = f"项目村户籍人口合计 {hh_aggregate} 人，" if hh_aggregate is not None else ""
        why = f"{hh_prefix}项目村常住人口 {total} 人 {'＞' if total > planned else '＜' if total < planned else '＝'} 计划吸纳 {planned} 人。"
        if total == planned:
            why += "人数相等，未满足严格大于的要求。"
    parts, group_refs = _breakdown(observations, planned)
    candidate_breakdowns=[]
    if planned is None:
        for count in sorted({o['planned'] for o in observations if o['groups']}):
            found,refs=_breakdown(observations,count)
            candidate_breakdowns.append(dict(total=count,**found,evidence=refs))
            group_refs.extend(refs)
    breakdown_str = "、".join(f"{k} {v} 人" for k, v in parts["groups"].items())
    if parts["balance"] in ("matches", "short", "over"):
        match = "与" if parts["balance"] == "matches" else "与总数不符："
        v5_2_reason = (f"拟吸纳人员构成：{breakdown_str}；分项合计 {parts['group_sum']} 人，"
                       f"{match}计划吸纳 {planned} 人" + ("一致。" if parts["balance"] == "matches" else "。")
                       + "人数加总不证明人员无重叠，身份及口径仍待核。")
    elif parts["balance"] == "conflicting":
        v5_2_reason = "同一拟吸纳总数下存在同类人群分项人数不一致，不能汇总：" + "、".join(
            f"{k} " + "/".join(str(x["count"]) for x in vs) + " 人"
            for k, vs in parts["candidates"].items() if len(vs) > 1) + "。"
    elif parts["balance"] == "incomplete_sources":
        v5_2_reason = "多处拟吸纳人员分项只取得各自的部分清单，不拼接为完整构成。"
    elif candidate_breakdowns:
        v5_2_reason='存在多个计划人数口径，暂不合并；已取得候选重点群体分布：'+'；'.join(
            str(row['total'])+'人口径下，'+'、'.join(f'{name}{count}人' for name,count in row['groups'].items()) for row in candidate_breakdowns)+'。须核对阶段或计划版本，不能据此说材料未列分布。'
    else:
        v5_2_reason = "未在拟吸纳人数下取得可归属的重点群体分项构成；意愿摸底、村情总量和按工种分配不能替代。"
    willing_details=[];willing_refs=[]
    for count in sorted(willing):
        data,refs=_breakdown(willing_observations,count)
        willing_details.append(dict(total=count,**data))
        willing_refs.extend(refs)
        if data['groups']:
            groups='、'.join(f'{k} {n} 人' for k,n in data['groups'].items())
            v5_2_reason+=f"摸底意愿 {count} 人的重点群体构成已检出：{groups}。"
            if data['group_sum'] is not None:v5_2_reason+=f"分项合计 {data['group_sum']} 人，"+('与摸底人数一致。' if data['balance']=='matches' else '与摸底总数不一致。')
        else:v5_2_reason+=f"摸底意愿人数 {count} 人已单列。"
    if willing:
        v5_2_reason+='上述为摸底意愿口径，不能直接替代计划吸纳人员的重点群体构成。'
        if any(x['groups'] for x in willing_details) and parts['balance']=='no_breakdown':
            v5_2_reason=v5_2_reason.replace('未在拟吸纳人数下取得可归属的重点群体分项构成；意愿摸底、村情总量和按工种分配不能替代。',
                f'摸底重点群体数据已检出；计划吸纳 {planned} 人的重点群体分类尚未明确，工种分类不能替代。')
    checks = [
        check("V5-1", "常住人口与吸纳人数", state, why, residents + job_refs + household_refs),
        check("V5-2", "拟吸纳人员的重点群体构成", "manual", v5_2_reason, group_refs + job_refs[:1] +
              willing_refs + [xs[0] for xs in willing.values()]),
    ]
    checks[0].update(resident_total=total, planned_workers=planned, planned_values=sorted(jobs),
                     household_total=hh_aggregate,
                     project_villages=sorted(villages),
                     resident_by_village={k: sorted(v) for k, v in population.items()},
                     household_by_village={k: sorted(v) for k, v in household_pop.items()})
    checks[1].update(parts, planned_workers=planned, willing_values=sorted(willing),willing_breakdowns=willing_details)
    if parts['balance']=='matches':checks[1]['status']='pass'
    design_jobs={}
    for b in documents.get('design',[]):
        s=_flat(veto_evidence.text(b))
        for m in JOBS.finditer(s):design_jobs.setdefault(_int(m[1]),[]).append(veto_evidence.ref(b))
    if design_jobs:
        dc=next(iter(design_jobs)) if len(design_jobs)==1 else None
        ds='manual' if total is None or dc is None else 'pass' if total>dc else 'fail'
        dr=(f'初设批复带动就业{dc}人；' if dc is not None else '初设批复带动人数存在不同候选；')+(f'项目村常住人口{total}人，'+('大于' if total>dc else '不大于')+'初设批复人数。' if total is not None and dc is not None else '缺少可唯一确认的项目村常住人口或初设人数，无法比较。')
        checks.append(check('V5-1-design','初设批复人口与就业人数',ds,dr,residents+[e for xs in design_jobs.values() for e in xs]))
    if planned is not None and len(trainings) == 1:
        tr_val = next(iter(trainings))
        if tr_val != planned:
            checks.append(check(
                "V5-7", "吸纳人数与技能培训人数口径对照", "manual",
                f"计划吸纳务工 {planned} 人，文本技能培训 {tr_val} 人，两者人数不一致，请核对培训覆盖口径。",
                job_refs[:2] + trainings[tr_val][:2],
            ))
    conflicting_poverty = {n: v for n, v in poverty.items() if len(v) > 1}
    if conflicting_poverty:
        versions = [f"{village} {h} 户 {n} 人（p{refs[0]['page']}）" for village, values in conflicting_poverty.items()
                    for (h, n), refs in values.items()]
        checks.append(check("V5-3", "村情数据不同版本", "manual",
                            "项目村材料中的脱贫人口有不同记载：" + "、".join(versions) +
                            "。请核对统计时点、来源和口径；不影响已独立核出的常住人口比较。",
                            [e for values in conflicting_poverty.values() for xs in values.values() for e in xs]))
    import v5_extensions
    area = v5_priority.check(scoped, blocks, base["items"][0]["evidence"])
    checks.append(check("V5-4", "重点地区", area["status"], area["reason"], area["evidence"]))
    location = base["items"][2]
    locations = list(sites)
    for village in base["sites"]:
        name = (village["town"] or "") + village["village"]
        if not any(site.endswith(name) for site in locations):
            locations.append(name)
    location_status = "pass" if len(site_names) == 1 else location["status"]
    location_reason = f"建设地点原文指向 {next(iter(site_names))}。" if len(site_names) == 1 else location["reason"]
    if len(villages) > 1 or len(site_names) > 1:
        location_status = "external"
        location_reason = "已定位多处建设地点，须核验涉及乡镇、行政村的归属及相邻性。跨不相邻乡镇的，按建设地点过于分散核查。"
    if locations and location_status != "pass":
        location_reason = "建设地点：" + "、".join(locations) + "。" + location_reason
    refs = [e for xs in sites.values() for e in xs]
    for village in base["sites"]:
        if any(e["page"] == village["page"] and village["village"] in e["quote"] for e in refs):
            continue
        block = next((b for b in scoped if b.get("page_pdf") == village["page"]
                      and "建设地点" in veto_evidence.text(b) and village["village"] in veto_evidence.text(b)), None)
        if block:
            refs.append(veto_evidence.ref(block))
    checks.append(check("V5-5", "建设地点与相邻性", location_status, location_reason, refs))
    hh_total=(sum(next(iter(v)) for v in household_pop.values()) if villages and coverage_ok
              and set(household_pop)==villages and all(len(v)==1 for v in household_pop.values()) else None)
    checks.append(v5_extensions.population_check(hh_total,total,household_refs+residents))
    disaster = v5_extensions.disaster_check(scoped)
    leads = disaster["lead_evidence"] or disaster["document_evidence"]
    narrative = disaster["narrative_evidence"]
    lead_text = ("检出项目受灾叙述。" if narrative else "检出救灾响应或灾前灾后线索，仍须核对是否涉及本项目。"
                 if leads else "全文未检出本项目受灾叙述或国家救灾应急响应线索。")
    if narrative:
        excerpt = re.sub(r"\s+", " ", narrative[0]["quote"]).strip()
        lead_text += " 原文提到“" + excerpt[:100] + ("…" if len(excerpt) > 100 else "") + "”。"
    checks.append(check("V5-6-leads", "灾害线索", "pass" if narrative else "manual" if leads else "not_applicable",
                        lead_text, leads))
    if disaster["disaster_document_located"]:
        proof = "已检出国家四级及以上救灾应急响应文件线索，须核验文件及覆盖地区、时间。"
    else:
        proof = "未检出可确认的国家四级及以上救灾应急响应证明材料。"
    if not leads:
        proof += " 本项目未触发受灾附加材料要求。"
    else:
        remaining = [field for field in disaster["missing_fields"] if not field.startswith("国家启动")]
        if remaining:
            proof += " 仍需核对" + "、".join(remaining) + "。"
    if disaster["comparison_located"]:
        proof += " 已定位灾前、灾后对比描述，页码见原文。"
    checks.append(dict(disaster, title="受灾证明材料及灾前灾后对比", reason=proof,
                       evidence=_unique(disaster["document_evidence"] + disaster["before_evidence"] + disaster["after_evidence"])))
    group_inventory=v5_extensions.group_inventory(scoped,GROUP)
    checks[1]['searched_groups']=group_inventory
    checks[1]['candidate_breakdowns']=candidate_breakdowns
    order = ["V5-4", "V5-2", "V5-1", "V5-1-design", "V5-5", "V5-6-leads", "V5-6", "V5-8", "V5-3", "V5-7"]
    checks.sort(key=lambda c: order.index(c["id"]))
    detail = [dict(name=c["title"] + "：" + c["reason"],
                   ok={"pass": True, "fail": False}.get(c["status"]),
                   page=c["evidence"][0]["page"] if c["evidence"] else None)
              for c in checks]
    reason = " ".join([why, v5_2_reason] + [c["reason"] for c in checks if c["id"] in ('V5-4','V5-3','V5-8','V5-6-leads','V5-6')])
    statuses = {c["status"] for c in checks if c.get("affects_decision", True)}
    state = "fail" if "fail" in statuses else "pass" if statuses <= {"pass", "not_applicable"} else "manual"
    out = result(state, reason, detail,
                 _unique([e for c in checks for e in c["evidence"]], 28))
    out["business_checks"] = checks
    out['phase_employment']={'feasibility':sorted(jobs),'design_approval':sorted(design_jobs)}
    return out
