"""V1—V10展示分栏：已取得/满足、不满足/不一致、待核；不改变原判定。"""
import re
import unicodedata
from decimal import Decimal

LABELS = {'satisfied': '已取得／满足', 'failed': '不满足／不一致', 'pending': '待核事项'}
PASS = {'pass', 'supported', 'annual_equivalent', 'calculated_only', 'same'}
FAIL = {'fail', 'conflict', 'discrepancy', 'confirmed_missing'}
PENDING = re.compile(r'待核|待确认|待取证|需(?:人工|外部|核对|核实|复核|确认)|须核|请核|尚未|未取得|未明确|缺少|无法|不能认定|不直接认定|不代表|不证明|证据不足|疑似|可能|口径仍|身份及口径')
NEGATIVE = re.compile(r'不满足|不一致|不符合|不通过|未达到|明确冲突|确认缺少|确认缺失|超过上限|超出上限|低于(?:要求|下限)')
CONDITION = re.compile(r'条件试算|仅在确认|仅在.*适用|当前材料状态未核实')
NUMBER_FACT = re.compile(r'(?:总投资|申请中央[^：:=]{0,20}|中央资金|建安(?:工程)?费|劳务报酬|工程建设其他费用|预备费)[：:=]\s*\d')
V8_AMOUNT_FACT = re.compile(r'[^：:=]+[：:=]\s*[\d,.]+\s*万元[。]?')
FISCAL = re.compile(r'财(?:政|评).{0,12}(?:评审|报告|免评)|财评|不再(?:进行|开展)?(?:财政(?:预算|投资)?)?评审|免[予于].{0,8}评审')
FISCAL_CHOICE = '财政评审报告或“不再评审”说明'


def _entry_key(text):
    text=unicodedata.normalize('NFKC',text)
    text=re.sub(r'^(?:缺少什么[／/或]?|缺少|引用待核|已找到|已取得)[：:]?', '', text)
    raw=re.sub(r'[\s：:。；;·]', '', text)
    amount=re.fullmatch(r'([^:=]{2,40})\s*[:=]\s*([\d,]+(?:\.\d+)?)\s*(万元?|元|%|人)[。.]?',text)
    if not amount:return raw
    label,value,unit=amount.groups()
    label=re.sub(r'[\s()（）]','',label)
    label=re.sub(r'[A-Z]$','',label)
    for field,pattern in (
        ('central',r'(?:申请)?中央(?:预算内(?:投资|资金)?|资金(?:额度|金额|总额)?)'),
        ('wage',r'(?:拟)?(?:发放)?劳务报酬(?:金额|规模|合计|总额)?'),
        ('wage_ratio',r'劳务报酬(?:占(?:申请)?中央资金)?(?:占比|比例)'),
        ('build',r'建安(?:工程)?费(?:用|金额)?'),
        ('build_ratio',r'(?:申请)?中央资金(?:占|除以)建安(?:工程)?费(?:占比|比例)?'),
    ):
        if re.fullmatch(pattern,label):
            unit='万元' if unit=='万' else unit
            return field, Decimal(value.replace(',','')),unit
    return raw

