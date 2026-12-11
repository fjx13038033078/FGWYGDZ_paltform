"""V10: review the components of special income without confusing a lead with inclusion."""
import re
from copy import deepcopy
from decimal import Decimal

import veto_evidence


BRANCH = {
    "A": r"(?:公益性?(?:管护)?岗位?|管护岗位?|轻劳力管护)",
    "B": r"(?:折股量化|分红|产业(?:运营|经营|用工)|运营收益)",
}
TITLES = {"A": "公益岗／管护岗", "B": "折股分红／产业运营"}
NUMBER = r"\d[\d,，]*(?:\.\d+)?"
MONEY = rf"({NUMBER})(万元|元)"
WAGE_TOTAL = r"(?:本项目|项目)?劳务报酬(?:范围|总额|合计|测算|构成|金额)?"
INCLUDE = r"(?:计入|纳入|列入|计作|列作|计为)"
EXCLUDE = r"(?:不再|未|不|不得|不予|未将|不将|未被|不被)"
HYPOTHETICAL = r"(?:可以|允许|应当|须|能否|可将|若|如需|如果|原则上)"
PAY = r"工资|报酬|收入|薪酬|补贴|收益|分红"
COMMITMENT = r"(?:资金|经费|工资|薪酬|报酬)(?:保障|支付)?承诺函|承诺书|情况说明"
POST_BUILD = r"(?:项目)?(?:建成|建设完成|竣工|完工)后|建后"
THREE_YEARS = r"(?:三|3)(?:个)?年"
PERIOD = {
    "month": (r"月", "月", 12),
    "day": (r"工日|日|天", "工日", 366),
}


def _compact(text):
    return re.sub(r"\s+", "", text).replace("｜", "|").replace("％", "%")


def _dedup(rows):
    return list({(s.get("page"), s.get("block_id"), s.get("quote")): s for s in rows}.values())


def _clauses(blocks):
    for block in blocks:
        if veto_evidence.policy(block):
            continue
        raw = veto_evidence.text(block)
        # PDF text lines wrap prose; tables, on the other hand, must not join distinct rows.
        chapter = _compact("".join(block.get("chapter_path") or []))
        for quote in re.split(r"[。！？；;\n]" if block.get("type") == "table" else r"[。！？；;]", raw):
            quote = quote.strip()
            s = _compact(quote)
            if s and not re.search(r"^\(?[^。，]{0,28}(?:\.{3,}|…{2,})\d+$|^（扫描件）第\d+页", s):
                yield block, chapter, s, quote


def _ref(block, quote, match=None):
    # Return the source quote, not a generated paraphrase. Trim unrelated long clauses.
    if len(quote) > 300 and match:
        quote = match[0]  # compact OCR/PDF text still links to its original block
    return veto_evidence.ref(block, quote[:320])


def _evidence(rows, patterns):
    out = []
    for block, _, s, quote in rows:
        for rx in patterns:
            for match in re.finditer(rx, s):
                out.append((match, _ref(block, quote, match)))
    return out


def _pick(rows, patterns, decode=lambda m: m[1]):
    """Keep conflicts visible instead of polling a first/majority value."""
    candidates = {}
    for match, source in _evidence(rows, patterns):
        value = decode(match)
        if value is not None:
            candidates.setdefault(value, []).append(source)
    return candidates


def _num(value):
    return Decimal(value.replace(",", "").replace("，", ""))


def _money(amount, unit):
    return _num(amount) * (10000 if unit == "万元" else 1)


def _display(value):
    return format(value, "f") if isinstance(value, Decimal) else str(value)


def _check(ident, title, status, reason, evidence=(), **extra):
    return dict(id=ident, title=title, status=status, reason=reason, evidence=_dedup(evidence), **extra)


def _field(ident, title, values, unit=""):
    sources = [s for group in values.values() for s in group]
    names = [_display(x) + unit for x in values]
    if len(names) == 1:
        return _check(ident, title, "supported", names[0], sources, value=names[0])
    if names:
        return _check(ident, title, "needs_review", "存在不同候选值（" + "、".join(names) + "），请核分项及材料口径。", sources)
    return _check(ident, title, "insufficient", "已解析的分支原文未取得具体取值，请核原文、附表及扫描件。")


def _headcounts(rows):
    """Explicitly included village/job counts are not competing project totals."""
    patterns=[rf"(?:用工规模|用工人数|吸纳人数|(?:管护|公益性?(?:管护)?)岗位|产业用工)[：:为共]*(?:为|共)?({NUMBER})(?:名|人|个)",
              rf"(?:养护员|管护员|保洁员|巡查员|操作工|分拣工)({NUMBER})(?:名|人|个)"]
    totals={};parts=[];included_blocks=set()
    for block,_,s,quote in rows:
        for pattern in patterns:
            for m in re.finditer(pattern,s):
                value=_num(m[1])
                if value<=0 or value!=value.to_integral_value():continue
                prefix=s[:m.start()]
                marker=max(prefix.rfind('其中'),prefix.rfind('包括'),prefix.rfind('分别为'))
                reset=re.search(r'(?:全项目|本项目|项目总计|项目合计)[^，,]{0,15}$',prefix)
                source=_ref(block,quote,m)
                continued=block.get('block_id') in included_blocks and re.search(r'[^，,]{2,20}(?:村|社区)(?:设置|设立|安排|配备)$',prefix)
                if (marker>=0 or continued) and not reset:
                    included_blocks.add(block.get('block_id'))
                    label=re.split(r'[，,、]',prefix[marker:] if marker>=0 else prefix)[-1]
                    label=re.sub(r'^(?:其中|包括|分别为)','',label)
                    label=re.sub(r'(?:设置|设立|安排|配备|负责)[^，,]*$','',label) or '原文所列分项'
                    parts.append(dict(label=label,value=_display(value),unit=m[0][-1],evidence=[source]))
                else:totals.setdefault(value,[]).append(source)
    return totals,list({(p['label'],p['value'],p['unit']):p for p in parts}.values())


def _programme_years(rows):
    return _pick(rows, [rf"(?:岗位设置(?:的持续时间)?|岗位(?:持续|设置)?期限|设置期限|运营(?:周期|期限|期间|期)|经营期限)[为：:]?({NUMBER})年",
                        rf"({NUMBER})年(?:产业运营|运营|经营|务工|用工|分红|收入)"],
                 lambda m: _num(m[1]) if _num(m[1]) > 0 else None)


