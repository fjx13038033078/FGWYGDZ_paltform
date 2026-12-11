"""审查会话的真实Office Open XML导出，无额外运行依赖。"""
import io,json,re,zipfile,datetime
from xml.sax.saxutils import escape
MODES={'audit':'脚本审查','pre':'提前批评审','tpl':'模板审查','table':'表格专项审查'}
STATUS={'pass':'通过','fail':'不通过','pending':'待核','manual':'待人工核验','external':'待外部核验','partial':'部分符合','insufficient':'证据不足','unknown':'未确认','not_applicable':'不适用'}
SUB_STATUS={**STATUS,'pass':'已核对','supported':'已取得依据','needs_review':'待人工核验','not_triggered':'未触发',
            'conflict':'明确冲突','discrepancy':'存在差异','advisory':'提示','confirmed_missing':'原文明示缺少',
            'annual_equivalent':'按原文人均年值折算','calculated_only':'程序复算，原文未列合计'}

def clean(value):
    from table_review import safe_text
    text=json.dumps(value,ensure_ascii=False) if isinstance(value,(dict,list)) else str('' if value is None else value)
    text=safe_text(text)
    text=re.sub(r'(?i)(?:Bearer\s+)[A-Za-z0-9._~-]+','Bearer [已隐藏]',text)
    text=re.sub(r'(?i)(?:sk-|gw-)[A-Za-z0-9_.-]{12,}','[密钥已隐藏]',text)
    return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]','',text)

def pack(parts):
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,'w',zipfile.ZIP_DEFLATED) as z:
        for name,content in parts.items():z.writestr(name,content.encode('utf-8'))
    return stream.getvalue()

def status(v):return STATUS.get(v,v or '未确认')

def item_status(session,item):
    if session.get('mode')!='pre':
        return {'manual':'需补充或复核依据','external':'需外部依据，统一在提前批核验','insufficient':'当前证据不足','pending':'当前依据未确认'}.get(item.get('status'),status(item.get('status')))
    if item.get('status')=='fail' and item.get('id','').startswith('V'):
        return '人工确认否决' if item.get('id') in session.get('veto_conclusion',{}).get('confirmed_veto_ids',[]) else '初判不通过，待核验'
    if item.get('status')=='pass' and item.get('requires_manual'):
        return '初判通过，待核验'
    return status(item.get('status'))

OCR_PENDING='OCR 待人工复核'

def is_ocr_pending(e):
    return isinstance(e,dict) and e.get('evidence_status')=='ocr_pending'

def pre_sources(item):
    """导出明细中的原文；栏目和首页展示数量的限制不应截断跨表对照。"""
    refs=list(item.get('evidence') or [])
    refs.extend(item.get('current_evidence') or [])
    related=[item, *(item.get('business_checks') or []), *(item.get('sub_results') or []),
             *(item.get('remediation') or [])]
    for row in related:
        if row is not item:
            refs.extend(row.get('evidence') or [])
        for comparison in [*(row.get('table_comparisons') or []), *(row.get('table_unmatched') or [])]:
            refs.extend(comparison.get('evidence') or [])
    seen=set()
    for e in refs:
        key=str(e) if not isinstance(e,dict) else tuple(str(e.get(k,'')) for k in
                ('page','page_pdf','block_id','table_id','row','table_row','quote','text','evidence_status','material'))
        if key not in seen:
            seen.add(key)
            yield e

def scoring_item(i):
    return (i.get('category') or i.get('cat'))=='打分' or str(i.get('id','')).startswith('S')

def score_pending(i):
    return bool(i.get('score_pending') or (i.get('status')=='manual' and i.get('score') is None))

def pre_score(i):
    if not scoring_item(i):return None
    score=i.get('score')
    if not score_pending(i):return score if score is not None else '未定分'
    known=i.get('known_score') if i.get('known_score') is not None else score
    points=i.get('pending_points')
    part='已计 '+clean(known)+' 分；' if known is not None and (score is not None or known!=0) else ''
    return part+(clean(points)+' 分' if points else '')+'待核，未定分'

def sub_score(row,max_key='max_points'):
    max_points=row.get(max_key)
    if row.get('earned') is None or (row.get('status')=='manual' and row['earned']==0):
        return '待人工复核，未定分'+('（满分 '+clean(max_points)+'）' if max_points is not None else '')
    return ('暂计 ' if row.get('status')=='manual' else '')+clean(row['earned'])+('/'+clean(max_points) if max_points is not None else '')+'分'

