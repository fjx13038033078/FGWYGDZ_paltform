"""四类审查统一会话，人工补录可追溯，完成命令不等于全部通过。"""
import copy,hashlib,json,re,threading,time
from decimal import Decimal
from pathlib import Path
from functools import lru_cache
_LOCK=threading.RLock()
MODES={'audit':'脚本审查','pre':'提前批评审','tpl':'模板审查','table':'表格专项'}
STATUSES={'pass','fail','partial','manual','external'}

def folder_for(root,doc,mode):
    if mode not in MODES or not re.fullmatch(r'[0-9A-Za-z-]{4,40}',doc or ''):raise ValueError('文档或审查类型无效')
    folder=Path(root)/doc
    if not (folder/'blocks.json').is_file():raise ValueError('未找到本次材料解析记录')
    return folder

def fingerprint(folder,mode=None):
    import rule_config,table_rules
    digest=hashlib.sha256()
    import legacy_veto
    digest.update(legacy_veto.VERSION.encode())
    import preaudit
    if mode=='pre':digest.update(preaudit.PRE_IMPLEMENTATION.encode())
    result_path=Path(folder)/'result.json'
    if result_path.exists():
        try:digest.update(json.dumps(json.loads(result_path.read_text(encoding='utf-8')).get('volumes',{}),ensure_ascii=False,sort_keys=True).encode())
        except (OSError,ValueError):pass
    for name in ('blocks.json','table_recovery.json','scan_review.json')+(('approval_ocr.json',) if mode=='pre' else ()):
        p=folder/name
        if p.exists():digest.update(p.read_bytes())
    digest.update(json.dumps([rule_config.load(),table_rules.load()],sort_keys=True,ensure_ascii=False).encode())
    p=Path(__file__).with_name('rules')/'templates'/'shanxi_2024.json'
    if p.exists():digest.update(p.read_bytes())
    return digest.hexdigest()

def table_input_stamp(folder, pre_stamp=None):
    """Strict P5 input receipt without changing the validity rules for other human decisions."""
    digest = hashlib.sha256((pre_stamp or fingerprint(folder, 'pre')).encode())
    result = folder / 'result.json'
    if result.is_file():
        digest.update(result.read_bytes())  # report versions, TOC and stage/page boundaries
    source = folder / 'source.pdf'
    if source.is_file():
        s = source.stat()
        digest.update(str((s.st_size, s.st_mtime_ns, s.st_ctime_ns)).encode())
    return digest.hexdigest()

def _read(path):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}

def _save(path,data):
    temp=path.with_suffix('.tmp');temp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8');temp.replace(path)

@lru_cache(maxsize=96)
def _archived_receipts(path, stat_key):
    # 扫描文字核验会将旧缓存移入 review_history。只带回结构化回执，绝不把旧响应当当前意见。
    import pre_decision
    raw=_read(path)
    return {qid:[*entry.get('history',[]),pre_decision.receipt(entry)]
            for qid,entry in raw.get('items',raw).items() if isinstance(entry,dict)}

def _pre_store(folder,store):
    """The old desk mirrored every write into the classic file (but not vice versa).
    Import both without changing either on a read. Unversioned evidence must be rechecked."""
    if store.get('record_schema')==2:return store
    store=copy.deepcopy(store)
    records=store.setdefault('records',{})
    for rid,classic in _read(folder/'pre_original_adjust.json').items():
        old=records.get(rid)
        if old and any(old.get(k)!=classic.get(k) for k in ('status','reason','score','reviewer')):
            store.setdefault('history',[]).append({'item_id':rid,**old})
        records[rid]={**(old or {}),**classic}
    store.update(record_schema=2)
    store.setdefault('messages',[]);store.setdefault('revision',0)
    return store

