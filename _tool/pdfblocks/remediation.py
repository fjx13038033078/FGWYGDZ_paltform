"""把可追溯的程序事实转成整改清单，不把解析未命中编造成违规。"""
import re

# 原脚本为9否决+15检查，不能直接拿同号标准规则解释。
SCRIPT_TO_STANDARD={'V1':'V1','V2':'V2','V3':'V3','V4':'V5','V5':'V6','V6':'V7','V7':'V8','V8':'V9','V9':'V10','S1':'S1','S3':'S2','S4':'S3','S5':'S4','S6':'S5','S7':'S6','S8':'S7','S9':'S8','S10':'S9','S11':'S10','S12':'S11','S13':'S12','S14':'S13','S15':'S14'}

def _plain(value):return re.sub(r'\s+',' ',str(value or '')).strip()

def _facts(evidence):
    rows=[]
    for e in evidence:
        quote=_plain(e.get('quote') or e.get('text'))
        if quote:rows.append('p'+str(e.get('page','未核'))+'原文“'+quote[:240]+('…（完整原文见证据页）' if len(quote)>240 else '')+'”')
        if len(rows)==2:break
    return '；'.join(rows)

def _location(evidence,anchor=''):
    pages=sorted({str(e.get('page')) for e in evidence if isinstance(e,dict) and e.get('page') is not None},key=lambda p:(not p.isdigit(),int(p) if p.isdigit() else p))
    return ('已定位物理页 '+ '、'.join('p'+p for p in pages)) if pages else ('建议补充位置：'+anchor if anchor else '未定位具体原页；请在本项对应章节或附件明确列示')

def _rule(item,mode):
    if mode=='tpl':return None,{}
    import rule_config
    standard=SCRIPT_TO_STANDARD.get(item['id']) if mode=='audit' else item['id']
    if mode=='audit' and not standard:
        import audit
        q=next((q for q in audit.QS if q['qid']==item['id']),{})
        return None,{'description':q.get('logic') or item.get('title'),'extract_fields':q.get('logic') or item.get('title')}
    cfg=dict(rule_config.rule(standard)) if standard else {}
    if standard and standard not in ('S3','S4','S6','S7','S8'):
        import legacy_veto
        original=next((r for r in legacy_veto.items() if r['id']==standard),None)
        if original:
            cfg['description']=legacy_veto.RULE_HINT.get(standard) or legacy_veto.ADVICE.get(standard) or original['title']
    return standard,cfg

