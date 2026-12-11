"""可追溯的跨材料取证与专项收入检查；不把检索命中当作业务通过。"""
import re
from decimal import Decimal

VERSION='veto-evidence-20261126-r1'

def text(block):
    if block.get('type')=='table':
        return '\n'.join(' | '.join(str(c or '') for c in row) for row in (block.get('table') or {}).get('cells',[]))
    return block.get('text') or ''

def ref(block,quote=None):
    out={'page':block.get('page_pdf'),'block_id':block.get('block_id'),'quote':quote if quote is not None else text(block)}
    if (block.get('ocr_provenance') or {}).get('automatic_review_ocr'):
        out.update(automatic_review_ocr=True,ocr_provenance=block['ocr_provenance'],navigation_only=True,validity_pending=True)
    if block.get('evidence_status') in ('ocr_pending','ocr_text_confirmed') and 'material' in block:
        out.update(evidence_status=block['evidence_status'],material=block['material'],identity=block['identity'],
                   title_page=block['title_page'],ocr_provenance=block['ocr_provenance'])
    return out

def policy(block):
    return block.get('role') in ('policy_quote','toc') or any(x in ' '.join(block.get('chapter_path') or []) for x in ('政策依据','负面清单说明','编制依据','政策解读'))

def volume_map(vols):
    if isinstance(vols,dict) and 'vols' in vols:return {v['key']:v for v in vols['vols']}
    return vols or {}

def pages_of(volume):
    result=set()
    for span in (volume or {}).get('pages',[]):
        if isinstance(span,(list,tuple)) and span:result.update(range(int(span[0]),int(span[-1])+1))
    return result

def project_names(blocks):
    names=[]
    for b in blocks:
        if policy(b):continue
        raw=text(b)
        for m in re.finditer(r'(?:^|\n)\s*(?:\d+(?:\.\d+)*[.、．]?\s*)?项目名称\s*[：:]\s*([^。；：:]{4,140}?(?:项目|工程))(?=\s*(?:$|[。；]|\d+[.、．]|项目代码|项目业主|建设单位|建设地点))',raw):
            value=re.sub(r'\s+','',m[1]).strip('：:')
            if re.search(r'XX|××|某某|某县',value,re.I):continue
            if value not in names:names.append(value)
    return names

def document_text(block):
    """能用于正文判断的文字；人工核对 OCR 只确认转录，不确认公文效力。"""
    origin=block.get('ocr_provenance') or {}
    return (block.get('type')=='text' and not policy(block) and not block.get('review_candidate')
            and block.get('evidence_status')!='ocr_pending' and not origin.get('automatic_catalog_only')
            and (origin.get('automatic_review_ocr') or origin.get('confirmed') is not False)
            and (not origin or origin.get('automatic_review_ocr') or origin.get('confirmed') is True or bool(origin.get('confirmation_reason'))))

def document_ref(block,quote=None):
    evidence=ref(block,quote)
    if block.get('ocr_provenance'):
        evidence.update(evidence_status='ocr_text_confirmed',validity_pending=True,
                        ocr_provenance=block['ocr_provenance'])
    return evidence

def document_subjects(blocks):
    """独立的申报/报告名称字段，保留折行全称；不从公文自述推回本项目。"""
    names=set()
    for b in blocks:
        if not document_text(b) or b.get('source_kind') in ('approval','ky_pf','cs_pf'):continue
        names.update(project_names([b]))
        val=re.sub(r'\s+','',text(b))
        m=re.match(r'(?:[（(]?[一二三四五六七八九十\d.]+[）).、]?)?项目名称[：:]'
                   r'([^。；：:]{2,110}?(?:项目|工程))(?=$|[。；，,]|申请|项目业主|[一二三四五六七八九十\d]+[.、])',val)
        if m and not re.search(r'XX|××|某某|某县',m[1],re.I):names.add(m[1])
    return names