def _pre_program(doc,folder,item_ids=None):
    import preaudit,preaudit_ai,audit_ai,rule_config,pre_decision
    if item_ids is None:
        data=preaudit.run(doc)
    else:
        import legacy_veto
        data=legacy_veto.run(doc,item_ids=item_ids)
    config=rule_config.load()
    raw_ai=_read(folder/'pre_ai.json')
    ai=raw_ai.get('items',raw_ai)
    settings=audit_ai.ai_settings()
    active_ai={}
    original, input_stamp = pre_decision.inputs(folder)
    archived={}
    for path in sorted(folder.glob('review_history/*/pre_ai.json')):
        stat=path.stat()
        for rid,receipts in _archived_receipts(path,(stat.st_ino,stat.st_size,stat.st_mtime_ns)).items():
            archived.setdefault(rid,[]).extend(receipts)
    for i in data['items']:
        rid=i['id']
        # Bind the decision to this rule and its actual pre-AI evidence, not OCR progress
        # timestamps or the results of unrelated rules.
        i['basis_stamp']=pre_decision.basis(i, config['rules'].get(rid) or {}, preaudit.PRE_IMPLEMENTATION, original)
        i['script_reason']=i['reason'];i['script_segs']=copy.deepcopy(i.get('segs'))
        i['explicit_human_check']=bool(i.get('need_human'))
        entry=ai.get(rid)
        i['decision_trail']=pre_decision.trail(i)
        if pre_decision.matches(entry,preaudit_ai.pre_fingerprint(rid),i['basis_stamp'],input_stamp,i,settings):
            active_ai[rid]={**entry,'history':[*archived.get(rid,[]),*entry.get('history',[])]}
        elif isinstance(entry,dict) or rid in archived:
            if isinstance(entry,dict):
                labels={'rule_fingerprint':'规则或模型配置','basis_stamp':'本项程序依据','input_stamp':'解析证据内容或版本指纹','scan_evidence_stamp':'扫描核验记录'}
                expected={'rule_fingerprint':preaudit_ai.pre_fingerprint(rid),'basis_stamp':i['basis_stamp'],
                          'input_stamp':input_stamp,'scan_evidence_stamp':i.get('scan_evidence_stamp')}
                changes=[label for key,label in labels.items() if entry.get(key)!=expected[key]]
                i['previous_ai']={k:v for k,v in entry.items() if k!='history'}
                i['previous_ai'].update(stale=True,stale_reason='、'.join(changes or ['复核协议'])+'有更新；以下保留上次意见，未用于本轮判定。')
            i['decision_trail']['history']=[*archived.get(rid,[]),*
                ([*entry.get('history',[]),pre_decision.receipt(entry)] if isinstance(entry,dict) else [])]
            i['decision_trail']['adoption']={'state':'stale','reason':'旧意见不适用于当前材料、规则或模型；未用于本轮。'}
    preaudit.apply_ai(data,active_ai)
    return data

_NEEDS_POINT_REVIEW = {'manual','external','needs_review','insufficient','unknown','pending','partial'}


def _verification_points(item, store):
    """Return stable, evidence-bound records independently of the item decision."""
    import pre_decision
    scoring = item['id'] in ('S12','S13','S14')
    if not item['id'].startswith('V') and not scoring:
        return []
    rows = (item.get('sub_results') or []) if scoring else (item.get('business_checks') or item.get('program_checks') or item.get('detail') or [])
    if scoring and not rows:
        return []
    if not rows:
        rows = [{'id':'overall', 'name':'本项规则', 'status':item['status'],
                 'reason':item.get('script_reason') or item.get('reason')}]
    saved = store.get('point_records', {}).get(item['id'], {})
    points = []
    used = set()
    for index, row in enumerate(rows):
        if row.get('required') is False or row.get('affects_decision') is False:
            continue
        title = row.get('title') or row.get('label') or row.get('name', '').split('：', 1)[0] or f'核查点 {index + 1}'
        key = str(row.get('id') or f'check-{index + 1}')
        if key in used:
            key += f'-{index + 1}'
        used.add(key)
        stamp = pre_decision.stamp([item.get('basis_stamp'), key, row])
        record = saved.get(key)
        status = row.get('status') or ('pass' if row.get('ok') is True else 'fail' if row.get('ok') is False else 'manual')
        required = row.get('earned') is None and status!='not_applicable' if scoring else status in _NEEDS_POINT_REVIEW
        reviewable = scoring and row.get('provisional_score') and status!='not_applicable'
        active = record if record and record.get('basis_stamp')==stamp else None
        if not required and not active and not reviewable:
            continue
        points.append(dict(id=key, row_index=index, title=title, reason=row.get('reason') or row.get('name',''), basis_stamp=stamp,
                           required=required, external=item['id']=='V4' or status=='external', record=active,
                           max_points=row.get('max_points') if scoring else None,
                           previous_record=record if record and record.get('basis_stamp')!=stamp else None))
    return points


