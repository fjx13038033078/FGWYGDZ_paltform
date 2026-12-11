"""六类工程表逻辑拼接与T1/T3/T4勾稽，不使用会计恒等式。

参考 RockyproJiang/annual-report-financial-analyzer 的分层、范围及证据设计；
工程算法为本平台独立实现。来源及MIT许可见 THIRD_PARTY_NOTICES.txt。
"""
import re
from collections import defaultdict
from decimal import Decimal

PROTOCOL='project-reconciliation-20261209-r1'


def _name(value):
    # 只处理排版符号；不擅自把“挡土墙”“护坡”等近义工程视为同一项。
    return re.sub(r'\s+','',str(value or '')).replace('（','(').replace('）',')')


def logical_tables(tables):
    byid={t['id']:t for t in tables}
    groups={}
    for t in tables:
        root=t;seen=set()
        while root.get('continued_from') in byid and root['id'] not in seen:
            seen.add(root['id']);prev=byid[root['continued_from']]
            if prev.get('standard_id')!=root.get('standard_id') or prev.get('review_scope',{}).get('id')!=root.get('review_scope',{}).get('id'):
                break
            root=prev
        t['logical_table_id']=root['id']
        scope=t.get('review_scope') or {'id':'document','label':'当前文档（未区分卷册）'}
        t['review_scope']=scope
        g=groups.setdefault(root['id'],{'id':root['id'],'title':root['title'],'standard_id':root.get('standard_id'),
                                      'scope':scope,'table_ids':[],'pages':[],'rows':[]})
        g['table_ids'].append(t['id']);g['rows'].extend(t['rows'])
        if t['page'] not in g['pages']:g['pages'].append(t['page'])
        for r in t['rows']:
            r['source']['scope_id']=scope['id']
            r['source']['logical_table_id']=root['id']
            # 原行几何存在则携带；无几何时只保留已知页码，不编坐标。
            if r.get('bbox'):r['source']['bbox']=r['bbox']
    # T3具名小计行之后的工种属于该工序；只添加勾稽分组元数据，不填改原单元格。
    for g in groups.values():
        if g['standard_id']!='T3':continue
        active=None
        for r in g['rows']:
            if r.get('cross_project_name'):
                active=r['cross_project_name'];continue
            project=r.get('normalized_values',{}).get('project_name') or r['values'].get('project_name','')
            job=r['values'].get('name','')
            if project:
                active=project
                r['cross_project_name']=project
                r['cross_project_basis']='本行明确工程名称'
            elif active and job and not r['total'] and any(r['values'].get(k) not in ('',None) for k in ('days','rate','wage')):
                r['cross_project_name']=active
                r['cross_project_basis']='同一逻辑表中上一具名工序/小计的后续工种行，至下一具名工程止'
            elif r['total'] and not project:
                active=None
    return list(groups.values())


def _rows(tables):
    groups=defaultdict(list)
    for t in tables:
        if t['standard_id'] not in ('T1','T3','T4') or t.get('placeholder'):continue
        scope=t.get('review_scope') or {'id':'document','label':'当前文档（未区分卷册）'}
        for r in t['rows']:
            if r['placeholder'] or r.get('layout_fragment_of'):continue
            vals=r.get('normalized_values',{})
            name=r.get('cross_project_name') or vals.get('project_name') or vals.get('name') or ''
            # 工序具名的小计可以直接比较，不能与其工种子行重复相加。
            if r['total'] and not (t['standard_id']=='T3' and vals.get('project_name')):continue
            if name:groups[(scope['id'],_name(name))].append((t,r))
    return groups