# Stable internal IDs map to the numbered conditions shown in the user's current table.
PARTS = {
 'V4': [('1','乡村振兴项目库入库','V4-1$','乡村振兴项目库|脱贫攻坚'),
        ('2','县级红灯状态','V4-2$','红灯|预警'),
        ('3','省级重大建设项目','V4-3$','省级重大|省重点'),
        ('4','国家重大建设项目库','V4-4$','国家重大建设项目库')],
 'V1': [('1','申请中央资金额度','V1-1$','资金区间|额度'),('2','劳务报酬占比','V1-2$','劳务报酬|报酬比例'),
        ('3','财评材料与建安费90%条件','V1-(?:[34]|limit-feasibility|limit-design)$','财评|财政评审|不再评审|免评|建安费|90%')],
 'V2': [('1','初设深度：文本、图纸、概算册','V2-[123]$','初步设计文本|设计图纸|概算册|概算表'),('2','附初步设计批复','V2-4$','初步设计批复|初设批复')],
 'V3': [('1','批复与对应报告关键数据一致','V3-(?:feasibility|design)-','批复|总投资|劳务报酬|人数|工期|建设内容'),('2','劳务组织模式一致且符合村民自建要求','V3-(?:organization-fulltext(?:-ky_text|-cs_design)?|self-build)$','劳务组织|组织模式|村民自建|理事会|合作社'),
        ('附','租购聘方式','V3-rental$','租购聘|机械租赁|材料采购|质量监督')],
 'V5': [('1','重点地区、重点人群','V5-(?:2|4)$','重点|返乡|脱贫|退役|低收入'),('2','常住人口大于带动就业人数','V5-1(?:-design)?$','常住|吸纳|就业'),('3','建设地点不过度分散','V5-5$','地点|相邻|乡镇'),('4','受灾项目附加要求','V5-6(?:-leads)?$','受灾|灾害|灾前|应急'),('附加','空心村人口核查','V5-8$','空心村|户籍|人口差额')],
 'V6': [('1','主体建筑物','V6-','楼堂馆所|主体建筑|生产用房|厂房|办公'),
        ('2','设备、资产及生产性物资','V6-','车辆|机械|井盖|路灯|垃圾桶|花草|饲料|化肥'),
        ('3','技能培训、建后管护补贴','V6-','技能培训|管护补贴|管护岗位补贴'),
        ('4','非集体设施及其他禁止建设内容','V6-','围墙|大门|民居|泵站|灌站|堤坝|管护用房|景观'),
        ('5','施工队','V6-','施工队'),
        ('附件1','附件1及其他实际用途','V6-','附件1|道路|护坡|沟渠|管线|桥梁|管涵|大棚')],
 'V7': [('1','行业定额、本地同类造价依据','V7-[12]$','定额|参照|分项|单价'),('2','造价、工日单价及参数是否超限','V7-(?:3|4(?:-within)?)$','超限|工日|上限|参数|附件2')],
 'V8': [('1','总投资－中央资金＞其他费＋预备费','V8-1$','总投资|其他费|预备费'),('2','建安工程费＞中央资金','V8-2$','建安|工程费|中央资金')],
 'V9': [('1','指定主体承接的村民自建','V9-(?:self-build|organizer|builder|delegate)$','自建|理事会|合作社|委托|施工承接'),
        ('2','劳务组织模式统一','V9-[12]$','模式|统一|一致'),
        ('附','租购聘方式','V9-rental$','租购聘|机械租赁|材料采购|质量监督')],
 'V10': [('1','公益岗位要素、测算、资金及承诺','A','公益|岗位|工资|资金|承诺|管护|人数'),('2','分红／产业运营要素及测算','B','分红|产业|运营主体|股|年度分红')],
}


def _answers(item, program, ai_groups):
    parts = PARTS.get(item.get('id'), [])
    checks = item.get('reviewed_business_checks') or item.get('business_checks') or item.get('reviewed_program_checks') or item.get('detail') or []
    result = []
    for index,(number,title,pattern,keywords) in enumerate(parts):
        groups = _empty()
        for check in checks:
            if (re.match(pattern,str(check.get('id',''))) and
                    (item.get('id') != 'V6' or check.get('policy_part', 6) == index + 1)):
                _check(groups, check)
        if item.get('id')=='V1' and number=='3':
            _v1_fiscal(groups)
        for fact in program['satisfied'] if not groups['satisfied'] or item.get('id') in ('V5','V8') else []:
            if fact.get('kind') == 'fact' and re.search(keywords,fact['text']):
                _add(groups,'satisfied',fact['text'],fact['evidence'],kind='fact')
        if not any(groups.values()):
            # Legacy and untriggered branches keep their own actual conclusion, not an invented pass.
            if not checks or item.get('id')=='V10' and not any(re.match(pattern,str(c.get('id',''))) for c in checks):
                if item.get('id')=='V10' and item.get('status')=='pass':
                    _add(groups,'satisfied','当前已解析范围未触发本分支。')
                else:
                    _add(groups,'pending','本轮未取得该条件的独立核查结果，请核对完整记录。')
        ai_part = _empty()
        for kind,entries in ai_groups.items():
            for entry in entries:
                # Match the most specific condition; do not repeat the same AI text under every row.
                scores = [len(re.findall(spec[3],entry['text'])) for spec in parts]
                if scores and entry.get('kind')!='validation' and max(scores)>0 and scores.index(max(scores))==index:
                    ai_part[kind].append(entry)
        if any(groups.values()) or any(ai_part.values()):
            result.append(dict(number=number,title=title,program=groups,ai=ai_part))
    return result