def pre_coverage_text(cov):
    parts=[]
    if cov.get('sent_chars') is not None:parts.append('送审 '+clean(cov['sent_chars'])+' 字')
    if cov.get('pages_covered') is not None:parts.append('涉及 '+clean(cov['pages_covered'])+'/'+clean(cov.get('total_pages','?'))+' 个解析页')
    if cov.get('physical_pages'):parts.append('原件 '+clean(cov['physical_pages'])+' 页')
    if cov.get('tables_included') is not None:parts.append('表格块 '+clean(cov['tables_included'])+' 个')
    if cov.get('complete_blocks_sent') is not None:parts.append('本条可用原文及表格块完整送入 '+clean(cov['complete_blocks_sent'])+'/'+clean(cov.get('eligible_blocks','?'))+' 个')
    if cov.get('ocr_pending_pages'):parts.append('含待核 OCR 物理页 p'+'、p'.join(map(str,cov['ocr_pending_pages'])))
    if cov.get('priority_omitted'):parts.append('未送入 '+clean(len(cov['priority_omitted']))+' 个优先证据块')
    if cov.get('priority_incomplete'):parts.append('未送全原句或表行：'+'、'.join(map(clean,cov['priority_incomplete'])))
    if cov.get('private_pages_not_sent'):parts.append('个人资料及关联页未送入：'+clean(len(cov['private_pages_not_sent']))+' 页')
    if cov.get('sent_page_ranges'):parts.append('送入选段的物理页：'+clean(cov['sent_page_ranges']))
    parts.extend(map(clean,cov.get('source_gaps') or []))
    return ('；'.join(parts)+'；不代表全文逐行复核') if parts else '未记录详细送审范围'

def pre_score_summary(s):
    summary=s.get('summary') or {}
    scoring=[i for i in s.get('items',[]) if scoring_item(i)]
    pending=[i for i in scoring if score_pending(i)]
    total=summary.get('score_total')
    if total is None and scoring and all(i.get('points') is not None for i in scoring):
        total=sum(i['points'] for i in scoring)
    got=summary.get('score_got')
    known_rows=[i for i in scoring if i.get('score') is not None or i.get('known_score')]
    if got is None and known_rows:
        got=sum((i.get('known_score') if score_pending(i) and i.get('known_score') is not None else i.get('score')) or 0 for i in known_rows)
    if pending:
        points=[i.get('pending_points') for i in pending]
        note=('（'+clean(sum(points))+' 分待核）') if all(isinstance(x,(int,float)) and x>0 for x in points) else ''
        counted='已计 '+clean(got)+' 分；' if got is not None and (known_rows or got!=0) else ''
        return counted+clean(len(pending))+' 项未定分'+note+'，不作零分；总分未定'+('（满分 '+clean(total)+'）' if total is not None else '')
    if got is None:return '未记录汇总分数，详见逐项审查'
    return clean(got)+('/'+clean(total) if total is not None else ' 分')

def evidence_text(e):
    if not isinstance(e,dict):return clean(e)
    page=e.get('page',e.get('page_pdf'))
    if e.get('navigation_only'):
        return '物理页 p'+clean(page)+' 仅原图导航，无已读引文，不参与计分。'
    row=e.get('table_row',e.get('row'))
    ctx=table_context(e)
    if is_ocr_pending(e):
        result=OCR_PENDING+'；材料：'+clean(e.get('material') or '未注明')+'；物理页 '+clean(page if page else '未记录')+'；块 '+clean(e.get('block_id') or e.get('table_id') or '未记录')
        return result+('；原行 '+clean(row) if row is not None else '')+'；识别摘录：'+clean(e.get('quote',e.get('text')))+('；'+ctx if ctx else '')
    result='原页 '+(str(page) if page is not None else '未核实')+'；块 '+clean(e.get('table_id') or e.get('block_id',''))
    return result+('；原行 '+clean(row) if row is not None else '')+'；'+clean(e.get('quote',e.get('text','')))+('；'+ctx if ctx else '')

