"""P3结构化归一和P4分项勾稽。原值、单位、来源与未决条件均保留。"""
import re
from collections import defaultdict
from decimal import Decimal

def enrich(tables,cfg,raw_blocks):
    from table_review import blank_cell,compact,numeric
    byid={b.get('block_id'):b for b in raw_blocks}
    dictionaries=cfg.get('value_aliases',{})
    for t in tables:
        raw=(byid.get(t['id'],{}).get('table') or {})
        spans=raw.get('merge_spans',[])
        cells=raw.get('cells',[])
        headers=[compact(label) for label in t['header']]
        ranges=t.get('header_ranges',[])
        shifts={}
        if t['standard_id']=='T1':
            populated=[cells[r['row']-1] for r in t['rows']]
            for key in ('price','amount'):
                col=t['mapping'].get(key)
                if (col is not None and col>=2 and not headers[col-1] and not headers[col-2]
                    and not any(col<len(r) and not blank_cell(r[col]) for r in populated)
                    and sum(col-1<len(r) and numeric(r[col-1]) is not None for r in populated)>=3
                    and not any(col-2<len(r) and not blank_cell(r[col-2]) for r in populated)):
                    shifts[key]=col-1
        seq_col=next((i for i,h in enumerate(headers) if h=='序号'),None)
        def field_cell(source,col):
            if col is None or col>=len(source):return ''
            direct=source[col]
            if not blank_cell(direct):return direct
            candidates={i for start,end in ranges if start<=col<=end
                        for i in range(start,min(end+1,len(source))) if not blank_cell(source[i])}
            return source[candidates.pop()] if len(candidates)==1 else direct
        checkbox={}
        if t['standard_id']=='T5':
            starts=[(i,key) for i,h in enumerate(headers) for key,pattern in
                    [('work_content',r'拟务工工种|拟务工岗位'),('category',r'群众类型|群众类别|人员类型')]
                    if re.match(pattern+r'/',h)]
            for n,(start,key) in enumerate(starts):
                stop=starts[n+1][0] if n+1<len(starts) else len(headers)
                labels={}
                for i in range(start,stop):
                    label=headers[i].split('/')[-1]
                    if re.match('备注|说明|签字|签名|联系电话',label):break
                    if label:labels[i]=label
                if len(labels)>1:checkbox[key]=labels
        t['checkbox_fields']=list(checkbox)
        project_col=t['mapping'].get('project_name')
        project_cols=[project_col] if project_col is not None else []
        if t['standard_id']=='T3':
            for span in spans:
                sr,sc=span['row_start'],span['col_start']
                if sr<len(cells) and sc<len(cells[sr]) and re.sub(r'\s+','',str(cells[sr][sc] or ''))=='工程名称':
                    project_cols=list(range(span['col_start'],span['col_end']+1));break
            prior=next((p for p in tables if p['id']==t.get('continued_from')),None)
            if prior and prior.get('project_name_columns') and len(project_cols)<=1:project_cols=prior['project_name_columns'][:]
            t['project_name_columns']=project_cols
        byrow={r['row']:r for r in t['rows']}
        t['merge_geometry_available']='merge_spans' in raw
        stack=[];section=None
        for row in t['rows']:
            row['original_values']=dict(row['values']);row['inherited_fields']={};row['merge_references']={}
            source=cells[row['row']-1] if row['row']<=len(cells) else []
            for field,col in t['mapping'].items():
                if field=='wage' and row['values'].get('pricing_basis'):continue
                if blank_cell(row['values'].get(field)) and not blank_cell(value:=field_cell(source,shifts.get(field,col))):
                    row['values'][field]=str(value).strip()
            for field,labels in checkbox.items():
                selected=[label for i,label in labels.items() if i<len(source)
                          and compact(source[i]) in ('√','✓','✔','☑','是','有','1')]
                if selected:row['values'][field]='、'.join(selected)
                elif compact(row['values'].get(field)) in ('√','✓','✔','☑','是','有','1'):
                    row['values'].pop(field)
            for span in spans:
                start=span['row_start']+1;end=span['row_end']+1
                if not start<row['row']<=end or start not in byrow:continue
                for key,col in t['mapping'].items():
                    if span['col_start']<=col<=span['col_end'] and not row['values'].get(key) and byrow[start]['values'].get(key):
                        row['merge_references'][key]={'row':start,'value':byrow[start]['values'][key],'basis':'合并单元格组值，禁止当各行独立值重复加总'}
                        if key not in ('name','project_name','unit','village','category','intention'):continue
                        row['values'][key]=byrow[start]['values'][key]
                        row['inherited_fields'][key]={'row':start,'value':row['values'][key],'basis':'原PDF合并单元格范围'}
            field_names=set(cfg['field_aliases'])|set(row['values'])
            row['field_states']={}
            for key in field_names:
                v=row['values'].get(key)
                state=('value' if key=='pricing_basis' or key in checkbox and v else 'not_listed' if key in checkbox
                       else 'column_absent' if key not in t['mapping']
                       else 'blank' if v is None or str(v).strip()=='' else 'not_listed' if blank_cell(v)
                       else 'zero' if re.fullmatch(r'[+-]?0+(?:\.0+)?',str(v).strip()) else 'value')
                col=t['mapping'].get(key)
                row['field_states'][key]={'state':state,'raw':row['original_values'].get(key),'value':v,'header':t['header'][col] if col is not None and col<len(t['header']) else None}
            row['normalized_values']={}
            for key in ('name','project_name','intention'):
                value=row['values'].get(key,'');matches=[standard for standard,aliases in dictionaries.get(key,{}).items() if value==standard or value in aliases]
                row['normalized_values'][key]=matches[0] if len(matches)==1 else value
            if t['standard_id']=='T3' and project_cols:
                path=[];ri=row['row']-1;kind=''
                for col in project_cols:
                    label=str(cells[ri][col] or '').strip() if ri<len(cells) and col<len(cells[ri]) else ''
                    origin=ri
                    if not label:
                        for span in spans:
                            if span['row_start']<=ri<=span['row_end'] and span['col_start']<=col<=span['col_end']:
                                origin=span['row_start'];label=str(cells[origin][span['col_start']] or '').strip();break
                    clean=re.sub(r'\s+','',label)
                    if clean in ('合计','总计'):kind='grand';continue
                    if clean=='小计':kind=kind or 'subtotal';continue
                    if label and (not path or path[-1]['value']!=label):path.append({'column':col,'value':label,'source_row':origin+1})
                if path:
                    row['project_path']=path
                    value=path[-1]['value'];matches=[s for s,aliases in dictionaries.get('project_name',{}).items() if value==s or value in aliases]
                    row['cross_project_name']=matches[0] if len(matches)==1 else value
                    row['cross_project_basis']='工程名称合并表头列与原PDF合并单元格范围；保留完整层级'
                if kind:row['cross_total_level']=kind
            seq=str(field_cell(source,seq_col) or row['raw'].split('|')[0]).strip()
            seq=seq.rstrip('、.．')
            if re.fullmatch(r'[（(][一二三四五六七八九十]+[）)]',seq):seq=seq[1:-1]
            valid=bool(re.fullmatch(r'\d+(?:[.．]\d+)*',seq))
            chinese=bool(re.fullmatch(r'[一二三四五六七八九十]+',seq))
            parent=None
            if chinese:
                section=row['row'];stack=[]
            if valid:
                parts=seq.replace('．','.').split('.')
                parent_seq='.'.join(parts[:-1])
                parent=next((number for number,label in reversed(stack) if label==parent_seq),None) if parent_seq else section
                stack.append((row['row'],seq.replace('．','.')))
            row['hierarchy']={'sequence':seq if valid or chinese else None,'parent_row':parent,'level':1 if chinese else len(seq.replace('．','.').split('.'))+(1 if section else 0) if valid else None,'status':'父编号未先出现，待核' if valid and '.' in seq and parent is None else '明确编号' if valid or chinese else '未明确，不猜层级'}
            row['source']={'table_id':t['id'],'page':t['page'],'row':row['row'],'quote':row['raw']}
        if t['standard_id']=='T1' and 'amount' in t['mapping']:
            amount_col=t['mapping']['amount']
            name_col=t['mapping'].get('name')
            name_ranges=[(start,end) for start,end in ranges if name_col is not None and start<=name_col<=end]
            def name_span(span):
                return name_col is not None and (span['col_start']<=name_col<=span['col_end'] or
                      any(start<=span['col_start']<=span['col_end']<=end for start,end in name_ranges))
            vertical=[s for s in spans if s['row_start']<s['row_end'] and
                        (name_span(s) or s['col_start']<=amount_col<=s['col_end'])]
            for span in sorted(vertical,key=lambda s:(not s['col_start']<=amount_col<=s['col_end'],s['row_end']-s['row_start'])):
                fragments=[byrow[i] for i in range(span['row_start']+1,span['row_end']+2) if i in byrow]
                names=[r for r in fragments if not blank_cell(r['original_values'].get('name')) or
                       not blank_cell(r['values'].get('name')) and 'name' not in r['inherited_fields']]
                if len(fragments)<2 or len(names)!=1 or any(r.get('layout_fragment_of') or r.get('layout_sources') or r['total'] for r in fragments):continue
                anchor=names[0]
                other=[r for r in fragments if r is not anchor]
                if any(r['hierarchy']['sequence'] for r in other):continue
                numbers={key:[r['values'][key] for r in fragments if not blank_cell(r['values'].get(key))]
                         for key in ('quantity','price','amount')}
                if not all(len(numbers[k])==1 and numeric(numbers[k][0]) is not None for k in ('quantity','price')):continue
                if len(numbers['amount'])>1 or numbers['amount'] and numeric(numbers['amount'][0]) is None:continue
                if not numbers['amount'] and 'amount' not in anchor['merge_references']:continue
                units=[r['values']['unit'] for r in fragments if not blank_cell(r['values'].get('unit')) and 'unit' not in r['inherited_fields']]
                if not units:continue
                restored={k:v[0] for k,v in numbers.items() if v}
                restored['unit']=''.join(units)
                anchor['values'].update(restored)
                for key,value in restored.items():
                    anchor['merge_references'].pop(key,None)
                    anchor['field_states'][key].update(state='value',value=value)
                anchor['layout_sources']=[r['source'] for r in other]
                for r in other:r['layout_fragment_of']=anchor['row']
            for span in vertical:
                if not span['col_start']<=amount_col<=span['col_end']:continue
                row=byrow.get(span['row_start']+1)
                if row and not row.get('layout_fragment_of') and not row['hierarchy']['sequence'] and all(
                    blank_cell(row['values'].get(k)) for k in ('name','quantity','price')
                ) and numeric(row['values'].get('amount')) is not None:
                    row['row_kind']='合并金额组'
        for row in t['rows']:
            row['hierarchy']['has_children']=any(r['hierarchy']['parent_row']==row['row'] for r in t['rows'])
    return tables