def _text(value):
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        return str(value.get('reason') or value.get('content') or value.get('description') or value.get('message') or '').strip()
    return ''


def _values(value):
    return [t for t in (_text(x) for x in (value if isinstance(value, list) else [value])) if t]


def _claim_refs(text, refs, *, check_v3_numbers=False):
    from veto_ai_contract import mentioned_pages
    pages=mentioned_pages(text)
    selected=[e for e in refs if not pages or str(e.get('page','')).isdigit() and int(e['page']) in pages]
    if pages and not pages.issubset({int(e['page']) for e in selected}):return None
    if check_v3_numbers:
        from audit_ai import _citation_forms
        values=re.findall(r'([\d.]+)\s*(万元|亿元|个月|工日|人|%)',text)
        evidence=[_citation_forms(e.get('quote') or '')[0] for e in selected]
        if any(not any(re.search(r'(?<![\d.])'+re.escape(n+u),quote) for quote in evidence) for n,u in values):
            return None
    return selected


def _empty():
    return {key: [] for key in LABELS}


def _add(groups, key, text, evidence=(), *, kind='check', brief=None, **metadata):
    text = _text(text)
    if not text:
        return
    refs=[e for e in evidence if isinstance(e,dict)]
    canonical=_entry_key(text)
    for row in groups[key]:
        if _entry_key(row['text'])==canonical:
            row['evidence'].extend(e for e in refs if e not in row['evidence'])
            return
    groups[key].append({'text': text, 'brief': brief or text, 'evidence': refs, 'kind': kind, **metadata})


def _v1_fiscal(groups, *, ai=False):
    pending=groups['pending']
    fiscal=[e for e in pending if not str(e.get('check_id','')).startswith('V1-limit-') and not re.search(r'引用待核',e['text']) and
            (FISCAL.search(e['text']) or not ai and CONDITION.search(e['text']) and '建安费' in e['text'])]
    if not fiscal:return
    if ai and any(FISCAL.search(e['text']) and e['evidence'] for e in groups['satisfied']):
        # 只有未定位的材料备选与有据文件冲突时，继续核文件效力。
        message=FISCAL_CHOICE+'已定位材料线索，待核其是否适用于本项目及文件效力。'
    else:
        message=FISCAL_CHOICE+'，两种材料有一份有效件即可。'
        proof=next((e for e in fiscal if e['evidence'] and not CONDITION.search(e['text']) and
                    re.search(r'已识别|扫描线索|取得|OCR',e['text']) and not re.search(r'未取得|尚未|未检出',e['text'])),None)
        message=(proof['brief']+' '+message) if proof else message+'当前待核是否有有效件。'
    ratio=next((e for e in fiscal if CONDITION.search(e['text']) and re.search(r'=\s*[\d.]+%',e['text'])),None)
    if ratio and not ai:
        message+=' '+ratio['brief']
    pending[:]=[e for e in pending if e not in fiscal]
    _add(groups,'pending',message,[ref for e in fiscal for ref in e['evidence']],check_id='V1-3')


def _distinct_program_v1(program):
    patterns={'central':r'中央资金', 'wage':r'劳务报酬', 'build':r'建安(?:工程)?费'}
    checks=[e for group in program.values() for e in group if e['kind']!='fact']
    retained=[]
    for row in program['satisfied']:
        key=_entry_key(row['text'])
        if row['kind']=='fact' and isinstance(key,tuple) and key[0] in patterns:
            pattern=patterns[key[0]]+r'[：:\s]*([\d,]+(?:\.\d+)?)\s*万元?'
            match=next((check for check in checks if any(Decimal(n.replace(',',''))==key[1]
                       for n in re.findall(pattern,check['text']))),None)
            if match:
                for ref in row['evidence']:
                    if not any(ref.get('page')==e.get('page') for e in match['evidence']):match['evidence'].append(ref)
                continue
        retained.append(row)
    program['satisfied']=retained


def supplemental_program(item, program):
    shown=[e for group in program.values() for e in group]
    keys={_entry_key(s) for e in shown for s in (e['text'],e['brief'])}
    return list(dict.fromkeys(
        part for s in re.split(r'[；;\n]|(?<=。)',_text(item.get('reason')))
        if (part:=s.strip()) and _entry_key(part) not in keys
        and not (item.get('id')=='V1' and FISCAL.search(part)
                 and any(FISCAL.search(e['text']) for e in shown))))


