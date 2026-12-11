"""V7造价证据：按字段取分项单价或用明确合价÷工程量，不执行负面清单。"""
import re
from decimal import Decimal
import veto_evidence as ve


def flat(x):return re.sub(r'\s+','',str(x or '')).replace('（','(').replace('）',')')


def number(x):
    s=flat(x).replace(',','').replace('，','')
    return Decimal(s) if re.fullmatch(r'\d+(?:\.\d+)?',s) else None


def money(x,header='',page_unit=None):
    s=flat(x);m=re.fullmatch(r'(\d[\d,]*(?:\.\d+)?)(万元|元)?',s)
    if not m:return None
    unit=m[2] or ('万元' if '万元' in flat(header) else '元' if '元' in flat(header) else page_unit)
    return Decimal(m[1].replace(',',''))*({'万元':Decimal(10000),'元':Decimal(1)}.get(unit)) if unit in ('万元','元') else None


def unit(x):
    x=flat(x)
    return {'m':'米','km':'公里','千米':'公里','m2':'平方米','m²':'平方米','㎡':'平方米',
            'm3':'立方米','m³':'立方米','工日':'工日'}.get(x,x)


def rows(blocks, include_unpriced=False):
    page_units={}
    for b in blocks:
        if b.get('type')!='text' or ve.policy(b):continue
        m=re.search(r'(?:^|\n)\s*金额单位[：:]?\s*(万元|元)\s*(?:\n|$)',ve.text(b))
        if m:page_units[b.get('page_pdf')]=m[1]
    out=[]
    for b in blocks:
        if b.get('type')!='table' or ve.policy(b):continue
        cells=(b.get('table') or {}).get('cells',[])
        supplied=(b.get('table') or {}).get('header')
        headers=([(-1,supplied)] if supplied else [])+list(enumerate(cells[:8]))
        for hi,header in headers:
            hs=[flat(c) for c in header]
            def col(rx):
                hits=[i for i,h in enumerate(hs) if re.fullmatch(rx,h)]
                return hits[0] if len(hits)==1 else None
            name=col(r'(?:单项|分项|工程|项目|分部分项|工程或费用|项目及费用|工程及费用)名称|工程项目及费用|工程项目|名称')
            price=col(r'(?:(?:项目|本项目|概算|预算|申报)?(?:综合单价|单价|单位造价))(?:\([^)]*\))?')
            amount=col(r'(?:金额|合价|合计|总价)(?:\([^)]*\))?')
            qty=col(r'(?:数量|工程量)(?:\([^)]*\))?')
            measure=col(r'(?:计量)?单位')
            benchmark=col(r'(?:行业定额|行业基准|本地同类项目|当地同类项目|本地市场|当地市场)(?:综合)?(?:单价|基准价|参考价)(?:\([^)]*\))?')
            source=col(r'(?:基准|参考|对比|取价|比较)(?:项目|来源|依据)')
            code=col(r'定额编号|定额号|定额编码')
            width=col(r'(?:道路|路面|硬化)?宽度(?:\((?:m|米|cm|厘米|mm|毫米)\))?')
            if name is None or price is None and (amount is None or (qty is None and not include_unpriced)):continue
            denom=re.search(r'[/／]([^()]+)',hs[price]) if price is not None else None
            for ri,row in enumerate(cells[hi+1:] if hi>=0 else cells,hi+2 if hi>=0 else 1):
                def cell(i):return str(row[i] or '').strip() if i is not None and i<len(row) else ''
                label=cell(name)
                if not label or re.search(r'合计|总计|小计|总投资',label) or not re.search(r'[\u4e00-\u9fffA-Za-z]',label):continue
                u=unit(cell(measure) or (denom[1] if denom else ''))
                if not u and not include_unpriced:continue
                if denom and cell(measure) and unit(denom[1])!=u:continue
                page_unit=page_units.get(b.get('page_pdf'))
                p=money(cell(price),hs[price],page_unit) if price is not None else None
                q=number(cell(qty));a=money(cell(amount),hs[amount],page_unit) if amount is not None else None
                amount_resolution=None
                if a is not None:
                    original=flat(cell(amount)).replace(',','')
                    numeric=Decimal(re.sub(r'(万元|元)$','',original))
                    in_wan=original.endswith('万元') or (not original.endswith('元') and
                           ('万元' in hs[amount] or ('元' not in hs[amount] and page_unit=='万元')))
                    amount_resolution=Decimal(1).scaleb(numeric.as_tuple().exponent)*(10000 if in_wan else 1)
                calculation=None
                if p is None and (price is None or not cell(price)) and u and q is not None and q>0 and a is not None:
                    p=a/q;calculation=f'本行合价{a}元÷本行工程量{q}{u}＝{p}元/{u}'
                if p is None and not include_unpriced:continue
                bp=money(cell(benchmark),hs[benchmark],page_unit) if benchmark is not None else None
                src=cell(source)
                if not re.search(r'《[^》]+》|(?:项目|定额).+\d|[^\s]{4,}项目$',src):bp=None
                road_width=number(cell(width))
                if road_width is not None and width is not None:
                    if re.search(r'\((?:cm|厘米)\)',hs[width]):road_width/=100
                    elif re.search(r'\((?:mm|毫米)\)',hs[width]):road_width/=1000
                    elif not re.search(r'\((?:m|米)\)',hs[width]):road_width=None
                out.append(dict(item=label,unit=u,price=str(p) if p is not None else None,code=cell(code),
                    benchmark=str(bp) if bp is not None and bp>0 else None,benchmark_source=src,
                    calculation=calculation,quantity=str(q) if q is not None else None,
                    amount_yuan=str(a) if a is not None else None,width_m=float(road_width) if road_width is not None else None,
                    raw_amount=cell(amount), raw_price=cell(price), raw_quantity=cell(qty),
                    amount_resolution_yuan=str(amount_resolution) if amount_resolution is not None else None,
                    evidence=dict(ve.ref(b,' | '.join(str(x or '') for x in row)),row=ri,header=list(header))))
            break
    return out


