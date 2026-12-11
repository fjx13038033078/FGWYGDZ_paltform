"""Compare like-for-like approval and report facts without treating retrieval as a verdict."""
import re
from datetime import date
from decimal import Decimal

import current_veto
import decision_documents
import scan_precheck
import veto_evidence


FIELDS = (
    ('labor', '吸纳务工人数', '人'),
    ('wage', '劳务报酬规模', '万元'),
    ('total', '项目总投资', '万元'),
    ('central', '申请中央资金', '万元'),
    ('construction', '建设内容及规模', ''),
    ('organization', '务工组织模式', ''),
)
STAGES = {
    'feasibility': ('可研', 'ky_pf', 'ky_text'),
    'design': ('初设', 'cs_pf', 'cs_design'),
}
NUMBER = r'(\d[\d,]*(?:\.\d+)?)'
MONEY = NUMBER + r'(亿元|万元|元)(?![/／])'
MONEY_FACTOR = {'亿元': Decimal('10000'), '万元': Decimal('1'), '元': Decimal('0.0001')}
AMOUNTS = {
    'wage': r'(?:总劳务报酬(?:\(人工费用\))?|(?:农民工)?劳务报酬(?:总额|规模|合计|共计)?|(?:计划|拟)发放劳务报酬)',
    'total': r'(?:(?:项目)?总投资(?:额|估算|概算)?|项目概算投资)',
    'central': r'(?:申请)?(?:以工代赈)?(?:中央|上级)(?:预算内)?(?:以工代赈)?(?:投资|资金|专项资金)',
    'build': r'(?:建筑安装工程费(?:用)?|建安工程费(?:用)?|建安费用|工程建设费(?:用)?|工程费用)',
    'other': r'(?:工程建设其他费(?:用)?|其他费用)',
    'reserve': r'(?:基本)?预备费',
}
LABOR = re.compile(
    r'(?:(?:计划|拟|预计|可)?(?:吸纳|带动)(?:当地|本地|项目村)?(?:农村)?'
    r'(?:有劳动力和就业意向)?(?:群众|劳动力|务工人员|劳务用工人员)?(?:参与)?(?:务工|就业)?(?:总人数|人数)?|计划(?:用工|务工)人数|项目共需务工人员)'
    r'[：:为共计]*' + NUMBER + r'(万人|人)(?!次)'
)
MODE = re.compile(r'村[民级]自建|竞争性谈判|竞争性磋商|单一来源|直接发包|(?:公开)?招(?:投)?标')
CONSTRUCTION_CONTENT = re.compile(r'(?:主要)?建设内容[：:]([^。；\n]+)')
CONSTRUCTION_SCALE = re.compile(r'(?:主要)?建设(?:规模(?:及主要建设内容|及内容|与内容)?|内容及规模)[：:]([^。；\n]+)')
NAME = re.compile(r'(?:^|\n)(?:[一二三四五六七八九十\d]+(?:[.．]\d+)*[、.．]?)?项目名称[：:]([^\n。；]{4,110})')
DOC_NO = re.compile(r'[〔\[【（(]20\d{2}[〕\]】）)]\d+号')


def _clean(value):
    s=re.sub(r'\s+', '', str(value or ''))
    s=re.sub(r'(?<=\d)[·．](?=\d)', '.', s)
    s=re.sub(r'(?<=\d)，(?=\d{1,2}(?:万元|元|%|％|米|人))', '.', s)
    return s.replace('，', ',').replace('（', '(').replace('）', ')')


def _eligible(block):
    origin = block.get('ocr_provenance') or {}
    return (not block.get('review_candidate') and block.get('evidence_status') != 'ocr_pending'
            and not origin.get('automatic_catalog_only') and (origin.get('confirmed') is not False or origin.get('automatic_review_ocr'))
            and block.get('type') in ('text', 'table')
            and block.get('role') not in ('policy_quote', 'toc', 'header_footer', 'image')
            and not veto_evidence.policy(block)
            and not re.search(r'\.{4,}|…{2,}|·{4,}', veto_evidence.text(block)))


def _native(block):
    return not block.get('ocr_provenance') and block.get('evidence_status') != 'ocr_text_confirmed'


def _stage_blocks(blocks, vols):
    volumes = veto_evidence.volume_map(vols)
    pages = {k: veto_evidence.pages_of(volumes.get(k)) for _, a, r in STAGES.values() for k in (a, r)}
    grouped = {stage: {'approval': [], 'report': []} for stage in STAGES}
    for b in blocks:
        if not _eligible(b):
            continue
        page = b.get('page_pdf')
        explicit = b.get('source_kind')
        declared_stage = {'ky': 'feasibility', 'cs': 'design'}.get(b.get('stage'), b.get('stage'))
        for stage, (_, a, r) in STAGES.items():
            if explicit in (a, r):
                if declared_stage and declared_stage != stage:
                    break
                explicit, declared_stage = ('approval' if explicit == a else 'report'), stage
                break
        if explicit and explicit not in ('report', 'approval'):
            continue
        matches = [(stage, kind) for stage, (_, a, r) in STAGES.items()
                   for kind, k in [('approval', a), ('report', r)] if page in pages[k]]
        if not matches and explicit in ('approval', 'report'):
            matches = [(declared_stage or 'feasibility', explicit)]
        if len(matches) == 1:
            stage, kind = matches[0]
            if stage in grouped and (not explicit or explicit == kind) and (not declared_stage or declared_stage == stage):
                if stage == 'feasibility' and kind == 'report' and any(
                    '附表' in title or '附件' in title for title in b.get('chapter_path') or []
                ):
                    continue
                grouped[stage][kind].append(b)
    return _merge_combined_stage(grouped)


def _combined_document(blocks):
    """可研代初设：一份报告同时代替初设，批复也是同一份，应和可研放在同一阶段比较。"""
    sample = _clean('\n'.join(veto_evidence.text(b)[:400] for b in blocks[:12]))[:900]
    return bool(re.search(
        r'可研代初设|可研代初步设计|可行性研究报告[（(]代(?:初步设计|初设)[)）]|可行性研究报告代(?:初步设计|初设)',
        sample))