def _check(groups, row):
    if (row.get('required') is False or row.get('affects_decision') is False) and not row.get('show_in_report'):
        return
    title = row.get('title') or ''
    text = _text(row.get('reason') or row.get('name'))
    refs = row.get('evidence') or ([{'page': row['page']}] if row.get('page') else [])
    human = row.get('human_review')
    if human:
        key = {'pass':'satisfied','fail':'failed'}.get(human['status'],'pending')
        _add(groups, key, (title + '：' if title else '') + '人工核验：' + human['reason'], refs, kind='human')
        return
    status = row.get('status')
    if status in ('not_applicable', 'not_triggered', 'skip', 'advisory'):
        if text:
            _add(groups, 'satisfied', (title + '（未触发／不适用）：' if status != 'advisory' else title + '：') + text, refs)
        return
    confirmed_missing = row.get('absence_confirmed') is True or row.get('confirmed_missing') is True
    base = 'satisfied' if status in PASS or row.get('ok') is True else 'failed' if status in FAIL or row.get('ok') is False or confirmed_missing else 'pending'
    conditional = bool(CONDITION.search(text))
    if row.get('id')=='V3-cross-total':
        _add(groups,base,text,refs,check_id=row.get('id'),brief=text)
        return
    stage_change = row.get('comparison_scope') == 'cross_stage' and row.get('comparison_result') != 'same'
    values = row.get('values') or {}
    scope = row.get('comparison_scope')
    if values and scope in ('same_stage', 'cross_stage'):
        key = 'pending' if conditional or stage_change else base
        if scope == 'cross_stage':
            sides = [('可研批复', 'feasibility'), ('初设批复', 'design')]
        else:
            sides = [('批复', 'approval'), ('报告', 'report')]
        amounts = '，'.join(f'{name}为{values.get(field) or "待取证"}' for name, field in sides)
        conclusion = {'satisfied': '同口径一致', 'failed': '不一致', 'pending': '口径或依据待核'}[key]
        if stage_change and row.get('comparison_result') == 'changed':
            conclusion = '存在阶段变化，调整依据待核'
        prefix = re.match(r'^(?:可研|初设)?批复[：:].*?[。](?=.+)', text)
        detail = text[prefix.end():].strip() if prefix else text
        if detail in ('同口径值一致。', '内容与规模均一致。'):
            detail = ''
        brief = f'{title}：{amounts}，{conclusion}。'
        _add(groups, key, brief + (f' {detail}' if detail else ''), refs, kind='comparison',
             brief=brief, description=detail, check_id=row.get('id'))
        return
    if str(row.get('id','')).startswith('V1-limit-'):
        _add(groups,base,(title+'：'+text),refs,brief=title+'：'+text,check_id=row['id'])
        return
    for sentence in re.split(r'(?<=。)', text):
        sentence = sentence.strip()
        if not sentence:
            continue
        key = base
        if conditional or stage_change:
            key = 'pending'
        elif base == 'failed':
            key = 'failed'
        elif base == 'satisfied' and re.search(r'未发现.{0,18}禁止|未命中|不触发|未触发',sentence):
            key = 'satisfied'
        elif NEGATIVE.search(re.sub(r'未见不一致|未发现不一致|无不一致|不存在不一致|未见冲突|未发现冲突', '', sentence)) and not PENDING.search(sentence):
            key = 'failed'
        elif PENDING.search(sentence):
            key = 'pending'
        _add(groups, key, (title + '：' if title else '') + sentence, refs, brief=sentence, check_id=row.get('id'))


