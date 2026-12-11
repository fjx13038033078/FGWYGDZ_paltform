"""提前批 AI 取证边界。记录哪侧原文实际进入本次请求，不认定材料缺失或有效。"""
import re
from collections import defaultdict

import scan_precheck
import veto_evidence as ve


def _procurement_sides(blocks, vols):
    """只用实际施工决定定位文书侧；页码是检索提示，引用本项政策不是另一侧。"""
    import v79_depth
    result = v79_depth.v9(blocks, vols)
    methods = result['business_checks'][0]['methods']
    pair = v79_depth.method_pair(methods, conflict=True) or v79_depth.method_pair(methods, conflict=False)
    pair=v79_depth.statement_conflict(methods) or pair
    sides = list(pair) if pair else [next((e for e in methods if e['source'] != 'unknown'), None)]
    lookup = {b.get('block_id'): b for b in blocks if b.get('block_id')}
    volumes = ve.volume_map(vols)
    first = sides[0]
    out = []
    for i, ref in enumerate(sides):
        label = '本项目施工实选方式' if not i else '本项目存在差异的实际施工方式表述（保留文书及原页）'
        if ref:
            # 先把决定性原句送入；其后才按检索词找政策背景。
            label += '·' + ref['document']
            refs = [ref] + [e for e in methods if e is not ref and e['source'] == ref['source']]
            bs = [lookup[e['block_id']] for e in refs if e['block_id'] in lookup]
            out.append((label, bs, [], []))
        else:
            hints = sorted({p for k in ('ky_pf', 'cs_pf', 'ky_text', 'cs_design')
                            if not first or k != first['source'] for p in ve.pages_of(volumes.get(k))})[:4]
            out.append((label, [], [], hints))
    return out


def _duration_sides(stage, name, a, r, candidates):
    """有可复核批复工期或扫描批复线索时，题名、条款和报告工期须分别记录送入情况。"""
    import decision_documents
    import v3_depth
    linked, located = v3_depth._linked_approval(a, r, stage)
    pending = [b for b in candidates if b.get('material_kind') == 'approval' and b.get('stage') == stage]
    names = ve.document_subjects(r)
    confirmed_pair = located and v3_depth._confirmed_pair(linked, r, stage)
    bound_titles = {b.get('page_pdf') for b in [*linked, *pending] if
                    len(names) == 1 and scan_precheck.classify(b.get('text')) == ('approval', stage)
                    and decision_documents.describe([b], approval=True)['project'] in names}
    trusted = {b['block_id'] for b in linked if b.get('block_id')
               and (confirmed_pair or located and any(x.get('page_pdf') in bound_titles for x in linked))}
    def ids(bs):
        return {e.get('block_id') for e in v3_depth._duration_facts(bs) if e.get('block_id')}
    approval = [*linked, *pending]
    ai = ids(approval)
    if not pending and not ai:
        return []
    ri = ids(r)
    fixed = [b for b in approval if b.get('block_id') in ai
             and (b.get('block_id') in trusted or b.get('identity') == 'full_name' and b.get('title_page') in bound_titles)]
    other = [b for b in approval if b.get('block_id') in ai and b not in fixed]
    ah = sorted({b['page_pdf'] for b in approval if b.get('page_pdf')})[:4]
    return [(name+'批复工期条款（含批复续页）', fixed, other, ah),
            (name+'报告正文的明示工期', [b for b in r if b.get('block_id') in ri], [],
             sorted({b['page_pdf'] for b in r if b.get('page_pdf')})[:4])]