def _merge_combined_stage(grouped):
    design, feas = grouped['design'], grouped['feasibility']
    if design['approval'] or not design['report']:
        return grouped
    if not (_combined_document(design['report']) and (_combined_document(feas['approval']) or _combined_document(feas['report']))):
        return grouped
    seen = {id(b) for b in feas['report']}
    feas['report'] = feas['report'] + [b for b in design['report'] if id(b) not in seen]
    design['report'] = []
    return grouped


def _linked_approval(approval, report, stage):
    """限于匹配题名开始的连续物理页，不能用同卷更早/隔页/下一份函里的数值或文号。"""
    by_page = {}
    for b in approval:
        if isinstance(b.get('page_pdf'), int):
            by_page.setdefault(b['page_pdf'], []).append(b)
    # 同页已有完整原生标题和文号时，OCR只是重复识别，不能凭错字制造第二份批复。
    # 原生信息不完整的图片页仍保留OCR供后续文书核对。
    for p, bs in by_page.items():
        native = [b for b in bs if _native(b)]
        joined = ''.join(_clean(veto_evidence.text(b)) for b in native)
        if DOC_NO.search(joined) and any(
                scan_precheck.APPROVAL.search(re.split(r'[：:。；]', _clean(veto_evidence.text(b)), 1)[0][:215])
                and scan_precheck.classify(veto_evidence.text(b)) == ('approval', stage)
                for b in native):
            by_page[p] = native
    titles = {}
    for p, bs in by_page.items():
        for b in bs:
            head = re.split(r'[：:。；]', _clean(veto_evidence.text(b)), 1)[0][:215]
            m = scan_precheck.APPROVAL.search(head)
            if m and scan_precheck.classify(veto_evidence.text(b)) == ('approval', stage):
                titles.setdefault(p, []).append(m[0])
    if not titles:
        return approval, False
    names = veto_evidence.document_subjects(report)
    starts = [p for p, ts in titles.items() if len(set(ts)) == 1
              and (len(titles) == 1 or len(names) == 1 and next(iter(names)) in ts[0])]
    if len(starts) != 1:
        return approval, False  # 同阶段多个版本，没有依据选择有效件
    start = starts[0]
    linked = list(by_page[start])
    for n in range(start + 1, max(by_page) + 1):
        if n not in by_page or n in titles:
            break
        # 另件标题即终止；报告中的附件题名、引用公文不得接在批复后面。
        bs = by_page[n]
        if any(scan_precheck.classify(veto_evidence.text(b)) or
               re.match(r'^(?:附件[：:一二三四\d]|目录|第一章|关于)', _clean(veto_evidence.text(b)))
               for b in bs):
            break
        linked.extend(bs)
    return linked, True


def _locations(blocks):
    return {_clean(m[1]) for b in blocks if b.get('type') != 'table'
            for m in re.finditer(r'建设地点[：:]([^。；\n]{3,50})', veto_evidence.text(b))}


def _report_project_names(report, native_first=True):
    """识别明确项目名称字段，不拿分项表头、公示模板或数值充当项目身份。"""
    if native_first:
        native=[b for b in report if _native(b)]
        names=_report_project_names(native,False) if native else set()
        if names:return names
    names=set();covers=set()
    for b in report:
        if b.get('type')=='table':
            rows=(b.get('table') or {}).get('cells',[])
            for row in rows:
                cells=[_clean(c) for c in row]
                if (cells and cells[0].rstrip('：:')=='项目名称' and len(cells)>1
                        and cells[1].endswith(('项目','工程')) and not re.search(r'项目名称|专家评审',cells[1])):
                    names.add(cells[1].strip('《》'))
            continue
        raw=re.sub(r'[^\S\n]+','',veto_evidence.text(b))
        if re.search(r'参考模板|参考漠板|XX|××',raw,re.I):continue
        for m in NAME.finditer(raw):
            remainder=raw[m.start(1):]
            wrapped=re.match(r'([^：:。；\n]{2,110}(?:\n[^：:。；\n]{1,45})?项目)(?=$|[。；\n])',remainder)
            value=wrapped[1] if wrapped else m[1]
            value=re.split(r'编制单位|建设单位|可行性研[究宄]报告|初步设计|项目代码|项目负责人|统一社会信用',value,1)[0]
            if _clean(value) in ('执行批复','按批复执行','同批复','详见批复'):continue
            names.add(_clean(value).strip('《》'))
        # 封面/页眉可以没有“项目名称：”标签，但须紧接明确报告类型。
        cover=re.match(r'^(?:\d{1,4}\n)?([^：:。；\n]{4,110}?(?:项目|工程))\s*(?:可行性研[究宄]报告|可研报告|初步设计|初设文件)',raw)
        if cover and not re.match(r'\d+[、.]',cover[1]):covers.add(_clean(cover[1]).strip('《》'))
    if not names:names=covers
    # 同一全称的末字被分页截断，只在完整名称确实存在时去掉该截断重复。
    return {n for n in names if not any(other==n+'目' and other.endswith('项目') for other in names)}


def _report_matches_project(name, approval, report):
    names=_report_project_names(report)
    if names=={name}:return True
    def identity_key(value):
        # 仅处理明确的题名通用尾缀，不模糊匹配地名、年份或项目类型。
        value=value.replace('基础设施建设项目','基础设施项目')
        return value.removesuffix('项目') if value.endswith('工程项目') else value
    if names and {identity_key(n) for n in names}=={identity_key(name)}:return True
    return (name.endswith('项目') and names=={name[:-1]}
            and len(_locations(approval))==1 and _locations(approval)==_locations(report))


def _confirmed_pair(approval, report, stage):
    """Use the numbered project-specific approval, not the packet or an unrelated approval."""
    expected = r'(?:可行性研究报告|可研报告)' if stage == 'feasibility' else r'(?:初步设计|初设文件)'
    titles = []
    for b in approval:
        compact = _clean(veto_evidence.text(b))
        # 整页 OCR 首页常把机关、文号与正标题放在同一块；只看正文/主送机关之前。
        head = re.split(r'[：:。；]',compact,maxsplit=1)[0][:260]
        m = re.search(r'关于([^。；]{4,160}?)(?:可行性研究报告|可研报告|初步设计(?:及概算)?|初设文件)(?:[（(]代(?:初步设计|初设)[)）])?的?批复',head)
        if m:
            titles.append((m[1].strip('《》'), bool(re.search(expected, head[m.end(1):m.end()]))))
    names = {name for name, _ in titles}
    if len(names) != 1 or not all(matches_stage for _, matches_stage in titles):
        return False
    name = next(iter(names))
    text = '\n'.join(_clean(veto_evidence.text(b)) for b in approval)
    if (not DOC_NO.search(text) or re.search(r'(?:不同意|不予批准|不予批复)[^。；]{0,60}' + expected, text)
            or not re.search(r'批复如下|(?:同意|批准|予以批复)[^。；]{0,120}' + expected, text)):
        return False
    return _report_matches_project(name,approval,report)