def build(item):
    program = _empty()
    # Data fields are facts already obtained, distinct from passing an entire condition.
    for row in (item.get('segs') or {}).get('data') or []:
        text = _text(row.get('t')) if isinstance(row, dict) else ''
        if (text and not row.get('miss') and NUMBER_FACT.search(text)
                and not CONDITION.search(text) and not PENDING.search(text)
                and (item.get('id') != 'V8' or V8_AMOUNT_FACT.fullmatch(text))):
            _add(program, 'satisfied', text, [{'page': row['p']}] if row.get('p') else [], kind='fact')
    checks = item.get('reviewed_business_checks') or item.get('business_checks') or item.get('reviewed_program_checks') or item.get('detail') or []
    for row in checks:
        if isinstance(row, dict):
            _check(program, row)
    # Retain independently extracted population counts even when the comparison is unresolved.
    for row in item.get('business_checks') or []:
        if row.get('id') == 'V5-1':
            for key, title in [('household_total', '已取得项目村户籍人口'), ('resident_total', '已取得项目村常住人口'), ('planned_workers', '已取得计划吸纳人数')]:
                if row.get(key) is not None:
                    _add(program, 'satisfied', title + '：' + str(row[key]) + '人', row.get('evidence') or [], kind='fact')
    if not any(program.values()):
        _check(program, {'status': item.get('status'), 'reason': item.get('reason'), 'evidence': item.get('evidence') or []})
    if item.get('id')=='V1':
        _v1_fiscal(program)
        _distinct_program_v1(program)
    ai = item.get('ai')
    ai_groups = _empty()
    suggestions = []
    source_notes=[]
    available = bool(isinstance(ai, dict) and not ai.get('stale'))
    label = '本轮暂无有效AI复核记录'
    if available:
        from veto_ai_contract import regional_investment_claim,v3_background_step
        review = ai.get('review_summary') or {}
        is_v3=item.get('id')=='V3'
        findings=_values(review.get('findings') or ai.get('findings'))
        background=[s for s in findings if is_v3 and regional_investment_claim(s)]
        labels = {'pass': '建议通过', 'fail': '建议不通过', 'stage_pass': '现阶段符合，仍待核', 'manual': '需人工核验', 'insufficient': '证据不足', 'partial': '部分符合'}
        label = labels.get(review.get('conclusion') or ai.get('verdict') or ai.get('status'), '已返回意见')
        if (ai.get('adoption') or {}).get('state') == 'withheld':
            label += '（未采纳）'
        for fact in ai.get('located_items') or []:
            text = '：'.join(str(fact.get(k) or '') for k in ('field', 'content'))
            refs = fact.get('evidence') or []
            if refs and not (is_v3 and regional_investment_claim(text)):
                _add(ai_groups, 'satisfied', text, refs, kind='fact')
        for text in _values(review.get('confirmed') or ai.get('confirmed')):
            if is_v3 and regional_investment_claim(text):continue
            refs=_claim_refs(text,ai.get('evidence') or [],check_v3_numbers=is_v3)
            if refs is not None:
                _check(ai_groups, {'status': 'supported', 'reason': text, 'evidence': refs})
        for text in findings:
            if text in background:continue
            for sentence in filter(None, re.split(r'(?<=[。！？])', text)):
                refs=_claim_refs(sentence,ai.get('evidence') or [],check_v3_numbers=is_v3)
                if refs is None:continue
                affirmative = re.sub(r'(?:未发现|未见|不存在|没有)(?:明显)?(?:不一致|违规|超限|冲突)', '', sentence)
                certain = re.search(r'确认(?:缺少|缺失|未提供)|\b违规\b|违规[：:，。]|不符合|不满足|不通过|不一致|超(?:出|过)(?:配置|参考)?上限|(?:并非|而非)规定的[“「"]?村民自建', affirmative)
                uncertain = re.search(r'请核|待核|待确认|可能|疑似|本次仅|片段|未确认|尚未确认|不能确定|不能认定|是否(?:违规|不符合)', sentence)
                status = 'fail' if certain and not uncertain and not CONDITION.search(sentence) else 'manual'
                _add(ai_groups, 'failed' if status=='fail' else 'pending', sentence, refs)
        suggestions = list(dict.fromkeys(
            re.sub(r'^(?:无|暂无)[，,]当前审查项通过[。.]\s*(?=建议)', '', text)
            for text in _values(review.get('next_steps') or ai.get('next_steps'))
            if not re.fullmatch(r'(?:无|暂无|不适用)[。.!！]?', text)))
        if is_v3:
            suggestions=[s for s in suggestions if not v3_background_step(s,background)]
        for field, title in [('missing', '未定位'), ('validation_issues', '引用校验')]:
            for text in _values(review.get(field) or ai.get(field)):
                if field=='validation_issues':
                    if re.search(r'^模型提示需人工核验|^本次仅现阶段符合',text):continue
                    if re.search(r'^AI提取项|^存在无法核对的原文引用|^未取得可校验的逐字引用',text):
                        text='部分 AI 引文未通过校验，已记录于复核回执。' if ai.get('evidence') else '本轮未取得可校验的 AI 引文，可查看程序原文或重新复核。'
                    if text not in source_notes:source_notes.append(text)
                    continue
                certain = field == 'missing' and re.search(r'确认(?:缺少|缺失|未提供)|经(?:全文|全部材料|全量).*确认.*(?:缺少|缺失)', text) and not re.search(r'待核|请核|尚未确认|本次仅', text)
                _add(ai_groups, 'failed' if certain else 'pending', ('确认缺项' if certain else title) + '：' + text)
        if item.get('id')=='V1':_v1_fiscal(ai_groups,ai=True)
        if not any(ai_groups.values()) and not suggestions and not source_notes and not background:
            reason = ai.get('reason') or review.get('summary')
            if reason:
                status = 'pass' if (review.get('conclusion') or ai.get('verdict') or ai.get('status')) == 'pass' else 'manual'
                _check(ai_groups, {'status': status, 'reason': reason})
    # Suggestions that only repeat the unresolved condition are already available in its row.
    if item.get('id')=='V1' and any(FISCAL.search(e['text']) for e in ai_groups['pending']):
        suggestions=[s for s in suggestions if not FISCAL.search(s)]
    if item.get('id')=='V2' and item.get('drawing_pages'):
        suggestions=[text for text in suggestions if not re.search(r'(?:补齐|补充|提供|上传).{0,16}(?:整套|全部|设计)?图纸(?:原件|及|。|，|$)|(?:图纸|图幅).{0,8}(?:未提供|缺失)',text)]
    advisory = [row for row in checks if row.get('status') == 'advisory' and row.get('affects_decision') is False
                and (item.get('id') != 'V7' or bool((row.get('wage_rates') or []) and row.get('id')=='V7-4'))]
    if item.get('id')=='V7':
        suggestions = [text for text in suggestions if not re.search(r'(?:250|工日|工种|工资|劳务报酬).{0,22}(?:否决|扣分|不满足)', text)]
    brief = _empty()
    if item.get('id')=='V7':
        prices = [p for w in item.get('construction_costs',[]) for p in w['prices'] if p.get('amount_check')]
        discrepant = [p for p in prices if p['amount_check']['status']=='金额差异待核']
        if prices:
            brief['satisfied' if len(prices)>len(discrepant) else 'pending'].extend(
                [f'主要工程金额已复算{len(prices)}条，{len(prices)-len(discrepant)}条一致或在原列取整范围内。'])
        if discrepant:
            brief['pending'].append('金额差异待核：'+'、'.join(dict.fromkeys(p['item'] for p in discrepant))+'。')
    for key, entries in program.items():
        for entry in entries:
            if entry['kind']=='fact':
                continue
            line = without_pages(entry['brief'])
            if line and line not in brief[key]:
                brief[key].append(line)
    return {'program': program, 'brief_program':brief, 'ai': ai_groups, 'ai_available': available, 'ai_label': label,
            'program_notes':supplemental_program(item,program),
            'advisories': advisory, 'ai_source_notes':source_notes, 'ai_suggestions': suggestions, 'requirement_answers': _answers(item, program, ai_groups)}