def _apply_scoring_points(item, points):
    records = {p['row_index']:p['record'] for p in points
               if (p.get('record') or {}).get('status') in ('pass','fail')}
    if not records or item['id'] not in ('S12','S13','S14'):
        return
    rows = item['sub_results']
    for index, record in records.items():
        row = rows[index]
        earned = row['max_points'] if record['status']=='pass' else 0
        rows[index] = dict(row,earned=earned,status=record['status'],need_human=False,human_review=record)
    known = sum((Decimal(str(r['earned'] or 0)) for r in rows),Decimal(0))
    waiting = sum((Decimal(str(r['max_points'])) for r in rows if r['earned'] is None),Decimal(0))
    item.update(score=None if waiting else float(known), known_score=float(known), pending_points=float(waiting),
                score_pending=bool(waiting),need_human=bool(waiting),requires_manual=bool(waiting),
                status='manual' if waiting else 'pass' if known==Decimal(str(item['points'])) else 'partial' if known else 'fail')
    item['reason'] = (f'人工分项已确认{len(records)}项，暂计{known:g}分，另有{waiting:g}分待定。' if waiting else
                      f'按程序结果与已保存的人工分项结论汇总，得分{known:g}／{item["points"]:g}。')


def _apply_saved(data,store,current,table_stamp=None):
    import preaudit,preaudit_ai
    active={};stale=[]
    for i in data['items']:
        stamp=i.setdefault('basis_stamp',current)
        i['verification_points'] = _verification_points(i, store)
        points = i['verification_points']
        required = [p for p in points if p['required']]
        outstanding = sum((p.get('record') or {}).get('status') not in ('pass','fail') for p in required)
        i['point_review_summary'] = dict(total=len(required), pending=outstanding, resolved=len(required)-outstanding)
        _apply_scoring_points(i, points)
        for original, field in ((i.get('business_checks'), 'reviewed_business_checks'),
                                (i.get('program_checks') or i.get('detail'), 'reviewed_program_checks')):
            if not original or (field=='reviewed_program_checks' and i.get('business_checks')):
                continue
            resolutions = {p['row_index']:p['record'] for p in points if p['record']}
            if resolutions:
                i[field] = [dict(row, human_review=resolutions[n]) if n in resolutions else row
                            for n,row in enumerate(original)]
        record=store.get('records',{}).get(i['id'])
        if not record:continue
        # P5 shares this store, but its table reviewer saw the full rows, not just the
        # excerpts used by the script. Never replay it against changed rows or rules.
        table_record = record.get('source') == '表格专项人工终审'
        rule_ok = (not record.get('rule_fingerprint') and not table_record
                   or record.get('rule_fingerprint') == preaudit_ai.pre_fingerprint(i['id']))
        table_ok = not table_record or bool(table_stamp and record.get('table_input_stamp') == table_stamp)
        if stamp and record.get('basis_stamp') == stamp and rule_ok and table_ok and not record.get('point_review_changed'):
            active[i['id']]=record
            continue
        stale.append(i['id'])
        i['previous_review']={k:v for k,v in record.items() if k not in ('basis_stamp','rule_fingerprint')}
        if i['id'] in ('S12','S13','S14') and i.get('score') is not None:
            continue
        i['initial_status']=i['status']
        i.update(status='external' if i['status']=='external' else 'manual',requires_manual=True,need_human=True,manual_record=None,
                 reason=('分项核验已更新，请重新确认本项总评。' if record.get('point_review_changed') else
                         '依据已变更或旧记录未绑定证据，请重新核验。')+'当前程序依据：'+i['reason'])
        if (i.get('cat') or i.get('category'))=='打分':
            i.update(score=None,score_pending=True,known_score=0,pending_points=i['points'])
        preaudit.sync_concl(i)
    # Also rebuild the summary when an old decision is withheld.
    preaudit.apply_adjust(data,active)
    for i in data['items']:
        if i.get('decision_trail') is not None and i['id'] in active:
            record=active[i['id']]
            final = record.get('status') in ('pass','fail','partial') and not (
                (i.get('cat') or i.get('category'))=='否决' and record.get('status')=='partial')
            if record.get('initial_status')=='external' and not record.get('external_reference'):
                final=False
            i['decision_trail']['human']={k:record.get(k) for k in ('ts','reviewer','status','score','model_attempt_id')}
            i['decision_trail']['human']['final']=final
    return stale

