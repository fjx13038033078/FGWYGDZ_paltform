"""造价依据对照、以及本项目承接方式和劳务主体的一致性核查。"""

import re
from collections import defaultdict
from decimal import Decimal

import current_veto
import decision_documents
import veto_evidence as ve
import village_delivery


def _flat(value):
    return re.sub(r"\s+", "", str(value or ""))


def _unique(items):
    seen = set()
    result = []
    for item in items:
        key = item.get("page"), item.get("block_id"), item["quote"]
        if key not in seen:
            result.append(item)
            seen.add(key)
    return result


def _check(check_id, title, status, reason, evidence=(), **extra):
    return dict(id=check_id, title=title, status=status, reason=reason,
                evidence=_unique(evidence), **extra)


def _result(status, reason, checks, **extra):
    evidence = _unique(e for c in checks for e in c["evidence"])
    detail = [dict(name=c["title"] + "：" + c["reason"],
                   ok={"pass": True, "fail": False}.get(c["status"]),
                   page=c["evidence"][0]["page"] if c["evidence"] else None)
              for c in checks]
    out = current_veto.result(status, reason, detail, evidence)
    out.update(business_checks=checks, need_human=status == "manual", **extra)
    return out


_STD = re.compile(r"《[^》\n]{3,90}(?:定额|预算编制规定|计价依据|造价管理信息|材料指导价格|建设标准)[^》\n]{0,30}》")