def without_pages(value):
    text = re.sub(r'(?<![A-Za-z0-9])(?:PDF\s*)?(?:物理页\s*)?[pP]\s*\d+(?:\s*[—–-]\s*[pP]?\s*\d+)?(?:\s*第?\d+行)?|第?\s*\d+\s*页', '', str(value or ''))
    text = re.sub(r'[（(]\s*(?:[、,，/：:等页]+\s*)*[）)]', '', text)
    return re.sub(r'(?:原文|原页|见|页码)[：:\s]*(?=[。；，、）)\n]|$)', '', text).strip()


SCORE_LABELS = {'pass':'满足','partial':'部分满足','fail':'不满足','manual':'待核',
                'not_applicable':'不适用','insufficient':'证据不足','advisory':'提醒'}


def _veto_summary(item, sections):
    brief = {k:list(v) for k,v in sections['brief_program'].items()}
    if item['id']=='V3':
        display = {'satisfied':'一致','failed':'不一致','pending':'待核'}
        for state, label in display.items():
            grouped = {}
            extra = []
            for entry in sections['program'][state]:
                if entry['kind']=='fact':
                    continue
                title = entry['brief'].split('：',1)[0]
                stage, sep, field = title.partition('·')
                if entry.get('check_id')=='V3-cross-total':
                    extra.append(entry['brief'].rstrip('。'))
                elif entry['kind']=='comparison' and sep:
                    grouped.setdefault(stage,[]).append(field)
                elif len(title) <= 48 and title not in extra:
                    extra.append(title)
            brief[state] = [f'{stage}批复与报告的{"、".join(dict.fromkeys(fields))}{label}。'
                            if stage in ('初设','可研') else f'{stage}的{"、".join(dict.fromkeys(fields))}{label}。'
                            for stage,fields in grouped.items()]
            brief[state].extend(line.rstrip('。')+'。' for line in extra)
    elif item['id']=='V6' and item.get('funding_destinations'):
        brief = _empty()
        groups = {}
        for row in item['funding_destinations']:
            key = {'命中':'failed','待核':'pending','未命中':'satisfied'}[row['status']]
            groups.setdefault(key,[]).append(row['family'])
        for key, names in groups.items():
            brief[key] = ['、'.join(dict.fromkeys(names))+{'failed':'命中本项要求。','pending':'仍需核对适用条件。','satisfied':'已核查资金用途。'}[key]]
    elif item['id']=='V1':
        for key, entries in brief.items():
            for index, line in enumerate(entries):
                if FISCAL.search(line) and CONDITION.search(line) and not line.startswith(('可研阶段','初设阶段')):
                    match = re.search(r'(中央资金[\s\S]*?=\s*[\d.]+%[^。；]*[）)])',line)
                    entries[index] = ('待核财评报告或“不再评审”说明，二选一。两者均无有效件时，'+match[1]+'。'
                                      if match else '待核财评报告或“不再评审”说明，二选一。')
    elif item['id']=='V2':
        brief = _empty()
        for check in item.get('business_checks') or []:
            title = check['title']
            status = check['status']
            state = 'satisfied' if status=='pass' else 'failed' if status=='fail' else 'pending'
            brief[state].append(('已定位' if status=='pass' else '未定位')+title+'。')
    for state, lines in brief.items():
        compact = []
        for line in lines:
            line = without_pages(line).strip(' 、，；。')
            if len(line)>150:
                first = re.split(r'。|；',line,maxsplit=1)[0]
                line = first if len(first)<=140 else first.split('：',1)[0]
                if len(line)>140:
                    line = ('已取得对应依据' if state=='satisfied' else '存在明确不符合项' if state=='failed' else '依据待补')+'，见分项核查'
            if line and line not in compact:
                compact.append(line+'。')
        if len(compact)>8:
            total = len(compact)
            compact = compact[:7]+[f'其余 {total-7} 项见对应明细表。']
        brief[state] = compact
    return brief