def decorate(session):
    for item in session.get('items',[]):
        if 'original_reason' not in item:item['original_reason']=item.get('reason','')
        standard,cfg=_rule(item,session['mode'])
        item['standard_rule_id']=standard
        refs=[e for e in item.get('evidence',[]) if isinstance(e,dict)]
        description=_plain(cfg.get('description')) or item.get('title','')
        anchor=_plain(cfg.get('anchors'))
        field_requirement=_plain(cfg.get('extract_fields'))
        rows=[]
        def add(requirement,observed,kind,action,evidence=None,verification=None):
            selected=refs if evidence is None else evidence
            rows.append({'requirement':requirement,'observed':observed,'issue_type':kind,'location':_location(selected,anchor),'evidence':selected,'action':action,'verification':verification or '修订后重新解析并复算；需人工或外部核验的材料应记录文号、出具机关、日期和核验结果。'})
        # 已保存人工结论是最终补录事实，不能再用原缺证提示覆盖它。
        manual=item.get('manual_record')
        if manual and manual.get('reason'):
            add(description,'人工核验：'+manual['reason'],'人工已确认' if item['status'] in ('pass','fail','partial') else '人工仍待核',
                '按已确认的不符合内容修订并提交对应佐证。' if item['status']=='fail' else '保留本次核验依据及原材料版本；材料或规则变化时重新核验。',verification='核验人 '+str(manual.get('reviewer','未记录'))+'；核验时间 '+str(manual.get('ts','未记录'))+'；外部来源 '+str(manual.get('external_reference','未记录')))
        else:
            for check in item.get('program_checks',[]):
                observed=_plain(check.get('name'))
                if not observed:continue
                evidence=[e for e in refs if check.get('page') is not None and e.get('page')==check.get('page')]
                if check.get('quote'):evidence=[{'page':check.get('page'),'quote':check['quote']}]
                positive=check.get('ok') is True
                missing=any(w in observed for w in ('未取到','未检出','缺少','未核','无法','未明确'))
                kind='程序已核实' if positive else '取数未确认' if missing else '程序条件不满足'
                add(description,observed+('。取证摘要：'+_facts(evidence) if _facts(evidence) else ''),kind,
                    '本条程序判据已满足，保留所列取值、口径和原文依据；不要求无依据修改。' if positive else '明确补充上述字段、单位与来源，或提供已存在内容的准确表名和页码，再按本项公式复算。' if missing else '针对上述未满足条件修正原值或补充适用例外证明，列明调整前后数值及依据。',evidence)
            ai=item.get('ai') or {}
            if ai.get('reason') and ai.get('evidence') and not ai.get('invalid_quotes'):
                add(description,ai['reason'],'AI已取证复核意见','按本项既有评审要求核对AI指出的字段、数值或口径，补充所列材料；AI建议不新增政策条件。',ai['evidence'])
                for missing in ai.get('missing',[]) if isinstance(ai.get('missing'),list) else []:
                    add(description,str(missing),'AI建议补充核验','请在'+(anchor or item['title']+'对应章节')+'补充或明确：'+str(missing)+'；附数据口径、来源和可检索位置。',[])
            for finding in item.get('findings',[]):
                message=_plain(finding.get('message'))
                fields={'name':'工程或工序名称','person':'姓名','identity':'身份证号','village':'村组','work_content':'务工内容','category':'人员类型','unit':'计量单位','quantity':'工程数量','price':'单价','amount':'投资金额','wage':'劳务报酬金额','days':'总工日','rate':'报酬标准','labor':'人工费','material':'材料费','machine':'机械费'}
                message=re.sub(r'\b(?:'+ '|'.join(fields)+r')\b',lambda m:fields[m[0]],message)
                if not message:continue
                code=finding.get('code','')
                formatting=any(token in code for token in ('TITLE','FIELD','UNIT','HEADER','MERGE','HIERARCH','PLACEHOLDER','TABLE_ALIAS','UNCLASSIFIED'))
                fixes={
                    'TABLE_ALIAS':'在该表原页使用明确、完整的表题，并保留工程名称及表号；按表头确认实际用途，别名命中本身不要求改动数据。',
                    'UNCLASSIFIED':'为该表补齐准确表题和完整列名、单位；属于项目扩展表的应说明用途及与标准表的对应关系，不强行改成无关标准表。',
                    'AMBIGUOUS_HEADER':'拆分或补齐多层表头的金额含义，明确人工、材料、机械、投资合计与劳务报酬列，不让同一列名对应多个不同字段。',
                    'T4_LEAF_QUANTITY_PRICE':'在本分项列明单位、数量、单价和金额，或注明对应概算分册、表号及定额子目；不能只保留费用大类后要求推算明细。',
                    'T6_SCOPE_NOTE':'注明概算分册名称、编号及本表所属单位工程；与测算表有差异时逐项说明定额单位、费用组成和换算口径，并列关联主材及人材机汇总表。',
                    'T1_PURPOSE_DISAMBIGUATION':'在表题或编制说明中明确本表是主要工程量测算、工程量汇总还是定额清单，并按用途补齐单位、数量、单价、金额列。',
                    'MACHINE_COST':'对该机械相关分项明确列机械费；确为0或已含在综合单价中的，应写明计算依据和包含范围，不能留空让审核方猜测。',
                    'WAGE_GT_COST':'核对本行劳务报酬与分项造价是否同范围同单位；修正金额或说明跨项分摊、汇总层级及费用口径，禁止父子项重复计入。',
                    'CROSS_ITEM_DIFFER':'按本条指出的两表同分项金额逐一核对，列出原金额、修正金额、单位及差异原因，确保修正后仍与汇总表勾稽。'}
                add(description,message,'材料表述或字段不规范' if formatting else finding.get('kind') or '程序疑点',
                    fixes.get(code) or ('按标准表名、完整列名和明确单位重新列示；跨页续表重复表头，合并组值注明范围，保留原始明细。' if formatting else '核对该分项原值、单位及统计范围，修正不一致数据或提供可核验差异说明。'),finding.get('sources') or [finding])
            # 专项AI子项已经过来源校验；直接保留具体问题和证据。
            for check in item.get('business_checks',[]):
                reason=_plain(check.get('reason'))
                state=check.get('status','')
                if not reason:continue
                good=check.get('ai_review') or {}
                evidence=good.get('evidence') or check.get('evidence') or []
                explanations=good.get('reasons') or [reason]
                title=check.get('title') or check.get('id') or description
                pending=state not in ('pass','supported','not_applicable','脚本统计已完成','全局AI原文支持','全局AI判不适用，须核依据','AI原文支持，待人工终审')
                action=('请按所列原文核验文书、口径或适用性，并保存实际核验结论；已有有效材料无需重复补交。' if '人工' in state else '请逐项补充或明确“'+title+'”：'+reason) if pending else '保留该子项原文及统计依据；修改材料后核对同口径一致性。'
                add(title,'；'.join(explanations),'待人工核验' if pending and '人工' in state else '待补证据或语义核验' if pending else '已取证',action,evidence)
            # 程序已形成逐行差额时必须把数值、公式、容差带入理由。
            for calc in item.get('calculations',[]):
                delta=calc.get('difference_yuan');status=calc.get('status','')
                if delta is None or status!='不一致':continue
                formula=calc.get('formula','原列公式');tolerance=calc.get('tolerance_yuan')
                observed=str(formula)+'；复算 '+str(calc.get('calculated_yuan',calc.get('left_yuan','未记录')))+' 元；原列 '+str(calc.get('declared_yuan',calc.get('right_yuan','未记录')))+' 元；差额 '+str(delta)+' 元；容差 '+str(tolerance)+' 元'
                add('同口径数值勾稽',observed,'数值不一致' if status=='不一致' else '算术一致',
                    '逐项核对数量、单价、总工日、金额及单位，修正原列数值或补充差异口径说明；不得通过调整容差掩盖错误。' if status=='不一致' else '保留取值与单位依据；算术一致不代替政策符合性判断。',calc.get('sources') or [])
            # 检索日志中的零命中可以明确指出缺的是哪个取证要素。
            for keyword in item.get('keyword_checks',[]):
                if keyword.get('hits')!=0:continue
                if standard in ('V1','V8'):continue  # 数值专项已有完整取数判据，不让旧关键词漏匹配覆盖已取到的数。
                use=keyword.get('use') or keyword.get('pat') or '本项要素'
                add(description,'当前解析结果未检出“'+use+'”对应的可核验表述。','未提取到所需要素',
                    '请在'+(anchor or '“'+item['title']+'”对应章节或附件')+'明确列出“'+use+'”的内容、数据及来源；若原页已有，提供可复制文字层或清晰独立表格，避免只用图片、跨列碎片或不规范简称。',[])
            # 原判定的具体缺值/条件未满足不得被简化成关键词数量。
            specific=_plain(item.get('original_reason'))
            generic=bool(re.fullmatch(r'(?:只命中\s*)?\d+/\d+\s*组(?:关键词命中|要素齐备|要素)?',specific)) or '已接入共享表格专项取证' in specific
            if specific and not generic and not rows:
                kind='待外部核验' if item['status']=='external' else '程序发现不符合线索' if item['status']=='fail' else '已定位对应内容' if item['status']=='pass' else '待核实问题'
                action=('补充有效的外部查询记录或当地标准，写明来源机关、版本、适用范围和查询日期。' if item['status']=='external' else
                        '按上述具体缺值、差异或条件补充、修正原文，并提交佐证；若原文已有请明确页码、表名和字段。' if item['status']!='pass' else
                        '本项已定位内容；保留原文。若当前仅确认章节或关键词，不据此替代整项业务核验。')
                add(description,specific+('。取证摘要：'+_facts(refs) if _facts(refs) else ''),kind,action)
            if not rows:
                hits=[k for k in item.get('keyword_checks',[]) if isinstance(k.get('hits'),(int,float)) and k['hits']>0]
                if hits:
                    for keyword in hits:
                        use=keyword.get('use') or keyword.get('pat')
                        evid=[e for e in refs if e.get('page') in keyword.get('pages',[])]
                        action='请核对该处是否明确给出“'+str(use)+'”对应的项目实际内容及依据；只有原则性描述时补充本项目安排。'
                        if any(k in str(use) for k in ('单价','定额','造价')):action='列明本分项单价、计量单位和适用定额名称、版本、子目编号及调整依据；对偏差给出逐项对比说明。'
                        elif '工程量' in str(use):action='列明具体施工工序、单位、数量及计算式，并注明对应图纸或分项位置，避免只写工程量汇总数。'
                        observed='已定位“'+str(use)+'”：'+(_facts(evid) or '仅定位到检索页，未取得与该要素对应的完整原文，不能确认该要素已填写完整。')
                        add(description,observed,'已定位待核业务',action,evid)
                        rows[-1]['action']=action
            if not rows:
                observed=_facts(refs) or '当前解析结果未定位本项可核验原文。'
                add(description,observed,'已定位待核业务' if refs else '取证不足',
                    ('请逐项核对并明确：'+field_requirement) if field_requirement else '请在“'+item['title']+'”对应位置补充完整文字、字段、单位与来源；如已有内容，请提供清晰表名、页码和可复制文本。')
        for finding in item.get('format_findings',[]):
            add(finding['requirement']+'【依据：'+finding['source']+'】',finding['observed'],'材料表述或字段不规范',finding['action'],finding['evidence'],finding['verification'])
        item['remediation']=rows
        priority={'人工已确认':-1,'数值不一致':0,'数值口径待核':0,'分项勾稽差异':0,'程序条件不满足':0,'取数未确认':1,'材料表述或字段不规范':1,'字段不足':1,'未提取到所需要素':2,'待外部核验':2,'已定位待核业务':9,'程序已核实':8}
        rows.sort(key=lambda r:priority.get(r['issue_type'],4))
        item['remediation_reason']='\n'.join(str(n+1)+'. '+r['observed']+'【'+r['location']+'】整改或核验要求：'+r['action'] for n,r in enumerate(rows[:5]))
        if len(rows)>5:item['remediation_reason']+='\n另有'+str(len(rows)-5)+'条，详见本项完整整改清单；所有原始记录保留。'
        original=_plain(item.get('original_reason'))
        if manual and manual.get('reason'):item['reason']='人工核验：'+manual['reason']
        elif original and not re.search(r'只命中|组关键词命中|组要素齐备',original):
            item['reason']=original
            corrections=[r for r in rows if r['issue_type'] not in ('程序已核实','已取证','已定位对应内容')]
            if corrections:item['reason']+='\n整改要求：'+'；'.join(r['observed']+'【'+r['location']+'】'+r['action'] for r in corrections[:2])
        else:item['reason']=item['remediation_reason']

    return session

def enrich_item(item,mode,context=None):
    """供旧接口与会话共用；保留调用者对象和原判断状态。"""
    if 'id' not in item and item.get('qid'):item['id']=item['qid']
    if 'reason' not in item:item['reason']=item.get('detail','')
    if 'keyword_checks' not in item and isinstance(item.get('kw'),list):item['keyword_checks']=item['kw']
    if item.get('table_review'):
        subject=item['table_review']
        item.setdefault('business_checks',subject.get('business_checks',[]))
        item.setdefault('findings',subject.get('findings',[]))
        item.setdefault('calculations',subject.get('calculations',[]))
    decorate({'mode':mode,'items':[item]})
    return item