def material_sides(qid, blocks, vols, candidates):
    """返回待送文书侧及提示页；仅卷分类不能证明卷内有该文书。"""
    if qid == 'V9':
        return _procurement_sides(blocks, vols)
    if qid not in ('V2', 'V3', 'S11', 'S12', 'S13', 'S14'):
        return []
    verified={}
    if qid in ('V2','V3'):
        import v3_sources
        verified=v3_sources.documents(blocks)
        vols=v3_sources.correct_volumes(blocks,vols)
    volumes = ve.volume_map(vols)
    pages = {k: ve.pages_of(v) for k, v in volumes.items()}
    names = scan_precheck._report_names(blocks, vols) or ve.document_subjects(blocks)
    found, unbound = defaultdict(list), defaultdict(list)
    for b in blocks:
        if b.get('type') != 'text' or not b.get('block_id') or ve.policy(b) or not (b.get('text') or '').strip():
            continue
        if not ve.document_text(b):
            continue
        page = b.get('page_pdf')
        kind = scan_precheck.classify(b['text'])
        if kind:
            # 另一项目的批复或正文转述不能补齐本项目的批复侧。
            head = scan_precheck.flat(b['text']).split('。',1)[0][:230]
            if not re.search(r'依据|根据|参见|详见|已取得|引用|^\d+[.、].*《',head[:50]):
                bound = len(names)==1 and next(iter(names)) in head
                (found if bound else unbound)[kind].append(b)
            continue
        for stage, key in [('feasibility', 'ky_text'), ('design', 'cs_design')]:
            if page in pages.get(key, ()) and b.get('source_kind') not in ('approval','ky_pf','cs_pf'):
                found['report', stage].append(b)
    for b in candidates:
        # 只使用候选首页作题名定位；正文续页不能证明文书身份。
        if b['page_pdf'] == b.get('title_page') and not re.match(r'^\d+[.、].*《',scan_precheck.flat(b['text'])[:80]):
            (found if b.get('identity') == 'full_name' else unbound)[b['material_kind'], b.get('stage')].append(b)

    duration_sides = []
    for stage,bs in verified.items():
        found['approval',stage]=bs
        unbound['approval',stage]=[]
    if qid == 'V3':
        import v3_depth
        for stage, side in v3_depth._stage_blocks(blocks, vols).items():
            # 只用相应阶段报告的正文；兼容有 source_kind 而没有卷页码映射的解析。
            r = [b for b in side['report'] if b.get('block_id') and ve.document_text(b)
                 and not scan_precheck.classify(b.get('text'))]
            found['report', stage] = sorted(r, key=lambda b: not bool(ve.document_subjects([b])))
            duration_sides.extend(_duration_sides(stage, v3_depth.STAGES[stage][0], verified.get(stage,side['approval']), r, candidates))

    wanted = []
    if qid in ('S11','S13','S14'):
        wanted.append((('fund', None), '配套资金承诺函', 'qita'))
        if qid == 'S13':
            wanted.extend([(('land', None), '用地意见', 'yongdi'),
                           (('environment', None), '环评意见', 'huanping'),
                           (('other', None), '适用的其他前期要件', 'qita')])
        if qid == 'S14':
            # 在批准正文中明示的简化决定也供复核。单凭“可研代初设”的题名不作此侧。
            title_pages={b.get('title_page') for b in candidates if b.get('material_kind')=='approval' and b.get('identity')=='full_name'}
            approval_text = [b for b in candidates if b.get('material_kind')=='approval' and b.get('title_page') in title_pages]
            approval_text += [b for (k,_), bs in found.items() if k=='approval' for b in bs]
            for b in approval_text:
                if re.search(r'(?:同意|决定|批准|予以)[^。；]{0,24}(?:简化审批|合并办理|一并审批|简化办理)',scan_precheck.flat(b['text'])):
                    found['simplification',None].append(b)
            wanted.append((('simplification',None),'简化手续证明或明确的审批决定','qita'))
    else:
        stages = [('feasibility', '可研', 'ky_pf', 'ky_text')]
        if qid != 'V2' and (pages.get('cs_pf') or pages.get('cs_design') or found.get(('approval','design'))
                            or found.get(('report','design'))):
            stages.append(('design', '初设', 'cs_pf', 'cs_design'))
        for stage, name, approval, report in stages:
            wanted.append((('approval', stage), name+'批复本体', approval))
            if qid != 'V2':
                wanted.append((('report', stage), name+'报告正文', report))
    return [(label, found[key], unbound[key], sorted(pages.get(vk, ()))[:4]) for key,label,vk in wanted] + duration_sides


def source_gaps(sides, sent_ids):
    gaps = []
    for label, blocks, unbound, hints in sides:
        sent = [b for b in blocks if b['block_id'] in sent_ids]
        if sent:
            if all(b.get('evidence_status') == 'ocr_pending' for b in sent):
                pages = '、'.join(f"p{p}" for p in sorted({b['page_pdf'] for b in sent})[:4])
                gaps.append(f'{label}识别文字已送入（{pages}，{scan_precheck.LABEL}），须核原图和文书效力')
            elif all(b.get('ocr_provenance') or b.get('evidence_status') == 'ocr_text_confirmed' for b in sent):
                pages = '、'.join(f"p{p}" for p in sorted({b['page_pdf'] for b in sent})[:4])
                gaps.append(f'{label}识别文字已送入（{pages}）；仅核转录，文书效力待核')
            continue
        shown=sorted({b['page_pdf'] for b in unbound if b['block_id'] in sent_ids})
        if shown:
            gaps.append(label+'有题名候选已送入（p'+'、p'.join(map(str,shown[:4]))+'），与本项目的对应关系待核')
            continue
        candidate_pages = sorted({b['page_pdf'] for b in blocks+unbound if b.get('page_pdf')}) or hints
        where = '，请核原图 p'+'、p'.join(map(str,candidate_pages[:4])) if candidate_pages else '，请核原件或分卷目录'
        gaps.append(label+('已定位但本次未送入原文' if blocks or unbound else '未定位到可送审原文')+where)
    return gaps