def _period_calculation(rows, annual_calc, years, tolerance, dividend=False):
    n = _sole(years)
    if n is None:
        return None
    count = '(?:三|3)' if n == 3 else re.escape(_display(n))
    pay = r'(?:年度)?分红' if dividend else r'(?:工资|劳务报酬|报酬|务工收入)'
    declared = _pick(rows, [rf'(?<!每人){count}年(?:公益性?岗位|公益岗|管护岗位|产业运营|产业用工)?{pay}(?:总额|合计)[：:为共计]*{MONEY}'],
                     lambda m: _money(m[1], m[2]))
    amount = _num(annual_calc['calculated_yuan'])*n
    total = _sole(declared)
    delta = amount-total if total is not None else None
    equal = (abs(delta/total)*100 <= tolerance if total else delta==0) if delta is not None else None
    return dict(branch=annual_calc['branch'], formula='年度复算'+('分红' if dividend else '报酬')+'×原文设置年限',
        status='needs_review' if len(declared)>1 else 'calculated_only' if equal is None else 'consistent' if equal else 'discrepancy',
        inputs={'annual_total_yuan': annual_calc['calculated_yuan'], 'programme_years': _display(n)},
        calculated_yuan=_display(amount), calculated_unit='元/'+_display(n)+'年',
        declared_yuan=_display(total) if total is not None else None, difference_yuan=_display(delta) if delta is not None else None,
        reason=f"{annual_calc['calculated_yuan']}元/年 × {_display(n)}年 = {_display(amount)}元（{_display(amount/10000)}万元，程序复算）。"+
               (f'原文期间合计{total}元，差额{delta}元；'+('一致。' if equal else '超过容差。') if total is not None else '原文期间合计有多候选，待确认。' if len(declared)>1 else '未取得原文期间合计，不将复算值冒充申报值。'),
        sources=_dedup(annual_calc['sources']+years[n]+[s for refs in declared.values() for s in refs]))


def _confirmed_absence(rows, check):
    # Only an actual project statement confirms absence; an extractor miss never does.
    terms = {
        'A1': r'岗位工种|岗位名称', 'A2': r'用工规模|用工人数',
        'A3': r'工资标准', 'A4': r'劳动力来源|选聘对象',
        'A5': r'年度报酬测算|年度工资测算', 'A6': r'报酬测算过程|工资测算过程',
        'A7': r'资金渠道|工资资金来源', 'A8': r'(?:公益性?岗位工资)?(?:专项)?资金承诺函|公益岗工资承诺函',
        'B1': r'运营主体', 'B2': r'分红比例', 'B7': r'报酬测算过程|年度分红测算',
    }.get(check['id'])
    if not terms or check['status'] == 'supported':
        return
    refs = []
    for b, _, s, q in rows:
        if re.search(r'若|如果|如未|如缺|不得|应当|须提供|需提供', s):
            continue
        if re.search(rf'(?:本项目|该项目).{{0,32}}(?:未提供|未编制|尚未提供|缺少|未明确|未落实)(?:对应|专项)?(?:{terms})', s):
            refs.append(_ref(b, q))
    if refs:
        check.update(status='confirmed_missing', reason='原文明示缺少'+check['title']+'；'+refs[0]['quote'],
                     evidence=_dedup(check['evidence'] + refs))


def _sole(values):
    return next(iter(values)) if len(values) == 1 else None


def _inclusion(rows, key):
    label = BRANCH[key]
    other = BRANCH["B" if key == "A" else "A"]
    found = {"included": [], "excluded": [], "leads": []}
    for block, chapter, s, quote in rows:
        if not re.search(label, s):
            continue
        if re.search(rf'(?:不涉及|未设置|不设置|不设立|不安排)(?:任何|相关)?{label}|{label}(?:未设置|不设置|不设立|不安排)', s) and not re.search(rf'{INCLUDE}.{{0,8}}{WAGE_TOTAL}',s):
            found["excluded"].append(_ref(block, quote))
            continue
        for match in re.finditer(rf"{label}[^，、,|]{{0,45}}?({INCLUDE})[为到至进]?(?:到)?{WAGE_TOTAL}", s):
            start = match.start(1)
            op_prefix = s[max(match.start(), start - 8):start]
            relevant = match[0]
            # “A、B …” is ambiguous; don't assign the second group's evidence to the first.
            if re.search(other, relevant) or not re.search(PAY, relevant[:start - match.start()]):
                continue
            if re.search(EXCLUDE + r"(?:拟|再|予|全部)?$", op_prefix):
                found["excluded"].append(_ref(block, quote, match))
            elif not re.search(HYPOTHETICAL, s[:start]) and not op_prefix.endswith(("可", "宜", "应")) and (
                re.search(r"本项目|该项目|本工程|拟计入|已计入|均计入", s)
                or re.search(r"劳务报酬|公益性岗位|产业运营", chapter)
            ):
                found["included"].append(_ref(block, quote, match))
        # A stated composition is also inclusion; a list of “赈济模式” is not.
        for match in re.finditer(rf"{WAGE_TOTAL}(?:构成|合计)?(?:中包括|包括|包含|由|其中含|[：:]包含)[^。]{{0,92}}?{label}[^，、,|]{{0,18}}?(?:{PAY})", s):
            if re.search(r"不包括|不包含|均不含|不计入|未计入|不得计入", s):
                found["excluded"].append(_ref(block, quote, match))
            elif not re.search(HYPOTHETICAL, s[:match.end()]):
                found["included"].append(_ref(block, quote, match))
        if re.search(r"本项目|该项目|" + POST_BUILD + r"|(?:设置|设立)[^，,]{0,12}" + label + r"\d+|\d+元|\d+(?:个|人|%)|资金渠道|签订协议|支付", s):
            found["leads"].append(_ref(block, quote))
    return {k: _dedup(v) for k, v in found.items()}


def _scope(rows, key):
    label, other = BRANCH[key], BRANCH["B" if key == "A" else "A"]
    out = []
    active_blk = None
    active_page = None
    for r in rows:
        blk, ch, s, _ = r
        p = blk.get("page_pdf")
        if key=='A' and not re.search(label,s) and not re.search(r'分列|分开|单独列示|分别列示',s) and re.search(r'建设期|普工|砼工|瓦工|砌筑工|钢筋工|机械工|特殊工种|安装工|运输工|培训资金|就业技能培训',s):
            # 相邻的建设期工种、工资不能因上一句提到公益岗而继承公益岗语境。
            active_blk=None
            continue
        if re.search(other, s):
            if blk is active_blk:
                active_blk = None
            continue
        if re.search(rf'(?:不涉及|不设置|未设置|不安排)(?:任何|相关)?{label}|不得使用|原则上|均不得', s) and not re.search(rf'{INCLUDE}.{{0,8}}{WAGE_TOTAL}',s):
            continue
        if re.search(r"(?:推广以工代赈|示范带动|赈济模式).*?(?:试点|样板|积极探索)", s):
            continue
        matched = bool(re.search(label, s + ch))
        # 同一段公益性岗位说明拆成多句时（如第1句写“设置…公益性岗位2个”，第2-3句写“主要职责/岗位待遇/所需资金由…”），延续同块上下文
        if not matched and blk.get("type") == "text" and blk is active_blk:
            matched = True
        if matched:
            out.append(r)
            active_blk = blk
            active_page = p
    return out