def classic_result(doc,root):
    import preaudit
    folder=folder_for(root,doc,'pre')
    data=_pre_program(doc,folder)
    with _LOCK:store=_pre_store(folder,_read(folder/'review_sessions.json').get('pre',{}))
    table_stamp = table_input_stamp(folder) if any(
        r.get('source') == '表格专项人工终审' for r in store.get('records', {}).values()) else None
    _apply_saved(data,store,None,table_stamp)
    data['veto_conclusion']=preaudit.veto_conclusion(data)
    data['summary']['veto_high_risk']=len(data['veto_conclusion']['high_risk_ids'])
    data['volumes']=_read(folder/'result.json').get('volumes') or {}
    import veto_sections
    import budget_nine
    budget_nine.display(data)
    import rule_config
    data['rule_version'] = rule_config.load().get('rule_version')
    veto_sections.attach(data)
    return data


def table_score_summary(doc, root):
    import budget_nine
    from table_review import SCRIPT_TO_STANDARD
    folder=folder_for(root,doc,'pre')
    data=_pre_program(doc,folder,set(SCRIPT_TO_STANDARD.values()))
    with _LOCK:
        store=_pre_store(folder,_read(folder/'review_sessions.json').get('pre',{}))
    stamp=table_input_stamp(folder) if any(
        r.get('source')=='表格专项人工终审' for r in store.get('records',{}).values()) else None
    _apply_saved(data,store,None,stamp)
    budget_nine.display(data)
    fields=('id','display_id','title','status','score','points','reason','evidence','human_review_record')
    part_fields=('label','status','earned','max_points','reason','evidence','provisional_score','human_review')
    rows=[]
    differences=[]
    for item in data['items']:
        row={key:item[key] for key in fields if key in item}
        row['sub_results']=[{key:p[key] for key in part_fields if key in p} for p in item.get('sub_results',[])]
        differences.extend(dict(pair,score_items=[item.get('display_id') or item['id']],score_point=part.get('label'))
                           for part in item.get('sub_results',[]) for pair in part.get('table_comparisons',[])
                           if pair['status']=='fail')
        rows.append(row)
    return {'doc':doc,'score_items':rows,'confirmed_differences':differences}

def _shared(doc,root):
    import table_review,global_review
    report=table_review.run(doc,root);reviews=table_review.cached_ai_reviews(report,root)
    for r in reviews:
        if r.get('target',{}).get('type')=='review_item':
            subject=next((s for s in report['specialized_items'] if s['id']==r['target']['id']),None)
            if subject:table_review.attach_subject_ai(subject,r)
    final=global_review.load(report,reviews,root)
    for s in report['specialized_items']:global_review.attach(s,final)
    report['validated_ai_reviews']=reviews
    return report