def v7(blocks, volumes=None):
    standards = []
    import construction_scope
    import cost_evidence
    import rule_config
    from negative_policy import reference_costs
    rule = rule_config.rule('V7')
    rules = rule.get('policy_reference_costs') or []
    scope = construction_scope.extract(blocks)
    cost_rows = cost_evidence.rows(blocks, include_unpriced=True)
    traces = list(cost_evidence.amount_traces(cost_rows))
    trace = cost_evidence.trace
    fmt = cost_evidence.decimal_text
    price_rows = [row for row in cost_rows if row["price"] is not None]
    parameters = []
    for block in blocks:
        if block.get("role") == "toc":
            continue
        if block.get("type") != "text":
            continue
        for clause in re.split(r"[。；;]", ve.text(block)):
            if _STD.search(clause) and re.search(r"编制依据|定额|参考|执行|取费|计价", clause):
                standards.append(ve.ref(block, " ".join(clause.strip().split())[:240]))
            if re.search(r"(?:设计|规范|标准)(?:规定|要求|采用)[^。；]{0,32}\d+(?:\.\d+)?\s*(?:米|厘米|毫米|m[²³]?|cm|mm)", clause):
                parameters.append(ve.ref(block, " ".join(clause.strip().split())[:240]))
    # 优先列可定量对照和有定额编号的分项，而不是用同一张大表淹没原文。
    price_rows.sort(key=lambda r: (r["benchmark"] is None, not bool(r["code"])))
    compared = []
    printed = set()
    for row in price_rows:
        identity = row["item"], row["unit"], row["price"], row["benchmark"], row["benchmark_source"]
        if row["benchmark"] is None or identity in printed:
            continue
        printed.add(identity)
        price, base = Decimal(row["price"]), Decimal(row["benchmark"])
        diff = (price - base) / base * 100
        compared.append(dict(row, difference_percent=float(diff)))
        traces.append(trace('行业或本地同类基准', row['item'],
                            f'({fmt(price)} − {fmt(base)}) ÷ {fmt(base)} × 100% = {diff:+.2f}%',
                            f"元/{row['unit']}", row['evidence'], result=price, original=base,
                            difference=price-base, basis=row['benchmark_source']))
    sampled = price_rows[:8]
    basis = _unique(standards)[:5]
    diff_sample = "；".join(
        f"{r['item']}：{r['price']} 对 {r['benchmark']} 元/{r['unit']}，差 {r['difference_percent']:+.2f}%"
        for r in compared[:3]
    )
    bench = rule_config.cost_benchmarks()
    req_docs = bench.get("required_cost_docs") or []
    max_wage = float(bench.get("max_daily_wage_yuan", 250))
    unit_caps = bench.get("unit_cost_caps") or []

    all_flat = "".join(_flat(ve.text(b)) for b in blocks if b.get("type") == "text")
    head_flat = "".join(_flat(ve.text(b)) for b in blocks[:25])
    # 工程专业类型判断：土地整理/农田水利类不强行要求房建市政类 154 号文（仅作提示），避免农业项目误报
    is_agri_land = bool(re.search(r"土地整理|基本农田|高标准农田|农田建设|农田水利", head_flat)) and not bool(
        re.search(r"道路改造|乡村道路|田间道路|巷道硬化|污水管网|雨水管网|人居环境|村内道路", head_flat)
    )
    has_agri_quota = bool(re.search(r"土地开发整理项目预算定额|水利建筑工程|农业农村|高标准农田建设通则", all_flat))

    # 1) 检查必查计价文件（如晋建科字[2025]154号）
    req_doc_hits = []
    if req_docs:
        for block in blocks:
            flat = _flat(ve.text(block))
            for doc_ref in req_docs:
                if _flat(doc_ref) in flat:
                    req_doc_hits.append(ve.ref(block, doc_ref + "：" + flat[max(0, flat.find(_flat(doc_ref)) - 16):flat.find(_flat(doc_ref)) + 48]))
                    break
            if req_doc_hits:
                break

    # 2) 检查工日单价是否超过配置上限（如 >250 元/工日）
    wages = cost_evidence.wage_rates(blocks, price_rows)
    wage_cap = Decimal(str(max_wage))
    for wage in wages:
        value = Decimal(str(wage['value']))
        traces.append(trace('各工种工日单价', wage['trade'],
                            f'{fmt(value)} − {fmt(wage_cap)} = {fmt(value-wage_cap)} 元/工日',
                            '元/工日', wage['evidence'], result=value, original=wage_cap,
                            difference=value-wage_cap, basis='系统配置比对值'))
    high_wages = [w for w in wages if w["value"] > max_wage]
    within_wages = [w for w in wages if w["value"] <= max_wage]
    over_details = "、".join(f"{w['trade']} {w['value']:g} 元/工日" for w in high_wages)
    within_details = "、".join(f"{w['trade']} {w['value']:g} 元/工日" for w in within_wages)
    wage_checks = []
    if high_wages:
        wage_checks.append(_check("V7-4", "劳务报酬偏高", "advisory",
                                  f"{over_details}，高于 {max_wage:g} 元/工日提示值。建议核实当地同工种标准。",
                                  [w["evidence"] for w in high_wages], wage_rates=high_wages, required=False, affects_decision=False))
    if within_wages:
        wage_checks.append(_check("V7-4-within", "工日报酬标准", "advisory",
                                  f"{within_details}，均未超过 {max_wage:g} 元/工日提示值。",
                                  [w["evidence"] for w in within_wages], wage_rates=within_wages, required=False, affects_decision=False))
    if not wages:
        wage_checks.append(_check("V7-4", "工日报酬标准", "advisory", "未定位工日报酬标准。", wage_rates=[], required=False, affects_decision=False))

    # 路基、路面没有单独写宽度时，用正文里已经检出的那一个道路宽度选档。
    road_widths = cost_evidence.project_road_widths(blocks)
    if len(road_widths) == 1:
        for row in cost_rows:
            if row.get('width_m') is None and cost_evidence.is_road_cost(row['item']):
                row['width_m'] = float(road_widths[0])
    # 3) 参考造价只比较已明确的单项单价，不用总投资或行内最大数字猜金额。
    cap_breaches = []
    cap_advisories = []
    table_references = cost_evidence.reference_comparisons(price_rows, rules)
    compared_caps = {(cost_evidence.row_key(ref['evidence']), ref['unit'], Decimal(str(ref['max_wan'])))
                     for ref in table_references}
    for cap in unit_caps:
        max_per=Decimal(str(cap.get('max_wan_per_unit') or 0))
        if max_per<=0:continue
        for row in price_rows:
            if not any(k in row['item'] for k in cap.get('project_keywords',[])):continue
            if cost_evidence.unit(row['unit'])!=cost_evidence.unit(cap.get('unit','亩')):continue
            if re.search(r'含|包括|及|与|配套|总投资',row['item']):
                cap_advisories.append(row['item']+'包含复合工程，须取得独立分项造价后比较')
                continue
            per_unit=Decimal(row['price'])/10000
            if per_unit>max_per:
                cap_breaches.append(dict(name=row['item'],per_unit=float(per_unit),cap=float(max_per),unit=row['unit'],evidence=row['evidence']))
            if (cost_evidence.row_key(row['evidence']), row['unit'], max_per) not in compared_caps:
                traces.append(trace('配置的分项参考价', row['item'],
                                    f'{row["price"]} ÷ 10000 − {fmt(max_per)} = {fmt(per_unit-max_per)} 万元/{row["unit"]}',
                                    f"万元/{row['unit']}", row['evidence'], result=per_unit, original=max_per,
                                    difference=per_unit-max_per, basis='系统配置参考价'))

    alerts = []
    alert_ev = []
    if req_docs and not req_doc_hits:
        if is_agri_land and has_agri_quota:
            cap_advisories.append(f"本项目属农田/土地整理类工程并引用农业/水利定额，未强制检出房建市政类计价文（{req_docs[0]}），请核对对应行业定额版本")
        else:
            cap_advisories.append(f"未检出配置计价依据（{' / '.join(req_docs[:2])}）；须先确认本项目专业、地区及年份是否适用，再核对应文件，不据此直接认定造价虚高")
    for br in cap_breaches:
        alerts.append(f"{br['name']}折算 {br['per_unit']} 万元/{br['unit']}，超参考上限 {br['cap']} 万元/{br['unit']}")
        alert_ev.append(br["evidence"])

    cost_notes = cap_advisories + [
        f"{b['name']}折算 {b['per_unit']} 万元/{b['unit']}，超参考上限 {b['cap']} 万元/{b['unit']}"
        for b in cap_breaches
    ]
    benchmark_check = wage_checks[0]
    v7_3_reason = (
        "造价参考偏离提示：" + "；".join(alerts) + "；另须核同行业标准版本、设计条件和参数适用性。"
        if alerts else "需核同行业标准版本、设计条件和参数适用性，不以概算或定额字样代替对比。"
    )
    checks = [
        _check("V7-1", "分项工程单价取数", "supported" if price_rows else "manual",
               f"已取得{len(price_rows)}条有名称、单位、单价的造价表记录。附件2的金额比较见下方。" if price_rows
               else "未定位有明确名称、计量单位和金额的分项综合单价；需核造价原表。",
               [r["evidence"] for r in sampled], rows=sampled, row_count=len(price_rows)),
        _check("V7-2", "行业定额／本地同类基准", "manual",
               ("同表参照价试算：" + diff_sample + "；需核地区、期次、施工条件及适用依据；没有统一阈值，不据此自动否决。"
                if compared else ("仅查到项目引用的定额/信息价，未取得同分项、同单位、同口径参照价。"
                                  if basis else "未取得可核的适用定额或同地区同类工程参照价。")),
               basis + [r["evidence"] for r in compared[:8]] + req_doc_hits + [b["evidence"] for b in cap_breaches],
               comparisons=compared[:8]),
        _check("V7-3", "关键设计参数与标准上限", "manual",
               v7_3_reason,
               (alert_ev + parameters)[:6]),
    ]
    if cost_notes:
        checks[1]["reason"] += " " + "；".join(cost_notes) + "。"
    reason = ("造价参考偏离提示：" + "；".join(alerts) + "；仍须结合定额人工终审。"
              if alerts else (("造价口径提示：" + "；".join(cap_advisories) + "；") if cap_advisories else "") + "分项价格与适用基准、关键设计参数需实质对照，现有材料不足以确认造价合理性。")
    # 附件1仅属于V6负面清单；V7只保留附件2造价参照及比价适用条件。
    references=reference_costs([b for b in blocks if ve.document_text(b)])+table_references
    seen=set();comparisons_may=[]
    for ref in references:
        k=(ref['rule_id'],cost_evidence.row_key(ref['evidence']),ref['actual_wan'],ref['unit'])
        if k in seen:continue
        seen.add(k);comparisons_may.append(ref)
        actual, cap = Decimal(str(ref['actual_wan'])), Decimal(str(ref['max_wan']))
        conversion = ref.get('calculation')
        difference = f'{fmt(actual)} − {fmt(cap)} = {fmt(actual-cap)} 万元/{ref["unit"]}'
        traces.append(trace('附件2金额比对', ref.get('item') or ref['name'],
                            f'{conversion}；{difference}' if conversion else difference,
                            f'万元/{ref["unit"]}', ref['evidence'], result=actual, original=cap,
                            difference=actual-cap, basis=f"附件2建议参考价，{ref['name']}"))
    pending = cost_evidence.reference_coverage(cost_rows, comparisons_may, rules, scope)
    if len(road_widths) > 1:
        shown = '、'.join(f'{value:g}' for value in road_widths)
        for entry in pending:
            if '宽度' in entry['reason']:
                entry['reason'] = f'正文检出多个道路宽度（{shown}米），不能确定这条该用哪一档'
    over = [entry for entry in comparisons_may if entry["exceeds_reference"]]
    compared_text = "；".join(e["reason"].replace("未超过参考，仍需核适用条件", "未超出附件2参考金额") for e in comparisons_may)
    pending_text = "；".join(dict.fromkeys(f"{e['item']}（{e['reason']}）" for e in pending))
    checks[2].update(title="附件2分项金额比对",
                     status="fail" if over else "pass" if comparisons_may and not pending else "manual",
                     reason=(compared_text or "尚未取得附件2同分项、同单位及同适用条件的可比金额。") +
                     (f" 待核分项为{pending_text}。" if pending_text else ""),
                     evidence=_unique(e["evidence"] for e in comparisons_may + pending))
    checks.extend(wage_checks)
    if comparisons_may and not pending and not over:
        summary = f"本项目可对应附件2的 {len(comparisons_may)} 项金额都已比对，符合要求。"
    else:
        summary = f"已比对 {len(comparisons_may)} 项，{len(over)} 项超过附件2参考金额，{len(pending)} 条待核。"
        if not comparisons_may:
            summary += " 当前无法确认附件2金额符合要求。"
    conclusion = 'fail' if over else checks[2]['status']
    checks.append(_check("V7-5", "附件2金额比对结论", conclusion, summary,
                         required=False, affects_decision=bool(over)))
    share = cost_evidence.fee_share(blocks)
    checks.append(_check('V7-6', '其他费和预备费占项目总投资', share['status'], share['reason'], share['evidence']))
    if share.get('percent') is not None:
        traces.append(trace('其他费和预备费占比', '（工程建设其他费+预备费）/项目总投资', share['reason'], '%',
                            share['evidence'][0] if share['evidence'] else {}, basis='建议不超过10%'))
    if share['status'] == 'fail' or over:
        final = 'fail'
        reason = share['reason'] if share['status'] == 'fail' else reason
        if over:
            reason = '有分项超过附件2建议价。' + reason
    elif share['status'] == 'pass' and checks[2]['status'] == 'pass':
        final = 'pass'
    else:
        final = 'manual'
    return _result(final, reason, checks, risk_tier='high_risk' if alerts or final == 'fail' else 'manual',
                   benchmark_alerts=alerts,benchmark_check=benchmark_check,
                   policy_reference_comparisons=comparisons_may,
                   calculation_evidence=traces,
                   construction_costs=cost_evidence.construction_costs(scope, cost_rows, comparisons_may, compared, volumes),
                   policy_source=rule.get('policy_source'))


