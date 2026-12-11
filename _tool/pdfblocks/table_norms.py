"""逐条执行表名对照的六类规范，结果仅提醒，不自动扣分。"""
import re,hashlib

def check(report,cfg):
    out=[];tables=report['tables']
    def add(code,t,message,row=None):
        refs=[{'table_id':t['id'],'page':t['page'],'quote':t['title']}]+t.get('caption_sources',[])
        if row:refs.append(row['source'])
        out.append({'id':hashlib.sha256((code+t['id']+str(row['row'] if row else '')).encode()).hexdigest()[:20],'code':code,'rule':'S7' if code=='T4_LEAF_QUANTITY_PRICE' else 'P2/P4','kind':'对照表规范提醒','message':message,'table_id':t['id'],'page':t['page'],'row':row['row'] if row else None,'quote':row['raw'] if row else t['title'],'sources':refs,'basis':cfg['source']})
    for t in tables:
        sid=t['standard_id'];title=t.get('matching_title') or t['title'];fields=t['mapping']
        std=next((s for s in cfg['tables'] if s['id']==sid),{})
        t['normative_basis']=std.get('normative_notes','')
        if sid=='T4':
            if not (re.search('概算|估算|预算',title) and re.search('投资|汇总',title)):add('T4_NAME_ELEMENTS',t,'表名未同时明确概算/估算/预算及投资汇总含义，核对原名；不因别名命中自动认定规范')
            if 'wage' not in fields:add('T4_WAGE_COLUMN',t,'未识别到单列劳务报酬列；核对表头和解析覆盖')
            names=[r['values'].get('name','') for r in t['rows'] if not r['total'] and not r['placeholder']]
            large=('工程费用','建筑安装工程费','工程建设其他费','其他费用','预备费','工程建设费')
            if names and all(n in large for n in names):add('T4_ONLY_CATEGORIES',t,'仅定位到费用大类，未见分部分项；核对是否有概算分册明细')
        if sid=='T1':
            t['table_purpose']='含单位/数量/单价/金额的工程量测算' if all(k in fields for k in ['unit','quantity','price','amount']) else '字段未齐，工程量汇总与测算用途待甄别'
        if sid=='T3':
            t['job_process_check']='岗位与工程名称均已映射，仍须逐工序核对匹配性' if 'project_name' in fields else '未取得独立工程名称字段，岗位与工序对应待补证'
        if sid=='T5' and re.search(r'XX年|XX月|××年|××月',t['title'],re.I):add('T5_SAMPLE_DATE',t,'占位年月台账表样不算正式台账')
        if sid=='T6':
            summary=bool(re.search('主材|主要材料|人材机汇总',t['title']))
            indices={i for i,h in enumerate(t['header']) if re.search(r'定额|子目|编号|编码',h)}
            codes=[]
            for row in t['rows']:
                if row['total'] or row['placeholder'] or not row['values'].get('name'):continue
                cells=[re.sub(r'\s+','',v) for v in row['raw'].split('|')]
                match=next((cells[i] for i in sorted(indices) if i<len(cells)
                            and re.search(r'^(?:借|换|补|套)?(?:[A-Z]+\d*|\d+)[-－—.]\d+',cells[i],re.I)),None)
                if match:codes.append(match)
            t['quota_detail_status']=('分册汇总附表' if summary else
                f'已定位 {len(codes)} 条定额子目，原表预留空行已略过。' if codes else '概算附表，按原表实填项目列示。')
            t['same_volume_tables']=[{'id':x['id'],'title':x['title'],'page':x['page'],'relation':'同报告已登记；同分册关系须有目录或附件编号证明'} for x in tables if x['id']!=t['id'] and re.search('主材|主要材料|人材机',x['title'])]
    return out