def row_key(evidence):
    return evidence.get("page"), evidence.get("block_id"), evidence.get("row"), evidence.get("quote")


def decimal_text(value):
    return format(value.normalize(), 'f') if value else '0'


def trace(group, label, formula, unit, evidence, *, result=None, original=None, difference=None, basis=""):
    return dict(group=group, label=label, formula=formula, calculated_unit=unit, declared_unit=unit,
                calculated=decimal_text(result) if result is not None else None,
                declared=decimal_text(original) if original is not None else None,
                difference=decimal_text(difference) if difference is not None else None,
                basis_hits=[basis] if basis else [], evidence=[evidence])


def amount_traces(rows):
    for row in rows:
        name, u, evidence = row['item'], row['unit'], row['evidence']
        p, q, a = (None if row[key] is None else Decimal(row[key])
                   for key in ('price', 'quantity', 'amount_yuan'))
        if row['calculation']:
            yield trace('分项工程金额', name, f'{decimal_text(a)} 元 ÷ {decimal_text(q)} {u} = {decimal_text(p)} 元/{u}',
                        f'元/{u}', evidence, result=p, basis=f"原表合价 {row['raw_amount']}，换算为 {decimal_text(a)} 元")
        elif p is not None and q is not None and u:
            result = p * q
            yield trace('分项工程金额', name, f'{decimal_text(q)} {u} × {decimal_text(p)} 元/{u} = {decimal_text(result)} 元',
                        '元', evidence, result=result, original=a, difference=result-a if a is not None else None,
                        basis=f"原表金额 {row['raw_amount']}，按表头或原值的币种换算" if a is not None
                        else '原表未取得可确认的金额，展示乘积')
        elif any(row[key] for key in ('raw_price', 'raw_amount', 'raw_quantity')):
            values = '、'.join(f'{label} {row[key]}' for key, label in
                              (('raw_quantity', '工程量'), ('raw_price', '单价'), ('raw_amount', '金额')) if row[key])
            unit_label = '元' if a is not None or p is None else f'元/{u}'
            yield trace('分项工程金额', name, f'原表取得{values}。工程量、单价、金额或单位不足以独立复算。',
                        unit_label, evidence, original=a if a is not None else p)