def fiscal_proof(blocks):
    # 同页题名、所列项目、发文部门与时间须相互支撑；免评说明还要有明确的决定。
    title_rx=re.compile(r'(?:免[于予]|不再|无需)(?:进行|开展)?财政(?:预算|投资)?评审[^。；：:]{0,16}(?:说明|通知|函)'
                        r'|财政(?:预算|投资)?评审(?:报告|意见|结论)')
    decided=r'(?:免[于予]|不再|无需)(?:进行|开展)?财政(?:预算|投资)?评审'
    pages={}
    for b in blocks:
        if document_text(b) and b.get('page_pdf') is not None:
            pages.setdefault(b['page_pdf'],[]).append(b)
    for page,bs in pages.items():
        parts=[re.sub(r'\s+','',text(b)) for b in bs]
        for i,s in enumerate(parts):
            head=re.split(r'[。；：:]',s,1)[0][:180]
            title=title_rx.search(head)
            if (not title or not (head.startswith(('关于','财政','不再','免于','免予','无需'))
                                  or re.match(r'^[^，,；。《》]{2,24}财政局(?:文件)?关于',head))
                    or re.search(r'申请出具|拟提供|引用|附件清单|《',head[:title.start()])):continue
            names=document_subjects(b for b in blocks if b.get('page_pdf')!=page)
            if len(names)!=1:continue
            name=next(iter(names))
            joined=''.join(parts)
            dated=bool(re.search(r'20\d{2}年\d{1,2}月|[〔\[［（(]20\d{2}[〕\]］）)]\d+号',joined))
            auto=any((b.get('ocr_provenance') or {}).get('automatic_review_ocr') for b in bs)
            if (name not in joined or not re.search(r'财政局|财政(?:投资|预算)?评审中心|人民政府',joined)
                    or not dated and not auto):continue
            if re.search(decided,title[0]):
                body=s[title.end():]+''.join(parts[i+1:])
                decisions=[c for c in re.split(r'[。；]',body) if re.search(decided,c) and
                           not re.search(r'拟|建议|若|如需|是否|可(?:以)?(?:免|不再)|不予免',c)]
                if not any(name in c or (re.search(r'(?:本|该|上述|以上|这[两二三四\d]个)项目',c)
                                         and not re.search(r'另一个|其他项目|除外|不包括',c))
                           or (name in head and re.match(r'(?:经(?:研究|我局研究)[，,]?)?(?:决定)?'+decided,c))
                           for c in decisions):continue
            refs=[document_ref(b) for b in [bs[i],*(x for j,x in enumerate(bs) if i!=j and parts[j])]]
            issuer=re.match(r'[^。；：:《》]{2,22}?(?:财政局|财政评审中心)',joined)
            for e in refs:e.update(document_identified=True,listed_project=name,issuer_name=issuer[0] if issuer else '',date_readable=dated)
            return refs
    return []

def approval(blocks,vols):
    """标题可为合并批复；文号、正文可跨页，正文必须覆盖本项目可研。"""
    names=project_names(blocks)
    candidates=[];proof=[]
    volume_pages=pages_of(volume_map(vols).get('ky_pf'))
    title_rx=re.compile(r'(?:^|\n)\s*(关于[^\n。；]{2,180}(?:可行性研究报告|可研报告|初步设计|实施方案)[^\n。；]{0,40}批复)')
    for b in blocks:
        if policy(b):continue
        m=title_rx.search(text(b))
        if not m:continue
        page=b.get('page_pdf')
        window=[x for x in blocks if page is not None and page<=x.get('page_pdf',-1)<=page+3 and not policy(x)]
        # 遇到后一个独立批复即截断，不能借用下一份文号或正文。
        later=[x['page_pdf'] for x in window if x['page_pdf']>page and title_rx.search(text(x))]
        if later:window=[x for x in window if x['page_pdf']<min(later)]
        numbered=[ref(x) for x in window if re.search(r'[〔\[（(]20\d{2}[〕\]）)]\s*\d+\s*号',text(x))]
        target=r'(?:可行性研究报告|可研报告|建设|实施)' if re.search(r'可行性研究报告|可研报告',m[1]) else r'(?:可行性研究报告|可研报告)'
        body=[ref(x) for x in window if re.search(r'(?:同意|批准|予以批复)[^。；]{0,120}'+target,re.sub(r'\s+','',text(x)))]
        joined=re.sub(r'\s+','','\n'.join(text(x) for x in window))
        identified=len(names)==1 and names[0] in joined
        candidates.append(ref(b,m[1]))
        if identified and numbered and body:proof=[ref(b,m[1]),*numbered,*body];break
    return {'verified':bool(proof),'evidence':proof or candidates,'candidate_pages':sorted(volume_pages|{x['page'] for x in candidates if x['page']}),'project_names':names,
            'status':'pass' if proof else 'manual','reason':'已定位本项目可研批复标题、文号及批准正文；允许合并批复和跨页正文，印章效力另行核验。' if proof else '未取得可确认的本项目可研批复。须区分解析未覆盖、扫描未核或确实未提供；不能仅凭未检出判缺件。',
            'missing_type':None if proof else 'parsing_or_attachment_unverified'}

SOURCE_LABELS={'report':'可研/初设文本','approval':'批复','application':'投资建议计划/申报表','basic':'基本情况表','unknown':'材料归属待核'}