def verified_approval_blocks(blocks, vols):
    """S12 只检索已归属于本项目、同阶段的批复正文。卷名或已核 OCR 转录不证明文书效力。"""
    native = [b for b in blocks if not b.get('ocr_provenance') and not b.get('review_candidate')
              and b.get('evidence_status') not in ('ocr_pending', 'ocr_text_confirmed')]
    result = []
    for stage, sides in _stage_blocks(native, vols).items():
        a, located = _linked_approval(sides['approval'], sides['report'], stage)
        if located and _confirmed_pair(a, sides['report'], stage):
            result.extend(a)
    return result


def _notes(block, quote, value):
    if block.get('automatic_v3_document') and block.get('ocr_provenance'):
        return {'value':value,**veto_evidence.ref(block,quote.strip()),'evidence_status':'ocr_auto_extracted',
                'validity_pending':True,'navigation_only':True,'ocr_provenance':block.get('ocr_provenance') or {}}
    return {'value': value, **veto_evidence.ref(block, quote.strip()),
            **({'evidence_status': 'ocr_text_confirmed', 'validity_pending': True,
                'ocr_provenance': block.get('ocr_provenance') or {}} if
               not _native(block) and block.get('evidence_status') != 'ocr_pending' else {})}


def _facts(blocks):
    import v3_sources
    import village_delivery
    facts = {key: [] for key, _, _ in FIELDS}
    facts.update({key:[] for key in ('build','other','reserve','road_length')})
    for i, b in enumerate(blocks):
        raw = v3_sources.current_text(veto_evidence.text(b))
        for m in re.finditer(r'(?:改造|改建|新建)(?:[\u4e00-\u9fff]{1,18}村)?(?:村内|村庄|乡村)?道路(?:共|全长|总长|长度)?'+NUMBER+r'(公里|千米|km|米|m)(?![²³23])',_clean(raw)):
            facts['road_length'].append(_notes(b,raw,Decimal(m[1].replace(',',''))*(1000 if m[2] in ('公里','千米','km') else 1)))
        main=v3_sources.main_scope(raw,_clean) if b.get('type')!='table' else None
        if main:
            facts['construction'].extend([_notes(b,raw,('规模',main)),_notes(b,raw,('内容','、'.join(x[0] for x in main)))])
        prior_approval = re.search(r'对可行性研究报告批复意见的执行情况|可行性研究报告的主要审批结论', raw)
        if prior_approval:
            raw = raw[:prior_approval.start()]
        for clause in re.split('[。；]', raw):
            compact = _clean(clause)
            # Dates, actuals, subgroup (not project total), rates, and alternative schemes
            # do not share the planned whole-project basis.
            if not compact or re.search(r'(?:方案[一二三1-3]|调整前|原批复|原计划|实际(?:吸纳|带动|用工|发放))', compact):
                continue
            for m in LABOR.finditer(compact):
                if re.search(r'(?:实际|其中|重点群体|公益岗|管护岗)[^,：:]{0,10}$', compact[:m.start()]):
                    continue
                facts['labor'].append(_notes(b, clause, Decimal(m[1].replace(',', '')) * (10000 if m[2]=='万人' else 1)))
            for m in re.finditer(r'(?:预计|拟|计划)吸纳[^。；]{0,140}?等'+NUMBER+r'人(?:参与|参加)?务工',compact):
                facts['labor'].append(_notes(b,clause,Decimal(m[1].replace(',',''))))
            for key, alias in AMOUNTS.items():
                for m in re.finditer(alias + r'[：:为共计约]*' + MONEY, compact):
                    prefix=compact[:m.start()]
                    if re.search(r'(?:人均|每人|每月|年度|公益岗|合计)[^,：:]{0,8}$', prefix):
                        continue
                    if key=='wage' and (re.search(r'(?:普工|砼工|瓦工|砌筑工|安装工|钢筋工|机械工|特殊工种)[^,：:]{0,24}$',prefix) or re.search(r'按[^。；]{0,30}元[/／](?:人|工日|天)',prefix)):continue
                    if key=='wage' and re.search(r'(?:带动|吸纳)(?:普通群众|脱贫|防返贫|监测|高校|退役|返乡|低收入|搬迁|困难|家庭经济困难|未就业退役)[^。；]{0,80}$',prefix):continue
                    value = Decimal(m[1].replace(',', '')) * MONEY_FACTOR[m[2]]
                    facts[key].append(_notes(b, clause, value))

        if b.get('type') == 'table':
            for row in (b.get('table') or {}).get('cells', []):
                cells = [_clean(c) for c in row if _clean(c)]
                if len(cells) < 3:
                    continue
                for key, patterns in AMOUNTS.items():
                    if len(cells) == 3 and re.fullmatch(patterns, cells[0]):
                        m = re.fullmatch(MONEY, cells[2]+cells[1])
                        if m:
                            value = Decimal(m[1].replace(',', '')) * MONEY_FACTOR[m[2]]
                            facts[key].append(_notes(b, ' | '.join(str(c or '') for c in row), value))
            continue

        for match in ([] if main else CONSTRUCTION_CONTENT.finditer(raw)):
            facts['construction'].append(_notes(b, match[0], ('内容', _clean(match[1]))))
        for match in ([] if main else CONSTRUCTION_SCALE.finditer(raw)):
            scope = match[1]
            continuation = None
            # OCR may split the item and its quantity across consecutive blocks.
            if not re.search(r'\d\s*(?:亩|km|m|公里|米|座|处|公顷)$', scope) and match.end() == len(raw) and i+1 < len(blocks):
                candidate = blocks[i+1]
                if b.get('page_pdf') == candidate.get('page_pdf') and candidate.get('type') != 'table':
                    number = re.match(r'\s*\d+(?:\.\d+)?\s*(?:亩|km|m|公里|米|座|处|公顷)(?=[。；\n，,、]|$)', veto_evidence.text(candidate))
                    if number:
                        scope += number[0]
                        continuation = (candidate, number[0])
            pieces = re.split(r'[，,、]', _clean(scope))
            amounts = [_quantity(piece) for piece in pieces]
            if amounts and all(amounts):
                value = ('规模', tuple(sorted(amounts)))
                facts['construction'].append(_notes(b, match[0], value))
                if continuation:
                    facts['construction'].append(_notes(*continuation, value))
        for line in re.split(r'[。；]',raw):
            m = re.search(r'(?:群众)?(?:务工|劳务(?:用工)?)组织(?:模式|方式)(?:[：:]|通过采用|采用|为)[“\"]?([^。；]+)|(?:组织实施方式|建设方式)[：:]?([^。；]+)|((?:通过|采用)[“\"]?竞争性磋商[^。；]+)', _clean(line))
            phrase=next((x for x in m.groups() if x), '') if m else ''
            if not m or re.search(r'(?:不采用|不得|可以|可采用|按规定)', phrase):
                continue
            context = _clean(line)
            chapter = _clean(' '.join(b.get('chapter_path') or ()))
            modes = set()
            phrase_start = m.start(next(i for i, value in enumerate(m.groups(), 1) if value))
            for value in MODE.finditer(phrase):
                start, end = phrase_start + value.start(), phrase_start + value.end()
                previous = re.split(r"[，,]", context[:start])[-2:-1]
                following = re.split(r"[，,]", context[end:],maxsplit=2)[1:2]
                if value[0] != '村民自建' and village_delivery.scope(context,start,end,previous[0] if previous else '',chapter,
                                                                   following[0] if following else '')=='rental':
                    continue
                modes.add('村民自建' if value[0].startswith(('村民','村级')) else '招标' if '招' in value[0] and '标' in value[0] else value[0])
            if len(modes) == 1:
                fact=_notes(b,line,next(iter(modes)))
                fact['organization_roles']=tuple(sorted(set(re.findall(r'施工企业|乡镇政府|村民委员会|社区|当地群众',phrase.replace('村委会','村民委员会')))))
                facts['organization'].append(fact)
    primary=[b for b in blocks if re.search(r'项目概况|概述',' '.join(b.get('chapter_path') or []))]
    if blocks and (all(b.get('automatic_v3_document') for b in blocks) or primary):
        combined=v3_sources.main_scope(''.join(veto_evidence.text(b) for b in (primary or blocks)),_clean)
        if combined:
            facts['construction']=[]
            for b in blocks:
                raw=veto_evidence.text(b)
                if not re.search(r'规模|生产道路|排水沟|污水管线|污水管道',_clean(raw)):continue
                facts['construction'].extend([_notes(b,raw,('规模',combined)),_notes(b,raw,('内容','、'.join(x[0] for x in combined)))])
    return facts