def amount_check(row):
    if row['calculation'] or not row['unit'] or any(row[k] is None for k in ('quantity','price','amount_yuan')):
        return None
    quantity, price, original = (Decimal(row[k]) for k in ('quantity','price','amount_yuan'))
    result = quantity * price
    difference = result-original
    rounding = Decimal(row['amount_resolution_yuan'])/2
    status = '一致' if difference==0 else '在原列取整范围内' if abs(difference)<=rounding else '金额差异待核'
    return dict(result=decimal_text(result), difference=decimal_text(difference), status=status)


def construction_costs(scope, rows, references, local, volumes):
    """Bind original estimates to separately established works without combining stages or subitems."""
    import construction_scope

    stages = ve.volume_map(volumes)
    by_page = {page: name for key, name in (('ky_text', '可研'), ('cs_design', '初设'))
               for page in ve.pages_of(stages.get(key))}
    refs_by_row = {}
    for ref in references:
        refs_by_row.setdefault(row_key(ref['evidence']), []).append(ref)
    scope_names = {work['name'] for work in scope}

    def work_names(label):
        names = set(construction_scope.names(label))
        if '生产道路' in scope_names and '道路改造与硬化' not in scope_names and '道路改造与硬化' in names:
            names.remove('道路改造与硬化')
            names.add('生产道路')
        return names | ({label} if label in scope_names else set())

    result = []
    for work in scope:
        name = work['name']
        def belongs(label):
            return (not re.search(r'含|包括|及|与|配套', label) and not _partial_cost(label)
                    and work_names(label) == {name})

        matches = [row for row in rows if belongs(row['item'])
                   and (row['amount_yuan'] is not None or row['price'] is not None)]
        attached = [ref for row in matches for ref in refs_by_row.get(row_key(row['evidence']), [])]
        attached += [ref for ref in references if ref['evidence'].get('row') is None
                     and work_names(ref['evidence']['quote']) == {name}]
        benchmarks = [row for row in local if belongs(row['item'])]
        if any(ref['exceeds_reference'] for ref in attached):
            status = '超过附件2参考价'
        elif attached or benchmarks:
            status = '已取得同口径比价'
        elif matches:
            status = '已找到造价，缺可比基准'
        else:
            status = '未定位同项造价'
        prices = [dict(row, stage=by_page.get(row['evidence']['page']), amount_check=amount_check(row)) for row in matches]
        result.append(dict(work, status=status, prices=prices, references=attached, benchmarks=benchmarks))
    return result


def _unit_factor(source, target):
    source, target = unit(source), unit(target)
    if source == target:
        return Decimal(1)
    factors = {"米": Decimal(1), "延米": Decimal(1), "公里": Decimal(1000)}
    if source in factors and target in factors:
        return factors[target] / factors[source]
    if source == "平方米" and target == "亩":
        return Decimal(2000) / 3
    if source == "亩" and target == "平方米":
        return Decimal(3) / 2000
    return None


def is_road_cost(item):
    """路基、路面属于道路造价。整本建安费、其他费、预备费不是某一条道路的单价。"""
    label = flat(item)
    if re.search(r'建筑安装|第一部分|第二部分|其他费|预备费|设备购置', label):
        return False
    return bool(re.search(r'路基|路面|道路工程|村道|田间路|水泥混凝土路|沥青混凝土路', label))


def width_fits(rule, width):
    """按附件2的宽度档判断。1米整进中间档，3.5米整进最宽档。"""
    if rule.get('width_min') is None:
        return True
    if width is None:
        return False
    value = Decimal(str(width))
    low, high = Decimal(str(rule['width_min'])), Decimal(str(rule['width_max']))
    low_ok = value >= low if rule.get('width_min_inclusive') else value > low
    high_ok = value <= high if rule.get('width_max_inclusive', True) else value < high
    return low_ok and high_ok