def source_of(b,vols):
    explicit=b.get('source_kind')
    if explicit in SOURCE_LABELS:return explicit
    heading=' '.join(b.get('chapter_path') or [])
    if re.search('基本情况表',heading):return 'basic'
    if re.search('投资建议计划|项目申报表',heading):return 'application'
    m=volume_map(vols);page=b.get('page_pdf')
    if any(page in pages_of(m.get(k)) for k in ('ky_pf','cs_pf')):return 'approval'
    if any(page in pages_of(m.get(k)) for k in ('ky_text','cs_design')):return 'report'
    return 'unknown'

FIELDS=[('labor','计划吸纳务工人数','people',r'(?:计划|拟|预计)?(?:吸纳|带动)(?:当地|本地|项目村)?(?:农村)?(?:群众|劳动力)?(?:务工|就业)?(?:人数|数量)?'),
 ('wage','劳务报酬规模','money',r'(?:劳务报酬(?:总额|规模|共计|合计)?|拟发放劳务报酬)'),
 ('total','项目总投资','money',r'(?:项目)?总投资(?:额)?'),
 ('central','申请中央资金','money',r'(?:申请(?:上级|中央)(?:以工代赈)?(?:资金)?|中央预算内投资|中央资金)'),
 ('construction','建设内容及规模','text',r'(?:主要)?建设内容(?:及规模)?'),
 ('organization','务工组织模式','text',r'(?:群众)?务工组织(?:模式|方式)|劳务组织(?:模式|方式)'),
 ('location','建设地点','text',r'(?:项目)?建设地点'),
 ('duration','建设工期','months',r'(?:项目)?(?:建设工期|建设期|实施工期)')]

def consistency(blocks,vols):
    rows=[];all_refs=[];hard=[];pending=[]
    for key,label,kind,pattern in FIELDS:
        facts=[]
        for b in blocks:
            if policy(b):continue
            source=source_of(b,vols)
            for clause in re.split(r'[。；\n]',text(b)):
                compact=re.sub(r'\s+','',clause)
                scope='actual' if re.search(r'实际(?:吸纳|带动|发放|完成)',compact) else 'planned'
                if kind=='text':rx=pattern+r'\s*[：:]\s*([^。；\n]{2,160})'
                else:rx=pattern+r'[^0-9。；]{0,18}(\d[\d,]*\.?\d*)\s*'+('人' if kind=='people' else '(万元|元)' if kind=='money' else '(个月|月|年)')
                for match in re.finditer(rx,clause if kind=='text' else compact):
                    if kind=='text':
                        value=re.sub(r'\s+','',match[1]);value=re.sub('公开招标|招投标','招标',value);value=re.sub('村民自建方式|村级自建','村民自建',value)
                    else:
                        value=Decimal(match[1].replace(',',''))
                        if kind=='money' and match[2]=='元':value/=10000
                        if kind=='months' and match[2]=='年':value*=12
                        value=str(value.normalize())
                    item={'source':source,'source_label':SOURCE_LABELS[source],'scope':scope,'value':value,**ref(b,clause.strip())}
                    if item not in facts:facts.append(item)
        bysource={s:[x for x in facts if x['source']==s and x['scope']=='planned'] for s in SOURCE_LABELS}
        distinct={s:sorted({x['value'] for x in xs}) for s,xs in bysource.items() if xs}
        known={s:v for s,v in distinct.items() if s!='unknown'}
        unambiguous=len(known)>=2 and all(len(v)==1 for v in known.values())
        state='manual';reason='未取得至少两类材料的同口径唯一值；原文线索保留，不据此认定一致或违规。'
        if unambiguous:
            values=[v[0] for v in known.values()]
            if len(set(values))==1:state='pass';reason='已提取的跨材料同口径值一致；未提供来源仍标未取得。'
            elif kind=='money':
                difference=max(map(Decimal,values))-min(map(Decimal,values))
                if difference>1:state='fail';reason='同口径跨材料金额差超过1万元，超过原表各候选容差；需核调整说明及项目归属。'
                else:reason='金额存在差异；原表0容差、差额≥1万元及±1万元口径冲突，暂不自动择一。'
            elif kind in ('people','months'):state='fail';reason='跨材料同口径数值不一致，须核调整说明及项目归属。'
            else:reason='文本表述不同，需按数量单位、建设范围及组织方式确认实质一致性，不以字符串不同直接否决。'
        if any(len(v)>1 for v in distinct.values()):state='manual';reason='同一来源存在多个候选值，须先区分分项、时间或计划/实际口径，再作跨材料判定。'
        row={'id':key,'title':label,'status':state,'reason':reason,'sources':bysource,'values':facts,'unit':'万元' if kind=='money' else '人' if kind=='people' else '月' if kind=='months' else '原文'}
        rows.append(row);all_refs.extend(facts)
        if state=='fail':hard.append(label)
        elif state!='pass':pending.append(label)
    # 批复身份未核实前，来源分类不能充当“本项目同口径”证明。
    identity=approval(blocks,vols)['verified']
    status='fail' if hard and identity else 'manual' if hard or pending or not identity else 'pass'
    reason=('检出同项目跨材料差异：'+ '、'.join(hard)) if hard and identity else '跨材料核对尚待完成：'+ '、'.join(pending or ['批复项目身份']) if status=='manual' else '八类字段已取得跨材料同口径一致证据。'
    return {'status':status,'reason':reason,'comparisons':rows,'evidence':all_refs,'rule_conflicts':[{'source':'Sheet1!K5、M5；05_阈值与维护!B14','issue':'金额差阈值、零容差及±1万元相互冲突；差异落入争议区间时待确认'}]}

