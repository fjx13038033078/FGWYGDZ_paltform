"""材料可检索性与填写规范整改；不改变原审查分数或否决规则。"""
import re

LABELS={'name':'工程/工序或工种名称','person':'姓名','village':'村组','identity':'身份证号','work_content':'务工内容','category':'人员类型','unit':'计量单位','quantity':'工程数量','price':'单价','amount':'投资金额','wage':'劳务报酬','days':'总工日','rate':'报酬标准'}
RELATED={'T5':['S3','S4'],'T1':['S6','S7','S8'],'T2':['S6'],'T3':['S4','S8'],'T4':['S4','S7','S8'],'T6':['S6','S7','S8']}

def inspect(blocks):
    import table_review,table_rules
    report=table_review.analyze_cached(blocks);cfg=table_rules.load();rules={r['id']:r for r in cfg['tables']}
    findings=[]
    def add(table,code,observed,action,quote='',row=None,fields=None):
        standard=table.get('standard_id');refs=[{'page':table['page'],'table_id':table['id'],'row':row,'quote':quote or table.get('title','')}]
        findings.append({'code':code,'issue_type':'材料规范整改','table_id':table['id'],'table_title':table['title'],'related_rules':RELATED.get(standard,['V3']), 'source':'表处理内容_V1.1：P2表名规范、P3字段归一、对应标准表字段要求','requirement':rules.get(standard,{}).get('normative_notes') or '表题完整、字段清晰、单位明确、保留原始明细及可检索文字。','observed':observed,'action':action,'evidence':refs,'fields':fields or [],'verification':'写作方修订后重新上传，复查同一表名、字段、单位和原行；本规范提醒不单独改变评分或否决结论。'})
    for t in report['tables']:
        title=t.get('title') or ''
        if re.fullmatch(r'(?:未识别表名|表\s*[A-Za-z0-9.\-－—]+)',title.strip()):
            add(t,'TITLE_INCOMPLETE','当前提取表题仅为“'+title+'”，未取得完整用途名称。','在表格上方明确写出表号和完整表名；如原页已有，请调整为可复制文字并标明表题所在位置。')
        if t.get('placeholder'):
            add(t,'PLACEHOLDER_CONTENT','表题或表体仍含XX年XX月、示例或表样标记。','提交本项目真实填写的数据表；如仅为参考样式，明确标注“不作为本次申报数据”，另附正式台账。')
        ambiguous=t.get('ambiguous_fields') or []
        if ambiguous:
            add(t,'AMBIGUOUS_FIELDS','同名或多层表头存在多个字段候选：'+'、'.join(LABELS.get(x,x) for x in ambiguous)+'。','拆分并完整填写表头，分别注明投资合计、劳务报酬、工资标准等含义；注明合并单元格覆盖范围。',quote=' | '.join(t['header']),fields=ambiguous)
        standard=rules.get(t.get('standard_id'),{})
        required=standard.get('required_fields',[])
        missing=[x for x in required if x not in t['mapping']]
        if missing:
            add(t,'REQUIRED_COLUMNS','当前未映射到必需列：'+'、'.join(LABELS.get(x,x) for x in missing)+'；已提取表头为“'+' | '.join(t['header'])+'”。','写作方按本表用途补齐对应列名、单位和实际值；已有同义列的，给出准确对应说明及页码，不要求修改真实数值。',quote=' | '.join(t['header']),fields=missing)
        for field in ('amount','wage','price','rate'):
            col=t['mapping'].get(field)
            if col is not None and not table_review.money_unit(t['header'][col]):
                add(t,'CURRENCY_UNIT_UNCLEAR','“'+str(t['header'][col])+'”未取得明确的元/万元口径。','在表头明确标注金额单位；如单位统一写在表外，明确说明适用范围和位置，避免不同表混用元与万元。',quote=' | '.join(t['header']),fields=[field])
        for r in t['rows']:
            if r.get('total') or r.get('placeholder') or r.get('hierarchy',{}).get('has_children'):continue
            blank=[key for key in required if key in t['mapping'] and r.get('field_states',{}).get(key,{}).get('state') in ('blank','not_listed') and key not in r.get('merge_references',{})]
            if blank:
                add(t,'ROW_REQUIRED_VALUES','第'+str(r['row'])+'行未明确填写：'+'、'.join(LABELS.get(x,x) for x in blank)+'。','逐行补齐真实值；数值为0时明确写0，不适用时注明原因，不用空白或横线代替。属于汇总/组名行的请明确标注层级。',quote=r['raw'],row=r['row'],fields=blank)
            identity=str(r.get('values',{}).get('identity') or '')
            if identity and re.search(r'\d\.\d+[Ee][+]?\d+',identity):
                add(t,'IDENTITY_SCIENTIFIC_NOTATION','身份证字段被显示为科学计数法，无法按原始证件号核对。','将证件号列按文本格式保存，保留完整字符；提交前核对导出PDF未发生截断、变形或四舍五入。',quote=r['raw'],row=r['row'],fields=['identity'])
    return {'count':len(findings),'findings':findings,'policy':'规范整改用于指导写作方补充和改进材料，不以提取失败本身认定材料造假。'}
