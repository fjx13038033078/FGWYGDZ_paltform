"""2026-12-03用户九项新表；内部ID保留，避免旧核验记录错配。"""
import copy
import re
from decimal import Decimal
import rule_config
import veto_evidence as ve

PROFILE = 'budget-nine-20261203'


def enabled():
    return (rule_config.load().get('review_profile') or {}).get('id') == PROFILE


def _finish(out, checks):
    import current_veto
    deciding = [c for c in checks if c.get('affects_decision',True)]
    state = 'fail' if any(c['status'] == 'fail' for c in deciding) else 'manual' if any(c['status'] not in ('pass', 'supported', 'not_applicable') for c in deciding) else 'pass'
    refs = [e for c in checks for e in c.get('evidence', [])]
    detail = [dict(name=c['title'] + '：' + c['reason'], ok=True if c['status'] in ('pass', 'supported') else False if c['status'] == 'fail' else None, page=next((e.get('page') for e in c.get('evidence', []) if e.get('page')), None)) for c in checks]
    out.update(current_veto.result(state, ' '.join(c['title'] + '：' + c['reason'] for c in checks), detail, refs))
    out.update(business_checks=checks, need_human=state == 'manual')
    return out


def v1(blocks, vols, candidates=()):
    import current_veto
    old = current_veto.v1(blocks, vols, candidates)
    titles = ('申请中央资金区间', '劳务报酬比例', '财政评审报告或“不再评审”说明', '中央资金占建安费上限')
    checks = []
    for n, (title, row) in enumerate(zip(titles, old['detail']), 1):
        status = 'pass' if row['ok'] is True else 'fail' if row['ok'] is False else 'manual'
        if n == 4 and checks[2]['status'] == 'pass':
            status = 'not_applicable'
        checks.append(dict(id=f'V1-{n}', title=title, status=status, reason=row['name'], evidence=row.get('evidence') or []))
    if len(checks[1]['evidence']) == 2:
        wage, fund = checks[1]['evidence']
        if fund.get('value'):
            ratio = Decimal(str(wage['value'])) / Decimal(str(fund['value'])) * 100
            minimum = rule_config.threshold('wage_ratio_min_percent', 40)
            checks[1]['reason'] = f"劳务报酬{wage['value']:g}万元÷中央资金{fund['value']:g}万元＝{ratio:.2f}%（须≥{minimum:g}%）。"
    if old.get('stage_ratio_checks'):
        checks = [*checks[:3],*old['stage_ratio_checks']]
    result = _finish(dict(old), checks)
    if not old.get('stage_ratio_checks'):
        result['segs'] = old['segs']
    return result


def v2(blocks, item, vols, candidates):
    import current_veto, v3_sources
    old = current_veto.v2(blocks, item, vols, candidates)
    documents = v3_sources.documents(blocks)
    usable = [b for b in blocks if (ve.document_text(b) or b.get('type') == 'table' and not b.get('review_candidate') and b.get('evidence_status') != 'ocr_pending') and not ve.policy(b)]
    mapping = ve.volume_map(vols)
    design_pages = ve.pages_of(mapping.get('cs_design'))
    design = [b for b in usable if b.get('type') == 'text' and (b.get('source_kind') == 'cs_design' or b.get('page_pdf') in design_pages) and len(re.sub(r'\s+', '', ve.text(b))) >= 80 and len(re.findall(r'设计|工程|结构|参数|断面|施工|混凝土|管径', ve.text(b))) >= 2]
    actual_drawings = {}
    drawing_title = r'平面(?:布置)?图|剖面图|结构图|断面图|布置图|配筋图|详图|大样图|图号'
    for b in blocks:
        page = b.get('page_pdf')
        if not page or ve.policy(b) or (design_pages and page not in design_pages):
            continue
        text = ve.text(b)
        marked = b.get('role')=='drawing' or any(str(f).startswith('drawing=') for f in b.get('flags') or []) or re.search(r'-d\d+$',str(b.get('block_id','')))
        title = re.search(drawing_title,re.sub(r'\s+','',text))
        if marked or (page in design_pages and title and re.search(r'图名|图号|设计单位|制图|比例|图纸编号',text)):
            ref = ve.ref(b)
            if not ref['quote']:
                ref['navigation_only'] = True
            if page not in actual_drawings or title:
                actual_drawings[page] = ref
    drawings = [actual_drawings[p] for p in sorted(actual_drawings)]
    catalog = list((old.get('drawing_catalog') or {}).get('evidence') or [])
    estimates = [ve.ref(b) for b in usable if b.get('type') == 'table' and re.search(r'总概算|概算表|工程概算|概算书', (b.get('table') or {}).get('title', '') + ve.text(b)) and len(re.findall(r'\d+(?:\.\d+)?', ve.text(b))) >= 5]
    approvals = list(documents.get('design') or [])
    combined = [b for b in documents.get('feasibility', []) if re.search(r'可行性研究报告[（(]代初步设计[）)]|可研[（(]代初设[）)]', re.sub(r'\s+', '', ve.text(b)))]
    approval_refs = [ve.ref(b) for b in approvals or combined]
    checks = []
    for n, title, refs in [(1, '初步设计文本', [ve.ref(b) for b in design]), (2, '设计图纸', drawings), (3, '概算册／概算表', estimates), (4, '初步设计批复（含明确代初设的合并批复）', approval_refs)]:
        pages = sorted({e.get('page') for e in refs if e.get('page')})
        shown = '、'.join(f'p{p}' for p in pages[:3])
        status = 'pass' if refs else 'manual'
        if n==2:
            reason = (f'已定位图纸页 {shown}，共 {len(pages)} 页。图幅完整性按原图检查。' if refs else
                      '已定位图纸目录，图幅页面尚未定位。' if catalog else '未定位图纸页或图纸目录，请核对原册。')
        elif n==4 and refs:
            seals = sorted({e['page'] for e in refs if (e.get('ocr_provenance') or {}).get('stamp_candidate')})
            reason = '已定位本项目初步设计批复或合并批复正文 '+shown+'。'
            reason += ('印章图像线索见 '+ '、'.join(f'p{p}' for p in seals)+'，效力以整份原件为准。'
                       if seals else '签字、盖章查看同一批复完整首页、续页和落款。')
        else:
            reason = ('已取得'+title+'（'+shown+'）。' if refs else '当前解析未定位可确认的'+title+'本体。')
        checks.append(dict(id=f'V2-{n}',title=title,status=status,reason=reason,evidence=(refs or (catalog if n==2 else []))[:12]))
    result = _finish({}, checks)
    result.update(drawing_pages=sorted(actual_drawings), drawing_catalog=old.get('drawing_catalog'), approval_review={'verified': bool(approval_refs), 'evidence': approval_refs}, design_depth_review=checks)
    return result