def project_road_widths(blocks):
    """从正文里找已经写明的道路宽度，不把建议标准里的宽度档当成项目宽度。"""
    found = []
    pattern = re.compile(r'(?:路基|路面|道路|硬化)?(?:宽度|路宽)(?:为|约|：|:)?(\d+(?:\.\d+)?)(?:米|m)(?![²³23])')
    for block in blocks:
        if block.get('type') != 'text' or ve.policy(block):
            continue
        raw = ve.text(block)
        for match in pattern.finditer(raw):
            window = raw[max(0, match.start()-12):match.end()+12]
            if re.search(r'建议|不超过|附件2|＜|<', window):
                continue
            found.append(Decimal(match[1]))
    unique = []
    for value in found:
        if value not in unique:
            unique.append(value)
    return unique


def reference_rules(item, rules):
    label = flat(item)
    # 只归一同一工程对象，保留道路宽度、工程性质等独立适用条件。
    label = re.sub(r"污水(?:管网|管线|管道)|雨污排水管网|排水管网", "污水管道", label)
    label = re.sub(r"给水管网|供水管线|供水管道(?:铺设)?", "供水管网", label)
    label = label.replace("挡墙", "挡土墙")
    if '林业' in label or '防火' in label:
        return [rule for rule in rules if any(term in label for term in rule['terms']) and ('林业' in rule.get('name', '') or any('林业' in term or '防火' in term for term in rule['terms']))]
    matched = [rule for rule in rules if any(term in label for term in rule['terms'])]
    if not matched and is_road_cost(label):
        matched = [rule for rule in rules if rule.get('width_min') is not None and any(term in ('道路', '公路') for term in rule['terms'])]
    return matched


def _partial_cost(label):
    return bool(re.search(r"\(人工\)|（人工）|施工人工费|伸缩缝|压顶|拆除|挡(?:土)?墙基础|基础垫层", label, re.I))


def reference_comparisons(price_rows,rules):
    out=[]
    for row in price_rows:
        if row["price"] is None or re.search(r'含|包括|及|与|配套',row['item']) or _partial_cost(row["item"]):continue
        for rule in reference_rules(row['item'], rules):
            factor = _unit_factor(row['unit'], rule['unit'])
            if factor is None:continue
            if rule.get('width_min') is not None:
                w=row.get('width_m')
                if not width_fits(rule, w):continue
            actual=Decimal(row['price'])*factor/10000;cap=Decimal(str(rule['max_wan']))
            band = f"道路宽度{Decimal(str(row.get('width_m'))):g}米，适用{rule['name']}。" if rule.get('width_min') is not None else ''
            shown = f"{actual:.6f}".rstrip('0').rstrip('.')
            out.append(dict(rule_id=rule['id'],name=rule['name'],actual_wan=float(actual),max_wan=float(cap),
                unit=rule['unit'],exceeds_reference=actual>cap,advisory_only=False,
                reason=f"{row['item']}实际{shown}万元/{rule['unit']}。{band}建议不超过{cap}万元/{rule['unit']}。" +
                       ('超过建议，不满足。' if actual>cap else '未超过建议。'),
                calculation=f"{row['price']} 元/{row['unit']} × {decimal_text(factor)} ÷ 10000 = {decimal_text(actual)} 万元/{rule['unit']}",
                item=row['item'], evidence=row['evidence']))
    return out