def table_context(e):
    parts=[]
    if e.get('table_title'):parts.append('表名：'+clean(e['table_title']))
    if e.get('field'):parts.append('原列：'+clean(e['field']))
    if e.get('header'):
        loc='（p'+clean(e['header_page'])+' '+clean(e.get('header_block_id'))+'）' if e.get('header_page') else ''
        parts.append('表头'+loc+'：'+' | '.join(map(clean,e['header'])))
    if e.get('unit'):parts.append('单位：'+clean(e['unit']))
    if e.get('remarks'):parts.append('原行备注：'+clean(e['remarks']))
    return '；'.join(parts)

def pre_main_reason(item):
    """主表使用本轮生效的人工结论或程序初判；AI独立意见在它自己的栏。"""
    source=item.get('reason_source') or '程序审查'
    record=item.get('manual_record') or {}
    if (not item.get('previous_review') and isinstance(record,dict) and record.get('reason')
            and (source=='人工核验' or record.get('status') in ('pass','partial','fail') and not item.get('requires_manual'))):
        return record['reason'],'人工核验'
    if source=='人工核验':
        return item.get('reason') or '',source
    if source.startswith('AI'):
        if ((item.get('decision_trail') or {}).get('adoption') or {}).get('state')=='adopted':
            return item.get('reason') or '',source
        return item.get('script_reason') or '未单独保存程序初判理由','程序审查'
    if source=='需重新核验':
        return item.get('reason') or item.get('script_reason') or '',source
    return item.get('script_reason') or item.get('reason') or '',source

def original_reason(session,item):
    if session.get('mode')!='pre':return item.get('reason')
    seg=item.get('script_segs') or item.get('segs') or {};parts=[]
    for row in seg.get('data',[]):
        if isinstance(row,dict):parts.append(clean(row.get('t'))+('（原页p'+str(row['p'])+'）' if row.get('p') else ''))
        else:parts.append(clean(row))
    parts.extend(clean(row) for row in seg.get('rules',[]))
    for check in item.get('program_checks',[]):
        if check.get('name'):parts.append(clean(check['name'])+('（原页p'+str(check['page'])+'）' if check.get('page') else ''))
    if str(item.get('id','')).startswith('V'):
        for check in item.get('business_checks',[]):
            pages=list(dict.fromkeys(e.get('page') for e in check.get('evidence',[]) if e.get('page')))
            parts.append(clean(check.get('title',check.get('id')))+'〔'+SUB_STATUS.get(check.get('status'),'待核')+'〕：'+
                         clean(check.get('reason'))+('（原页 '+', '.join('p'+str(p) for p in pages)+'）' if pages else ''))
    if seg.get('concl'):parts.append(clean(seg['concl']))
    main,source=pre_main_reason(item)
    program=item.get('script_reason') or (main if source.startswith('程序') else '')
    if program:parts.append(clean(program))
    return '\n'.join(dict.fromkeys(parts))

def decision_cells(trail):
    model=trail.get('model') or {};raw=model.get('raw_suggestion') or {}
    adoption=trail.get('adoption') or {};human=trail.get('human') or {}
    def view(stage):
        return status(stage.get('status') or stage.get('verdict'))+(' · '+clean(stage['score'])+' 分' if stage.get('score') is not None else '')
    program=trail.get('program') or {}
    return [view(program)+(' · 未定分' if program.get('pending') else ''),
            view(raw) if raw else '本轮无建议',
            {'stale':'旧版未采用','withheld':'未采纳','not_run':'未运行','adopted':'已采纳'}.get(adoption.get('state'),'未采纳'),
            adoption.get('reason') or '',view(human) if human.get('final') else '已记录，尚未核完' if human else '未确认']


