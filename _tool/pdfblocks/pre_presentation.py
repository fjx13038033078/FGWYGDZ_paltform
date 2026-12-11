"""提前批当前意见与核验工作清单，不修改原版规则判定。"""
import copy
from collections import Counter

def is_veto(item):
    category = item.get('category') or item.get('cat')
    return category == '否决' if category else item['id'].startswith('V')

def apply(item):
    item.setdefault('script_reason',item.get('reason',''))
    item.setdefault('script_segs',copy.deepcopy(item.get('segs')))
    ai=item.get('ai') or {};record=item.get('manual_record') or {}
    disposition=(item.get('decision_trail') or {}).get('adoption') or {}
    advisory=bool(disposition.get('state')=='withheld' or ai.get('advisory') and (item['status']=='pass' or str(item.get('id','')).startswith('V')))
    conflict=bool(not advisory and ai and (ai.get('status') in ('pass','fail','partial') and ai['status']!=item['status'] or ai.get('verdict') in ('pass','fail','partial') and ai['verdict']!=item['status']))
    valid_ai=bool(ai.get('reason') and ai.get('evidence') and not conflict and ai.get('evidence_valid') is not False and not ai.get('invalid_quotes') and not ai.get('manual_review_required') and not ai.get('review_issue') and ai.get('status') in ('pass','fail','partial') and ai.get('status')==item['status'])
    item['reason_source']='程序审查'
    item['reason']=item['script_reason']
    if valid_ai and disposition.get('state')!='withheld':
        item['ai_reason']=ai['reason'];item['current_evidence']=ai['evidence']
        existing=item.setdefault('evidence',[])
        for evidence in ai['evidence']:
            if not any(e.get('page')==evidence.get('page') and e.get('quote')==evidence.get('quote') for e in existing):existing.append(copy.deepcopy(evidence))
        if disposition.get('state')=='adopted':
            item['reason']=ai['reason'];item['reason_source']='AI子项建议（已校验采纳）'
    if record.get('reason') and record.get('status') in ('pass','fail','partial'):
        item['reason']=record['reason'];item['reason_source']='人工核验'
    reasons=[]
    resolved=bool(record.get('status')==item['status'] and item['status'] in ('pass','fail','partial') and str(record.get('reason') or '').strip())
    if is_veto(item) and item['status']=='partial':
        resolved=False
    if resolved and record.get('initial_status')=='external' and not str(record.get('external_reference') or '').strip():
        resolved=False;reasons.append('外部核验尚未填写文件或查询来源')
    if not resolved:
        if is_veto(item) and item['status']=='fail':
            reasons.append('初判不通过，须保存人工核验理由后才能确认否决')
        if item.get('previous_review'):
            reasons.append('原人工记录已留存；证据已变更或旧记录无证据版本，须重新核验')
        if item.get('score_pending'):
            reasons.append('分数尚未确认')
        if conflict:reasons.append('AI意见与当前审查结论存在冲突，需要核对证据与口径')
        if item['status']=='partial':reasons.append('部分条件尚未确认，需要核对未满足或缺证要素')
        if item['status']=='external':reasons.append('需要项目库、文书效力或其他外部查询依据')
        elif item['status'] in ('manual','insufficient','unknown','pending'):reasons.append('当前证据或业务口径不足以形成确定结论')
        if ai and not advisory and (ai.get('manual_review_required') or ai.get('invalid_quotes') or ai.get('review_issue') or ai.get('status') in ('manual','insufficient')):
            reasons.append(ai.get('review_issue') or 'AI复核存在疑点或引用尚未验证')
        if item.get('explicit_human_check',item.get('need_human')):
            reasons.append('原版要求核验盖章、承诺或文书有效性')
    item['requires_manual']=bool(reasons)
    item['manual_reasons']=list(dict.fromkeys(reasons))
    item['manual_resolved']=resolved
    item['review_outcome']='待核验' if reasons else '不通过' if item['status']=='fail' else '部分符合' if item['status']=='partial' else '通过'
    if ai and (not valid_ai or disposition.get('state')=='withheld') and item['reason_source']=='程序审查':
        item['reason']=item['script_reason'];item['reason_source']='程序审查（AI意见未采纳）' if advisory else '程序审查（AI意见待核）'
    if item.get('previous_review'):
        item['reason_source']='需重新核验'
        item['reason']='依据已变更或旧记录无证据版本，上次人工意见未采纳。'+item['script_reason']
    return item

def veto_overview(items, expected_ids=None):
    """从同一批已合并核验记录的项目生成否决结论，不把缺项、重复项或初判当作通过/终审。"""
    veto = [i for i in items if is_veto(i)]
    counts = Counter(i['id'] for i in veto)
    expected_ids = [f'V{n}' for n in range(1, 11)] if expected_ids is None else expected_ids
    missing = [rid for rid in expected_ids if rid not in counts]
    duplicates = [rid for rid, count in counts.items() if count > 1]
    confirmed = [i['id'] for i in veto if counts[i['id']] == 1 and i['status'] == 'fail'
                 and i.get('manual_resolved') and not i.get('requires_manual')]
    pending = list(dict.fromkeys([i['id'] for i in veto if i['id'] in duplicates or i.get('requires_manual')
                                  or (i['status'] != 'pass' and i['id'] not in confirmed)] + missing))
    status = 'fail' if confirmed else 'pending' if pending else 'pass'
    text = {'fail':'存在人工确认否决项，一票否决审查不通过',
            'pending':'一票否决审查待核，不能认定通过',
            'pass':'本轮启用的否决项均通过，不代表评分及全部项目审批通过'}[status]
    if missing: text += '；未生成：' + '、'.join(missing)
    if duplicates: text += '；编号重复：' + '、'.join(duplicates)
    return {'status':status, 'text':text, 'conclusion':text, 'coverage_complete':not (missing or duplicates),
            'missing_ids':missing, 'duplicate_ids':duplicates, 'confirmed_veto_ids':confirmed,
            'script_or_ai_fail_ids':list(dict.fromkeys(i['id'] for i in veto if (i.get('orig') or i)['status']=='fail')),
            'high_risk_ids':list(dict.fromkeys(i['id'] for i in veto if i.get('risk_tier')=='high_risk' and not i.get('manual_resolved'))),
            'failed_ids':confirmed, 'pending_ids':pending, 'scope':'仅对应本轮一票否决审查'}

def overview(items, pending_ids=(), confirmed_veto_ids=()):
    pending=list(dict.fromkeys([i['id'] for i in items if i.get('requires_manual') or i.get('score_pending')]+list(pending_ids)))
    failed=[i['id'] for i in items if i['status']=='fail' and i['id'] not in pending]
    status = ('fail' if confirmed_veto_ids else 'pending' if pending or not items else
              'fail' if failed else 'partial' if any(i['status']=='partial' for i in items) else 'pass')
    text = ('存在人工确认否决项：'+'、'.join(confirmed_veto_ids) if confirmed_veto_ids else
            '仍有'+str(len(pending))+'项需核验；已有'+str(len(failed))+'项不通过' if pending else
            '尚无审查结果，不能认定通过' if not items else
            '审查已汇总：存在'+str(len(failed))+'项不通过' if failed else
            '审查已汇总：部分符合' if status=='partial' else '本轮审查项目全部通过')
    if confirmed_veto_ids and pending:text+='；另有'+str(len(pending))+'项待核'
    return {'status':status,'text':text,
            'pending_ids':pending,'failed_ids':failed,'scope':'本轮材料审查范围内的结果'}