def _fund_source(value):
    value=re.sub(r'^(?:由|从|通过)','',value).strip()
    value=re.sub(r'^.{2,30}人民政府从', '', value)
    value=re.sub(r'(?:予以|负责|统一|共同)?(?:解决|支付|支出|列支|拨付|承担|保障|支持)$','',value)
    value=re.sub(r'(?:中|予以|列支|安排)+$','',value)
    return re.sub(r'资金(?:以及|及|和)', '资金及',value)


def _rate(rows, unit):
    label, _, _ = PERIOD[unit]
    prefix = "每月" if unit == "month" else r"每工日|每日|每天"
    return _pick(rows, [rf"(?<!\d)({NUMBER})元/(?:人[·./])?(?:{label})(?:/人)?",
                        rf"(?:{prefix})(?:每人)?(?:工资|报酬|薪酬)?[：:为]?({NUMBER})元(?:/人)?"],
                 lambda m: _num(m[1]) if _num(m[1]) > 0 else None)


def _duration(rows, unit):
    label, _, cap = PERIOD[unit]
    return _pick(rows, [rf"(?:每年|年度)(?:按|工作|务工|计酬|发放|支付)?({NUMBER})(?:个)?(?:{label})",
                        rf"(?:年度用工期限|年度工作期限|年度务工时间|年度计薪月数|年度计薪工日|计薪月数|计薪工日|年度务工天数)[：:为]?({NUMBER})(?:个)?(?:{label})"],
                 lambda m: _num(m[1]) if 0 < _num(m[1]) <= cap else None)


def _arithmetic(ident, people, rates, periods, annual, tolerance, annual_rate=None):
    """Never interpret an employment contract or a multi-year programme as paid months."""
    count, declared = _sole(people), _sole(annual)
    annual_per_person = _sole(annual_rate or {})
    matched = [unit for unit in PERIOD if _sole(rates[unit]) and _sole(periods[unit])]
    if count is None or len(matched) != 1:
        # In the sample there is a documented rate per person per year but no paid-month
        # detail. This permits a clearly-labelled annual equivalent, not formal verification.
        if count is not None and annual_per_person is not None:
            amount = count * annual_per_person
            delta = amount-declared if declared is not None else None
            within = (abs(delta/declared)*100 <= tolerance if declared else delta==0) if delta is not None else None
            return {
                "branch": ident, "formula": "人数×原文人均年报酬",
                "status": 'annual_equivalent' if within is None else 'consistent' if within else 'discrepancy', "calculated_yuan": _display(amount),
                "declared_yuan": _display(declared) if declared is not None else None,
                "difference_yuan": _display(delta) if delta is not None else None,
                "inputs": {"people": _display(count), "annual_per_person_yuan": _display(annual_per_person)},
                "sources": _dedup(people[count] + annual_rate[annual_per_person] + annual.get(declared, [])),
                "reason": f"{_display(count)}人 × {_display(annual_per_person)}元/人·年 = {_display(amount)}元/年（按原文人均年值折算，计入口径单独核查）。"+
                          (f'原文年度总额{declared}元，差额{delta}元；'+('一致。' if within else '超过容差。') if declared is not None else '原文未单列年度总额。'),
            }
        return None
    unit = matched[0]
    rate, length = _sole(rates[unit]), _sole(periods[unit])
    amount = count * rate * length
    delta = amount - declared if declared is not None else None
    percent = abs(delta / declared) * 100 if declared else None
    within = (percent <= tolerance) if percent is not None else (amount == 0 if declared == 0 else None)
    state = "calculated_only" if within is None else "consistent" if within else "discrepancy"
    expression = f"{count}人 × {rate}元/{PERIOD[unit][1]} × {length}{PERIOD[unit][1]} = {amount}元/年"
    if declared is not None:
        expression += f"；原文申报{declared}元/年，差额{delta}元" + ("，超过容差，需核口径。" if not within else "。")
    else:
        expression += "；未取得原文申报年度总额，无法对账。"
    return {
        "branch": ident, "formula": "人数×工资标准×年度计薪期限", "status": state,
        "inputs": {"people": _display(count), "rate_yuan": _display(rate),
                   "period": _display(length), "period_unit": PERIOD[unit][1]},
        "calculated_yuan": _display(amount), "declared_yuan": _display(declared) if declared is not None else None,
        "difference_yuan": _display(delta) if delta is not None else None,
        "deviation_percent": _display(percent) if percent is not None else None,
        "tolerance_percent": _display(tolerance), "reason": expression,
        "sources": _dedup(people[count] + rates[unit][rate] + periods[unit][length] + annual.get(declared, [])),
    }


def _checked_post(rows):
    # 仅确认转录的专项承诺函：同一页的题名、独立项目全称、承诺主体/行为、
    # 岗位工资和承担渠道须对应。不能从报告里借一句工资填到另一份承诺函。
    blocks=list({id(b): b for b, _, _, _ in rows if veto_evidence.document_text(b)}.values())
    result=[]
    for b in blocks:
        if not b.get("ocr_provenance"):
            continue
        s=_compact(veto_evidence.text(b))
        head=re.split(r"[：:。；]",s,1)[0][:180]
        title=re.match(r"(?:附件\d*[：:]?)?关于[^。；：:《》]{2,110}?(?:公益性?(?:管护)?岗位|管护岗位|公益岗)"
                       r"[^。；：:]{0,16}?承诺[函书]",head)
        if not title:continue
        names=veto_evidence.document_subjects(x for x in blocks if x.get("page_pdf")!=b.get("page_pdf"))
        if len(names)!=1 or next(iter(names)) not in title[0]:continue
        body=s[title.end():]
        if (re.search(r"(?:我村|本村|本单位|村委会|村民委员会|人民政府)[^。；]{0,55}?(?:郑重|特此)?承诺",body)
                and re.search(r"公益性?(?:管护)?岗位|管护岗位|公益岗",body)
                and re.search(r"(?:工资|报酬|薪酬)[^。；]{0,30}(?:支付|计发|发放|元)",body)
                and re.search(r"(?:资金|经费|工资|报酬)(?:来源)?由[^。；，,]{1,35}(?:解决|支付|承担|列支|保障)",body)):
            result.append(veto_evidence.document_ref(b))
    return result