def _base(doc,mode,root):
    import rule_config,audit,table_review
    folder=folder_for(root,doc,mode)
    meta=_read(folder/'result.json').get('meta',{})
    version=rule_config.load().get('rule_version')
    if mode=='pre':
        data=_pre_program(doc,folder)
        import budget_nine
        budget_nine.display(data)
        items=[]
        for i in data['items']:
            items.append({'id':i['id'],'title':i['title'],'status':i['status'],'reason':i['reason'],'evidence':i.get('evidence',[]),'requires_manual':bool(i.get('need_human')) or i['status'] in ('manual','external','unknown','insufficient'),'manual_record':i.get('human_review_record') if i.get('adjusted') else None,'score':i.get('score'),'points':i.get('points'),'score_pending':bool(i.get('score_pending')),'category':i.get('cat'),'calculations':i.get('calculation_evidence',[]),'ai':i.get('ai'),'business_checks':i.get('business_checks',[]),'sub_results':i.get('sub_results',[]),'risk_tier':i.get('risk_tier'),'benchmark_alerts':i.get('benchmark_alerts',[]),'segs':i.get('segs'),'program_checks':i.get('detail',[]),'format_findings':i.get('format_findings',[])})
            items[-1].update({k:i[k] for k in ('script_reason','script_segs','explicit_human_check','basis_stamp','decision_trail')})
            items[-1]['display_id'] = i.get('display_id',i['id'])
            if i['id']=='V3':
                items[-1].update(cross_stage_checks=i.get('cross_stage_checks',[]),
                                 same_stage_checks=i.get('same_stage_checks',[]),
                                 source_bindings=i.get('source_bindings',{}),review_sequence=i.get('review_sequence',[]))
            if i['id']=='V10':
                items[-1].update(income_review=i.get('income_review'), public_post_profile=i.get('public_post_profile'))
            if i['id']=='V6':
                items[-1].update(funding_destinations=i.get('funding_destinations',[]), funding_summary=i.get('funding_summary',{}),
                                 construction_scope=i.get('construction_scope',[]))
            if i['id']=='V7':
                items[-1].update(construction_costs=i.get('construction_costs',[]))
            if i['id']=='V8':
                items[-1].update(amount_inputs=i.get('amount_inputs',{}), amount_alternatives=i.get('amount_alternatives',{}))
            if 'pending_points' in i:items[-1].update(known_score=i.get('known_score',0),pending_points=i['pending_points'])
    elif mode=='tpl':
        import template_check
        data=template_check.check(str(folder));version='模板 '+str(data['template'].get('version'))
        items=[]
        for i in data['nodes']:
            status={'ok':'pass','skip':'manual','warn':'manual','miss':'manual'}.get(i['status'],'manual')
            items.append({'id':i['id'],'title':i.get('title',''),'status':status,'reason':i.get('reason') or ('已定位对应内容' if status=='pass' else '未在当前解析范围确认，需核对原页或补材料'),'evidence':[{'page':i.get('page'),'quote':i.get('matched') or ''}] if i.get('page') else [],'requires_manual':status!='pass','manual_record':None,'source_status':i['status']})
    else:
        shared=_shared(doc,root)
        if mode=='table':
            items=[]
            for s in shared['specialized_items']:
                g=s.get('global_ai');checks=g.get('checks',[]) if g else []
                status='fail' if any(c['status']=='fail' for c in checks) else 'pass' if checks and all(c['status'] in ('pass','not_applicable') for c in checks) else 'manual'
                final=shared.get('final_reviews',{}).get(s['id'])
                if final:status=final['status']
                items.append({'id':s['id'],'title':s['title'],'status':status,'reason':final['reason'] if final else '；'.join(c['id']+'：'+c['reason'] for c in checks) if checks else s['reason'],'evidence':[e for c in checks for e in c.get('evidence',[])] or s['evidence'],'requires_manual':status!='pass','manual_record':final,'score':final.get('score') if final else None,'points':rule_config.rule(s['id']).get('points',0),'score_pending':not final or final.get('score') is None,'calculations':s['calculations'],'business_checks':s['business_checks'],'findings':s.get('findings',[])})
        else:
            blocks=audit.load_blocks(doc,root)
            if isinstance(blocks,dict):blocks=blocks['blocks']
            import audit_ai
            settings=audit_ai.ai_settings();ai_cache=_read(folder/'audit_ai.json').get('items',{})
            items=[]
            for i in audit.run_all(blocks):
                standard=table_review.SCRIPT_TO_STANDARD.get(i['qid']);subject=next((s for s in shared['specialized_items'] if s['id']==standard),None)
                status=i['status'] if i['status'] in STATUSES else 'manual'
                reason=i.get('detail','')
                q=next((q for q in audit.QS if q['qid']==i['qid']),None)
                ai=ai_cache.get(i['qid'])
                if ai and (ai.get('requested_model')!=settings['model'] or ai.get('provider')!=settings['provider'] or ai.get('evidence_protocol')!=audit_ai.EVIDENCE_PROTOCOL or ai.get('rule_fingerprint')!=audit_ai.audit_fingerprint(q)):ai=None
                if ai:reason+='。AI复核意见：'+str(ai.get('reason',''))
                if subject and subject.get('global_ai'):reason+='。全局AI：'+subject['global_ai']['status']
                final=shared.get('final_reviews',{}).get(standard) if standard else None
                if final:status=final['status'];reason+='。人工核验：'+final['reason']
                findings=subject.get('findings',[]) if subject else [f for f in shared.get('findings',[]) if f.get('code') in ('WAGE_GT_COST','QUANTITY_PRICE','CROSS_ITEM_DIFFER','UNIT_UNKNOWN')] if i['qid']=='V6' else []
                items.append({'id':i['qid'],'title':i['title'],'status':status,'reason':reason,'evidence':i.get('evidence',[]),'requires_manual':bool(i.get('need_ai')) or status!='pass','manual_record':final,'shared_standard_id':standard,'keyword_checks':i.get('kw',[]),'findings':findings,'business_checks':subject.get('business_checks',[]) if subject else [],'calculations':subject.get('calculations',[]) if subject else [],'ai':ai})
    return {'ok':True,'doc':doc,'mode':mode,'mode_title':MODES[mode],'material':meta.get('file_name') or doc,'rule_version':version,'items':items,**({'summary':data.get('summary',{})} if mode=='pre' else {})}