_METHOD = r"(?:竞争性谈判|竞争性磋商|单一来源(?:采购)?|村民自建|村集体自建|村级自建|公开招标|邀请招标|招投标|招标|直接发包|委托代建)"
_METHOD_HIT = re.compile(_METHOD)
_ROLE_FIELD = r"(?:组织实施(?:方式|模式)|(?:劳务|务工|施工)?组织(?:模式|方式|形式))"
_FIELD = r"(?:(?:施工|工程|项目)?(?:承接方式|发包方式|采购方式)|工程建设方式|施工方式|" + _ROLE_FIELD + r")"
_ACTION = r"(?:拟|已|将)?(?:采用|采取|通过|以|选用|选择|确定为|实行|优选)"
_QUOTE = r"[“「\"']?"
_ACTION_END = _ACTION + _QUOTE + r"(?:通过)?$"
_FIELD_LEFT = re.compile(_FIELD + r"(?:确定为|确定|为|[：:]|采用|选择|采取|通过)" + _QUOTE
                         + r"(?:项目建设|本工程|本项目)?(?:" + _ACTION + r")?" + _QUOTE + r"(?:通过)?$")
_PROJECT_LEFT = re.compile(r"(?:[本该](?:项目|工程)|本次施工|建安工程|工程施工|项目(?:单位|建设|施工))"
                           r"[^，,。；:：]{0,24}?" + _ACTION_END)