def _commitment(rows, scan_refs=(), checked_refs=()):
    if checked_refs:
        return _check("A8","公益岗工资资金承诺函","needs_review",
                      "已定位本项目公益岗专项承诺函及工资、资金承担条款（p%d，OCR 文字已核对）；"
                      "仍需核原件、出具单位、承诺期限及签章，不据此判定已计入劳务报酬。" % checked_refs[0]["page"],
                      checked_refs)
    related, general, identified = [], [], []
    declarations = {}
    rows=[r for r in rows if veto_evidence.document_text(r[0]) and not r[0].get("ocr_provenance")]
    for block, _, s, quote in rows:
        if re.search(r"(?:本单位|本村|本公司|村民委员会|财政局|人民政府|合作社)[，,:：]?(?:郑重|特此)?(?:承诺|保证)", s) and (
            re.search(r"支付|发放|承担|安排资金|落实资金", s) and re.search(BRANCH["A"], s)
        ):
            if block.get("page_pdf") is not None:
                declarations.setdefault(block["page_pdf"], []).append(_ref(block, quote))
    for block, chapter, s, quote in rows:
        if not re.search(COMMITMENT, s):
            continue
        ref = _ref(block, quote, re.search(rf".{{0,28}}(?:{COMMITMENT}).{{0,35}}", s))
        if re.search(BRANCH["A"], s + chapter) and re.search(r"岗位|工资|薪酬|管护经费", s):
            related.append(ref)
            # A document-like title and an actual undertaking must be present together.
            # A generic capital commitment or “拟提供承诺函” never fills the requirement.
            full = _compact(veto_evidence.text(block))
            if re.search(rf"^(?:附件[0-9一二三四五六七八九十]*[：:]?)?(?:关于)?.{{0,70}}{COMMITMENT}", full) and (
                declarations.get(block.get("page_pdf")) and re.search(r"项目", full)
                and not re.search(r"(?:未|暂无|拟|待|须|应)(?:另行)?(?:提供|提交|出具|附上)(?:资金)?承诺函", full)
            ):
                identified.extend([ref, *declarations[block["page_pdf"]]])
        else:
            general.append(ref)
    if identified:
        return _check("A8", "公益岗工资资金承诺函", "needs_review", "定位到指向本项目公益岗资金的承诺文字；核对原件、出具单位、承诺期限和签章。", identified)
    if scan_refs:
        from scan_precheck import describe, LABEL
        return _check("A8","公益岗工资资金承诺函","needs_review",
                      f"{LABEL}：{describe(scan_refs)}；请核资金来源、支付期限、出具单位和签章，不据此认定计入申报报酬。",list(scan_refs))
    message = "未取得专门覆盖本项目公益岗工资的有效承诺函；县级情况说明须明确本项目公益岗工资来源、金额和期限，请核对原件、出具单位及签章。"
    if general:
        message += "已发现一般项目资金承诺函线索，不能替代公益岗工资承诺。"
        general.sort(key=lambda ref: not bool(re.search(r"^关于.*承诺函", _compact(ref["quote"]))))
    return _check("A8", "公益岗工资资金承诺函", "insufficient", message, related + general[:3])


def _common_fields(rows, active):
    separate = [s for _, s in _evidence(rows, [r"(?:与|和)建设期(?:劳务)?报酬(?:分开|分别|单独)列示|(?:单独|分别)列示[^，,。]{0,22}(?:报酬|收入|工资|分红)"])]
    ratio = _pick(rows, [rf"占(?:(?:项目)?劳务报酬(?:总额|合计))(?:的|为|比例)?[：:]?({NUMBER})%"],
                  lambda m: _num(m[1]) if 0 <= _num(m[1]) <= 100 else None)
    checks = [
        _field("C1", "专项收入占劳务报酬总额比例", ratio, "%"),
        _check("C2", "与建设期劳务报酬分列", "supported" if separate else "insufficient",
               "有分列说明，仍需核对表中实际列示。" if separate else "未取得分列说明，请核对申报口径，不要将不同期间报酬直接相加。", separate),
    ]
    for check in checks:
        if not active and check["status"] != "supported":
            check["status"] = "not_triggered"
            check["reason"] = "未确认该分支计入申报报酬；若计入，须核本项。"
    return checks