def _quantity(piece):
    m = re.fullmatch(r'([^\d]+?)' + NUMBER + r'(公里|千米|km|米|m|平方米|m²|㎡|亩|公顷|hm²|座|处|立方米|m³)', piece)
    if not m:
        return None
    label = m[1]
    unit, factor = {
        '公里': ('米', 1000), '千米': ('米', 1000), 'km': ('米', 1000), 'm': ('米', 1),
        'm²': ('平方米', 1), '㎡': ('平方米', 1), '公顷': ('亩', 15), 'hm²': ('亩', 15),
        'm³': ('立方米', 1),
    }.get(m[3], (m[3], 1))
    return (label, unit, Decimal(m[2].replace(',', ''))*factor)


def _display(value, unit=''):
    if isinstance(value, Decimal):
        return f'{value:f}' + unit
    if isinstance(value, tuple):
        if len(value)==2 and isinstance(value[0],(int,float,Decimal)) and value[1] in ('个月','天'):
            return f'{value[0]:g}'+value[1]
        return value[1] if value[0] == '内容' else '、'.join(f'{name}{amount:f}{measure}' for name, measure, amount in value[1])
    return str(value)


def _refs(*fact_lists):
    evidence = []
    for facts in fact_lists:
        for fact in facts:
            ref = {k: v for k,v in fact.items() if k != 'value'}
            if ref not in evidence:
                evidence.append(ref)
    return evidence


def _sides(a, r, stage):
    return _refs(*([dict(e, side=side, stage=stage, document=STAGES[stage][0]+doc) for e in facts]
                   for facts, side, doc in ((a, 'approval', '批复'), (r, 'report', '报告'))))


