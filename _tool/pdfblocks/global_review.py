"""基于已核验引用做整项AI归并，再汇总原24项；不改最终评分。"""
import hashlib,json,re,time,threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from review_storage import write_json

_LOCK=threading.RLock()
_RUNNING=set()
_POOL=ThreadPoolExecutor(max_workers=3,thread_name_prefix='pdf-semantic-review')
_ACTIVE_STATES=('已排队','已启动','归并运行中')
_AUTO_FINDINGS={
    'NARRATIVE_WILLING_CONFLICT':('S3','S4'),
    'NARRATIVE_PEOPLE_CONFLICT':('S4',),
    'NARRATIVE_LEDGER_PEOPLE':('S3','S4'),
    'PEOPLE_DIFFER':('S3','S4'),
    'MACHINE_COST':('S6',),
    'LABOR_GE_COST':('S6',),
    'WAGE_GT_COST':('S7','S8'),
}

def _read(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError):
        return {}

def _write_status(folder,state,**details):
    path=folder/'global_review_status.json'
    data={'status':state,**details}
    write_json(path,data)
    return data

def status(doc,root):
    folder=Path(root)/doc
    with _LOCK:
        state=_read(folder/'global_review_status.json')
        if state.get('status') in _ACTIVE_STATES and str(folder.resolve()) not in _RUNNING:
            return {'status':'归并中断','error':'语义复核中断，可重新运行'}
    progress=_read(folder/'semantic_progress.json') if state.get('status')=='归并运行中' and state.get('rule') else None
    return {**state,'progress':progress}

def _automatic_targets(report):
    import table_review
    targets=set()
    for finding in report.get('findings',[]):
        if any(source.get('quote') for source in finding.get('sources',[])):
            targets.update(_AUTO_FINDINGS.get(finding['code'],()))
    if report.get('evidence_graph',{}).get('department_links'):
        targets.add('S3')
    return [rid for rid in table_review.SUBJECT_TABLES if rid in targets]