_ACTION_LEFT = re.compile(_ACTION_END)
# 宾语限定为工程/施工承包人；“通过磋商购买设备”不能作为施工决定。
_CONTRACT_RIGHT = re.compile(r"^(?:采购)?(?:的)?(?:方式)?(?:"
                             r"(?:委托|确定|选定|选择|择优选定)(?:的)?(?:当地|专业|合适的|一家)?施工(?:企业|单位|队)"
                             r"|将(?:本|该)?(?:工程|项目)(?:直接)?发包给(?:施工|村级|项目理事会)"
                             r"|组织实施(?:选择施工单位)?)")
_OTHER_SCOPE = re.compile(r"(?:物资|设备|材料)(?:购置|采购)|(?:购买|采购)(?:物资|设备|材料)|勘察设计|监理|技术服务|勘察单位|设计服务")
_OTHER_PROJECT = re.compile(r"非本(?:项目|工程)|(?:其他|其它|同类|外地|周边|邻村|上年度|往年)(?:的|类似|建设|施工)?(?:工程|项目)"
                            r"|政策示例|例如|示范文本|示例|案例|仅供参考|样表|范本")
_NON_ACTUAL = re.compile(r"不得|严禁|不予|未(?:确定|明确|选定)|(?:不|未|不能|不宜|禁止|不得|而非|并非)(?:应)?(?:再)?(?:予以)?"
                         r"(?:采用|选择|采取|使用|通过|委托|进行|实行|考虑|是|以)|不招标|否决|不适用|备选|可选|有待确定"
                         r"|(?:可(?:以)?|允许|如(?:需)?|若|应(?:当)?|须|可考虑)(?:优先|尽量)?(?:采用|选择|采取|通过|委托|组织)"
                         r"|包括以下|从中选择|原则上|考虑采用|建议|供选择")
_ALTERNATIVES = re.compile(_METHOD + r"(?:的?方式)?(?:或者|或|、|/|／|和|及|与)" + _METHOD)
_REFERENCE = re.compile(r"^(?:文件|程序|方案|代理|制度|采购文件|单列条款)")
_SOURCE_LABELS = {
    "ky_pf": "可研批复", "cs_pf": "初设批复", "approval": "批复",
    "ky_text": "可研文本", "cs_design": "初设文本", "report": "报告",
    "application": "申报表", "basic": "基本情况表",
}


def _method(value):
    if value in {"村集体自建", "村级自建"}:
        return "村民自建"
    if value in {"招标", "招投标"}:
        return "招标"
    if value.startswith("单一来源"):
        return "单一来源"
    return value


def _method_family(value):
    return "招标" if value in {"公开招标", "邀请招标", "招标"} else value


def _different_method(a, b):
    return _method_family(a) != _method_family(b) or {a, b} == {"公开招标", "邀请招标"}


def _source(block, pages):
    source = block.get("source_kind")
    if block.get('text_identity_verified') and source in ('ky_pf','cs_pf'):
        return source  # Verified document boundary outranks the coarse volume directory.
    volume = pages.get(block.get("page_pdf"))
    families = {"approval": {"ky_pf", "cs_pf"}, "report": {"ky_text", "cs_design"}}
    if volume:
        # 卷内的基本情况表、申报字段或小节名称不能另算一份文书。
        if source in (None, "", "basic", "application", volume) or volume in families.get(source, ()):
            return volume
        # 来源与卷分类矛盾/卷分类重叠；没有另行核实的文书边界。
        return "unknown"
    if source in _SOURCE_LABELS:
        return source
    return "unknown"