def reference_coverage(rows, comparisons, rules, scope=()):
    matched_rows = {row_key(c["evidence"]) for c in comparisons}
    covered_rules = {c["rule_id"] for c in comparisons}
    pending = []
    represented_rules = set()
    seen = set()
    for row in rows:
        candidates = reference_rules(row["item"], rules)
        key = row_key(row["evidence"])
        if not candidates or key in seen:
            continue
        seen.add(key)
        represented_rules.update(r["id"] for r in candidates)
        if key in matched_rows:
            continue
        if _partial_cost(row["item"]) and any(r["id"] in covered_rules for r in candidates):
            continue
        why = ("目前仅有施工组成或人工单价，缺完整分项造价" if _partial_cost(row["item"])
               else "复合工程需拆分独立单价" if re.search(r"含|包括|及|与|配套", row["item"])
               else "缺有效单价或同一行可复算的工程量和合价" if row["price"] is None
               else "道路宽度缺失或未落入附件参考区间" if any(r.get("width_min") is not None for r in candidates)
               and not any(width_fits(r, row.get("width_m")) for r in candidates if r.get("width_min") is not None)
               else "计量单位或适用条件未对应")
        pending.append(dict(item=row["item"], reason=why, evidence=row["evidence"]))
    aliases = {"生产道路": "道路", "道路改造与硬化": "道路", "给水工程": "供水管网", "污水管线": "污水管道"}
    for work in scope:
        options = reference_rules(aliases.get(work["name"], work["name"]), rules)
        if options and not any(rule["id"] in represented_rules | covered_rules for rule in options):
            pending.append(dict(item=work["name"], reason="已识别建设内容，未取得与附件2同范围、可比的单价",
                                evidence=work["evidence"]))
    return pending


_WAGE_AMOUNT = re.compile(r"(\d{1,4}(?:\.\d+)?)\s*元\s*[/／]\s*(?:工日|人[·•・/]?日|人[·•・/]?工日)")
_TRADE = re.compile(r"([\u4e00-\u9fff]{0,9}?(?:特殊岗位(?:人员)?|工种|操作手|司机|技术人员|管理人员|工人|工|员))"
                    r"\s*(?:工资|报酬|单价|标准|为|按|每人每天|每工日|[：:]|\s)*$")


def fee_share(blocks):
    """（工程建设其他费 + 预备费）÷ 项目总投资。超过 10% 为不满足。"""
    found = {key: [] for key in ('total', 'other', 'reserve', 'basic', 'rise')}
    patterns = (
        ('total', r'(?:项目|工程)?总投资(?:额|估算|概算)?'),
        ('other', r'工程建设其他费(?:用)?'),
        ('basic', r'基本预备费'),
        ('rise', r'涨价预备费'),
        ('reserve', r'预备费'),
    )
    for block in blocks:
        if block.get('type') != 'table' or ve.policy(block):
            continue
        cells = (block.get('table') or {}).get('cells') or []
        for header_index, header in enumerate(cells[:6]):
            labels = [flat(cell) for cell in header]
            name_at = next((i for i, label in enumerate(labels) if re.fullmatch(r'(?:(?:单项|分项|工程|项目|分部分项|工程或费用|项目及费用|工程及费用)名称|工程项目及费用|工程项目|名称)', label)), None)
            amount_at = next((i for i, label in enumerate(labels) if re.fullmatch(r'(?:金额|合价|合计|总价|投资额)(?:\([^)]*\))?', label)), None)
            if name_at is None or amount_at is None:
                continue
            page_unit = '万元' if '万元' in labels[amount_at] else '元' if '元' in labels[amount_at] else None
            for row_number, row in enumerate(cells[header_index + 1:], header_index + 2):
                if max(name_at, amount_at) >= len(row):
                    continue
                label, raw_amount = flat(row[name_at]), str(row[amount_at] or '')
                amount = money(raw_amount, labels[amount_at], page_unit)
                if amount is None:
                    continue
                for key, pattern in patterns:
                    if re.fullmatch(pattern, label):
                        found[key].append(dict(amount=amount, label=label, evidence=dict(ve.ref(block, ' | '.join(str(v or '') for v in row)), row=row_number)))
                        break
            break

    def one(rows, prefer_largest=False):
        if not rows:
            return None
        return max(rows, key=lambda item: item['amount']) if prefer_largest else rows[0]

    totals = [item for item in found['total'] if item['label'].startswith('项目')] or found['total']
    total = one(totals, prefer_largest=True)
    other = one(found['other'])
    reserve_rows = found['reserve'] or found['basic'] + found['rise']
    if found['reserve']:
        reserve_amount = one(found['reserve'])['amount']
        reserve_evidence = [one(found['reserve'])['evidence']]
    elif found['basic'] or found['rise']:
        reserve_amount = sum((item['amount'] for item in found['basic'] + found['rise']), Decimal(0))
        reserve_evidence = [item['evidence'] for item in found['basic'] + found['rise']]
    else:
        reserve_amount, reserve_evidence = None, []
    missing = [name for name, value in (('项目总投资', total), ('工程建设其他费', other), ('预备费', reserve_amount)) if value is None]
    if missing:
        return dict(status='manual', reason='还没从投资表里同时找到' + '、'.join(missing) + '，不能计算（其他费+预备费）占项目总投资的比例。', evidence=[])
    share = (other['amount'] + reserve_amount) / total['amount']
    other_wan, reserve_wan, total_wan = (value / Decimal(10000) for value in (other['amount'], reserve_amount, total['amount']))
    percent = share * 100
    formula = f'({decimal_text(other_wan)} + {decimal_text(reserve_wan)}) ÷ {decimal_text(total_wan)} = {percent:.2f}%'
    over = share > Decimal('0.1')
    reason = formula + '。建议不超过10%。' + ('超过10%，不满足。' if over else '未超过10%。')
    return dict(status='fail' if over else 'pass', reason=reason, percent=float(percent),
                evidence=[other['evidence'], *reserve_evidence, total['evidence']])