def summarize(items,mode):
    pending=[i['id'] for i in items if i['status'] not in ('pass','fail','partial') or i.get('score_pending') or (i.get('requires_manual') and not i.get('manual_record'))]
    failed=[i['id'] for i in items if i['status']=='fail' and i.get('manual_record')]
    status='fail' if failed else 'pass' if items and not pending and all(i['status']=='pass' for i in items) else 'partial' if items and not pending else 'pending'
    return {'status':status,'text':'存在已确认不符合项' if status=='fail' else '本类审查项目已全部确认通过' if status=='pass' else '已完成核验，存在部分符合项目' if status=='partial' else '仍有待核事项，本次输出为带待核清单的审查报告','pending_ids':pending,'failed_ids':failed,'scope':'仅对应所选审查类型，不代替其他审查、行政审批或材料真实性核验'}

def completion_check(items):
    missing=[]
    for item in items:
        record=item.get('manual_record') or {};needs=[]
        if item['status'] in ('manual','external','insufficient','unknown','pending'):needs.append('尚未保存明确的核验结论')
        if item.get('requires_manual') and not record:needs.append('尚未保存人工核验记录及理由')
        if item.get('requires_manual') and record and item['status']=='partial':
            needs.extend(item.get('manual_reasons') or ['部分条件尚待核验'])
        if record and not str(record.get('reason') or '').strip():needs.append('未填写核验事实、测算或证据理由')
        initial=record.get('initial_status') or item.get('initial_status')
        if (initial=='external' or item['status']=='external') and not str(record.get('external_reference') or '').strip():needs.append('未填写外部核验的文件名、文号或查询记录')
        if item.get('score_pending'):needs.append('人工确认分数尚未填写')
        points_pending = (item.get('point_review_summary') or {}).get('pending', 0)
        if points_pending and any(p.get('record') for p in item.get('verification_points', [])):
            needs.append(f'还有 {points_pending} 个待核分项')
        if needs:missing.append({'id':item['id'],'title':item['title'],'missing':needs})
    return {'complete':not missing,'missing':missing}