def _fields(rows, all_rows, key, active, tolerance, scan_refs=(), checked_refs=()):
    def job_name(m):
        name=m[1].split('岗位职责')[-1]
        return re.sub(r'^[一二三四五六七八九十、.]+','',name)
    explicit_job = _pick(rows, [r"(?:岗位工种|岗位名称|产业用工岗位)[：:]([^，,;|：:\d]{2,28}?)(?=$|[，,;|]|(?:\d+[人个]))",
                       r"([^，,;|：:\d]{2,18}?(?:养护员|管护员|保洁员|巡查员|维护员|操作工|分拣工))岗位职责",
                       r"(?:岗位职责|工种)[：:]?([^，,;|：:\d]{2,16}?(?:养护员|管护员|保洁员|巡查员))岗位职责",
                       r"(?:设置|设立|设有|开发|提供)([^，,;|：:\d]{2,18}?(?:养护员|管护员|保洁员|巡查员|维护员|操作工|分拣工))(?:\d+(?:人|名|个))?"],job_name)
    duties = _pick(rows,[r"主要职责为(?:负责)?([^，,;|：:\d]{3,38})",
                        r"(?:主要)?负责([^，,;|：:\d]{3,24}?(?:清扫|养护|管护|维护|巡检|巡视|清掏疏通|保洁))(?:工作|任务)?"])
    job=explicit_job or duties
    specific = [v for v in job if re.search(r'道路|地下管网|护坝|护地坝|保洁员|养护员|巡查员|分拣工', v)]
    if specific:
        job = {v: refs for v, refs in job.items() if v in specific}
    for short in list(job):
        longer = next((v for v in job if short != v and short in v), None)
        if longer:
            job[longer].extend(job.pop(short))
    count,count_parts = _headcounts(rows)
    labor = _pick(rows, [r"(?:劳动力来源|务工人员来源|用工来源)[：:](.{2,38}?)(?=$|[，,|])",
                         r"(?:主要)?为([^，,|]{2,38}?(?:低收入特殊人群|低收入人群|低收入群体|困难群众|农村劳动力))提供",
                         r"(?:用于|优先吸纳|面向|从)([^，,|]{2,38}?(?:低收入特殊人群|低收入人群|低收入群体|困难群众|农村劳动力|本村村民))(?:就业|选聘|招聘|遴选|用工|(?=$|[，,|]))"])
    # 选聘对象是一个人员集合，多个已列对象应汇总，不能当作互斥数值。
    selection = [r for r in rows if re.search(r'选聘对象|优先安[排置]|岗位人员选聘|符合条件.*(?:脱贫|低收入)', r[2])]
    groups = []
    for r in selection:
        for name, rx in [('脱贫人口', r'脱贫人口|脱贫户'), ('防返贫监测对象', r'易返贫致贫监测对象|防返贫监测对象|监测对象|边缘易致贫户'),
                         ('易地扶贫搬迁人口', r'易地扶贫搬迁户|易地扶贫搬迁人口'), ('其他低收入人口', r'其他低收入人口|农村低收入群体|低收入群体'),
                         ('因疫因灾滞留农村劳动力', r'因疫因灾滞留农村的劳动力')]:
            if re.search(rx, r[2]) and name not in groups:
                groups.append(name)
    rates = {u: _rate(rows, u) for u in PERIOD}
    duration = {u: _duration(rows, u) for u in PERIOD}
    annual_rate = _pick(rows, [rf"每人每年(?:可|预计|约)?(?:获得|发放|发给|领取)?(?:工资|稳定收入|报酬|收入)?[：:为]?{MONEY}",
                              rf"{MONEY}/人[·/]年"], lambda m: _money(m[1], m[2]))
    annual = _pick(rows, [
        rf"(?<![人每一二三四五六七八九十\d])(?:年发放劳务报酬|年度(?:务工|工资|劳务)?报酬(?:规模|总额|合计)?|年工资总额|年度工资(?:总额|合计|规模))[：:为共计|]*{MONEY}(?!/人|/月|/年)",
    ], lambda m: _money(m[1], m[2]))
    wage = {f"{_display(v)}元/人·{label}": s
            for u, (pattern, label, cap) in PERIOD.items() for v, s in rates[u].items()}
    if not wage:
        wage = {f"{_display(v)}元/人·年": s for v, s in annual_rate.items()}
    display_labor = {re.sub(r"^当地", "", v): s for v, s in labor.items()}
    if groups:
        display_labor = {'、'.join(groups): [_ref(r[0], r[3]) for r in selection]}
    if len(display_labor) == 2:  # same class, named with or without its concrete descriptors
        short, long = sorted(display_labor, key=len)
        if short in long:
            display_labor[long] += display_labor.pop(short)
    calc = _arithmetic(key, count, rates, duration, annual, tolerance, annual_rate)
    process = _check("A6" if key == "A" else "B7", "年度报酬测算过程",
                     "supported" if calc and calc["status"] == "consistent" else "needs_review" if calc else "insufficient",
                     calc["reason"] if calc else "未取得同分支、同口径的人数、工资标准、明确年度计薪期限及可对账总额；合同期限不等于实际计薪期。",
                     calc["sources"] if calc else [])
    checks = [
        _field("A1" if key == "A" else "B3", "岗位工种", job),
        _field("A2" if key == "A" else "B4", "用工规模", count, "人"),
        _field("A3" if key == "A" else "B5", "工资标准", wage),
        _field("A4" if key == "A" else "B6", "劳动力来源", display_labor),
    ]
    checks[0].update(job_basis='explicit_name' if explicit_job else 'duty_description',
                     responsibilities=[dict(description=name,evidence=_dedup(refs)) for name,refs in duties.items()])
    if count_parts:
        field=checks[1]
        field['included_parts']=count_parts
        field['reason']+=('；包含分项：' if count else '；已取得包含关系中的分项：')+'、'.join(p['label']+p['value']+p['unit'] for p in count_parts)+'。分项计入总数，不作为不同总人数互相比较。'
        field['evidence']=_dedup(field['evidence']+[e for p in count_parts for e in p['evidence']])
    calculations = [calc] if calc else []
    years = _programme_years(rows)
    period_check = _field('A9' if key == 'A' else 'B8', '岗位设置期限' if key == 'A' else '产业运营期间', years, '年')
    if not years:
        three = [s for _, s in _evidence(rows, [rf'{THREE_YEARS}(?:产业)?(?:运营|经营|务工|用工|分红|收入)'])]
        if three:
            years = {Decimal(3): three}
            period_check = _field('A9' if key == 'A' else 'B8', '岗位设置期限' if key == 'A' else '产业运营期间', years, '年')
    if calc and _sole(years) is not None:
        calculations.append(_period_calculation(rows, calc, years, tolerance))
    if key == "A":
        funds = _pick(rows, [r"(?:由|从|通过)([^，,|：:\d]{2,54}?)(?:中|予以|列支|安排)?(?:(?<!转移)支付|支出|列支|拨付|承担|保障|解决|支持)",
                             r"(?:资金渠道|资金来源|工资资金来源|管护经费来源)[：:]([^，,|：:\\d]{2,48})"],
                      lambda m: _fund_source(m[1]) if re.search(r"集体|财政|公共服务|运营收益|统筹整合|社会帮扶|专项|自筹|合作社|企业|捐赠|光伏|转移支付", m[1]) else None)
        # “项目所在村村集体/村集体经济资金”并非两种来源；不同具名村仍分别列示。
        local=r"(?:本村|项目所在村)?村集体(?:经济)?(?:资金|收入)?"
        named=[v for v in funds if re.fullmatch(r"[\u4e00-\u9fff]{1,12}村集体(?:经济)?(?:资金|收入)?",v) and not re.fullmatch(local,v)]
        common=named[0] if len(named)==1 else "村集体资金"
        for v in list(funds):
            if v!=common and re.fullmatch(local,v):
                funds.setdefault(common,[]).extend(funds.pop(v))
        annual_check = _field("A5", "年度务工报酬合计", annual, "元")
        if not annual and calc:
            annual_check.update(status='supported', value=calc['calculated_yuan']+'元/年（程序复算）',
                                reason="程序复算年度报酬=" + calc["calculated_yuan"] + "元；原文未单列年度合计，未将复算数冒充原文申报数。", evidence=calc["sources"])
        if calc and calc['status'] in ('annual_equivalent', 'calculated_only'):
            process.update(status='supported', reason=calc['reason']+' 已保留输入和公式；计入口径单独判断。')
        checks.extend([annual_check, process, _field("A7", "资金支付渠道", funds), _commitment(all_rows, scan_refs, checked_refs), period_check])
        if len(funds)>1:
            channel = next(c for c in checks if c['id']=='A7')
            channel['reason'] = '原文列有不同层次的资金渠道：'+'；'.join(funds)+'。需核对是否为统筹资金的具体来源，不直接认定前后矛盾。'
            channel['candidates'] = list(funds)
    else:
        operator = _pick(rows, [r"(?:项目运营主体|运营主体|运营单位|运营方)[：:为]([^，,|：:\d]{2,35})",
                                r"(?:由|委托)([^，,|：:\d]{2,28}(?:合作社|公司|村委会|村集体|联合社))(?:负责)?(?:项目|产业)?运营"])
        ratio = _pick(rows, [rf"(?:年度)?分红比例[：:为|]*({NUMBER})%"],
                      lambda m: _num(m[1]) if 0 <= _num(m[1]) <= 100 else None)
        base = _pick(rows, [rf"(?:年度可分配收益|年度分红基数|年分红基数)[：:为|]*{MONEY}"], lambda m: _money(m[1], m[2]))
        dividends = _pick(rows, [rf"(?:年度分红总额|年分红总额|年度分红金额)[：:为|]*{MONEY}"], lambda m: _money(m[1], m[2]))
        method = [s for _, s in _evidence(rows, [r"(?:分配办法[：:]|按(?:股权|股比|股份|持股|入股|劳务贡献)|根据(?:股权|股份|用工))[^，,|]{2,30}"])]
        values = [_sole(x) for x in (base, ratio, dividends)]
        if all(x is not None for x in values):
            amount = values[0] * values[1] / 100
            delta = amount - values[2]
            dpc = abs(delta / values[2]) * 100 if values[2] else None
            equal = dpc <= tolerance if dpc is not None else delta == 0
            calculations.append(dict(branch=key, formula="年度可分配收益×年度分红比例", status="consistent" if equal else "discrepancy",
                                     calculated_yuan=_display(amount), declared_yuan=_display(values[2]), difference_yuan=_display(delta),
                                     deviation_percent=_display(dpc) if dpc is not None else None,
                                     inputs={"base_yuan": _display(values[0]), "ratio_percent": _display(values[1])},
                                     reason=f"复算分红{_display(amount)}元/年；申报分红{_display(values[2])}元/年，差额{_display(delta)}元。",
                                     sources=_dedup(base[values[0]] + ratio[values[1]] + dividends[values[2]])))
        parts = [part for _, _, s, _ in rows for part in re.split(r'[，,]', s)]
        dividend_applies = any(re.search(r'分红|折股量化', s) and not re.search(r'不涉及|不计入|未计入|不包括|不设', s) for s in parts)
        wage_applies = any(re.search(r'用工|工资|岗位|工资标准', s) and not re.search(r'不涉及|不计入|未计入|不包括|不设', s) for s in parts)
        if dividend_applies and method and dividends:
            process["evidence"] = _dedup(process["evidence"] + method + [s for v in dividends.values() for s in v])
            if len(calculations) > int(bool(calc)) and calculations[-1]["status"] == "discrepancy":
                process["status"] = "needs_review"
                process["reason"] += " 年度分红复算与原文不一致。"
        checks = [_field("B1", "项目运营主体", operator), _field("B2", "年度分红比例", ratio, "%")] + checks + [
            process, period_check]
        if calc and calc['status'] in ('annual_equivalent', 'calculated_only'):
            process.update(status='supported')
        if dividend_applies:
            dividend_calc = next((c for c in calculations if c['formula']=='年度可分配收益×年度分红比例'), None)
            checks.extend([_field('B9','年度分红基数',base,'元'), _field('B10','年度分红金额',dividends,'元'),
                _check('B11','年度分红测算过程', 'supported' if dividend_calc and dividend_calc['status']=='consistent' else 'needs_review' if dividend_calc else 'insufficient',
                       dividend_calc['reason'] if dividend_calc else '未取得可对账的分红基数、比例及年度分红金额。', dividend_calc['sources'] if dividend_calc else [])])
            if dividend_calc and _sole(years) is not None:
                calculations.append(_period_calculation(rows, dividend_calc, years, tolerance, dividend=True))
        for c in checks:
            if (c['id']=='B2' and not dividend_applies) or (c['id'] in ('B3','B4','B5','B6','B7') and not wage_applies):
                c.update(status='not_applicable', reason='本分支未涉及该类收入，不要求填写对应字段。', required=False)
        checks.append(_check('B0','收入类型适用性','supported' if wage_applies or dividend_applies else 'needs_review',
                             '、'.join(x for x, yes in [('产业用工工资',wage_applies),('折股分红',dividend_applies)] if yes) or '尚未明确运营收入由工资还是分红构成。'))
    for c in checks:
        c.setdefault('required', True)
        _confirmed_absence(rows, c)
    for c in calculations:
        if c['formula'].startswith('年度复算'):
            checks.append(_check('A10' if key=='A' else 'B12'+('D' if '分红' in c['formula'] else 'W'),
                '期间报酬总额复算', 'needs_review' if c['status'] in ('needs_review','discrepancy') else 'supported',
                c['reason'], c['sources'], required=True))
    common = _common_fields(rows, active)
    for c in common:
        c['required'] = False
    return checks + common, calculations