def wage_rates(blocks, price_rows=()):
    rates = {}

    def add(trade, price, evidence):
        trade = re.sub(r"^(?:人工单价|劳务单价|工资标准|工资单价)", "", flat(trade))
        trade = {"特殊工": "特殊工种", "特殊岗位人员": "特殊岗位"}.get(trade, trade)
        if len(trade) <= 1:
            trade = "未标明工种"
        value = Decimal(price)
        rates.setdefault((trade, value), {"trade": trade, "value": float(value), "evidence": evidence})

    for block in blocks:
        if ve.policy(block) or block.get("review_candidate") or block.get("evidence_status") == "ocr_pending":
            continue
        if block.get("type") == "text":
            raw = ve.text(block)
            for amount in _WAGE_AMOUNT.finditer(raw):
                left = re.split(r"[，,、。；;：:|]", raw[max(0, amount.start()-48):amount.start()])[-1]
                match = _TRADE.search(left)
                # 分别定位每个工种，保留原句中的空格和换行。
                start = amount.start() - len(left) + match.start(1) if match else amount.start()
                add(match[1] if match else "", amount[1], ve.ref(block, raw[start:amount.end()].strip()))
        elif block.get("type") == "table":
            cells = (block.get("table") or {}).get("cells") or []
            for index, header in enumerate(cells[:8]):
                labels = [flat(h) for h in header]
                trade_col = next((i for i, label in enumerate(labels) if label in ("工种", "用工工种", "劳务工种")), None)
                wage_col = next((i for i, label in enumerate(labels) if re.search(r"工日单价|日工资|日薪|(?:工资标准|单价|报酬标准).*元[/／](?:人[·•・/]?日|工日)", label)), None)
                if trade_col is None or wage_col is None:
                    continue
                for row_number, row in enumerate(cells[index+1:], index+2):
                    if max(trade_col, wage_col) >= len(row):
                        continue
                    trade, raw_value = row[trade_col], str(row[wage_col] or "")
                    value = _WAGE_AMOUNT.search(raw_value)
                    price = Decimal(value[1]) if value else money(raw_value, "元")
                    if trade and not re.search(r"合计|小计|平均", str(trade)) and price is not None:
                        add(trade, price, dict(ve.ref(block, " | ".join(str(v or "") for v in row)), row=row_number))
                break
    for row in price_rows:
        if row["unit"] == "工日" and _TRADE.fullmatch(row["item"]):
            add(row["item"], row["price"], row["evidence"])
    return list(rates.values())