def get(doc,mode,root):
    folder=folder_for(root,doc,mode);current=fingerprint(folder,mode)
    result=_base(doc,mode,root)
    with _LOCK:store=_read(folder/'review_sessions.json').get(mode,{})
    valid=store.get('fingerprint')==current
    stale=[]
    if mode=='pre':
        store=_pre_store(folder,store)
        table_stamp = table_input_stamp(folder, current) if any(
            r.get('source') == '表格专项人工终审' for r in store.get('records', {}).values()) else None
        stale=_apply_saved(result,store,current,table_stamp)
    records=store.get('records',{}) if valid and mode!='pre' else {}
    for item in result['items']:
        record=records.get(item['id'])
        if record:
            item['initial_status']=record.get('initial_status',item['status']);item['status']=record['status'];item['manual_record']=record;item['requires_manual']=record['status'] not in ('pass','fail');item['reason']+='。人工核验：'+record['reason']
            if record.get('score') is not None:item['score']=record['score'];item['score_pending']=False
    import remediation
    if mode!='pre':
        remediation.decorate(result)
        result['conclusion']=summarize(result['items'],mode)
    else:
        import pre_presentation
        for item in result['items']:pre_presentation.apply(item)
        import veto_sections
        veto_sections.attach(result)
        import rule_config
        veto=result['veto_conclusion']=pre_presentation.veto_overview(result['items'],rule_config.ordered_rule_ids(category='否决',only_enabled=True))
        result.setdefault('summary',{})['manual_required']=sum(i['requires_manual'] for i in result['items'])
        result['summary']['veto_high_risk']=len(veto['high_risk_ids'])
        result['completion_check']=completion_check(result['items'])
        missing=result['completion_check']['missing']
        for ids, issue in ((veto['missing_ids'],'未生成该否决项'),(veto['duplicate_ids'],'该否决项有重复结果')):
            missing.extend({'id':rid,'title':'否决项覆盖异常','coverage_issue':True,
                            'missing':[issue+'，请核对规则并重新评审']} for rid in ids)
        result['completion_check']['complete']=not missing
        result['conclusion']=pre_presentation.overview(result['items'], veto['pending_ids']+[m['id'] for m in missing],
                                                       veto['confirmed_veto_ids'])
        if not veto['coverage_complete']:result['conclusion']['text']+='；否决项覆盖不完整，请核对规则并重新评审'
    result['completion_requested']=bool(valid and any(m.get('text')=='已完成' for m in store.get('messages',[])))
    result['revision']=store.get('revision',0) if valid or mode=='pre' else 0
    result['messages']=store.get('messages',[]) if valid or mode=='pre' else []
    if not result['messages']:result['messages']=[{'role':'assistant','text':'已生成'+MODES[mode]+'结果，请逐项查看原文，并补充待核事项。'}]
    result['stale_records']=bool(stale) if mode=='pre' else bool(store) and not valid
    result['fingerprint']=current
    import table_review
    return json.loads(table_review.safe_text(json.dumps(result,ensure_ascii=False)))