def _trace(calc):
    """Use the same trace format as the advance-review workbench and its exports."""
    raw = calc.get("inputs", {})
    labels = {
        "people": ("用工人数", "人"),
        "rate_yuan": ("工资标准", "元/" + raw.get("period_unit", "年")),
        "period": ("年度计薪期限", raw.get("period_unit", "")),
        "annual_per_person_yuan": ("人均年报酬", "元/人·年"),
        "base_yuan": ("年度可分配收益", "元"),
        "ratio_percent": ("年度分红比例", "%"),
        "annual_total_yuan": ("年度复算报酬", "元/年"),
        "programme_years": ("原文设置年限", "年"),
    }
    return {
        **calc,
        "label": TITLES[calc["branch"]] + ("（等效折算，不作计入认定）" if calc["status"] == "annual_equivalent" else ""),
        "inputs": [{"name": name, "value": raw[key], "unit": unit} for key, (name, unit) in labels.items() if key in raw],
        "calculated": calc["calculated_yuan"], "calculated_unit": calc.get('calculated_unit', '元/年'),
        "declared": calc.get("declared_yuan"), "declared_unit": calc.get('calculated_unit', '元/年'),
        "basis_hits": [calc["reason"]] if calc.get("reason") else [],
        "evidence": calc["sources"],
    }