_ABSENCE = re.compile(r'(?:未(?:提供|附|提交|取得|见|检[出索]|找到|载明|明确)|缺(?:失|少|乏|件)|未包含|无(?:法核实|相关|[\u4e00-\u9fff]{0,8}(?:批复|承诺函|证明)))')


def decision_limit(coverage, obj):
    """只在客观材料范围不足/缺件推断时止于建议；不禁用有原句的正面发现。"""
    blockers = list(coverage.get('source_gaps') or [])
    if coverage.get('priority_omitted') or coverage.get('priority_incomplete'):
        blockers.append('本项优先引用的原句或表行未全部送入，请核对下列证据原页')
    if blockers:
        return '；'.join(blockers)+'。不能据此认定项目缺件、扣分或否决。'
    if not coverage.get('all_source_content_sent'):
        prose = ' '.join(str(obj.get(k) or '') for k in ('reason','sub_scores','risks'))
        missing = obj.get('missing') or []
        stated = any(str(x).strip(' 。') not in ('','无','无缺项','无缺失','无缺失项','无缺失材料') for x in missing)
        if stated or _ABSENCE.search(prose):
            return '本次仅复核选入的片段；请核对相关文书原件、附件及表格续页，再认定是否缺项。'
    return ''


def _cited(ref, quotes):
    """物理页和块符合仍不够，引用本身须含本判断的选用动作、完整字段值或原表行。"""
    if (not ref.get('block_id') or not ref.get('page') or ref.get('usage') == 'title'
            or ref.get('validity_pending') or ref.get('evidence_status') in ('ocr_pending', 'ocr_text_confirmed')):
        return False
    anchor = scan_precheck.flat(ref.get('decision_quote') or ref.get('quote'))
    return bool(anchor and any(q.get('block_id') == ref['block_id'] and q.get('page') == ref['page']
                               and anchor in scan_precheck.flat(q.get('quote')) for q in quotes))


def veto_decision_limit(item, verdict, quotes):
    """用于 *已校验且实际送入* 的引用。非空即改人工待核；空串也不授权把 AI 建议作终审否决。"""
    qid = item.get('id')
    if qid not in ('V3', 'V9') or verdict not in ('pass', 'fail', 'partial'):
        return ''
    checks = item.get('business_checks') or []
    if qid == 'V9':
        import v79_depth
        self_build = next((c for c in checks if c.get('id') == 'V9-self-build'), {})
        if self_build:
            cited_self = [e for e in self_build.get('evidence', []) if _cited(e, quotes)]
            if verdict == 'fail' and self_build.get('status') == 'fail' and cited_self:
                return ''
            if verdict == 'pass' and self_build.get('status') != 'pass':
                return '本轮要求村民自建；尚无可确认的指定承接主体安排，不能建议通过。'
        core = next((c for c in checks if c.get('id') == 'V9-1'), {})
        cited = [e for e in core.get('methods', []) if _cited(e, quotes)]
        if (verdict != 'partial' and item.get('status') == core.get('status') == verdict
                and (v79_depth.statement_conflict(cited) if verdict=='fail' else
                     any(e.get('source') in v79_depth._SOURCE_LABELS and
                         (not e.get('validity_pending') or e.get('text_identity_verified')) for e in cited))):
            return ''
        return ((core.get('reason') or '尚需核实施工承接方式。') +
                ' AI 引文须支持本项目实际选用的施工方式；不通过须有具体矛盾表述。'
                '不强制要求两份独立文书；政策引述、“依法不招标”及核准表勾选不单独作为实选方式。')
    def both(c):
        cited = [e for e in c.get('evidence', []) if _cited(e, quotes)]
        return all(any(e.get('side') == side for e in cited) for side in ('approval', 'report'))
    self_build = next((c for c in checks if c.get('id') == 'V3-self-build'), None)
    if self_build:
        cited = any(_cited(e, quotes) for e in self_build.get('evidence', []))
        if verdict=='fail' and self_build['status']=='fail' and cited:
            return ''
        if verdict=='pass' and (self_build['status']!='pass' or not cited):
            return 'V3须核实本项目实际采用村民自建及指定承接主体，并引用对应原文。'
    if verdict == 'fail' and any(c.get('status') == 'fail' and both(c) for c in checks):
        return ''
    active = [c for c in checks if c.get('field')]
    if (verdict == 'pass' and item.get('status') == 'pass' and active
            and all(c.get('status') == 'supported' and both(c) for c in active)):
        return ''
    duration = next((c for c in checks if c.get('field') == 'duration'
                     and (c.get('candidate_conflict') or c.get('status') == 'needs_review')), None)
    return ((duration['reason'] + ' ' if duration else '') +
            '须核本项目同阶段批复题名、批复正文（含续页）与报告正文；同一字段的双侧原句不足，'
            '或仅有待核识别值，不能据此认定缺件、一致或否决。')