def sections(s):
    con=s.get('conclusion') or {};items=s.get('items') or []
    overview=[
      '审查类别：'+MODES.get(s.get('mode'),clean(s.get('mode'))),
      '材料：'+clean(s.get('material'))+'；文档编号：'+clean(s.get('doc')),
      '规则版本：'+clean(s.get('rule_version'))+'；结果版本：'+clean(s.get('revision')),
      '生成时间：'+datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
      '结论：'+clean(con.get('text',con.get('conclusion',status(con.get('status'))))),
      '待核项目：'+clean(con.get('pending_ids',[])),
      '不通过项目：'+clean(con.get('failed_ids',con.get('confirmed_veto_ids',[]))),
      '本报告只反映所选审查及已保存核验记录。存在待核事项时不是全部通过；人工补录不等于系统已验证文书、身份或印章真实性。']
    if s.get('mode')=='pre':
        if any(is_ocr_pending(e) for i in items for e in pre_sources(i)):
            overview.append('标记“OCR 待人工复核”的摘录只供预检。在本项目工作台按物理页打开原图核对，不表示文书有效、印章属实或材料缺失。')
    yield '审查概况',overview
    if s.get('veto_conclusion'):yield '一票否决独立结论',[clean(s['veto_conclusion']['conclusion']),'尚未核完：'+clean(s['veto_conclusion'].get('pending_ids',[])),'已确认否决：'+clean(s['veto_conclusion'].get('confirmed_veto_ids',[]))]
    yield ('待人工或外部核验清单' if s.get('mode')=='pre' else '建议补充依据及整改清单'), [clean(i.get('display_id') or i.get('id'))+' '+clean(i.get('title'))+'：'+item_status(s,i)+'；'+clean(pre_main_reason(i)[0] if s.get('mode')=='pre' else i.get('reason')) for i in items if i.get('requires_manual') or i.get('status') in ('manual','external','pending','insufficient','unknown')] or ['当前所选审查没有标记补充事项，仍以审查范围及证据覆盖为限。']
    for i in items:
        if s.get('mode')=='pre':
            reason,source=pre_main_reason(i)
            lines=['结果：'+item_status(s,i),'当前理由：'+clean(reason),'理由来源：'+clean(source),'程序原始依据与核算过程：'+clean(original_reason(s,i))]
        else:
            lines=['结果：'+item_status(s,i),'理由及原版核算过程：'+clean(original_reason(s,i))]
        for f in i.get('remediation',[]) or []:
            lines.extend(['审查要求：'+clean(f.get('requirement')),'当前发现：'+clean(f.get('observed')),'问题类型：'+clean(f.get('issue_type')),'涉及位置：'+clean(f.get('location')),'具体整改要求：'+clean(f.get('action')),'整改复核方式：'+clean(f.get('verification'))])
            lines.extend('整改依据：'+evidence_text(e) for e in f.get('evidence',[]) or [])
        if i.get('sub_results'):
            lines.append('评分细则拆解（程序初判）：'+'；'.join(clean(sr.get('label'))+' '+sub_score(sr)+'（'+clean(sr.get('reason'))+'）' for sr in i['sub_results']))
        if i.get('benchmark_alerts'):
            lines.append('造价红线提示：'+'；'.join(clean(x) for x in i['benchmark_alerts']))
        if i.get('ai'):
            cov=i['ai'].get('coverage')
            if cov:lines.append('AI送审范围：'+pre_coverage_text(cov))
            if i['ai'].get('sub_scores'):lines.append('AI子项建议分：'+'；'.join(clean(x.get('label'))+' '+sub_score(x,'max') for x in i['ai']['sub_scores']))
            lines.append('AI复核理由（独立意见）：'+clean(i['ai'].get('reason') or '本轮未取得有效AI复核理由'))
        score=pre_score(i) if s.get('mode')=='pre' else i.get('score')
        if score is not None:lines.append('得分或暂计分：'+clean(score)+'；以本轮审查评分口径为准')
        if i.get('decision_trail'):
            cells=decision_cells(i['decision_trail'])
            lines.append('程序初判：%s；AI 原始建议（未经校验）：%s；系统采纳：%s；原因：%s；人工终审：%s。'%tuple(cells))
        refs=list(pre_sources(i)) if s.get('mode')=='pre' else i.get('evidence',[])
        lines.extend(('待查原图：' if isinstance(e,dict) and e.get('navigation_only') else '扫描要件预检：' if is_ocr_pending(e) else '原文证据：')+evidence_text(e) for e in refs)
        if not refs:lines.append('本项未取得可核验原文，不能据此推定原材料必然缺失。')
        for c in i.get('calculations',i.get('calculation_evidence',[])) or []:lines.append('测算依据：'+clean(c))
        if i.get('previous_review'):lines.append('上次核验（未采纳，须重新核验）：'+clean(i['previous_review']))
        if i.get('manual_record'):lines.append('人工核验记录：'+clean(i['manual_record']))
        else:lines.append(('人工核验记录：尚需填写' if i.get('requires_manual') else '人工核验：本项无需人工填写') if s.get('mode')=='pre' else '人工核验记录：本轮未保存')
        yield clean(i.get('display_id') or i.get('id'))+' '+clean(i.get('title')),lines
    yield '会话及处理记录', [clean(m) for m in s.get('messages',[])] or ['本轮无额外会话记录。']