def _post_table_scope(scope, volumes, table_report, computed):
    """Use the submitted T3 wage column and its own subtotals, never the estimate column."""
    from project_reconciliation import logical_tables

    funds = [(b, s, quote) for b, _, s, quote in scope
             if veto_evidence.document_text(b) and
             re.search(r'不(?:使用|占用|列支)(?:本项目|申请的|申请|上级|中央预算内)*以工代赈(?:专项)?资金', s)
             and re.search(r'统筹|社会帮扶|财政|村集体|自筹|另行安排', s)]
    period = next((c for c in computed if c['formula']=='年度复算报酬×原文设置年限'
                   and c['status'] in ('calculated_only','consistent')), None)
    candidates = [t for t in (table_report or {}).get('tables', []) if t.get('standard_id')=='T3']
    tables = logical_tables(deepcopy(candidates))
    volume_map = veto_evidence.volume_map(volumes)
    pages = {key: veto_evidence.pages_of(volume_map.get(key)) for key in ('ky_text','cs_design')}
    proofs, mentions, examined = [], [], []

    def amount(row):
        field = row.get('field_states', {}).get('wage', {})
        raw = _compact(str(field.get('raw') or '')).replace(',','').replace('，','')
        match = re.fullmatch(r'(\d+(?:\.\d+)?)(万元|元)?', raw)
        if not match:
            return None
        value = Decimal(match[1])
        unit = match[2] or ('万元' if '万元' in (field.get('header') or '') else
                            '元' if '元' in (field.get('header') or '') else None)
        if unit:
            factor = 10000 if unit=='万元' else 1
            return value*factor, Decimal(1).scaleb(value.as_tuple().exponent)*factor/2

    for table in tables:
        table_pages = set(table['pages'])
        if not re.search(r'用工.*劳务报酬.*测算', _compact(table.get('title') or '')):
            continue
        relevant = [row for row in table['rows'] if not row.get('placeholder')]
        if not relevant:
            continue
        examined.append(table['pages'])
        post_rows = [row for row in relevant if re.search(
            BRANCH['A']+r'|道路清扫管护|(?:地下)?管网巡检|建后管护', _compact(row['raw']))]
        totals = [row for row in relevant if row.get('total') and
                  re.match(r'^(?:\|)?(?:总计|合计)\|', _compact(row['raw']))]
        stage = next((key for key, pp in pages.items() if table_pages and table_pages <= pp), None)
        same_stage = stage and any(b.get('page_pdf') in pages[stage] for b, _, _, _ in scope)
        if same_stage and len(totals)==1 and relevant[-1] is totals[0] and amount(totals[0]):
            for row in post_rows:
                if row is not totals[0] and amount(row) and amount(row)[0]>0 and not re.search(
                        r'不计入|未计入|另列|不纳入|不含', _compact(row['raw'])):
                    mentions.append(dict(row['source'], block_id=row['source']['table_id']))
        roots = [row for row in relevant if re.match(r'^[一二三四五六七八九十]+\|', _compact(row['raw']))]
        matching_funds = [ref for ref in funds if stage and ref[0].get('page_pdf') in pages[stage]]
        if not (period and matching_funds and not post_rows and len(totals)==1 and relevant[-1] is totals[0] and roots
                and max(table_pages)-min(table_pages)+1==len(table_pages)):
            continue
        whole, parts = amount(totals[0]), [amount(row) for row in roots]
        if not whole or any(value is None for value in parts):
            continue
        annual = _num(period['inputs']['annual_total_yuan'])
        term = _num(period['calculated_yuan'])
        if any(amount(row) and amount(row)[0] in (annual,term)
               and not row.get('cross_project_name') and not row.get('values', {}).get('name')
               for row in relevant):
            continue
        diff = abs(whole[0]-sum(value[0] for value in parts))
        rounding = whole[1]+sum(value[1] for value in parts)
        if diff <= rounding and term > rounding:
            b, _, quote = matching_funds[0]
            refs = [dict(row['source'], block_id=row['source']['table_id']) for row in [*roots, totals[0]]]
            proofs.append((table['pages'], whole[0], [_ref(b, quote), *refs]))
    return examined, mentions, proofs, period