def cross_items(tables,cfg):
    import project_reconciliation
    return project_reconciliation.cross_items(tables,cfg)


def _legacy_cross_items(tables,cfg):
    groups=defaultdict(lambda:defaultdict(list))
    for t in tables:
        if t['standard_id'] not in ('T1','T3','T4'):continue
        for r in t['rows']:
            if r['total'] or r['placeholder']:continue
            name=r.get('normalized_values',{}).get('project_name') or r.get('normalized_values',{}).get('name') or ''
            name=re.sub(r'\s+','',name)
            if name:groups[name][t['standard_id']].append((t,r))
    out=[]
    for name,g in groups.items():
        refs=[r['source'] for rows in g.values() for t,r in rows]
        status='待补对应表';reason='同名分项未覆盖T1/T3/T4，保留原名，不模糊强配'
        if set(g)=={'T1','T3','T4'}:
            status='已关联，口径待核';reason='三表同名仅证明对应线索；工程量、工日和金额不同维度不直接相等'
        comparisons=[]
        if 'T3' in g and 'T4' in g:
            import table_review as tr
            def money(t,r):
                col=t['mapping'].get('wage')
                return tr.in_yuan(r['values'].get('wage'),tr.money_unit(t['header'][col])) if col is not None else None
            detail=[(t,r) for t,r in g['T3'] if r['values'].get('name') and r['values'].get('wage') not in ('',None)]
            # 分项汇总行可没有工种；有明细时仅累加明细，避免汇总与明细重复。
            selected=detail or [(t,r) for t,r in g['T3'] if r['values'].get('wage') not in ('',None)]
            a=[money(t,r) for t,r in selected]
            b=[money(t,r) for t,r in g['T4']]
            if a and all(x is not None for x in a) and len(b)==1 and b[0] is not None:
                delta=sum(a,Decimal(0))-b[0];tolerance=Decimal(str(cfg['thresholds']['cross_table_tolerance_yuan']))
                comparisons.append({'formula':'同分项T3报酬-T4分项报酬','left_yuan':float(sum(a,Decimal(0))),'right_yuan':float(b[0]),'sources':[r['source'] for t,r in selected+g['T4']], 'difference_yuan':float(delta),'tolerance_yuan':float(tolerance),'status':'一致' if abs(delta)<=tolerance else '不一致'})
        if 'T1' in g and 'T4' in g:
            import table_review as tr
            def cost(t,r):
                col=t['mapping'].get('amount')
                return tr.in_yuan(r['values'].get('amount'),tr.money_unit(t['header'][col])) if col is not None else None
            leaves=[(t,r) for t,r in g['T1'] if not r['hierarchy']['has_children']]
            # 同名分项唯一汇总行本身就是可比造价；其子工序不得再叠加。
            if len(g['T1'])==1:leaves=list(g['T1'])
            a=[cost(t,r) for t,r in leaves];b=[cost(t,r) for t,r in g['T4']]
            if a and all(x is not None for x in a) and len(b)==1 and b[0] is not None:
                delta=sum(a,Decimal(0))-b[0];tol=Decimal(str(cfg['thresholds']['cross_table_tolerance_yuan']))
                comparisons.append({'formula':'同分项T1末级金额求和-T4分项造价','left_yuan':float(sum(a,Decimal(0))),'right_yuan':float(b[0]),'sources':[r['source'] for t,r in leaves+g['T4']], 'difference_yuan':float(delta),'tolerance_yuan':float(tol),'status':'一致' if abs(delta)<=tol else '不一致'})
        if 'T1' in g and 'T3' in g:
            import table_review as tr
            labor=[(t,r) for t,r in g['T1'] if r.get('work_type')=='labor' and not r['hierarchy']['has_children']]
            workers=[r for t,r in g['T3'] if r['values'].get('name') and r.get('work_type')!='machine']
            quantities=[tr.numeric(r['values'].get('quantity')) for t,r in labor]
            days=[tr.numeric(r['values'].get('days')) for r in workers]
            units={r['values'].get('unit','') for t,r in labor}
            if quantities and days and len(units)==1 and '' not in units and all(x is not None for x in quantities+days) and sum(days,Decimal(0))>0:
                unit=next(iter(units))
                if not re.match(r'^\d{2,}',unit):
                    value=sum(quantities,Decimal(0))/sum(days,Decimal(0));ranges=[v for k,v in cfg['daily_quantity_ranges'].items() if k in name]
                    state='未配置唯一当地基准，不判合理性' if len(ranges)!=1 else '区间内' if Decimal(str(ranges[0][0]))<=value<=Decimal(str(ranges[0][1])) else '超出已配置区间，需人工认定'
                    comparisons.append({'formula':'同工序人工工程量÷总工日','value':float(value),'unit':unit+'/工日','status':state})
        if comparisons:
            status='存在勾稽差异' if any(c['status']=='不一致' for c in comparisons) else '已完成可比字段核算'
            reason='按字段含义和单位分别核算投资与报酬；未取得的可比字段不推定一致，工程量不与工日直接比较'
        out.append({'comparisons':comparisons,'name':name,'status':status,'reason':reason,'table_types':sorted(g),'sources':refs})
    return out