def _check(key, title, unit, a, r, paired, stage, label, text_only=False):
    sides = [{f['value'] for f in xs} for xs in (a, r)]
    av, rv = sides
    av_text, rv_text = ['、'.join(sorted(_display(x, unit) for x in values)) or '待取证' for values in sides]
    reason = f'{label}批复：{av_text}；{label}报告：{rv_text}。'
    status = 'insufficient'
    if not paired:
        reason += '尚未核实同项目同阶段批复和报告，不能认定一致。'
    elif not av or not rv:
        reason += '缺少一方同口径数据，不能认定一致。'
    elif key == 'construction':
        groups = [{kind: {v[1] for v in vals if v[0] == kind} for kind in ('内容','规模')} for vals in sides]
        if all(len(values) == 1 for group in groups for values in group.values()):
            status = 'supported' if av == rv else 'needs_review'
            reason += '内容与规模均一致。' if av == rv else '建设范围、分项名称或数量不同；需按同一分项复核，不能仅以措辞不同直接否决。'
            qa, qr = ({(name, measure): amount for name, measure, amount in next(iter(g['规模']))} for g in groups)
            if any(qa[k] < qr[k] for k in qa.keys() & qr.keys()):
                reason += '批复中有同名同单位分项小于报告，优先核对是否存在“报大建小”或有效调整说明。'
        else:
            reason += '未同时取得唯一的建设内容和规模，不能确认全量一致。'
    elif len(av) != 1 or len(rv) != 1:
        status = 'needs_review'
        reason += '同一材料存在多个候选值，请核对分项、阶段或实际/计划口径。'
    elif av == rv:
        status = 'supported'
        reason += '同口径值一致。'
        if key=='organization' and av!={'村民自建'}:
            roles=[{f.get('organization_roles') for f in xs if f.get('organization_roles')} for xs in (a,r)]
            roles=[{role for role in group if not any(set(role)<set(other) for other in group)} for group in roles]
            if not all(len(x)==1 for x in roles) or roles[0]!=roles[1]:
                status='needs_review'
                reason+='承接方式相同，但组织主体链未完整对应；批复：'+' / '.join('＋'.join(x) for x in roles[0])+'；报告：'+' / '.join('＋'.join(x) for x in roles[1])+'。请区分主体遗漏与名称不同。'
    elif unit == '万元' and abs(next(iter(av))-next(iter(rv))) <= 1:
        status = 'needs_review'
        reason += '金额存在差异；原表零容差、差额≥1万元、±1万元口径未统一，暂不自动否决。'
    else:
        status = 'fail'
        reason += '已定位同阶段同口径差异，请核对变更批复或调整说明。'
    automatic=bool(a and all(f.get('evidence_status')=='ocr_auto_extracted' for f in a))
    if not automatic and status in ('supported', 'fail') and (text_only or any(
            xs and not any(not f.get('validity_pending') for f in xs) for xs in (a, r))):
        status = 'needs_review'
        reason += ('自动OCR识别值须核原图及文书效力，不据此直接否决。' if any(f.get('evidence_status')=='ocr_auto_extracted' for f in a+r) else 'OCR 文字已核，仍须核实文书与原件效力，不据此通过或否决。')
    observations=[dict(side=side,value=_display(f['value'],unit),evidence={k:v for k,v in f.items() if k!='value'}) for side,xs in [('approval',a),('report',r)] for f in xs]
    contradictions=[]
    if key in ('labor','wage','total','central','wage_ratio','build','other','reserve','road_length') and len(av)==1:
        base=next(iter(av));seen=set()
        for f in r:
            if f['value']==base or f['value'] in seen:continue
            seen.add(f['value'])
            delta=f['value']-base
            contradictions.append({'report_value':_display(f['value'],unit),'approval_value':_display(base,unit),
                                   'difference':str(delta),'difference_unit':'个百分点' if key=='wage_ratio' else unit,
                                   'page':f.get('page'),'evidence':{k:v for k,v in f.items() if k!='value'}})
        if contradictions:
            reason+=' 具体差异：'+'；'.join(f"报告p{x['page']}为{x['report_value']}，批复为{x['approval_value']}，差额{x['difference']}{x['difference_unit']}" for x in contradictions)+'。'
    def distinct(xs):
        selected={}
        for f in xs:selected.setdefault(str(f['value']),f)
        return list(selected.values())[:8]
    comparison='missing' if not av or not rv else 'unresolved'
    if paired and av and rv:
        if key in ('labor','wage','total','central','wage_ratio','build','other','reserve','road_length'):
            comparison='same' if len(av)==len(rv)==1 and av==rv else 'different' if len(av)==1 and bool(rv-av) else 'unresolved'
        elif key=='construction':
            ag={v[1] for v in av if v[0]=='规模'};rg={v[1] for v in rv if v[0]=='规模'}
            comparison='same' if len(ag)==len(rg)==1 and ag==rg else 'unresolved'
            qa={(n,u):q for values in ag for n,u,q in values}
            if any(qa.get((n,u),q)!=q for values in rg for n,u,q in values):comparison='different'
        elif key=='organization':
            comparison='same' if status=='supported' else 'different' if av!=rv else 'unresolved'
        if automatic and comparison in ('same','different') and key in ('labor','wage','total','central','wage_ratio','construction'):
            status='supported' if comparison=='same' else 'fail'
            reason=reason.replace('同一材料存在多个候选值，请核对分项、阶段或实际/计划口径。','报告中同一字段存在不同记载，不能判为全文一致。')
    return {'id': f'V3-{stage}-{key}', 'field': key, 'title': f'{label}·{title}', 'status': status,
            'comparison_result':comparison,
            'reason': reason, 'comparison_scope':'same_stage','observations':observations,
            'contradictions':contradictions,'missing_sides':[side for side,vals in [('approval',av),('report',rv)] if not vals],
            'evidence': _sides(distinct(a), distinct(r), stage), 'values': {'approval': av_text, 'report': rv_text}}


_TERM_FIELD = re.compile(r'(?:建设工期|施工工期|项目工期|实施工期|建设期限|计划工期|总工期|建设周期|建设期)(?:[：:]|为期|为|计划为|预计为)*')
_TERM_NUMBER = r'(?:\d+(?:\.\d+)?|[一二两三四五六七八九十]+)'
_TERM_AMOUNT = re.compile(rf'({_TERM_NUMBER})(日历天|日历日|个?月|年|天|日)')
_DATE_START = re.compile(r'(?:自|从)?\d{4}(?:年|[-./])')
_DATE_RANGE = re.compile(
    r'(?:从|自)?(\d{4})年(\d{1,2})月(?:(\d{1,2})日)?(?:起)?'
    r'(?:至|到|[-—–－~～])(?:(\d{4})年)?(\d{1,2})月(?:(\d{1,2})日)?(?:止|底)?')
_STATED_TOTAL = re.compile(r'[,，(（]?(?:共计|合计|总计|共|计|历时|(?:总)?工期)[：:为]?')
_TERM_QUALIFIER = re.compile(r'约|大约|不[少多低高]于|不超过|至少|最多|以内|以上|以下|左右|上下')
_TERM_CONTEXT = re.compile(r'分项|举例|例如|其他项目|单项|养护|合同包|标段|第[一二三四五六七八九十\d]+阶段|不得超过|原批复|原计划|引用批复')


def _term_number(token):
    if token[0].isdigit():
        return Decimal(token)
    digits = {c: i for i, c in enumerate('零一二三四五六七八九')}
    digits['两'] = 2
    m = re.fullmatch('([一二两三四五六七八九]?)十([一二三四五六七八九]?)', token)
    return (Decimal(digits.get(m[1], 1) * 10 + digits.get(m[2], 0)) if m
            else Decimal(digits[token]) if token in digits else None)