def evaluate(blocks,candidates=(),*,volumes=None,table_report=None):
    import current_veto
    import rule_config

    rows = list(_clauses(blocks))
    checked_post = _checked_post(rows)
    from scan_precheck import cite, LABEL
    scan_refs=[cite(b,r"工资按|资金由|不使用上级资金|设置.{0,18}公益性岗位") for b in candidates if b["material_kind"]=="post"]
    tolerance = Decimal(str(rule_config.threshold("calculation_deviation_percent", 5)))
    branches, evidence, calculations = [], [], []
    table_exclusion = None
    for key in BRANCH:
        hits = _inclusion(rows, key)
        if key=="A":
            hits["leads"].extend([*checked_post,*scan_refs])
        if not any(hits.values()):
            continue
        included, excluded, leads = hits["included"], hits["excluded"], hits["leads"]
        state = "conflicting" if included and excluded else "included" if included else "excluded" if excluded else "potential"
        message = {
            "conflicting": "原文同时有计入和不计入口径，须核对报酬构成及版本。",
            "included": "已定位明确计入申报劳务报酬的表述；按该分支逐项核验。",
            "excluded": "已定位不计入或未设置的说明，不触发该分支缺项否决。",
            "potential": "发现岗位／收益安排，但未确认计入申报劳务报酬；不因缺证直接否决。",
        }[state]
        if key=='A' and state=='potential':
            message='已定位公益岗／管护岗安排，逐项核查岗位、人员、报酬测算、资金渠道及承诺函。'
        scope = _scope(rows, key)
        checks, computed = _fields(scope, rows, key, state in ("included", "conflicting"), tolerance, scan_refs, checked_post) if state != "excluded" else ([], [])
        if key == 'A' and state == 'potential':
            examined, mentions, proofs, period = _post_table_scope(scope, volumes, table_report, computed)
            if mentions and not proofs:
                state, message = 'included', '已在用工需求及劳务报酬测算表定位建后岗位，按该分支逐项核验。'
                included = mentions
                checks, computed = _fields(scope, rows, key, True, tolerance, scan_refs, checked_post)
                checks.insert(0,_check('A_TABLE','建后报酬计入口径','supported',message,mentions))
            elif len(proofs)==1 and not mentions:
                table_pages, total, excluded = proofs[0]
                page = f"p{table_pages[0]}" + (f"–p{table_pages[-1]}" if len(table_pages)>1 else '')
                table_exclusion = (f"建后公益性岗位报酬测算为{_display(_num(period['calculated_yuan'])/10000)}万元"
                                   f"，按原文另行筹资，未计入{page}测算表申报劳务报酬{_display(total/10000)}万元，本项未触发否决。")
                state, message = 'excluded', table_exclusion
                checks = [_check('A_TABLE','建后报酬计入口径','supported',message,excluded+period['sources'])]
                computed = []
            elif table_report is not None:
                message = ('已核测算表，尚不能确认建后报酬是否计入申报合计，需核同阶段的资金说明和合计口径。'
                           if examined else '未定位可核对的用工需求及劳务报酬测算表，暂不能确认建后报酬是否计入。')
                checks = [_check('A_TABLE','建后报酬计入口径','needs_review',message,mentions+leads[:2])]
                computed = []
        if key=="A" and (scan_refs or checked_post) and state=="excluded" and not table_exclusion:
            checks.append(_commitment(rows,scan_refs,checked_post))
        trigger = included + excluded + leads[:2]
        if key!='A':
            checks.insert(0, _check(key, TITLES[key] + "是否计入", "supported" if state in ("included", "excluded") else "needs_review", message, trigger))
        confirmed = [c for c in checks if c.get('required') and c['status']=='confirmed_missing']
        mismatches = [c for c in computed if c['status']=='discrepancy']
        # A confirmed statement of inclusion plus reproducible contradiction/express absence
        # can close the veto. Missing extraction/ambiguous candidates remain pending.
        fail_reasons = ([c['title']+'：'+c['reason'] for c in confirmed] + [c['reason'] for c in mismatches]) if state=='included' else []
        pending = [c for c in checks if c.get('required', True) and c['status'] in ('insufficient','needs_review')]
        decision = 'fail' if fail_reasons else 'not_triggered' if state=='excluded' else 'manual' if state!='included' or pending else 'pass'
        branch_reason = '已确认计入申报劳务报酬；'+ '；'.join(fail_reasons) if fail_reasons else message
        if pending:
            branch_reason += ' 待确认：'+'、'.join(c['title'] for c in pending)+'。'
        branches.append(dict(id=key, status=state, decision=decision, reason=branch_reason,
            missing_items=[c['title'] for c in pending if c['status']=='insufficient'],
            confirmed_defects=fail_reasons, trigger_evidence=_dedup(trigger), checks=checks))
        evidence.extend(s for check in checks for s in check["evidence"])
        calculations.extend(computed)
    scoped_pay = []
    for block, _, s, quote in rows:
        if re.search(r"建设期", s) and (m := re.search(rf"(?:预计|拟)?发放劳务报酬{MONEY}", s)):
            scoped_pay.append(_ref(block, quote, m))
    if scoped_pay:
        evidence.extend(scoped_pay[:4])
    active = [b for b in branches if b["status"] != "excluded"]
    checks = [c for branch in branches for c in branch["checks"]]
    unresolved = any(b['decision']=='manual' for b in branches)
    # 构建对标专家核查表的公益性岗位六要素结构化摘要（工种/规模/对象/标准/渠道/承诺函）
    public_post_profile = None
    branch_a = next((b for b in active if b["id"] == "A"), None)
    if branch_a:
        by_cid = {c["id"]: c for c in branch_a["checks"]}
        def _val_of(cid, missing_txt):
            c = by_cid.get(cid)
            if not c:
                return missing_txt
            if c.get("value"):
                return str(c["value"])
            if c.get('candidates'):
                return '；'.join(c['candidates'])
            if c.get("status") == "needs_review" and c.get("reason"):
                m = re.search(r"存在不同候选值（([^）]+)）", str(c["reason"]))
                if m:
                    return m.group(1)
            return missing_txt
        a7_c = by_cid.get("A7") or {}
        channel_conflict = a7_c.get("status") == "needs_review"
        a8_c = by_cid.get("A8") or {}
        commit_txt = (a8_c["reason"] if any(e.get("evidence_status") in ("ocr_pending","ocr_text_confirmed") for e in a8_c.get("evidence",[])) else
                      "已定位承诺文字（待核原件签章）" if a8_c.get("status")=="needs_review" else "未确认专项承诺函，须核原件")
        job_val = _val_of("A1", "未明确描述工种")
        public_post_profile = {
            "job": job_val,
            "people": _val_of("A2", "未明确人数"),
            "labor": _val_of("A4", "未明确人员对象"),
            "wage": _val_of("A3", "未明确工资标准"),
            "channel": _val_of("A7", "未明确资金渠道") + ("（另有渠道表述，需核对应关系）" if channel_conflict else ""),
            "commitment": commit_txt,
            "missing_job": job_val == "未明确描述工种",
            "channel_conflict": channel_conflict,
            "missing_commitment": a8_c.get("status") != "needs_review",
            "annual": _val_of('A5', '尚未取得年度报酬测算'),
            "programme_period": _val_of('A9', '未取得设置期限'),
            "programme_total": next((c['reason'] for c in calculations if c['branch']=='A' and c['formula']=='年度复算报酬×原文设置年限'), '设置期限或年度报酬不足，无法复算期间总额'),
        }

    failed = [b for b in branches if b['decision']=='fail']
    if failed:
        status, reason = 'fail', '；'.join(b['reason'] for b in failed)
    elif unresolved:
        status = "manual"
        reason = "；".join(b["reason"] for b in active)
        if public_post_profile:
            pp = public_post_profile
            reason += (
                f" 公益岗六要素：工种【{pp['job']}】｜人数【{pp['people']}】｜对象【{pp['labor']}】"
                f"｜标准【{pp['wage']}】｜年度【{pp['annual']}】｜期间测算【{pp['programme_total']}】"
                f"｜渠道【{pp['channel']}】｜承诺函【{pp['commitment']}】。"
            )
        if scoped_pay:
            reason += " 发现建设期报酬口径；不能据此把后续岗位收入并入同一总额。"
        if any(c["id"] == "A8" and c["status"] != "supported" for c in checks) and not public_post_profile:
            reason += " 公益岗工资专项承诺函待核。"
    elif active:
        status, reason = "pass", "已取得专项报酬计入口径及本规则要求的同分支核验资料。"
    elif table_exclusion:
        status, reason = 'pass', table_exclusion
    elif not rows:
        status, reason = "manual", "未取得可核验正文或表格，不能判断专项收入是否计入劳务报酬。"
        checks.append(_check("V10_COVERAGE", "专项收入证据覆盖", "insufficient", reason))
    else:
        status, reason = "pass", "当前可解析范围未触发专项收入计入条件，不代表未覆盖附件已核查。"
    if scan_refs and not public_post_profile and not table_exclusion:
        reason+=f" 公益岗专项承诺函 p{scan_refs[0]['page']}（{LABEL}），须核承诺与报酬计入口径。"
        if status=="pass":status="manual"
    elif checked_post and not public_post_profile and not table_exclusion:
        reason+=f" 已定位公益岗专项承诺函（p{checked_post[0]['page']}，OCR 文字已核对），须核原件签章及资金适用范围。"
        if status=="pass":status="manual"
    evidence = _dedup(evidence)
    detail = [{
        **c, "name": f"{c['id']} {c['title']}：{c['reason']}",
        "ok": True if c["status"] == "supported" else False if c['status']=='confirmed_missing' else None,
        "page": c["evidence"][0]["page"] if c["evidence"] else None,
    } for c in checks]
    triggered = any(b["status"] in ("included", "conflicting") for b in active)
    review = dict(status=status, reason=reason, branches=branches, calculations=calculations,
                  calculation_triggered=triggered, evidence=evidence,
                  construction_pay_evidence=_dedup(scoped_pay[:4]))
    result = current_veto.result(status, reason, detail, evidence)
    result.update(income_review=review, business_checks=checks, calculation_triggered=triggered,
                  calculation_evidence=[_trace(c) for c in calculations],
                  public_post_profile=public_post_profile,
                  need_human=status == "manual", ai_advisory_only=True)
    return result