def _value(rows, kind, field):
    import table_review as tr
    selected=[(t,r) for t,r in rows if t['standard_id']==kind]
    if not selected:return None,[],f'缺少{kind}对应分项'
    if any(t.get('review_scope',{}).get('id')=='unassigned' for t,r in selected):
        return None,[r['source'] for t,r in selected],f'{kind}卷册归属未确认，暂不比较'
    roots={t.get('logical_table_id',t['id']) for t,r in selected}
    if len(roots)>1:return None,[r['source'] for t,r in selected],f'{kind}同名分项位于多张独立表，版本/用途待确认，未累加'
    if kind=='T3':
        summaries=[(t,r) for t,r in selected if r['total'] or not r['values'].get('name')]
        grand=[(t,r) for t,r in summaries if r.get('cross_total_level')=='grand']
        if len(grand)==1:summaries=grand
        if len(summaries)==1:selected=summaries
        elif len(summaries)>1:return None,[r['source'] for t,r in selected],f'{kind}同名小计不唯一，未累加'
    elif len(selected)!=1:
        return None,[r['source'] for t,r in selected],f'{kind}同名行不唯一，须按父分项确认，未累加'
    values=[];sources=[]
    for t,r in selected:
        col=t['mapping'].get(field)
        header=t['header'][col] if col is not None else ''
        value=tr.in_yuan(r['values'].get(field),tr.money_unit(header))
        sources.append(dict(r['source'],table_title=t['title'],column=header,
                            source_value=r['values'].get(field),value_yuan=float(value) if value is not None else None))
        origin=t.get('ocr_provenance') or {}
        if origin and not (origin.get('confirmed') or origin.get('confirmation_reason')):
            return None,sources,f'{kind}原表为未确认的OCR结果'
        if field in r.get('merge_references',{}):
            return None,sources,f'{kind}金额为合并组值，未重复计入'
        if value is None:return None,sources,f"{kind}缺少可确认的{ {'amount':'金额','wage':'劳务报酬金额'}.get(field,field)}数值或金额单位"
        values.append(value)
    return sum(values,Decimal(0)),sources,''


def cross_items(tables,cfg):
    import table_review as tr
    logical_tables(tables)
    out=[];tol=Decimal(str(cfg['thresholds'].get('cross_item_tolerance_yuan',100)))
    for (scope_id,name),rows in _rows(tables).items():
        scope=rows[0][0]['review_scope'];checks=[]
        for metric,formula,left_kind,left_field,right_kind,right_field in (
            ('工程造价','工程量测算表金额 − 投资概算表造价','T1','amount','T4','amount'),
            ('劳务报酬','用工测算表报酬 − 投资概算表报酬','T3','wage','T4','wage')):
            sides=[[(t,r) for t,r in rows if t['standard_id']==kind]
                   for kind in (left_kind,right_kind)]
            if not any(sides):continue
            fields=(left_field,right_field)
            has_value=[any(not tr.blank_cell(r['values'].get(field)) or field in r.get('merge_references',{})
                           for t,r in side) for side,field in zip(sides,fields)]
            if not any(has_value):
                continue
            if not all(has_value):
                missing=[kind+('该项未列可比取值' if side else '未定位同口径分项')
                         for kind,side,present in zip((left_kind,right_kind),sides,has_value) if not present]
                checks.append({'formula':formula,'metric':metric,'scope_id':scope_id,
                               'sources':[r['source'] for side in sides for _,r in side],
                               'status':'未完成核算','missing_fields':missing,'reason':'；'.join(missing)})
                continue
            left,le,lerr=_value(rows,left_kind,left_field);right,right_refs,rerr=_value(rows,right_kind,right_field)
            missing=[s for s in (lerr,rerr) if s]
            c={'formula':formula,'metric':metric,'scope_id':scope_id,'sources':le+right_refs,'status':'未完成核算' if missing else '一致',
               'missing_fields':missing,'reason':'；'.join(missing),'tolerance_yuan':float(tol)}
            if not missing:
                diff=left-right
                c.update(left_yuan=float(left),right_yuan=float(right),difference_yuan=float(diff),
                         relative_difference=None if right==0 else float(abs(diff/right)),
                         status='一致' if abs(diff)<=tol else '不一致',
                         reason=f'{metric}：{left/10000:g} 万元 − {right/10000:g} 万元 = {diff/10000:g} 万元（容差 {tol/10000:g} 万元）。')
            checks.append(c)
        # 工程量与工日不是同一量纲，只计算同工序单日工程量，不假装三表所有数值相等。
        labor=[(t,r) for t,r in rows if t['standard_id']=='T1' and r.get('work_type')=='labor' and not r['hierarchy']['has_children']]
        workers=[(t,r) for t,r in rows if t['standard_id']=='T3' and not r['total'] and r['values'].get('name') and r.get('work_type')!='machine']
        quantities=[tr.numeric(r['values'].get('quantity')) for t,r in labor]
        days=[tr.numeric(r['values'].get('days')) for t,r in workers]
        units={r['values'].get('unit','') for t,r in labor}
        unique_labor={t.get('logical_table_id',t['id']) for t,r in labor}
        unique_workers={t.get('logical_table_id',t['id']) for t,r in workers}
        if quantities and days and (len(unique_labor)>1 or len(unique_workers)>1):
            checks.append({'formula':'同工序人工工程量÷总工日','metric':'单日工程量','status':'未完成核算','scope_id':scope_id,
                           'reason':'同名工序存在多张独立表，未将其工程量或工日相加','sources':[r['source'] for t,r in labor+workers]})
        elif quantities and days and scope_id!='unassigned' and None not in quantities+days and len(units)==1 and '' not in units and sum(days)>0:
            unit=next(iter(units))
            if not re.match(r'^\d{2,}',unit):
                value=sum(quantities)/sum(days);ranges=[v for k,v in cfg['daily_quantity_ranges'].items() if k in name]
                state='未配置唯一当地基准，不判合理性' if len(ranges)!=1 else '区间内' if Decimal(str(ranges[0][0]))<=value<=Decimal(str(ranges[0][1])) else '超出已配置区间，需人工认定'
                checks.append({'formula':'同工序人工工程量÷总工日','metric':'单日工程量','value':float(value),'unit':unit+'/工日','status':state,'scope_id':scope_id,'sources':[r['source'] for t,r in labor+workers]})
        compared=[c for c in checks if c['status'] in ('一致','不一致')]
        state='存在勾稽差异' if any(c['status']=='不一致' for c in compared) else '已完成可比字段核算' if compared else '待补对应表' if len({t['standard_id'] for t,r in rows})<3 else '未完成核算'
        out.append({'name':name,'scope':scope,'scope_id':scope_id,'status':state,
                    'reason':'限定同卷册、同分项、同单位；多版本不相加，小计与明细不重复；缺字段逐式保留。',
                    'table_types':sorted({t['standard_id'] for t,r in rows}),
                    'sources':[r['source'] for t,r in rows],'comparisons':checks})
    return out