def _term_amount(text, pos):
    """Read a stated quantity, never converting calendar months into fixed days."""
    m = _TERM_AMOUNT.match(text, pos)
    if not m:
        return None
    n, unit, end = _term_number(m[1]), m[2], m.end()
    if n is None:
        return None
    if unit == '年':
        n *= 12
        extra = _TERM_AMOUNT.match(text, end)
        if extra and extra[2] in ('月', '个月'):
            months = _term_number(extra[1])
            if months is not None:
                n += months
                end = extra.end()
    unit = '个月' if unit in ('年', '月', '个月') else '天'
    return (n, unit), end


def _dates_fit(m, value):
    """年月范围按首尾月均计入；带具体日的期限不套用整月日数。"""
    sy, sm, sd, ey, em, ed = m.groups()
    try:
        start = date(int(sy), int(sm), int(sd or 1))
        end = date(int(ey or sy), int(em), int(ed or 1))
    except ValueError:
        return False
    if (end.year, end.month) < (start.year, start.month) or (sd and ed and end < start):
        return False
    if value[1] == '天':
        if not (sd and ed):
            return True  # 文书明示天数；不按每月30天折算。
        delta = (end - start).days
    else:
        delta = 12 * (end.year - start.year) + end.month - start.month
        if not sd and not ed:
            return value[0] == delta + 1
    return value[0] in (delta, delta + 1)


def _term_read(text):
    """Return (value, quote length, uncertainty) for one scoped field, or no fact."""
    if not text:
        return None
    dates = None
    if re.match(rf'{_TERM_NUMBER}月(?:份|初|底|末|[上中下]旬|\d{{1,2}}[日号]|开工|起)', text):
        return None, len(text), '仅有开工月份或日期，未读到明确总工期'
    if _DATE_START.match(text):
        dates = _DATE_RANGE.match(text)
        summary = _STATED_TOTAL.match(text, dates.end()) if dates else None
        stated = _term_amount(text, summary.end()) if summary else None
        if not stated:
            return None, len(text), '仅有日期或起止时间，未读到明确总工期'
    else:
        stated = _term_amount(text, 0)
        if not stated:
            # e.g. “6至12个月”“不少于12个月”; not every “建设期” heading is a fact.
            if re.match(rf'(?:{_TERM_NUMBER}|[+\-－]|{_TERM_QUALIFIER.pattern})', text) and _TERM_AMOUNT.search(text):
                return None, len(text), '工期不是唯一的明示期限'
            return None
    value, end = stated
    suffix = text[end:]
    alt = re.match(r'[,，、(（]?(?:或者?|至|到|[-—–－~～])', suffix)
    if (_TERM_QUALIFIER.match(suffix) or _TERM_AMOUNT.match(suffix) or suffix.startswith(('内', '半', '零', '余', '多'))
            or (alt and _TERM_AMOUNT.match(suffix, alt.end()))):
        return None, len(text), '工期含范围、约数或未能归一的单位'
    if not dates:
        follows = re.match(r'[,，(（](?:拟定为|拟建设日期为|计划为|即)?', suffix)
        if follows:
            dates = _DATE_RANGE.match(text, end + follows.end())
            if dates:
                end = dates.end()
    if dates and not _dates_fit(dates, value):
        return None, end, '明示工期与起止日期不相符（仅年月按首尾月均计入），请核对原文'
    # Very broad plausibility guard, not an eligibility limit. Do not use obvious
    # OCR/unit outliers (e.g. 999 months) as either a supported match or a veto.
    if not 0 < value[0] <= (600 if value[1] == '个月' else 366 * 50):
        return None, end, '数值异常，请核原文与单位'
    return value, end, None


def _duration_facts(blocks):
    out = []
    for b in blocks:
        if b.get('type') != 'text':
            continue
        raw = veto_evidence.text(b)
        ix = [i for i, c in enumerate(raw) if not c.isspace()]
        compact = ''.join(raw[i] for i in ix)
        for m in _TERM_FIELD.finditer(compact):
            before = re.split(r'[。；;]', compact[max(0, m.start()-40):m.start()])[-1]
            if _TERM_CONTEXT.search(before):
                continue
            # Don't pick up the subtotal of a following sentence, row or section.
            tail = re.split(r'[。；;！？!?]', compact[m.end():m.end()+90], maxsplit=1)[0]
            read = _term_read(tail)
            if read:
                value, size, issue = read
                quote = raw[ix[m.start()]:ix[m.end()+size-1]+1]
                fact = _notes(b, quote, value)
                dates = _DATE_RANGE.search(_clean(quote))
                if dates and not dates[3] and not dates[6]:
                    sy, sm, _, ey, em, _ = dates.groups()
                    ey = ey or sy
                    months = (int(ey)-int(sy))*12+int(em)-int(sm)+1
                    if months > 0:
                        fact['calendar_basis'] = f'{sy}年{int(sm):02d}月至{ey}年{int(em):02d}月，首尾月均计入：({ey}－{sy})×12＋{int(em)}－{int(sm)}＋1＝{months}个月'
                if issue:
                    fact['duration_note'] = issue
                out.append(fact)
    return out