def income_review(blocks,tolerance_percent=5):
    branch_rx={'A':r'公益性岗位|公益岗|管护岗','B':r'折股量化|分红|产业运营|运营收入'}
    candidates={k:[] for k in branch_rx};confirmed={k:[] for k in branch_rx}
    for b in blocks:
        if policy(b):continue
        t=text(b)
        for k,rx in branch_rx.items():
            if not re.search(rx,t):continue
            relevant=[clause for clause in re.split(r'[。；\n]',t) if re.search(rx,clause)]
            if relevant and all(re.search(r'(?:不设置|不涉及|不安排|未设置|不计入|不纳入)',re.sub(r'\s+','',clause)) for clause in relevant):continue
            candidates[k].append(ref(b))
            for sentence in re.split(r'[。；\n]',t):
                flat=re.sub(r'\s+','',sentence)
                if not re.search(rx,flat):continue
                if re.search(r'(?:不|未|不得|无需)[^。；]{0,20}(?:计入|纳入|列入)',flat):continue
                if re.search(r'(?:可|可以|允许|应当|须|可将)[^。；]{0,20}(?:计入|纳入|列入)',flat):continue
                if re.search(r'(?:计入|纳入|列入)[^。；]{0,16}劳务报酬',flat) and re.search(r'本项目|该项目|本工程',flat):confirmed[k].append(ref(b,sentence))
    specs={
      'A':[('A1','岗位工种',r'岗位工种|岗位名称'),('A2','用工规模',r'用工规模|用工人数|吸纳人数'),('A3','工资标准',r'工资标准|报酬标准'),('A4','劳动力来源',r'劳动力来源|务工人员来源'),('A5','年度报酬规模',r'年度(?:务工)?报酬(?:规模|总额)?'),('A6','测算过程',r'测算过程|[×*]'),('A7','资金渠道',r'资金渠道|资金来源'),('A8','承诺函',r'承诺函')],
      'B':[('B1','项目运营主体',r'项目运营主体|运营单位'),('B2','年度分红比例',r'年度分红比例|分红比例'),('B3','产业用工岗位',r'产业用工岗位|岗位名称'),('B4','用工规模',r'用工规模|用工人数|吸纳人数'),('B5','工资标准',r'工资标准|报酬标准'),('B6','劳动力来源',r'劳动力来源|务工人员来源'),('B7','年度报酬测算过程',r'测算过程|分配办法|[×*]')]}
    out=[];calculations=[]
    for k,trigger in confirmed.items():
        if not trigger:continue
        # 不跨另一专项收入分支借数；一个块包含两分支时保留待核。
        scoped=[b for b in blocks if not policy(b) and re.search(branch_rx[k],' '.join(b.get('chapter_path') or [])+' '+text(b))]
        joined='\n'.join(text(b) for b in scoped)
        mixed=any(re.search(branch_rx['B' if k=='A' else 'A'],text(b)) for b in scoped)
        checks=[]
        for id_,title,rx in specs[k]:
            ev=[ref(b) for b in scoped if re.search(rx,text(b))]
            checks.append({'id':id_,'title':title,'status':'manual' if ev else 'insufficient','reason':'已定位要素线索，须核具体值与本分支归属；不以字段名出现代替落实。' if ev else '本分支已解析范围未查找到该要素，待补材料或确认覆盖。','evidence':ev})
        def unique(pattern):
            vals={Decimal(m[1].replace(',','')) for m in re.finditer(pattern,re.sub(r'\s+','',joined))}
            return next(iter(vals)) if len(vals)==1 else None
        people=unique(r'(?:用工规模|用工人数|吸纳人数)[：:为共]*(\d+)人')
        rate=unique(r'(?:工资标准|报酬标准)[：:为共]*(\d[\d,]*\.?\d*)元/(?:人[·/]?)?(?:月|工日|日)')
        time=unique(r'(?:用工期限|工作期限|务工期限|务工天数)[：:为共]*(\d+)个?(?:月|工日|天|日)')
        annual=unique(r'年度(?:务工)?报酬(?:规模|总额)?[：:为共]*(\d[\d,]*\.?\d*)万元')
        rate_units=re.findall(r'(?:工资标准|报酬标准)[：:为共]*\d[\d,]*\.?\d*元/(?:人[·/]?)?(月|工日|日)',re.sub(r'\s+','',joined))
        time_units=re.findall(r'(?:用工期限|工作期限|务工期限|务工天数)[：:为共]*\d+个?(月|工日|天|日)',re.sub(r'\s+','',joined))
        units_ok=bool(rate_units and time_units and len(set(rate_units))==len(set(time_units))==1 and ((rate_units[0]=='月')==(time_units[0]=='月')))
        if k=='A' and not mixed and all(v is not None for v in (people,rate,time,annual)) and units_ok:
            expected=people*rate*time/Decimal(10000);delta=abs(expected-annual);deviation=delta/abs(annual)*100 if annual else Decimal(0) if expected==0 else None
            state='consistent' if deviation is not None and deviation<=Decimal(str(tolerance_percent)) else 'discrepancy'
            calculations.append({'branch':k,'formula':'人数×标准×期限÷10000','inputs':{'people':str(people),'rate_yuan':str(rate),'period':str(time)},'calculated_wan':str(expected),'declared_wan':str(annual),'difference_wan':str(delta),'deviation_percent':str(deviation) if deviation is not None else None,'tolerance_percent':tolerance_percent,'status':state,'sources':[ref(b) for b in scoped]})
            for check in checks:
                if check['id'] in ('A2','A3','A5','A6'):check.update(status='supported' if state=='consistent' else 'needs_review',reason='同分支单位一致，已完成程序复算；年度期限适用性仍须核对。' if state=='consistent' else '程序复算超出容差，属于差异线索，不直接定性造假。')
        if k=='B' and not mixed:
            base=unique(r'(?:年度可分配收益|年度分红基数|可分配收益)[：:为共]*(\d[\d,]*\.?\d*)万元')
            ratio=unique(r'(?:年度分红比例|分红比例)[：:为共]*(\d[\d,]*\.?\d*)%')
            declared=unique(r'(?:年度分红总额|年分红总额|年度分红金额)[：:为共]*(\d[\d,]*\.?\d*)万元')
            if all(v is not None for v in (base,ratio,declared)) and 0<=ratio<=100:
                expected=base*ratio/100;delta=abs(expected-declared)
                deviation=delta/abs(declared)*100 if declared else Decimal(0) if expected==0 else None
                calculations.append({'branch':k,'formula':'年度可分配收益×年度分红比例÷100','inputs':{'base_wan':str(base),'ratio_percent':str(ratio)},'calculated_wan':str(expected),'declared_wan':str(declared),'difference_wan':str(delta),'deviation_percent':str(deviation) if deviation is not None else None,'tolerance_percent':tolerance_percent,'status':'consistent' if deviation is not None and deviation<=Decimal(str(tolerance_percent)) else 'discrepancy','sources':[ref(b) for b in scoped]})
                for check in checks:
                    if check['id']=='B7':check.update(status='supported' if calculations[-1]['status']=='consistent' else 'needs_review',reason='已对同分支年度分红基数、比例、总额进行程序复算；分配办法和可计入口径仍待核。')
        out.append({'id':k,'status':'manual','trigger_evidence':trigger,'checks':checks,'mixed_branch':mixed,'reason':'按分支逐项列出已定位/未查找要素，缺证与明确违规分开；承诺函效力及资金口径待确认。'})
    triggered=bool(out)
    mentions=[e for xs in candidates.values() for e in xs]
    return {'status':'manual' if triggered or mentions else 'pass','reason':'已确认专项收入计入，已分支列出要素、证据与可复算项；待完成要素及材料效力确认。' if triggered else '存在公益岗/分红线索，但尚未确认实际计入劳务报酬，暂不触发缺要素否决。' if mentions else '已解析文本未检出专项收入计入线索，本项暂未触发；不代表未覆盖附件已核查。','calculation_triggered':triggered,'branches':out,'calculations':calculations,'evidence':[e for xs in confirmed.values() for e in xs] or mentions}