def total_checks(tables,cfg):
    """同卷册T3/T4的明确合计比较；未取得合计时不以明细猜总额。"""
    import table_review as tr
    scoped=defaultdict(lambda:defaultdict(list))
    for t in tables:
        if t['standard_id'] not in ('T3','T4') or t.get('placeholder'):continue
        scoped[t['review_scope']['id']][t['standard_id']].append(t)
    out=[];tolerance=Decimal(str(cfg['thresholds']['cross_table_tolerance_yuan']))
    if not cfg['checks'].get('cross_wage',True):return out
    for scope,types in scoped.items():
        pair={};sources=[];missing=[]
        for sid in ('T3','T4'):
            if scope=='unassigned':missing.append(sid+'卷册归属未确认');continue
            part=types[sid];roots={t['logical_table_id'] for t in part}
            if len(roots)!=1:
                missing.append(sid+'未取得唯一逻辑表及总额');continue
            explicit=[(t,r) for t in part for r in t['rows'] if re.search(r'(?:^|\|)\s*(?:总计|合计)\s*(?:\||$)',r['raw']) and not r['placeholder']]
            if not explicit and sid=='T4':
                explicit=[(t,r) for t in part for r in t['rows'] if re.match(r'^\s*[一二三四五六七八九十]+\s*\|',r['raw']) and re.search('工程费用|建安费用|建筑安装工程费',r['values'].get('name',''))]
            amounts=[]
            for t,r in explicit:
                col=t['mapping'].get('wage');unit=tr.money_unit(t['header'][col]) if col is not None else ''
                value=tr.in_yuan(r['values'].get('wage'),unit)
                if value is not None:amounts.append((value,r['source']))
            if len(amounts)!=1:missing.append(sid+'未取得唯一明确报酬合计（缺行、缺单位或存在多个合计）')
            else:pair[sid]=amounts[0][0];sources.append(amounts[0][1])
        check={'scope_id':scope,'scope':next(iter(types.values()))[0]['review_scope'] if types else {'id':scope},
               'formula':'同卷册T3劳务报酬合计−T4劳务报酬合计','sources':sources,'missing_fields':missing,
               'status':'未完成核算','reason':'；'.join(missing)}
        if not missing:
            delta=pair['T3']-pair['T4']
            check.update(left_yuan=float(pair['T3']),right_yuan=float(pair['T4']),difference_yuan=float(delta),
                         tolerance_yuan=float(tolerance),status='一致' if abs(delta)<=tolerance else '不一致')
        out.append(check)
    return out