def _duration_check(a, r, paired, stage, label, candidates=(), text_only=False):
    """同阶段同项目才比较；OCR 原值即使两侧相等也不升级为受核证据。"""
    ad, rd = _duration_facts(a), _duration_facts(r)
    pending = [b for b in candidates if b.get('stage') == stage and b.get('material_kind') == 'approval'
               and b.get('evidence_status') == 'ocr_pending']
    if not (pending or ad or rd):
        return None
    if pending:
        # OCR页须能回到明确属于本项目的批复首页。错卷、另一项目或多版本不下冲突结论。
        title_pages = {b['title_page'] for b in pending}
        names = veto_evidence.document_subjects(r)
        titles = {b['page_pdf']: b for b in [*a, *pending] if b.get('page_pdf') in title_pages
                  and scan_precheck.classify(veto_evidence.text(b)) == ('approval', stage)}
        linked_names = {p: decision_documents.describe([b], approval=True)['project'] for p, b in titles.items()}
        eligible = [b for b in pending if b['identity'] == 'full_name' and len(names) == 1
                    and linked_names.get(b['title_page']) in names]
        new_ad = _duration_facts(eligible)
        if not new_ad and paired and ad and rd:
            pending = []  # 人工确认的双侧原文不因无关的未核 OCR 降级
        else:
            linked = {b['title_page'] for b in eligible}
            # 首页未确、续页已确时：只取直接相邻、同卷、同一题名的续页，仍保持候选结论。
            related=[b for b in a if (b.get('ocr_provenance') or {}).get('confirmation_reason')
                     and b.get('page_pdf') in {n+1 for n in linked}
                     and not re.search(r'关于|^附件',_clean(veto_evidence.text(b))[:100])]
            ad = new_ad + (ad if paired else _duration_facts(related))

    def describe(facts):
        vals = {f['value'] for f in facts if f['value'] is not None}
        notes = list(dict.fromkeys(f['duration_note'] for f in facts if f.get('duration_note')))
        pages = '、'.join(f"p{n}" for n in sorted({f['page'] for f in facts if f['page'] is not None}))
        display = '、'.join([*(f'{v:g}{u}' for v, u in sorted(vals)), *notes]) or '待取证'
        # Surface each distinct reading/ambiguity before repeated supporting citations.
        first = {}
        for f in facts:
            first.setdefault((f['value'], f.get('duration_note')), f)
        evidence = _refs(first.values(), facts)[:3]
        return vals, display, pages, bool(notes), evidence

    av, av_t, ap, a_unclear, ae = describe(ad)
    rv, rv_t, rp, r_unclear, re_ = describe(rd)
    comparable = ((len(title_pages) == 1 and bool(eligible) if pending else paired) and not (a_unclear or r_unclear)
                  and len(av) == len(rv) == 1 and next(iter(av))[1] == next(iter(rv))[1])
    evidence = _sides(ae, re_, stage)
    reason = f'{label}批复{ap}：{av_t}；{label}报告{rp}：{rv_t}。'
    result = {'id': f'V3-{stage}-duration', 'field': 'duration', 'title': f'{label}·建设工期',
              'values': {'approval': av_t, 'report': rv_t},
              'calendar_checks': list(dict.fromkeys(f['calendar_basis'] for f in [*ad, *rd] if f.get('calendar_basis')))}
    automatic=bool(a and all(b.get('automatic_v3_document') for b in a))
    result['comparison_result']='same' if comparable and av==rv else 'different' if comparable else 'missing' if not av or not rv else 'unresolved'
    ocr_dependent = not automatic and (text_only or any(xs and all(x.get('validity_pending') for x in xs) for xs in (ae, re_)))
    if pending or ocr_dependent:
        apparent = bool(comparable and av != rv)
        note = ('批复与文本工期不一致，核原图及变更依据。' if apparent else
                '识别值相同，仍需核原图。' if comparable else
                '尚无唯一、同口径的双侧明示工期，不认定一致或冲突。')
        evidence = _refs(evidence, [dict(scan_precheck.cite(b), side='approval', stage=stage, usage='title')
                                    for b in pending if b['page_pdf']==b['title_page']][:2])
        state = scan_precheck.LABEL if pending else 'OCR 文字已核，文书效力待核'
        return dict(result, status='needs_review', candidate_conflict=apparent,
                    reason=f'{state}：{reason}{note}', evidence=evidence)
    if not comparable:
        status, note = 'needs_review', '尚无同项目同阶段、同单位的唯一双侧明示工期，请核对原文。'
    elif av == rv:
        status, note = 'supported', '双侧明示工期一致。'
    else:
        status, note = 'fail', '批复与文本建设工期不一致，请人工核对调整说明。'
    return dict(result, status=status, reason=reason+note, evidence=evidence)