def review_comparison(item):
    """Compare evidence-bound AI advice with the current program decision."""
    ai = item.get('ai') or {}
    scoring = (item.get('cat') or item.get('category'))=='打分'
    recorded = ai.get('program') or {}
    program_status = item.get('script_status') or item.get('initial_status') or recorded.get('status') or item.get('status')
    program_score = recorded.get('score') if scoring and 'score' in recorded else item.get('score')
    known = {'pass','fail','partial'}
    result = dict(state='unavailable',label='暂无有效 AI 复核',
                  program=without_pages(item.get('script_reason') or item.get('reason') or ''),ai='')
    if not ai or ai.get('stale') or ai.get('execution_status') in ('failed','not_called'):
        return result
    review = ai.get('review_summary') or {}
    status = review.get('conclusion') or ai.get('verdict') or ai.get('status')
    score = ai.get('suggested_score')
    valid = bool(ai.get('evidence') and not ai.get('invalid_quotes') and not ai.get('review_issue'))
    result['ai'] = '\n'.join(dict.fromkeys(_values(review.get('summary') or ai.get('reason'))+
                                           _values(review.get('confirmed'))+_values(review.get('findings'))+
                                           _values(review.get('missing'))))
    if scoring and valid and score is not None and program_score is not None:
        match = abs(program_score-score)<1e-6
        note=f'程序 {program_score:g} 分，AI 建议 {score:g} 分。'
    elif not scoring and valid and (status in known or status in ('manual','insufficient','stage_pass') and program_status=='fail'):
        match = status==program_status
        note = f"程序{SCORE_LABELS.get(program_status,program_status)}，AI{SCORE_LABELS.get(status,'待核')}。"
    else:
        result.update(state='limited',label='AI 证据不足以形成对照结论')
        return result
    result.update(state='agree' if match else 'disputed',
                  label='程序与 AI 一致' if match else '复核结论有差异，保留程序结论',
                  note=note)
    return result