def _independent_sources(facts):
    kinds = {e["source"] for e in facts if e["source"] in _SOURCE_LABELS}
    if kinds & {"ky_pf", "cs_pf"}:
        kinds.discard("approval")
    if kinds & {"ky_text", "cs_design"}:
        kinds.discard("report")
    return kinds


def independent_decisions(a, b):
    """各是本项目明确的施工选择；不同块号、物理页、政策或笼统来源不等于两份材料。"""
    return (a.get("block_id") != b.get("block_id")
            and len(_independent_sources([a, b])) == 2
            and not (a.get("project") and b.get("project") and a["project"] != b["project"])
            and not any((e.get("validity_pending") and not e.get('text_identity_verified')) or e.get("evidence_status") == "ocr_pending"
                        for e in (a, b)))


def method_pair(methods, *, conflict):
    # 每份文书的每种选择只需一条，避免同一报告大量复述导致两两比较。
    samples = {}
    for e in methods:
        samples.setdefault((e["source"], e["method"], e.get("project"), bool(e.get("validity_pending"))), e)
    options = list(samples.values())
    return next(((a, b) for i, a in enumerate(options) for b in options[i + 1:]
                 if independent_decisions(a, b) and _different_method(a["method"], b["method"]) == conflict), ())


def statement_conflict(methods):
    """表述一致性检查允许同份报告内的明确矛盾；不把政策、外项目和未核OCR当决定。"""
    usable=[e for e in methods if e.get('source') in _SOURCE_LABELS
            and (not e.get('validity_pending') or e.get('text_identity_verified'))]
    return next(((a,b) for i,a in enumerate(usable) for b in usable[i+1:]
                 if _different_method(a['method'],b['method'])
                 and not (a.get('project') and b.get('project') and a['project']!=b['project'])),())


_ROLES = {
    "乡镇政府": r"(?:乡镇|镇|乡)(?:人民)?政府",
    "村委会": r"村委会|村民委员会",
    "社区": r"社区(?:居委会|居民委员会)?",
    "当地群众": r"当地群众|当地村民|本地群众|本村群众|群众",
    "施工企业": r"(?:当地|受托|中标|专业)?施工(?:企业|单位|队)",
    "村劳务合作社": r"(?:村)?劳务合作社(?:/施工队)?",
    "项目理事会": r"(?:村)?项目理事会|理事会",
    "村集体经济组织": r"村级股份经济合作社|村股份经济联合社|村集体经济(?:合作社|组织)|村股份经济合作社|村集体",
}
_ACTOR = "(?:" + "|".join(_ROLES.values()) + ")"
_CHAIN = re.compile(_ACTOR + r"(?:[+＋]" + _ACTOR + r"){1,6}")
_CHAIN_END = re.compile(r"^(?:$|[”」\"'）)]|的?(?:模式|形式|组织|劳务|建设|实施|方式)|共同|参与|\d+[.、])")
_ROLE_SIGNAL = re.compile(_ROLE_FIELD + r"|的(?:模式|劳务组织形式)|组织实施")


def _role_chain(part):
    # 只收完整的明确主体串。不能把“施工企业+村委会+未知单位”截成前两个主体。
    for hit in _CHAIN.finditer(part):
        before, after = part[:hit.start()], part[hit.end():]
        if before.endswith(("+", "＋")) or not _CHAIN_END.match(after):
            continue
        actors = re.split(r"[+＋]", hit[0])
        normalized = [next(k for k, rx in _ROLES.items() if re.fullmatch(rx, a)) for a in actors]
        display = ("委托" if before.endswith("委托") and normalized[0] == "施工企业" else "") + "＋".join(normalized)
        yield sorted(set(normalized)), display


_CONSTRUCTION_ROW = re.compile(r"^(?:施工|工程施工|工程建设|主体施工|本工程|(?:建安|建筑安装|建筑|施工|主体)工程)$")
_TABLE_FIELD = re.compile(_FIELD)


def _table_statements(block):
    """只读明确的施工字段/对应表头列；保留原始行和表头，不把采购方式选项表当作决定。"""
    tab = block.get("table") or {}
    rows = tab.get("cells") or []
    title = _flat(tab.get("title")) + _flat(" ".join(block.get("chapter_path") or []))
    if _OTHER_PROJECT.search(title):
        return
    cols = {}
    header = []
    for n, row in enumerate(rows, 1):
        cells = [_flat(c) for c in row]
        if not cells:
            continue
        line = " | ".join(str(c or "") for c in row)
        fields = {i: c for i, c in enumerate(cells) if _TABLE_FIELD.fullmatch(c)}
        # 字段—值表。通用“采购方式”须有工程限定；不要把下一列表头当值。
        if (len(fields) == 1 and _TABLE_FIELD.fullmatch(cells[0]) and len(row) == 2
                and (_METHOD_HIT.search(cells[1]) or re.search(r"[+＋]", cells[1]))
                and (cells[0] != "采购方式" or re.search(r"施工|建安|工程发包", title) or village_delivery.RENT.search(title))):
            prefix = title + "，" if village_delivery.RENT.search(title) else ""
            yield prefix + cells[0] + "：" + cells[1], dict(ve.ref(block, line), table_row=n, table_header=[row[0]])
        elif fields:
            cols, header = fields, list(row)
        elif cols and village_delivery.RENT.search("".join(cells)):
            for i, field in cols.items():
                if i < len(cells) and cells[i]:
                    target = next(c for c in cells if village_delivery.RENT.search(c))
                    yield target+"，"+field+"："+cells[i], dict(ve.ref(block,line), table_row=n, table_header=list(header))
        elif cols and any(_CONSTRUCTION_ROW.fullmatch(c) for c in cells):
            if any(rx.search(" ".join(cells)) for rx in (_OTHER_PROJECT, _OTHER_SCOPE, _NON_ACTUAL)):
                continue
            for i, field in cols.items():
                if i < len(cells) and cells[i]:
                    yield field + "：" + cells[i], dict(ve.ref(block, line), table_row=n, table_header=header)