def evaluate(blocks, vols, candidates=()):
    import v3_sources
    # 所有入口（新解析、旧项目刷新、脚本/AI复核）都先按文书校正卷别，
    # 不能依赖某个调用方预处理后才避免跨阶段取数。
    vols=v3_sources.correct_volumes(blocks,vols)
    native=[b for b in blocks if b.get('role')!='approval_auto_ocr']
    stages = _stage_blocks(native, vols)
    auto_documents=v3_sources.documents(blocks)
    auto_pages={b['page_pdf'] for xs in auto_documents.values() for b in xs}
    for stage,sides in stages.items():
        sides['report']=[b for b in sides['report'] if b['page_pdf'] not in auto_pages]
        if stage in auto_documents:sides['approval']=auto_documents[stage]
    checks = []
    stage_af, stage_rf = {}, {}
    documents = {}
    bindings = {}
    for stage, (label, _, _) in STAGES.items():
        a, r = stages[stage]['approval'], stages[stage]['report']
        if stage == 'design' and not (a or r or any(b['stage']==stage for b in candidates)):
            continue
        automatic=bool(a and all(b.get('automatic_v3_document') for b in a))
        a, located = (a,True) if automatic else _linked_approval(a, r, stage)
        documents[stage] = {
            'approval': decision_documents.describe(a + [b for b in candidates if b.get('stage') == stage],
                                                    approval=True),
            'report': decision_documents.describe(r),
        }
        af, rf = _facts(a), _facts(r)
        af['duration']=_duration_facts(a)
        af['wage_ratio']=v3_sources.ratio_facts(a,_notes,_clean)
        rf['wage_ratio']=v3_sources.ratio_facts(r,_notes,_clean)
        stage_af[stage] = (af, a)
        stage_rf[stage] = (rf, r)
        project_names={b['document_project'] for b in a if b.get('document_project')}
        paired = (len(project_names)==1 and _report_matches_project(next(iter(project_names)),a,r)
                  if automatic else located and _confirmed_pair(a,r,stage))
        bindings[stage]={'project':next(iter(project_names)) if len(project_names)==1 else documents[stage]['approval'].get('project'),
                         'paired':bool(paired),
                         'approval_pages':sorted({b['page_pdf'] for b in a}),
                         'report_pages':sorted({b['page_pdf'] for b in r}),
                         'document_numbers':sorted({b['document_number'] for b in a if b.get('document_number')}),
                         'reason':'同项目同阶段文书已对应' if paired else
                                  '批复尚未唯一定位' if not located else
                                  '报告项目名称未明确或与批复未唯一对应；未按数值相同选择材料'}
        text_only = paired and not _confirmed_pair([b for b in a if _native(b)],
                                                   [b for b in r if _native(b)], stage)
        checks.extend(_check(key, title, unit, af[key], rf[key], paired, stage, label, text_only) for key, title, unit in FIELDS)
        for key,title in [('build','建安／工程费用'),('other','工程建设其他费用'),('reserve','预备费'),('road_length','道路总长度')]:
            if af.get(key) or rf.get(key):
                checks.append(_check(key,title,'米' if key=='road_length' else '万元',af[key],rf[key],paired,stage,label,text_only))
        # 批复的政策/承接方式/综合赈济要素不能被一般投资审批要求替代。
        if a:
            joined=_clean(''.join(veto_evidence.text(b) for b in a))
            requirements=[('政策要求',r'能用人工|能用当地群众|以工代赈(?:项目)?管理办法|足额.{0,10}劳务报酬'),
                          ('施工承接方式',r'竞争性磋商|竞争性谈判|村民自建|村集体自建|公开招标|邀请招标'),
                          ('综合赈济模式',r'赈济模式|基础设施建设[+＋].{0,20}劳务报酬'),
                          ('吸纳务工人数',None),('发放劳务报酬',None)]
            gaps=[title for title,rx in requirements if not (re.search(rx,joined) if rx else af['labor' if title=='吸纳务工人数' else 'wage'])]
            if gaps:
                checks.append(dict(id=f'V3-{stage}-approval-content',field='approval_content',title=label+'批复内容完整性',status='needs_review',
                    missing_fields=gaps,reason='已识别'+label+'批复正文中未取得：'+'、'.join(gaps)+'。仅描述当前可读正文；扫描附表、未读续页及补充批复仍须核对，不直接认定材料未提供。',
                    evidence=_refs([veto_evidence.ref(b) for b in a])))

        if af['wage_ratio'] or rf['wage_ratio']:
            checks.append(_check('wage_ratio','劳务报酬占中央资金比例','%',af['wage_ratio'],rf['wage_ratio'],paired,stage,label,text_only))
        dur = _duration_check(a, r, paired, stage, label, candidates, text_only)
        if dur:
            checks.append(dur)
        if stage == 'design' and r and not a:
            checks.append({
                'id': 'V3-design-no-approval', 'field': 'design_approval',
                'title': '初设批复核对', 'status': 'needs_review',
                'reason': '已检出初步设计报告/概算内容，但未定位初步设计批复文件；请核实是否已有初设批复原件。',
                'evidence': _refs([veto_evidence.ref(r[0], veto_evidence.text(r[0])[:120])]),
            })
        # 若已定位本阶段批复，专门汇总“批复正文缺失的关键要素”（对应专家批复缺项核查）
        if paired:
            missing_in_pf = [title for key, title, _ in FIELDS if not af.get(key) and rf.get(key)]
            if len(missing_in_pf) >= 2:
                checks.append({
                    'id': f'V3-{stage}-approval-gaps', 'field': 'approval_gaps',
                    'title': f'{label}批复要素缺项提示', 'status': 'needs_review',
                    'reason': f'在已定位的{label}批复片段中未读到：' + '、'.join(missing_in_pf) + '；请核对批复原件、续页及补充说明，不据此认定缺项。',
                    'evidence': _refs([veto_evidence.ref(a[0], veto_evidence.text(a[0])[:120])]) if a else [],
                })
    design_no_pf = bool(stages['design']['report'] and not stages['design']['approval'])
    audit = [c for c in checks if not (design_no_pf and str(c.get('id', '')).startswith('V3-design-') and c.get('id') != 'V3-design-no-approval')]
    fe, de = (stage_af.get(stage, ({},[])) for stage in ('feasibility','design'))
    cross = []
    if 'design' in stage_af:
        def same_project(left,right):
            names = [_report_project_names(bs) or set(veto_evidence.project_names(bs)) for bs in (left,right)]
            return len(names[0])==1 and names[0]==names[1]
        def has_total(item):
            return len({x['value'] for x in item[0].get('total',[])})==1
        reports = [stage_rf.get(stage,({},[])) for stage in ('feasibility','design')]
        if all(map(has_total,reports)) and same_project(reports[0][1],reports[1][1]):
            cross = v3_sources.cross_checks(reports[0][0],reports[1][0],_refs,_display,source='报告')
        elif all(map(has_total,(fe,de))) and bindings.get('feasibility',{}).get('paired') and bindings.get('design',{}).get('paired') and same_project(reports[0][1],reports[1][1]):
            cross = v3_sources.cross_checks(fe[0],de[0],_refs,_display)
        else:
            cross = v3_sources.cross_checks({},{},_refs,_display)
        checks.extend(cross)
        audit.extend(cross)
    failed = [c['title'] for c in audit if c['status'] == 'fail']
    pending = [c['title'] for c in audit if c['status'] not in ('supported', 'fail')]
    supported = [c['title'] for c in audit if c['status'] == 'supported']
    if failed:
        status, reason = 'fail', '已定位同阶段差异：' + '、'.join(failed) + '；请人工确认。'
    elif pending:
        status, reason = 'manual', f'已成对核实{len(supported)}项；仍需核对：' + '、'.join(pending) + '。'
    else:
        status, reason = 'pass', '同项目同阶段六类字段均取得双侧一致证据。'
    scan_checks=[c for c in checks if 'candidate_conflict' in c]
    if scan_checks:
        reason=' '.join(c['reason'] for c in scan_checks)+' '+reason
    for c in checks:
        for e in c['evidence']:
            if e.get('side'):
                e.update(documents[e['stage']][e['side']])
    details = [{'name': c['title']+'：'+c['reason'], 'ok': True if c['status'] == 'supported' else False if c['status'] == 'fail' else None,
                'page': c['evidence'][0]['page'] if c['evidence'] else None}
               for c in checks]
    out = current_veto.result(status, reason, details, _refs(*(c['evidence'] for c in checks)))
    return {**out, 'business_checks': checks, 'cross_stage_checks':cross,'source_bindings':bindings,
            'same_stage_checks':[c for c in checks if c not in cross and c.get('field')!='cross_approval'],
            'review_sequence':['识别文书、项目及阶段','按文书归集字段并保留页码原文','统一金额、人数、规模和工期单位',
                               '同阶段批复与报告关键字段核对','跨阶段项目总投资浮动核对'],
            'ai_advisory_only': True, 'need_human': status != 'pass' or bool(scan_checks) or any(c.get('status')=='needs_review' for c in cross),
            **({'risk_tier':'high_risk'} if any(c['candidate_conflict'] for c in scan_checks) else {})}