def docx(s):
    def p(text,style=None):
        return '<w:p>'+('<w:pPr><w:pStyle w:val="'+style+'"/></w:pPr>' if style else '')+'<w:r><w:t xml:space="preserve">'+escape(clean(text))+'</w:t></w:r></w:p>'
    body=p('项目材料审查报告','Title')
    for heading,lines in sections(s):
        body+=p(heading,'Heading1')
        for line in lines:
            for segment in str(line).splitlines() or ['']:body+=p(segment)
    ns='http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    document='<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="'+ns+'"><w:body>'+body+'<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134"/></w:sectPr></w:body></w:document>'
    styles='<w:styles xmlns:w="'+ns+'"><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:eastAsia="宋体"/><w:sz w:val="22"/><w:color w:val="000000"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="330" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style><w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:pPr><w:spacing w:after="300"/></w:pPr><w:rPr><w:b/><w:sz w:val="36"/></w:rPr></w:style><w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="220" w:after="140"/></w:pPr><w:rPr><w:b/><w:sz w:val="26"/></w:rPr></w:style></w:styles>'
    return pack({'[Content_Types].xml':'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>', '_rels/.rels':'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>','word/document.xml':document,'word/styles.xml':styles,'word/_rels/document.xml.rels':'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>'})

def xlsx(s):
    import copy,issue_merge
    s=copy.deepcopy(s)
    # 合并呈现整改动作前留存每项原有复核方式；同一问题可能有两种验收手段。
    verifications={i.get('id'):list(dict.fromkeys(
        (clean(f.get('action'))+' → ' if f.get('action') else '')+clean(f['verification'])
        for f in i.get('remediation') or [] if f.get('verification'))) for i in s.get('items',[])}
    for item in s.get('items',[]):
        if item.get('remediation'):item['remediation']=issue_merge.remediation(item['remediation'])
    con=s.get('conclusion') or {};items=s.get('items') or []
    sheets=[('审查概览',[['项目','内容'],['材料',s.get('material')],['文档编号',s.get('doc')],['审查类别',MODES.get(s.get('mode'),s.get('mode'))],['规则版本',s.get('rule_version')],['结果版本',s.get('revision')],['结论',con.get('text',con.get('conclusion',status(con.get('status'))))],['待核项目',con.get('pending_ids')],['不通过项目',con.get('failed_ids')],['范围说明','以已保存结果和证据为准；有待核事项时不是全部通过。']]),('逐项审查',[['编号','审查项','结果','具体理由及取证依据','核验说明','AI复核理由']]+[[i.get('id'),i.get('title'),item_status(s,i),i.get('reason'),('需核验' if s.get('mode')=='pre' else '在提前批统一核验') if i.get('requires_manual') else '无新增核验事项',(i.get('ai') or {}).get('reason') or '本轮未取得有效AI复核理由'] for i in items]),('原文证据',[['审查项','物理页','表块','原行','原文']]+[[i.get('id'),e.get('page',e.get('page_pdf')),e.get('table_id',e.get('block_id')),e.get('row'),e.get('quote',e.get('text'))] for i in items for e in i.get('evidence',[]) if isinstance(e,dict)]),('人工核验',[['审查项','人工核验记录']]+[[i.get('id'),i.get('manual_record') or '本轮未保存'] for i in items]),('测算依据',[['审查项','公式及独立复算记录']]+[[i.get('id'),c] for i in items for c in i.get('calculations',i.get('calculation_evidence',[])) or []])]
    sheets.append(('整改清单',[['编号','审查项','问题类型','审查要求','当前发现','涉及位置','整改要求','复核方式','原文依据']]+[[i.get('id'),i.get('title'),f.get('issue_type'),f.get('requirement'),f.get('observed'),f.get('location'),f.get('action'),f.get('verification'),'\n'.join(evidence_text(e) for e in f.get('evidence',[]) or [])] for i in items for f in i.get('remediation',[]) or []]))
    if s.get('mode')=='pre':
        score_summary=s.get('summary') or {}
        sheets[0][1].extend([['否决项标记不通过数（含初判）',score_summary.get('veto_fail','详见逐项目报告')],['需人工或外部核验数',sum(bool(i.get('requires_manual')) for i in items)]])
        veto=s.get('veto_conclusion')
        if veto:
            sheets[0][1].extend([['一票否决独立结论',veto['conclusion']],['否决待核项目',veto['pending_ids']],
                                 ['人工确认否决',veto['confirmed_veto_ids']]])
        sheets[1][1][0].extend(['理由来源','需要核验的具体原因'])
        for row,item in zip(sheets[1][1][1:],items):
            reason,source=pre_main_reason(item)
            row[3]=reason or original_reason(s,item)
            row[4]='已核验' if item.get('manual_record') and not item.get('requires_manual') else '需要核验' if item.get('requires_manual') else '无需人工填写'
            row.extend([source,'；'.join(item.get('manual_reasons',[])) or '无需人工填写'])
        sheets[3]=('人工核验',[['审查项','核验状态','需要核验原因','已保存核验记录','上次核验（未采纳）']]+[[i['id'],'已核验' if i.get('manual_record') and not i.get('requires_manual') else '待核验','；'.join(i.get('manual_reasons',[])),i.get('manual_record') or '尚需填写',i.get('previous_review') or ''] for i in items if i.get('requires_manual') or i.get('manual_record')])
        if not any(i.get('remediation') for i in items):sheets=[sheet for sheet in sheets if sheet[0]!='整改清单']
        sheets[4]=('核算及判定过程',[['审查项','原版核算与判定依据']]+[[i.get('id'),original_reason(s,i)] for i in items])
        sheets.insert(1,('重点问题与待核',[['审查项','名称','结果','当前具体理由','理由来源','需核验原因','原文位置']]+[[i['id'],i['title'],item_status(s,i),*pre_main_reason(i),'；'.join(i.get('manual_reasons',[])), ''] for i in items if i.get('requires_manual') or i['status'] in ('fail','partial')]))
        # 保留原来的六张工作表；问题与整改同一行，完整原文及核算仍单独保留。
        import concise_report
        for sheet_name,rows in sheets:
            if sheet_name in ('重点问题与待核','逐项审查'):
                rows[0].append('整改要求')
                by_id={i['id']:i for i in items}
                for row in rows[1:]:
                    item=by_id[row[0]]
                    actions=[f.get('action','') for f in item.get('remediation',[]) or []]
                    row.append(concise_report.one_line_actions(actions) if actions else concise_report.action(item))
        # 长篇AI原意见完整放入计算明细，主表保留当前理由，避免单行高到无法阅读。
        calculation_rows=next(rows for name,rows in sheets if name=='核算及判定过程')
        calculation_rows[0].extend(['AI复核完整意见及表格问题明细', '整改复核方式'])
        for row,item in zip(calculation_rows[1:],items):
            sub_txt='\n'.join(clean(sr.get('label'))+'：'+sub_score(sr)+' — '+clean(sr.get('reason')) for sr in (item.get('sub_results') or []))
            if sub_txt:row[1]=(str(row[1] or '')+'\n【评分细则拆解】\n'+sub_txt).strip()
            calculations=item.get('calculations') or item.get('calculation_evidence') or []
            if calculations:
                row[1]=(str(row[1] or '')+'\n【测算依据】\n'+'\n'.join(map(clean,calculations))).strip()
            ai_obj=item.get('ai') or {}
            cov=ai_obj.get('coverage')
            cov_line=('【AI送审范围】'+pre_coverage_text(cov)+'\n' if cov else '')
            row.append(cov_line+str(ai_obj.get('reason') or ''))
            row.append('\n'.join(verifications.get(item.get('id')) or []))
        detail_rows=next(rows for name,rows in sheets if name=='逐项审查')
        for row in detail_rows[1:]:
            if len(str(row[6]))>180:
                opinion=str(row[6]);first=re.split(r'[。\n]',opinion)[0]
                row[6]=(first+'。' if len(first)<=180 else '')+'完整AI意见见“核算及判定过程”中'+str(row[0])+'项。'
        # 重点页只放位置，逐字引文保留在“原文证据”，减少重复长段落。
        for row in sheets[1][1][1:]:
            item=next(i for i in items if i['id']==row[0])
            refs=list(pre_sources(item))
            pages=lambda refs:issue_merge.page_label([e.get('page',e.get('page_pdf')) for e in refs if isinstance(e,dict)])
            typed=[e for e in refs if is_ocr_pending(e)]
            if typed:
                untyped=[e for e in refs if not is_ocr_pending(e)]
                row[6]=(pages(untyped)+'；' if untyped else '')+OCR_PENDING+'：'+pages(typed)
            else:
                row[6]=pages(item.get('current_evidence',refs))
        if s.get('table_issues'):
            rows=sheets[1][1]
            for issue in concise_report.merge_issues(s['table_issues']):
                rows.append([issue['rules'],'表格问题','需整改',issue['problem'],'表格检查','','涉及页码：'+issue['pages'],issue['action']])
                calculation_rows.append([issue['rules']+' 表格问题',issue['problem'],'涉及页码：'+issue['pages']+'\n'+'\n'.join(issue['details'])+'\n整改要求：'+issue['action']])
        sheets=[sheet for sheet in sheets if sheet[0]!='整改清单']
        from report_layout import wording
        evidence_rows=next(rows for name,rows in sheets if name=='原文证据')
        evidence_rows[:]=[['审查项','物理页','表块','原行','原文或识别摘录','证据状态','材料','原表上下文']]
        has_ocr=False
        for item in items:
            for e in pre_sources(item):
                if not isinstance(e,dict):continue
                candidate=is_ocr_pending(e)
                has_ocr=has_ocr or candidate
                original_row=e.get('table_row',e.get('row'))
                evidence_rows.append([item.get('id'),e.get('page',e.get('page_pdf')) or '页码未记录',
                                      e.get('block_id') or e.get('table_id'),original_row if original_row is not None else '行号未记录',
                                      '' if e.get('navigation_only') else e.get('quote') or e.get('text'),
                                      '核原图（未读，不作证据）' if e.get('navigation_only') else OCR_PENDING if candidate else '原文引文',e.get('material'),table_context(e)])
        if has_ocr:
            sheets[0][1].append(['扫描要件预检','“OCR 待人工复核”摘录不作为已确认文书。请在本项目的评审工作台按标注物理页打开原图核对。'])
        if any(i.get('decision_trail') for i in items):
            ledger=[['审查项','适用范围','程序初判','AI 原始建议（未经校验）','系统采纳','采纳或退回原因','人工终审',
                     '模型','本次 AI 回执','人工核验所见 AI 回执','规则指纹','原件 SHA256','送审包指纹']]
            for i in items:
                t=i.get('decision_trail')
                if not t:continue
                m=t.get('model') or {}
                ledger.append([i['id'],'本轮',*decision_cells(t),m.get('model'),m.get('attempt_id'),
                               (t.get('human') or {}).get('model_attempt_id'),m.get('rule_fingerprint'),
                               m.get('source_sha256'),m.get('packet_stamp')])
                for past in t.get('history',[]):
                    prior=dict(program=past.get('program'),model=past,adoption=past.get('adoption'))
                    ledger.append([i['id'],'历史 · 不参与本轮',*decision_cells(prior)[:4],'历史终审未关联',
                                   past.get('model'),past.get('attempt_id'),'',past.get('rule_fingerprint'),
                                   past.get('source_sha256'),past.get('packet_stamp')])
            sheets.append(('复核采纳记录',ledger))
        for name,rows in sheets:
            if name in ('原文证据','核算及判定过程','人工核验','复核采纳记录'):continue # 原句与指纹不改写。
            for row in rows[1:]:
                for c,value in enumerate(row):
                    if isinstance(value,str):row[c]=wording(value)
    if s.get('mode')=='pre':
        rendered_ids={i['id']:i.get('display_id') or i['id'] for i in items}
        for name,rows in sheets:
            if name=='审查概览':
                for row in rows:
                    if row and row[0] in ('待核项目','不通过项目') and isinstance(row[1],list):
                        row[1]=[rendered_ids.get(value,value) for value in row[1]]
                continue
            for row in rows[1:]:
                if row and isinstance(row[0],str) and row[0] in rendered_ids:
                    if name=='逐项审查' and len(row)>6 and isinstance(row[6],str):
                        row[6]=row[6].replace('中'+row[0]+'项','中'+rendered_ids[row[0]]+'项')
                    row[0]=rendered_ids[row[0]]
    return workbook(sheets)