def _v9_statements(block):
    if block.get("type") == "table":
        yield from _table_statements(block)
    elif block.get("type") == "text":
        for raw in re.split(r"[。；;！？]", ve.text(block)):
            if not re.search(r"[+＋]", raw) and not (_METHOD_HIT.search(_flat(raw)) or village_delivery.COMPETITION.search(_flat(raw))):
                continue
            yield raw, None


def _policy_option(part, start, previous):
    """引用的是政策的例句/方案，不是项目决定。政策名后另写“经议定…”则继续提取。"""
    before = part[:start]
    if before.rfind("《") > before.rfind("》"):
        return True
    cited = r"(?:政策|规定|办法|文件|条例|条文|通知)(?:中|明确)?(?:规定|写明|要求|指出|提出|称|为)?"
    return bool(re.search(cited + r'[：:][“「"]?[^”」"]*$', before)
                or re.search(cited + r'[：:][“「"]?$', previous)
                or re.search(cited + r'$', previous) and part.startswith(('“', '「', '"'))
                or re.search(r'(?:若|如果|假设|如需)(?:本|该)(?:项目|工程)', before))


def _facts(block, source, methods, role_facts, exclusions, rentals):
    chapter = _flat(" ".join(block.get("chapter_path") or []))
    for raw, table_ref in _v9_statements(block):
        prev = ""
        excluded_scope = False
        external_example = False
        parts = re.split(r"[，,]", raw)
        for index, raw_part in enumerate(parts):
            part = _flat(raw_part)
            following = _flat(parts[index+1]) if index+1 < len(parts) else ""
            # 换行是 PDF 排版而非业务断句。决策用去空白的文本，引用保留原换行。
            evidence = dict(table_ref or ve.ref(block, raw_part.strip()), source=source,
                            document=_SOURCE_LABELS.get(source, "材料归属待核"),
                            project=block.get("project_name"), issuer=block.get("issuer"),
                            stage={"ky_pf": "feasibility", "ky_text": "feasibility",
                                   "cs_pf": "design", "cs_design": "design"}.get(source) or block.get("stage"))
            if block.get("ocr_provenance") or block.get("evidence_status") == "ocr_text_confirmed":
                evidence.update(evidence_status="ocr_text_confirmed", validity_pending=True)
            if block.get('text_identity_verified'):evidence['text_identity_verified']=True
            # 前一分句可能交代采购范围，如“设备采购，采购方式为…”；
            # 换到明确的本项目施工时，不沿用前一采购对象。
            if re.search(r"[本该](?:工程|项目)|(?:建安|施工)工程", part):
                excluded_scope = bool(re.search(r"(?:例如|示例|范本|案例)[：:]?$", prev))
                external_example = False
            external_example |= bool(_OTHER_PROJECT.search(part))
            excluded_scope |= bool(_OTHER_PROJECT.search(part) or _OTHER_SCOPE.search(part))
            previous = prev
            prev = part
            actors = _role_chain(part) if re.search(r"[+＋]", part) else ()
            hits = list(_METHOD_HIT.finditer(part))
            rental_spans = set()
            if not (_NON_ACTUAL.search(part) or _ALTERNATIVES.search(part) or external_example):
                for hit in village_delivery.COMPETITION.finditer(part):
                    if (_policy_option(part, hit.start(), previous)
                            or village_delivery.scope(part, hit.start(), hit.end(), previous, chapter, following) != "rental"):
                        continue
                    left, right = part[:hit.start()], part[hit.end():]
                    if (_FIELD_LEFT.search(left) or _ACTION_LEFT.search(left)
                            or re.search(r"(?:采用|方式为|方式[：:]|开展|进行|参照)$", left)
                            or village_delivery.PLAN.search(chapter+part) and re.search(r"(?:参照|采用|实行)(?:政府采购(?:的)?)?$",left)
                            or village_delivery.RENT.search(right) and re.search(r"拟|确定|选择|已|通过|采用", left)):
                        rental_spans.add(hit.span())
                        quote = (previous+"，" if village_delivery.RENT.search(previous) and not village_delivery.RENT.search(part) else "")+part
                        if not village_delivery.RENT.search(quote) and village_delivery.RENT.search(following):
                            quote += "，"+following
                        rentals.append(dict(evidence, method=_method(hit[0]), quote=evidence["quote"] if table_ref else quote,
                                            rental_target=village_delivery.rental_target(part,hit.start(),hit.end(),previous,following)))
            if _NON_ACTUAL.search(part) or _ALTERNATIVES.search(part) or external_example:
                if hits:
                    exclusions.append(dict(evidence, usage="政策、否定或非本工程实选"))
                continue
            selected = False
            for hit in hits:
                classification = village_delivery.scope(part,hit.start(),hit.end(),previous,chapter,following)
                if classification == "rental" or hit.span() in rental_spans:
                    continue
                if excluded_scope and classification != "construction":
                    exclusions.append(dict(evidence, usage="非本工程施工承接事项"))
                    continue
                left, right = part[:hit.start()], part[hit.end():]
                if _REFERENCE.match(right) or _policy_option(part, hit.start(), previous):
                    exclusions.append(dict(evidence, usage="引述或程序，不是选用决定"))
                    continue
                signal = _FIELD_LEFT.search(left) or _PROJECT_LEFT.search(left)
                contract = _CONTRACT_RIGHT.match(right)
                action = _ACTION_LEFT.search(left)
                if signal or (action and (contract or classification=="construction")):
                    start = (signal or action).start()
                    # 对模型逐字引用再核“选用动作 + 方式”，不能只引“招标”两个字。
                    end = hit.end() + (contract.end() if contract else 0)
                    decision = part[start:] if classification == "construction" else part[start:end]
                    methods.append(dict(evidence, method=_method(hit[0]),
                                        decision_quote=evidence["quote"] if table_ref else decision))
                    selected = True
            if selected or _ROLE_SIGNAL.search(part) or re.search(_ROLE_FIELD, previous):
                for roles, display in actors:
                    role_facts.append(dict(evidence, roles=roles, role_display=display))