def _self_build_check(blocks, core, rule_id):
    methods = core.get('methods') or []
    forbidden = [e for e in methods if e.get('method') in ('竞争性磋商', '竞争性谈判', '公开招标', '邀请招标', '招标', '单一来源', '委托代建')]
    allowed = []
    actor = r'项目理事会|村级劳务合作社|村劳务合作社|[\u4e00-\u9fff]{1,12}村劳务合作社|股份经济合作社'
    for b in blocks:
        if not ve.document_text(b) or ve.policy(b):
            continue
        for clause in re.split(r'[。；;]', ve.text(b)):
            text = re.sub(r'\s+', '', clause)
            hit = re.search(actor, text)
            if not hit or not re.search(r'本项目|项目建设|组织实施|组织施工|负责(?:建设|施工)|承接|成立|组建|设立', text):
                continue
            prefix = re.split(r'[，,]', text[max(0, hit.start()-25):hit.start()])[-1]
            if re.search(r'不得|未(?:成立|组建|设立|采用)|不(?:由|采用)|应当|须成立|例如|可选择|可以由', prefix):
                continue
            if re.search(r'成立|组建|设立|承接|负责(?:建设|施工|组织施工)|组织(?:实施|建设|施工)|实行村民自建', text):
                allowed.append(ve.ref(b, clause.strip()))
    status = 'fail' if forbidden else 'pass' if allowed else 'manual'
    reason = ('本项目明确采用' + '、'.join(dict.fromkeys(e['method'] for e in forbidden)) + '作为施工承接方式，不符合本轮必须采用村民自建的要求。' if forbidden else '已取得项目理事会、村级劳务合作社或股份经济合作社承接的具体安排；符合本轮村民自建方式要求。' if allowed else '未取得可确认的项目理事会、村级劳务合作社或股份经济合作社承接安排，请核对原文或补充；不能仅凭政策引用认定采用村民自建。')
    title = '劳务组织模式：必须采用村民自建' if rule_id == 'V3' else '必须采用村民自建'
    return dict(id=f'{rule_id}-self-build', title=title, status=status, reason=reason, evidence=forbidden or allowed, methods=methods)


def self_build(blocks, vols):
    import v79_depth
    out = v79_depth.v9(blocks, vols)
    core = next(c for c in out['business_checks'] if c['id'] == 'V9-1')
    check = _self_build_check(blocks, core, 'V9')
    by_id = {c['id']:c for c in out['business_checks']}
    builder = by_id.get('V9-builder')
    organizer = by_id.get('V9-organizer')
    roles = by_id.get('V9-2')
    if builder and builder['status']=='fail' and check['status']!='fail':
        check.update(status='fail', reason=builder['reason'], evidence=builder['evidence'])
    if check['status']=='pass' and not check['methods'] and core['status'] == 'manual':
        core.update(status='pass', reason='已取得允许的自建承接主体安排；已检出的实际组织模式未见冲突。', evidence=check['evidence'])
    if roles and roles['status']=='manual' and not roles['evidence'] and organizer and builder and organizer['status']==builder['status']=='pass':
        roles.update(status='pass', reason='原文明示项目理事会的组织职责和实际施工主体，已检出表述未见冲突。',
                     evidence=organizer['evidence']+builder['evidence'])
    return _finish(out, [check, *out['business_checks']])


def v3(blocks, vols, candidates):
    import v3_depth, v79_depth
    out = v3_depth.evaluate(blocks, vols, candidates)
    checks = v79_depth.v9(blocks, vols)['business_checks']
    org = checks[0]
    self_build_check = _self_build_check(blocks, org, 'V3')
    builder = next((c for c in checks if c['id']=='V9-builder' and c['status']=='fail'), None)
    if builder and self_build_check['status']!='fail':
        self_build_check.update(status='fail', reason=builder['reason'], evidence=builder['evidence'])
    org = [dict(c, id=f'V3-organization-fulltext-{key}', title=label+'全文劳务组织模式一致性')
           for key,label in [('ky_text','可研'),('cs_design','初设')]
           if (pages:=ve.pages_of(ve.volume_map(vols).get(key)))
           for c in v79_depth.v9([b for b in blocks if b.get('page_pdf') in pages],vols)['business_checks']
           if c['id']=='V9-1' and c.get('evidence')]
    rental = [dict(c,id='V3-rental') for c in checks if c['id']=='V9-rental']
    return _finish(out, [*out.get('business_checks', []), *org, self_build_check, *rental])


def display(data):
    profile = rule_config.load().get('review_profile') or {}
    mapping = profile.get('display_ids') or {}
    for item in data.get('items', []):
        item['display_id'] = mapping.get(item.get('id'), item.get('id'))
    data['review_profile'] = profile
    return data