def report_item(item):
    """Use the published program/human result as the sole classification in report formats."""
    if (item.get('cat') or item.get('category')) == '打分':
        rows = []
        for part in item.get('sub_results') or []:
            status = part.get('status')
            earned, cap = part.get('earned'), part.get('max_points')
            points = ('不计分' if status=='advisory' else
                      f'待定／{cap:g} 分' if earned is None and cap is not None else
                      f'{earned:g}／{cap:g} 分' if cap is not None else '')
            human = part.get('human_review') or {}
            criteria = part.get('criteria') or {}
            award_detail = [] if human else [
                label+'：'+'、'.join(criteria[key])
                for key,label in [('earned','已得分'),('missing','未得分')] if criteria.get(key)]
            rows.append(dict(label=part['label'], status=SCORE_LABELS.get(status,status or '待核'),
                             points=points, text=human.get('reason') or part.get('display_reason') or part.get('reason',''),
                             detail_text=part.get('reason') if part.get('display_reason') and not human else '',
                             earned=earned, award_detail=award_detail,
                             evidence=(part.get('evidence') or [])[:5 if part.get('id')=='S6-4' else 2],
                             state='advisory' if status=='advisory' else 'satisfied' if earned==cap and cap is not None else
                             'pending' if earned is None else 'failed'))
        brief = _empty()
        for row in rows:
            if row['state']!='advisory':
                text = f"{row['label']}（{row['points']}）"
                if row['state']=='failed':
                    prefix = '未得分：' if row['earned']==0 else '部分得分：'
                    text = prefix+text
                    if row['earned'] and row['award_detail']:
                        text += '\n'+'\n'.join(row['award_detail'])
                    elif row['earned']:
                        first = re.split(r'[。\n]',without_pages(row['text']),maxsplit=1)[0]
                        if first and len(first)<130:text += '\n'+first+'。'
                brief[row['state']].append(text)
        ai = item.get('ai') or {}
        review = ai.get('review_summary') or {}
        suggestions = [] if ai.get('stale') else _values(review.get('next_steps') or ai.get('next_steps'))
        return dict(rows=rows, brief=brief, suggestions=suggestions[:3],comparison=review_comparison(item),
                    reason=(item.get('human_review_record') or item.get('manual_record') or {}).get('reason',''),
                    advisory=[without_pages(row['text']) for row in rows if row['state']=='advisory' and '劳务报酬偏高' in row['text']])
    sections = item.get('output_sections') or build(item)
    rows = []
    for state in ('failed','pending','satisfied'):
        for entry in sections['program'][state]:
            if entry['kind']=='fact' and item.get('id') != 'V8':
                continue
            title, separator, body = entry['text'].partition('：')
            if item['id']=='V1' and entry.get('check_id')=='V1-3':
                title, separator, body = FISCAL_CHOICE, '：', entry['text']
            rows.append(dict(label=title if separator else '核查结果', status=LABELS[state], points='',
                             text=body if separator else title, state=state, evidence=entry['evidence'][:2]))
    for row in sections.get('advisories',[]):
        rows.append(dict(label=row['title'],status='提醒',points='',text=row['reason'],state='advisory',
                         evidence=(row.get('evidence') or [])[:2]))
    if not rows:
        rows.append(dict(label='本项核查',status=SCORE_LABELS.get(item.get('status'),'待核'),
                         points='',text=item.get('reason',''),evidence=(item.get('evidence') or [])[:2]))
    return dict(rows=rows,brief=_veto_summary(item, sections),suggestions=sections.get('ai_suggestions',[])[:3],comparison=review_comparison(item),
                reason=(item.get('human_review_record') or item.get('manual_record') or {}).get('reason',''),
                advisory=[without_pages(row['reason']) for row in sections.get('advisories',[])])

def attach(data):
    for item in data.get('items') or []:
        if (item.get('cat') or item.get('category')) == '否决':
            item['output_sections'] = build(item)
        item['report_item'] = report_item(item)
    return data