def update(body,root,reviewer,*,table_evidence=None):
    doc=body.get('doc');mode=body.get('mode');folder=folder_for(root,doc,mode)
    if mode!='pre':raise ValueError('人工与外部核验统一在提前批评审填写；其他入口仅查看结果和导出')
    session=get(doc,mode,root)
    with _LOCK:
        path=folder/'review_sessions.json';all_store=_read(path);store=all_store.get(mode,{})
        store=_pre_store(folder,store)
        store['fingerprint']=session['fingerprint']
        action=body.get('action')
        if action=='verify_point':
            item = next((i for i in session['items'] if i['id']==body.get('item_id')), None)
            point = next((p for p in (item or {}).get('verification_points',[]) if p['id']==body.get('point_id')), None)
            if not point or point['basis_stamp']!=body.get('basis_stamp'):
                raise ValueError('核查分项或依据已更新，请刷新后保存')
            status, reason, reference = body.get('status'), body.get('reason'), body.get('external_reference','')
            if status not in ('pass','fail','manual') or not isinstance(reason,str) or not reason.strip() or len(reason)>10000:
                raise ValueError('请选择分项结论并填写实际核验理由')
            if not isinstance(reference,str) or len(reference)>2000 or (point['external'] and status!='manual' and not reference.strip()):
                raise ValueError('请填写有效的外部查询来源、文号或记录')
            records = store.setdefault('point_records', {}).setdefault(item['id'], {})
            old = records.get(point['id'])
            if old:
                store.setdefault('point_history',[]).append(dict(item_id=item['id'],point_id=point['id'],**old))
            records[point['id']] = dict(status=status,reason=reason.strip(),external_reference=reference.strip(),
                                        reviewer=reviewer,ts=time.strftime('%Y-%m-%d %H:%M:%S'),basis_stamp=point['basis_stamp'])
            overall = store['records'].get(item['id'])
            changed = any((old or {}).get(k) != records[point['id']][k]
                          for k in ('status','reason','external_reference'))
            if overall and changed:
                overall['point_review_changed'] = True
        elif action=='verify':
            item=next((i for i in session['items'] if i['id']==body.get('item_id')),None)
            if not item:raise ValueError('审查项不存在')
            if body.get('basis_stamp') and body['basis_stamp']!=item['basis_stamp']:
                raise ValueError('本项依据已更新，请刷新后重新核验')
            if body.get('status') not in STATUSES:raise ValueError('核验状态无效')
            reason=body.get('reason')
            if not isinstance(reason,str) or not reason.strip() or len(reason)>10000:raise ValueError('请填写有效核验理由')
            reference=body.get('external_reference','')
            if not isinstance(reference,str) or len(reference)>2000:raise ValueError('佐证来源无效')
            record={'status':body['status'],'reason':reason.strip(),'external_reference':reference.strip(),'reviewer':reviewer,'ts':time.strftime('%Y-%m-%d %H:%M:%S'),'initial_status':item.get('initial_status',item['status']),'basis_stamp':item['basis_stamp']}
            trail=item.get('decision_trail') or {}
            record['model_attempt_id']=(trail.get('model') or {}).get('attempt_id')
            if 'model_attempt_id' in body and body['model_attempt_id']!=record['model_attempt_id']:
                raise ValueError('本项 AI 意见已刷新，请查看新的复核记录后再保存。')
            # 人工确认绑定当时所见的意见；随后重新运行模型不会改写这份人工记录。
            record['program_snapshot']=trail.get('program')
            record['ai_disposition']=(trail.get('adoption') or {}).get('state')
            if (item.get('category')=='打分' or item['id'].startswith('S')):
                score=body.get('score')
                if record['status'] in ('pass','fail','partial') and score is None:
                    raise ValueError('请填写人工确认分数，或选择尚未核完')
                if score is not None and (not isinstance(score,(int,float)) or isinstance(score,bool) or not 0<=score<=item['points']):
                    raise ValueError('人工分数无效')
                if record['status'] in ('pass','fail','partial'):record['score']=score
            if table_evidence is not None:
                # Only table_review.finalize supplies this server-side keyword, never JSON input.
                import preaudit_ai
                if table_evidence['table_input_stamp'] != table_input_stamp(folder):
                    raise ValueError('材料或表格规则已更新，请刷新后重新核验')
                record.update(table_evidence, source='表格专项人工终审', rule_fingerprint=preaudit_ai.pre_fingerprint(item['id']))
            previous=store['records'].get(item['id'])
            if previous:store.setdefault('history',[]).append({'item_id':item['id'],**previous})
            store['records'][item['id']]=record
            store['messages'].append({'role':'user','text':'已保存 '+item['id']+' 的人工核验：'+reason.strip(),'ts':record['ts']})
        elif action=='complete':
            message=body.get('message','已完成')
            if message.strip()!='已完成':raise ValueError('请逐项填写核验卡片，再输入“已完成”汇总；不会根据自由文本自动更改结论')
            store['messages'].append({'role':'user','text':'已完成','ts':time.strftime('%Y-%m-%d %H:%M:%S')})
        else:raise ValueError('不支持的操作')
        store['revision']=store.get('revision',0)+1;all_store[mode]=store;_save(path,all_store)
    if table_evidence is not None and action=='verify':
        return record  # committed P5 receipt from inside the transaction, not a later reviewer's write
    result=get(doc,mode,root)
    if action=='complete':
        response=result['conclusion']['text']+'；待核 '+str(len(result['conclusion']['pending_ids']))+' 项。可导出当前Word说明和Excel台账。'
        with _LOCK:
            all_store=_read(path);all_store[mode]['messages'].append({'role':'assistant','text':response});_save(path,all_store)
        result=get(doc,mode,root)
    return result