def fingerprint(report,reviews):
    import legacy_veto
    data={'version':2,'veto_logic_version':legacy_veto.VERSION,'config':report['config_fingerprint'],'doc':report['doc'],'scan':report.get('scan_review'),'graph':report.get('evidence_graph'),'reviews':[(r['target'],r.get('input_fingerprint'),r.get('tokens'),r.get('completed'),r.get('failed')) for r in sorted(reviews,key=lambda x:str(x['target']))],'final':report.get('final_reviews',{})}
    return hashlib.sha256(json.dumps(data,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

def load(report,reviews,root):
    state=Path(root)/report['doc']/'global_review_status.json'
    if _read(state).get('status') in _ACTIVE_STATES and str(state.parent.resolve()) in _RUNNING:return None
    p=Path(root)/report['doc']/'global_review.json'
    if not p.exists():return None
    r=json.loads(p.read_text(encoding='utf-8'))
    return r if r.get('input_fingerprint')==fingerprint(report,reviews) else None

def consolidate(rid,step_definitions,review,report):
    import audit_ai,table_review
    sources={};lookup={}
    citations=[e for a in review.get('assessments',[]) for e in a.get('evidence',[])]+review.get('findings',[])+[e for c in review.get('business_checks',[]) for e in c.get('evidence',[])]
    graph=report.get('evidence_graph',{})
    if rid=='S3':
        citations += [s for d in graph.get('department_documents',[]) for s in d['sources'] if s.get('trusted_text',True)]
    else:
        citations += [s for d in graph.get('volume_differences',[]) for s in d.get('explanation_sources',[])+d.get('sources',[]) if s.get('trusted_text',True)]
    for e in citations:
        if not e.get('quote'):continue
        key=(e.get('table_id'),str(e.get('page')),str(e.get('row')),e['quote'])
        if key not in lookup:
            ref='e'+str(len(sources));lookup[key]=ref;sources[ref]={k:e.get(k) for k in ['table_id','page','row','quote']}
    compact_checks=[]
    for check in review.get('business_checks',[]):
        refs=[]
        for e in check.get('evidence',[]):
            key=(e.get('table_id'),str(e.get('page')),str(e.get('row')),e.get('quote'))
            if key in lookup:refs.append(lookup[key])
        compact_checks.append({'id':check['id'],'batch':check['batch'],'status':check['status'],'reason':check['reason'],'evidence_refs':refs})
    context={'rule':rid,'steps':[{'id':c['id'],'title':c['title'],'condition':c['reason']} for c in step_definitions],'batch_opinions':compact_checks,'sources':sources,'material_links':{'department_documents':graph.get('department_documents',[]) if rid=='S3' else [],'volume_differences':graph.get('volume_differences',[]) if rid in ('S6','S7','S8') else [],'unmatched_volumes':graph.get('volume_unmatched_items',[])},'coverage':report['coverage'],'scan_coverage':report.get('scan_review'),'program_facts':{k:report['summary'].get(k) for k in ['unique_people','groups','focus_people','focus_percent','narrative_people','narrative_facts','job_totals','income_scenarios']}}
    serialized=json.dumps(context,ensure_ascii=False)
    # 来源已在sources集中逐字留存，背景不再重复携带同一批原文和原行链。
    def background(value):
        if isinstance(value,dict):return {k:background(v) for k,v in value.items() if k not in ('sources','source_rows','source','evidence','quote','ledger_sources','wage_sources')}
        if isinstance(value,list):return [background(v) for v in value]
        return value
    context['program_facts']=background(context['program_facts'])
    context['material_links']=background(context['material_links'])
    serialized=json.dumps(context,ensure_ascii=False)
    if len(serialized)>85000:raise ValueError('归并输入超出本轮完整覆盖上限，未截断冒充完整')
    settings=audit_ai.ai_settings()
    prompt='你是工程评审整项归并助手。合并同一子项不同批次的证据，不做多数投票。某批没有证据不等于整份材料缺失；充分正向证据可解除其他批的缺证提示，但有冲突必须列明。只使用sources中的e编号作为证据，不补造页码或政策；扫描未覆盖不得判原文件缺材料。区分未提及、解析未覆盖、明确违规、外部核验。印章真实性、效力及造假定性保留人工，不自动打分。输出严格JSON：checks数组逐项含id、status(pass/fail/manual/insufficient/not_applicable)、reason、evidence_refs、missing_type(none/material_not_mentioned/parsing_not_covered/explicit_violation/external_check)。pass/fail/not_applicable必须有e编号原文依据；没有证据不能判定违规。只核本项给定步骤。'
    raw=audit_ai.request_ai(settings,{'model':settings['model'],'temperature':0,'max_tokens':6000,'messages':[{'role':'system','content':prompt},{'role':'user','content':serialized}]},timeout=120)
    choice=raw['choices'][0]
    if choice.get('finish_reason')=='length':raise ValueError('全局归并输出截断，未采纳')
    text=choice['message']['content'].strip();parsed=json.loads(re.sub(r'\s*```$','',re.sub(r'^```(?:json)?\s*','',text)))
    values=parsed.get('checks');out=[]
    if not isinstance(values,list):raise ValueError('归并未返回checks数组')
    for definition in step_definitions:
        found=[c for c in values if c.get('id')==definition['id']]
        if len(found)!=1:out.append({'id':definition['id'],'status':'insufficient','reason':'全局子项缺失或重复','evidence':[],'missing_type':'parsing_not_covered'});continue
        c=found[0];refs=c.get('evidence_refs') if isinstance(c.get('evidence_refs'),list) else []
        valid=[v for v in refs if isinstance(v,str) and v in sources]
        status=c.get('status');reason=str(c.get('reason') or '')
        if status not in ('pass','fail','manual','insufficient','not_applicable'):status='manual'
        if len(valid)!=len(refs) or (status in ('pass','fail','not_applicable') and not valid):status='insufficient';reason+='；归并引用未通过校验'
        if definition['id']=='S3-4a' and status=='pass':status='manual';reason+='；印章与效力仍须人工核验'
        out.append({'id':c['id'],'title':definition['title'],'status':status,'reason':reason,'evidence':[sources[v] for v in valid],'missing_type':c.get('missing_type','none')})
    states={c['status'] for c in out}
    overall='存在违规或矛盾线索，待人工定性' if 'fail' in states else '待人工或补充材料' if states&{'manual','insufficient'} else 'AI原文支持，仍需最终审核'
    return {'id':rid,'status':overall,'checks':out,'tokens':(raw.get('usage') or {}).get('total_tokens'),'model':raw.get('model'),'advisory_only':True}

def run(doc,root,complete_missing=True):
    folder=Path(root)/doc
    key=str(folder.resolve())
    with _LOCK:
        if key in _RUNNING:return status(doc,root)
        _RUNNING.add(key)
    try:
        _write_status(folder,'已启动')
        return _run_review(doc,root,complete_missing)
    except Exception as exc:
        _write_status(folder,'归并失败',error=str(exc)[:500])
        raise
    finally:
        with _LOCK:_RUNNING.discard(key)

def _run_review(doc,root,complete_missing=True,*,automatic=False):
    import audit_ai,table_review
    folder=Path(root)/doc
    report=table_review.run(doc,root);reviews=table_review.cached_ai_reviews(report,root)
    targets=_automatic_targets(report) if automatic else list(table_review.SUBJECT_TABLES)
    if not targets:
        return _write_status(folder,'无需语义复核',automatic=automatic)
    current=_read(folder/'global_review.json')
    stamp=fingerprint(report,reviews)
    if current.get('input_fingerprint')==stamp and not current.get('errors') and all(rid in current.get('rules',{}) for rid in targets):
        return _write_status(folder,'归并完成，非人工最终结论',automatic=automatic,cached=True,
                             completed_rules=len(targets))
    result={'doc':doc,'scope':'表格专项语义复核与归并，供评审参考','automatic':automatic,
            'selected_rules':targets,'rules':{},'errors':[],'created_at':time.strftime('%Y-%m-%d %H:%M:%S')}
    if current.get('input_fingerprint')==stamp:
        result['rules'].update(current.get('rules',{}))
    available=True
    try:
        settings=audit_ai.ai_settings();audit_ai.request_ai(settings,{'model':settings['model'],'messages':[{'role':'user','content':'只返回OK'}],'max_tokens':2},timeout=20)
    except Exception as exc:
        available=False;result['errors'].append({'error':'AI服务不可用：'+type(exc).__name__+': '+str(exc)[:180]})
    for rid in (targets if available else []):
        if rid in result['rules']:continue
        _write_status(folder,'归并运行中',rule=rid,automatic=automatic)
        target={'type':'review_item','id':rid}
        try:
            review=next((r for r in reviews if r.get('target')==target),None)
            if (review is None or review.get('failed')) and complete_missing:
                review=table_review.ensure_review_ai(doc,root,target,report=report)
                reviews=[r for r in reviews if r.get('target')!=target]+[review]
            if review is None or review.get('failed'):
                result['errors'].append({'rule':rid,'error':'专项AI未完成','detail':review.get('errors') if review else None})
                continue
            if review.get('batches')==0 or review.get('skipped'):
                result['errors'].append({'rule':rid,'error':'部分原文未能送审，专项覆盖不完整'})
                continue
            result['rules'][rid]=consolidate(rid,report['business_checks'][rid],review,report)
        except Exception as e:result['errors'].append({'rule':rid,'error':type(e).__name__+': '+str(e)[:250]})
    result['missing_rules']=[rid for rid in targets if rid not in result['rules']]
    result['status']='归并未完成' if result['errors'] or result['missing_rules'] else '归并完成，非人工最终结论'
    result['project_items']=[]
    try:
        import preaudit
        if Path(root).resolve()==Path(preaudit.OUT_ROOT).resolve():
            import review_session
            pre=review_session.classic_result(doc,root)
            result['project_items']=[{'id':it['id'],'title':it['title'],'script_or_human_status':it['status'],'score':it['score'],'human_confirmed':it.get('adjusted',False),'global_ai':result['rules'].get(it['id'])} for it in pre['items']]
            result['score_summary']=pre['summary'];result['score_label']='原系统暂计分或人工认定分，非本归并自动评分'
    except (OSError,KeyError,ValueError) as exc:result['errors'].append({'error':'原24项状态未取得：'+str(exc)[:150]});result['status']='归并未完成'
    result['input_fingerprint']=fingerprint(report,reviews)
    write_json(folder/'global_review.json',result,indent=2)
    _write_status(folder,result['status'],automatic=automatic,errors=result['errors'],
                  missing_rules=result['missing_rules'],completed_rules=len(targets)-len(result['missing_rules']))
    return result

def attach(subject,global_result):
    rule=(global_result or {}).get('rules',{}).get(subject['id'])
    if not rule:return
    subject['global_ai']=rule
    for c in subject.get('business_checks',[]):
        conclusion=next((x for x in rule['checks'] if x['id']==c['id']),None)
        if conclusion:
            c['status']={'pass':'全局AI原文支持','fail':'全局AI发现问题，待人工定性','manual':'全局待人工','insufficient':'全局证据不足','not_applicable':'全局AI判不适用，须核依据'}[conclusion['status']]
            c['ai_review']={'reasons':[conclusion['reason']],'evidence':conclusion['evidence'],'batches':'全局归并'}


def start(doc,root,*,automatic=False):
    folder=Path(root)/doc;key=str(folder.resolve())
    def worker():
        try:
            _write_status(folder,'已启动',automatic=automatic)
            _run_review(doc,root,automatic=automatic)
        except Exception as exc:
            _write_status(folder,'归并失败',automatic=automatic,error=str(exc)[:500])
        finally:
            with _LOCK:_RUNNING.discard(key)
    with _LOCK:
        if key in _RUNNING:return status(doc,root)
        if not (folder/'blocks.json').is_file():raise ValueError('未找到已发布的 PDF 解析结果')
        queued=_write_status(folder,'已排队',automatic=automatic)
        _RUNNING.add(key)
        try:_POOL.submit(worker)
        except Exception:
            _RUNNING.discard(key)
            return _write_status(folder,'归并失败',automatic=automatic,error='语义复核未能进入队列')
        return queued