def _provenance(e):
    return f"{_SOURCE_LABELS.get(e['source'], '材料')}(p{e['page']})"


def _locations(facts):
    pages = defaultdict(set)
    for e in facts:
        if e.get("page") is not None:
            pages[e["source"]].add(e["page"])
    return "、".join(_SOURCE_LABELS.get(k, "归属待核材料") + "("
                    + "、".join(f"p{p}" for p in sorted(ps)[:4]) + ("等" if len(ps) > 4 else "") + ")"
                    for k, ps in pages.items()) or "材料"


def _preview(facts, anchors, limit):
    """展示预算有限时，先保留导致冲突或形成跨材料比对的两侧原文。"""
    if len(facts) <= limit:
        return facts
    return (anchors + [e for e in facts if e not in anchors])[:limit]


def v9(blocks, vols):
    import v3_sources
    vols=v3_sources.correct_volumes(blocks,vols)
    verified=v3_sources.documents(blocks)
    verified_blocks=[dict(b,source_kind='ky_pf' if stage=='feasibility' else 'cs_pf',text_identity_verified=True,
                         ocr_provenance={**b.get('ocr_provenance',{}),'automatic_review_ocr':True}) for stage,bs in verified.items() for b in bs]
    verified_pages={b['page_pdf'] for b in verified_blocks}
    blocks=[b for b in blocks if not(b.get('page_pdf') in verified_pages and b.get('ocr_provenance'))]+verified_blocks
    volmap = ve.volume_map(vols)
    pages = {}
    for k in ("ky_text", "cs_design", "ky_pf", "cs_pf"):
        for p in ve.pages_of(volmap.get(k)):
            pages[p] = "unknown" if p in pages else k
    docs = defaultdict(list)
    for b in blocks:
        if ve.document_text(b):
            docs[_source(b, pages)].append(b)
    provenance = {s: decision_documents.describe(bs, approval=s in ("ky_pf", "cs_pf", "approval"))
                  for s, bs in docs.items() if s in _SOURCE_LABELS}
    project_names = ve.document_subjects(b for s in ("report", "ky_text", "cs_design") for b in docs[s])
    verified_names={b['document_project'] for bs in verified.values() for b in bs if b.get('document_project')}
    if len(verified_names)==1:project_names=verified_names
    project = next(iter(project_names)) if len(project_names) == 1 else None
    # 若一个文书来源有可辨的外项目题名，不把其中“本项目采用…”借给本项目。
    import scan_precheck
    unrelated = set()
    for b in blocks:
        source = _source(b, pages)
        if source not in ("ky_pf", "cs_pf", "approval") or not ve.document_text(b):
            continue
        title = scan_precheck.APPROVAL.search(re.split(r"[：:。；]", _flat(ve.text(b)), 1)[0][:210])
        if title and project and project not in title[0]:
            unrelated.add(source)
    methods, role_facts, rentals, exclusions, delivery_blocks = [], [], [], [], []
    for block in blocks:
        # V9 不消费未确认的扫描候选；图纸目录专用 OCR 也不能当施工批复。
        origin = block.get("ocr_provenance") or {}
        # policy_ref 仅代表段内引过规范，也可能同段紧接“经议定，拟采取…”，按句判定。
        if (ve.policy(block) or block.get("role") == "header_footer" or block.get("review_candidate")
                or block.get("evidence_status") == "ocr_pending"
                or origin.get("automatic_catalog_only") or origin.get("confirmed") is False and not block.get('text_identity_verified')):
            continue
        source = _source(block, pages)
        foreign = source in unrelated or len(project_names) > 1 or (project and block.get("project_name") not in (None, "", project))
        if foreign:
            source = "unknown"
        if source != "unknown":
            document = provenance.get(source, {})
            block = dict(block, project_name=block.get("project_name") or document.get("project") or project,
                         issuer=block.get("issuer") or document.get("issuer"))
        if not foreign:
            delivery_blocks.append(block)
        _facts(block, source, methods, role_facts, exclusions, rentals if not foreign else [])

    # 多列表的一个原行有时含两种决定；引用相同，不能据此合并两种方式。
    methods = list({(e["page"], e["block_id"], e["quote"], e["method"]): e for e in methods}.values())
    by_method = defaultdict(list)
    for m in methods:
        by_method[m["method"]].append(m)
    distinct = list(by_method)
    differing = next(((a, b) for i, a in enumerate(distinct) for b in distinct[i + 1:]
                      if _different_method(a, b)), ())
    by_document = defaultdict(set)
    for m in methods:
        by_document[m["source"]].add(m["method"])
    ambiguous = {source for source, opts in by_document.items()
                 if any(_different_method(a, b) for a in opts for b in opts)}
    unambiguous = [m for m in methods if m["source"] not in ambiguous]
    conflict = statement_conflict(methods)
    aligned = method_pair(unambiguous, conflict=False)
    anchors = list(conflict or aligned)
    usable=[m for m in methods if m['source'] in _SOURCE_LABELS and
            (not m.get('validity_pending') or m.get('text_identity_verified'))]
    method_status = "fail" if conflict else "pass" if usable and not differing else "manual"
    if conflict:
        a, b = conflict
        reason = f"同一工程承接方式冲突：{_provenance(a)}写“{a['method']}”，{_provenance(b)}写“{b['method']}”。"
    elif differing:
        a, b = (by_method[k][0] for k in differing)
        anchors = [a, b]
        reason = (f"{_provenance(a)}写“{a['method']}”，{_provenance(b)}写“{b['method']}”；"
                  "同一文书内有不同表述，或文书归属/效力待核，不能认定跨文书冲突。")
    elif methods:
        reason = _locations(methods) + "写明施工承接方式为“" + "、".join(by_method) + "”；" + (
            "已检出的本项目实际表述未见不一致；不要求额外取得另一份材料。" if method_status == "pass" else "材料归属或识别依据仍待核，暂不能确认表述一致。")
    else:
        reason = "未获得实际选用的施工承接方式；政府采购是类别，政策或否定表述不作肯定选项。"

    comparable_roles = [e for e in role_facts if e["source"] in _SOURCE_LABELS and (not e.get("validity_pending") or e.get('text_identity_verified'))]
    role_pairs = [(a, b) for i, a in enumerate(comparable_roles) for b in comparable_roles[i + 1:]
                  if a["roles"] != b["roles"] and (a["page"], a["source"]) != (b["page"], b["source"])]
    if role_pairs:
        a, b = role_pairs[0]
        role_reason = (f"{_provenance(a)}列“{'＋'.join(a['roles'])}”，{_provenance(b)}列"
                       f"“{'＋'.join(b['roles'])}”；两处明示的劳务组织主体不一致。")
        role_status = "fail"
    elif comparable_roles:
        role_reason = _locations(comparable_roles)+"列明“"+comparable_roles[0]['role_display']+"”；已检出主体表述未见不一致。"
        role_status = "pass"
    elif role_facts:
        role_reason = (_locations(role_facts) + "列明“" + role_facts[0]["role_display"]
                       + "”；未取得另一份可比材料的完整主体表述。")
        role_status = "manual"
    else:
        role_reason = "劳务组织与工程采购分开核对；未取得两份材料的可比完整主体表述。"
        role_status = "manual"
    methods_short = _preview(methods, anchors, 16)
    role_anchors = list(role_pairs[0]) if role_pairs else [
        next(e for e in comparable_roles if e["source"] == k) for k in sorted(_independent_sources(comparable_roles))]
    roles_short = _preview(role_facts, role_anchors, 8)
    checks = [
        _check("V9-1", "实际施工承接方式", method_status, reason, _preview(methods, anchors, 12), methods=methods_short),
        _check("V9-2", "劳务组织主体", role_status, role_reason, roles_short),
        *village_delivery.checks(delivery_blocks, methods),
        village_delivery.rental_check(rentals, "V9"),
    ]
    # 完整、可比的主体组合存在明确差异时判不满足。
    status = ("fail" if conflict or role_pairs else
              "pass" if method_status == "pass" and not role_pairs else "manual")
    if role_facts and not conflict and (role_pairs or method_status == "manual"):
        reason = reason + " " + role_reason
    return _result(status, reason, checks, risk_tier="high_risk" if (conflict or role_pairs) else ("pass" if status == "pass" else "manual"),
                   ai_advisory_only=True,
                   organization_core={"status": status, "reason": reason},
                   supplementary_pending=any(c["status"] == "manual" for c in checks[1:]),
                   organization_contexts={"labor": roles_short, "methods": methods_short,
                                          "excluded": exclusions[:8], "rental": rentals[:12]})
