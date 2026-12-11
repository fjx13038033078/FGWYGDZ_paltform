"""部门附件链与概算分册差异链：候选关系不等于真实性认定。"""
import re

def build(blocks,tables,scan=None):
    records=[dict(b,origin='数字文本或人工核对OCR',trusted_text=True) for b in blocks if b.get('type')=='text']
    for p in (scan or {}).get('pages',[]):
        if p.get('text') and not p.get('confirmed'):
            records.append({'block_id':'p%04d-ocrpending'%p['page'],'page_pdf':p['page'],'text':re.sub(r'(?<=[\u4e00-\u9fff])[ \t]+(?=[\u4e00-\u9fff])','',p['text']),'origin':'OCR未核对候选','trusted_text':False})
    agency_patterns={'农业农村':r'农业农村(?:局|部门|委员会)','人社':r'人力资源和社会保障局|人社(?:局|部门)','应急':r'应急管理(?:局|部门)|应急部门','统计':r'统计(?:局|部门|站)'}
    documents=[];references=[];volumes=[];explanations=[];boundaries=[]
    page_text={}
    for entry in records:page_text[entry.get('page_pdf')]=page_text.get(entry.get('page_pdf'),'')+'\n'+entry.get('text','')
    def ref(b,quote):return {'table_id':b.get('block_id'),'block_id':b.get('block_id'),'page':b.get('page_pdf'),'quote':quote,'origin':b.get('origin'),'trusted_text':b.get('trusted_text',True)}
    for b in records:
        text=b.get('text','');whole_page=page_text.get(b.get('page_pdf'),text);page_agencies=[k for k,pattern in agency_patterns.items() if re.search(pattern,whole_page)];topics=sorted(set(re.findall('常住人口|劳动力|脱贫|监测|摸底|人员|务工',text)))
        agencies=[k for k,pattern in agency_patterns.items() if re.search(pattern,text)]
        for line in text.splitlines():
            line=line.strip()
            if len(line)<100 and re.search(r'概算分册|概算书|第[一二三四五六七八九十0-9]+册',line) and not re.search('详见|根据|按照|应当|需要|拟编|另行',line):
                volumes.append({'title':line,'page':b['page_pdf'],'source':ref(b,line),'trusted_text':b.get('trusted_text',True)})
            if re.match(r'^(?:附件|附录|第[一二三四五六七八九十0-9]+册)',line) and len(line)<90 and not re.search('详见|参见|根据',line):boundaries.append({'page':b['page_pdf'],'title':line,'trusted_text':b.get('trusted_text',True)})
            la=[k for k,pattern in agency_patterns.items() if re.search(pattern,line)]
            if (la or page_agencies) and len(line)<140 and re.search('证明|情况说明|函|统计表|摸底表|调查表',line) and not re.search('数据来源|应提供|需提供|应当|将提供|拟提供|可由|根据|依据',line):
                documents.append({'id':b['block_id']+'-dept-'+str(len(documents)),'title':line,'agencies':la or page_agencies,'topics':topics,'date_candidates':re.findall(r'20\d{2}年\d{1,2}月\d{1,2}日',text),'number_candidates':re.findall(r'[^\s，。；]{1,12}[〔\[]20\d{2}[〕\]]\d+号',text),'sources':[ref(b,line)],'authenticity':'印章、机关与效力未确认，须人工核原件'})
        if agencies and re.search('数据来源|来源于|根据|依据|提供|摸底|统计',text):
            for agency in agencies:
                m=re.search(agency_patterns[agency],text)
                references.append({'agency_type':agency,'topics':topics,'source':ref(b,text[max(0,m.start()-60):m.end()+220])})
        for m in re.finditer('口径|差异|含材料|仅人工|定额换算|不含机械',text):
            explanations.append(ref(b,text[max(0,m.start()-60):m.end()+180]))
    links=[]
    for reference in references:
        candidates=[d for d in documents if reference['agency_type'] in d['agencies'] and any(s['block_id']!=reference['source']['block_id'] for s in d['sources'])]
        for d in candidates:
            shared=sorted(set(reference['topics'])&set(d['topics']))
            links.append({'reference':reference,'document':d,'shared_topics':shared,'status':'机关类别及主题对应的候选关联，具体出具机关仍须核对' if shared else '仅机关类别一致，不能确认对应'})
    volumes.sort(key=lambda x:x['page']);assignments=[]
    for t in tables:
        if t['standard_id'] not in ('T2','T6') and not re.search('总估算表|主要材料|人材机|分项工程估算|综合费|费用计算',t['title']):continue
        preceding=[v for v in volumes if v['trusted_text'] and v['page']<=t['page'] and not any(x['trusted_text'] and v['page']<x['page']<=t['page'] for x in boundaries)]
        volume=preceding[-1] if preceding else None
        assignments.append({'table_id':t['id'],'page':t['page'],'title':t['title'],'volume':volume,'status':'最近明确分册标题后的候选归属，分册终点仍须核对' if volume else '未取得明确分册标题，不能把同报告当同分册'})
    differences=[];unmatched=[]
    import table_review as tr
    for t in tables:
        if t['standard_id']!='T6' or re.search('主材|主要材料|人材机汇总',t['title']):continue
        matched_table=False
        for r in t['rows']:
            if r['total'] or r['placeholder']:continue
            name=r.get('normalized_values',{}).get('name') or r['values'].get('name')
            if not name:continue
            for other in tables:
                if other['standard_id'] not in ('T1','T3','T4'):continue
                for row in other['rows']:
                    if row['total'] or row['placeholder']:continue
                    othername=row.get('normalized_values',{}).get('project_name') or row.get('normalized_values',{}).get('name')
                    if name!=othername:continue
                    matched_table=True
                    different=[]
                    for field in ('unit','quantity','price','amount'):
                        a=r['values'].get(field);b=row['values'].get(field)
                        if a in (None,'') or b in (None,''):continue
                        if field=='unit':
                            if tr.compact(a)!=tr.compact(b):different.append({'field':field,'a':a,'b':b,'kind':'单位口径差异'})
                        else:
                            ca=t['mapping'].get(field);cb=other['mapping'].get(field)
                            av=tr.numeric(a);bv=tr.numeric(b)
                            if field in ('price','amount'):
                                av=tr.in_yuan(a,tr.money_unit(t['header'][ca]));bv=tr.in_yuan(b,tr.money_unit(other['header'][cb]))
                            if av is not None and bv is not None and av!=bv:different.append({'field':field,'a':a,'b':b,'kind':'同名行数值差异，须先核范围'})
                    if different:
                        notes=[x for x in explanations if abs((x['page'] or 0)-t['page'])<=1 or abs((x['page'] or 0)-other['page'])<=1]
                        if r['values'].get('note'):notes.append(dict(r['source'],quote=r['values']['note']))
                        differences.append({'name':name,'differences':different,'sources':[r['source'],row['source']],'explanation_sources':notes,'status':'找到说明线索，是否解释本差异须语义复核' if notes else '未定位口径差异说明；不直接认定原文件没有说明'})
        context=t.get('project_context',{})
        context_name=context.get('project_name','')
        norm=lambda value:re.sub(r'人工配合机械|人工|机械|[（）()\s]','',str(value or ''))
        if context_name:
            name=norm(context_name)
            for other in tables:
                if other['standard_id'] not in ('T1','T4'):continue
                rows=[row for row in other['rows'] if not row['total'] and not row['placeholder'] and not row['hierarchy']['has_children'] and len(norm(row['values'].get('name')) or '')>=4 and (name==norm(row['values']['name']) or name in norm(row['values']['name']) or norm(row['values']['name']) in name)]
                if not rows:continue
                matched_table=True;changes=[];ctx_sources=t.get('project_context_sources',[])
                a_qty=tr.numeric(context.get('quantity'));b_qty=[tr.numeric(row['values'].get('quantity')) for row in rows]
                units={tr.compact(row['values'].get('unit')) for row in rows}
                if a_qty is not None and all(v is not None for v in b_qty) and len(units)==1 and tr.compact(context.get('unit')) in units:
                    total=sum(b_qty)
                    if a_qty!=total:changes.append({'field':'工程量','a':str(a_qty),'b':str(total),'kind':'同名或近义候选数量差异'})
                total_rows=[row for row in t['rows'] if row['total'] and row['values'].get('amount')]
                if len(total_rows)==1 and 'amount' in other['mapping'] and 'amount' in t['mapping']:
                    a=tr.in_yuan(total_rows[0]['values']['amount'],tr.money_unit(t['header'][t['mapping']['amount']]))
                    bs=[tr.in_yuan(row['values'].get('amount'),tr.money_unit(other['header'][other['mapping']['amount']])) for row in rows]
                    if a is not None and all(v is not None for v in bs) and a!=sum(bs):changes.append({'field':'工程造价(元)','a':str(a),'b':str(sum(bs)),'kind':'候选范围、舍入及费用口径须核对'})
                notes=[x for x in explanations if abs((x['page'] or 0)-t['page'])<=1 or abs((x['page'] or 0)-other['page'])<=1]
                differences.append({'name':context_name,'match_method':'工程名去前缀/包含关系形成候选，非已确认同工序','differences':changes,'sources':ctx_sources+[r['source'] for r in total_rows]+[r['source'] for r in rows],'explanation_sources':notes,'status':'对应关系尚待确认；未发现可比差异或比较条件不足，不要求凭空补差异说明' if not changes else '有对应候选与说明线索，需核对范围及说明是否充分' if notes else '有对应候选，未定位口径说明；不是无差异或违规结论'})
        if not matched_table:unmatched.append({'table_id':t['id'],'title':t['title'],'page':t['page'],'project_context':t.get('project_context',{}),'status':'未取得同名或已确认别名的测算分项，不作无差异结论'})
    return {'volume_unmatched_items':unmatched,'department_documents':documents,'department_references':references,'department_links':links,'unmatched_references':[r for r in references if not any(l['reference']==r for l in links)],'volume_headers':volumes,'volume_tables':assignments,'volume_differences':differences,'boundary':'候选关联不证明文件或印章真实；OCR未核对只作候选，不纳入确定性取数。'}