def workbook(sheets):
    import report_layout
    ns='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    parts={'_rels/.rels':'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>'}
    workbook='<workbook xmlns="'+ns+'" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
    rels='<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    types='<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
    # 长篇原文/整改记录按续行完整导出，避免Excel单格上限导致整份报告失败。
    expanded=[]
    for name,rows in sheets:
        output=[]
        for row in rows:
            cells=[clean(value) for value in row]
            count=max([1]+[(len(value)+31999)//32000 for value in cells])
            for part in range(count):
                continuation=[value[part*32000:(part+1)*32000] if len(value)>32000 else (value if part==0 else '') for value in cells]
                if part:continuation[0]=cells[0][:200]+'（续'+str(part+1)+'）'
                output.append(continuation)
        expanded.append((name,output))
    sheets=expanded
    for n,(name,rows) in enumerate(sheets,1):
        rows,widths=report_layout.prepare(name,rows)
        workbook+='<sheet name="'+name+'" sheetId="'+str(n)+'" r:id="rId'+str(n)+'"/>'
        rels+='<Relationship Id="rId'+str(n)+'" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet'+str(n)+'.xml"/>'
        types+='<Override PartName="/xl/worksheets/sheet'+str(n)+'.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        xml='<worksheet xmlns="'+ns+'"><sheetPr><pageSetUpPr fitToPage="1"/></sheetPr><sheetViews><sheetView workbookViewId="0" showGridLines="0" zoomScale="85"><pane ySplit="1" topLeftCell="A2" state="frozen"/></sheetView></sheetViews><sheetFormatPr defaultRowHeight="30"/><cols>'
        for c,w in enumerate(widths,1):xml+='<col min="'+str(c)+'" max="'+str(c)+'" width="'+str(w)+'" customWidth="1"/>'
        xml+='</cols><sheetData>'
        for r,row in enumerate(rows,1):
            xml+='<row r="'+str(r)+'" ht="'+str(report_layout.row_height(row,widths,r==1))+'" customHeight="1">'
            for c,value in enumerate(row,1):
                column='';x=c
                while x:x,rem=divmod(x-1,26);column=chr(65+rem)+column
                # 全部来源值用inlineStr，避免公式注入并保留原始精度。
                value=clean(value)
                chunks=[value[i:i+32000] for i in range(0,len(value),32000)] or ['']
                if len(chunks)>1:value='\n'.join(chunks) # 如超Excel单元格上限则明确拒绝，绝不静默截断。
                if len(value)>32767:raise ValueError('单个字段超过Excel单元格32767字符上限，请拆分原始记录后导出')
                style='1' if r==1 else ('2' if r%2==0 else '0')
                xml+='<c r="'+column+str(r)+'" s="'+style+'" t="inlineStr"><is><t xml:space="preserve">'+escape(value)+'</t></is></c>'
            xml+='</row>'
        xml+='</sheetData><autoFilter ref="A1:'+chr(64+len(rows[0]))+str(len(rows))+'"/><pageMargins left="0.3" right="0.3" top="0.45" bottom="0.45" header="0.2" footer="0.2"/><pageSetup orientation="landscape" paperSize="9" fitToWidth="1" fitToHeight="0"/></worksheet>'
        parts['xl/worksheets/sheet'+str(n)+'.xml']=xml
    parts['xl/workbook.xml']=workbook+'</sheets></workbook>'
    parts['xl/_rels/workbook.xml.rels']=rels+'<Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>'
    parts['[Content_Types].xml']=types+'</Types>'
    parts['xl/styles.xml']='<styleSheet xmlns="'+ns+'"><fonts count="2"><font><sz val="11"/><color rgb="FF24364B"/><name val="Microsoft YaHei"/></font><font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Microsoft YaHei"/></font></fonts><fills count="4"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF244B75"/></patternFill></fill><fill><patternFill patternType="solid"><fgColor rgb="FFF2F6FA"/></patternFill></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="3"><xf fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf><xf fontId="1" fillId="2" borderId="0" xfId="0" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf><xf fontId="0" fillId="3" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'
    return pack(parts)

def render(session,format):
    if format not in ('docx','xlsx'):raise ValueError('仅支持docx或xlsx')
    filename=MODES.get(session.get('mode'),'项目审查')+'报告_'+re.sub(r'[^0-9A-Za-z-]','_',str(session.get('doc','result')))+'.'+format
    mime='application/vnd.openxmlformats-officedocument.'+('wordprocessingml.document' if format=='docx' else 'spreadsheetml.sheet')
    return (docx(session) if format=='docx' else xlsx(session),mime,filename)
