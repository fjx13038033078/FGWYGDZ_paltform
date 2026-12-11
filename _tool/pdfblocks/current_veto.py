"""提前批否决项：条件取证、未取得不等于缺失、政策冲突保留。"""
import re
from decimal import Decimal
import rule_config,veto_evidence,scan_precheck

def result(status,reason,checks=(),evidence=()):
 import preaudit
 return preaudit._special_result(status,reason,list(checks),list(evidence))

def amount_candidates(blocks,key):
 import preaudit
 aliases=list(dict.fromkeys(rule_config.aliases(key)+{'total':['总投资','投资合计'],'central':['申请中央以工代赈资金','申请以工代赈资金','申请以工代赈中央预算内投资','申请以工代赈中央预算内资金','申请上级以工代赈资金','申请上级资金','上级资金','投入中央以工代赈资金','中央预算内以工代赈专项资金','申请中央预算内以工代赈专项资金'],'build':['建筑安装工程费','建筑安装工程费用','工程建设费','建安工程费用'],'other':['工程建设其他费'],'reserve':['预备费','基本预备费'],'wage':['劳务报酬','劳务报酬累计','劳务报酬共计']} .get(key,[])))
 out=[]
 rx='(?:'+'|'.join(re.escape(x) for x in sorted(aliases,key=len,reverse=True))+r')[：:为共计合总额累计用申请估算投资约的]*([0-9][0-9,]*\.?[0-9]*)万元'
 for b in blocks:
  if veto_evidence.policy(b):continue
  raw=veto_evidence.text(b);flat=re.sub(r'\s+','',raw)
  for m in re.finditer(rx,flat):
   before=flat[max(0,m.start()-45):m.start()]
   if key=='wage' and re.search(r'\d{4}年\d{1,2}月|人均|每人|每月|元/工日|元/人日',before):continue
   if key=='central' and re.search(r'不超过|上限|下限|不得超过|单个项目',before):continue
   out.append(dict(value=float(m[1].replace(',','')),page=b.get('page_pdf'),quote=m[0],block_id=b.get('block_id')))
  if b.get('type')!='table':continue
  cells=(b.get('table') or {}).get('cells',[])
  remark_cols={j for row in cells[:3] for j,cell in enumerate(row) if re.search(r'备注|说明',re.sub(r'\s+','',str(cell or '')))}
  for row in cells:
   if key=='central':
    for j in remark_cols:
     if j<len(row):
      rcell=re.sub(r'\s+','',str(row[j] or ''))
      rm=re.search(r'(?:上级(?:以工代赈)?资金|中央(?:财政|预算内)?(?:以工代赈)?资金|申请(?:上级|中央)?(?:资金)?)[^0-9]{0,6}([0-9][0-9,]*\.?[0-9]*)万元',rcell)
      if rm:
       out.append(dict(value=float(rm[1].replace(',','')),page=b.get('page_pdf'),quote='[表备注] '+str(row[j]).strip(),block_id=b.get('block_id')))
   for col,label in enumerate(row):
    label=re.sub(r'\s+','',str(label or ''))
    if label not in aliases:continue
    tail=[str(x or '').strip().replace(',','') for x in row[col+1:]]
    nums=[float(x) for x in tail if re.fullmatch(r'\d+(?:\.\d+)?',x)]
    value=None
    if len(nums)==1:value=nums[0]
    else:
     heads=[(j,str(h)) for head in cells[:6] for j,h in enumerate(head) if str(h or '').strip() in ('合计','总计')]
     indices={j for j,h in heads}
     if len(indices)==1:
      j=indices.pop()
      if j<len(row) and re.fullmatch(r'\d+(?:\.\d+)?',str(row[j] or '').replace(',','').strip()):value=float(str(row[j]).replace(',',''))
    if value is None:continue
    if '万元' in raw:unit=1
    elif re.search(r'单位[：:]?元|金额[（(]元[）)]',raw):unit=.0001
    else:continue
    out.append(dict(value=value*unit,page=b.get('page_pdf'),quote=' | '.join(str(x or '') for x in row),block_id=b.get('block_id')))
 return out

def amounts(blocks,keys):
 values={};conflicts=[]
 for k in keys:
  xs=amount_candidates(blocks,k)
  distinct={round(x['value'],4) for x in xs}
  if len(distinct)>1 and max(distinct)-min(distinct)>.01:conflicts.append(k)
  values[k]=xs[0] if xs else None
 return values,conflicts

def v8(blocks):
 labels={'total':'总投资','central':'申请中央预算内投资／中央资金','other':'工程建设其他费用','reserve':'预备费','build':'建安工程费'}
 vals,conflicts=amounts(blocks,labels)
 by_block={}
 for key in labels:
  for candidate in amount_candidates(blocks,key):
   group=by_block.setdefault(candidate.get('block_id') or ('page',candidate.get('page')),{})
   group.setdefault(key,candidate)
 coherent=next((group for group in by_block.values() if all(key in group for key in labels)),None)
 if coherent:vals={key:coherent[key] for key in labels}
 if not vals['reserve']:
  for b in blocks:
   t=re.sub(r'\s+','',veto_evidence.text(b))
   if not veto_evidence.policy(b) and re.search(r'预备费[^。；，]{0,18}(?:不计取|不计列|不计提|为0)|不(?:计取|计列|计提)预备费',t):vals['reserve']=dict(value=0,page=b.get('page_pdf'),quote=veto_evidence.text(b));break
 checks=[dict(name=labels[k]+('='+str(v['value'])+'万元' if v else '：缺少可确认金额（当前解析未取得），请提供金额、单位及原表位置'),ok=True if v else None,page=v.get('page') if v else None) for k,v in vals.items()]
 ev=[x for x in vals.values() if x];formulas=[]
 for title,keys in [('（总投资－中央资金）＞（其他费＋预备费）',['total','central','other','reserve']),('建安费＞中央资金',['build','central'])]:
  missing=[labels[k] for k in keys if vals[k] is None];bad=[labels[k] for k in keys if k in conflicts]
  if missing:
   name=('缺少'+'、'.join(missing)+'的可确认金额，' if missing else '')+('存在不同数值待核：'+'、'.join(bad)+'；' if bad else '')+'所以公式 '+title+' 无法计算' 
   checks.append(dict(name=name,ok=None,page=None));formulas.append({'formula':title,'status':'unresolved','missing_fields':missing,'conflicting_fields':bad});continue
  v={k:Decimal(str(vals[k]['value'])) for k in keys}
  left=v['total']-v['central'] if 'total' in keys else v['build'];right=v['other']+v['reserve'] if 'other' in keys else v['central'];good=left>right
  relation='＞' if good else '＝' if left==right else '＜'
  expression=(f"{v['total']}－{v['central']}={left} {relation} {v['other']}＋{v['reserve']}={right}" if 'total' in keys else f"{left} {relation} {right}")
  checks.append(dict(name=title+'：'+expression+'；差额='+str(left-right)+'万元；'+('满足' if good else '不满足（严格大于）'),ok=good,page=vals[keys[0]]['page']))
  formulas.append({'formula':title,'inputs_wan':{k:float(x) for k,x in v.items()},'left_wan':float(left),'right_wan':float(right),'difference_wan':float(left-right),'status':'pass' if good else 'fail','conflicting_fields':bad,'sources':[dict(vals[k],input_name=labels[k]) for k in keys]})
 state='fail' if any(f['status']=='fail' for f in formulas) else 'manual' if any(f['status']=='unresolved' for f in formulas) else 'pass'
 reason='；'.join(x['name'] for x in checks[-2:])
 differences=[];amount_alternatives={}
 for k in conflicts:
  candidates=amount_candidates(blocks,k);seen=set();parts=[]
  for x in candidates:
   identity=(round(x['value'],4),x.get('page'))
   if identity in seen:continue
   seen.add(identity);parts.append(str(x['value'])+'万元(p'+str(x.get('page'))+')')
   amount_alternatives.setdefault(k,[]).append(x)
  differences.append(labels[k]+'：'+'、'.join(parts))
 out=result(state,reason,checks,ev);out['calculation_evidence']=formulas;out['amount_differences']=differences
 out['amount_inputs']={key:{'label':labels[key],**(value or {'value':None,'page':None})} for key,value in vals.items()}
 out['amount_alternatives']=amount_alternatives
 out['business_checks']=[{'id':'V8-'+str(i+1),'title':f['formula'],'status':{'unresolved':'manual'}.get(f['status'],f['status']),
                         'reason':checks[5+i]['name'],'evidence':f.get('sources',[]),'calculation':f} for i,f in enumerate(formulas)]
 out['segs']['rules']=[]
 out['segs']['concl']='两条公式均满足，通过' if state=='pass' else '存在不满足的不等式' if state=='fail' else '缺少公式所需金额，需核验' 
 return out


def pipe_specs(blocks):
 refs=[]
 for b in blocks:
  if b.get('type')!='table' or veto_evidence.policy(b):continue
  rows=(b.get('table') or {}).get('cells',[])
  for index,row in enumerate(rows):
   parent=' | '.join(str(x or '') for x in row)
   if '过路管涵' not in parent:continue
   for child in rows[index+1:index+4]:
    text=' | '.join(str(x or '') for x in child)
    m=re.search(r'(?:公称直径|[φΦØ]|DN)\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)',text,re.I)
    if m and ('混凝土管' in text or '管安装' in text):refs.append({'value_mm':float(m[1]),'parent':parent,'evidence':veto_evidence.ref(b,parent+'\n'+text)})
 return refs


def _v6_legacy(blocks):
 if not any(veto_evidence.text(b).strip() for b in blocks):return result('manual','未取得可检索正文或表格，无法核查附件1；请补解析或核对原页')
 cfg=rule_config.rule('V6');conditions=cfg.get('attachment_conditions',{});batch=conditions.get('batch_required',[])
 terms=[t for g in cfg.get('keyword_groups',[]) for t in g.get('any',[])];leads=[];excluded=[];linked_pipes=pipe_specs(blocks)
 coordinate_pages={b.get('page_pdf') for b in blocks if re.search(r'坐标系统|坐标系',veto_evidence.text(b))}
 verified_road_rows=[]
 neg=['不得','严禁','禁止','不包含','不购买','不购置','不建设','不安排','未采用','不采用','没有用于','未用于','不用于']
 for b in blocks:
  raw=veto_evidence.text(b)
  if b.get('page_pdf') in coordinate_pages and len(re.findall(r'\d+\.\d+',raw))>100:
   excluded.append(veto_evidence.ref(b,'地形图坐标及图例，不作为项目建设或采购清单'));continue
  if b.get('role')=='drawing' or re.search(r'-d\d+$',str(b.get('block_id') or '')):continue
  if b.get('type')=='table' and re.search(r'比较项目|比较内容|方案比较|方案比选',' '.join(' '.join(str(x or '') for x in row) for row in (b.get('table') or {}).get('cells',[])[:3])):
   excluded.append(veto_evidence.ref(b,'方案比较表，不作为本项目已选建设或采购清单'));continue
  if b.get('type')=='table':
   rows=(b.get('table') or {}).get('cells',[])
   for hi,header in enumerate(rows[:6]):
    columns=[j for j,x in enumerate(header) if re.fullmatch(r'道路宽度[（(](?:m|米)[）)]',re.sub(r'\s+','',str(x or '')),re.I)]
    if len(columns)!=1:continue
    col=columns[0]
    for row in rows[hi+1:]:
     if col>=len(row):continue
     number=str(row[col] or '').strip()
     if re.fullmatch(r'\d+(?:\.\d+)?',number):verified_road_rows.append({'value':float(number),'page':b.get('page_pdf'),'quote':' | '.join(str(x or '') for x in row),'block_id':b.get('block_id')})
    break
  for sentence in re.split(r'[。；;！？\n]|但(?:是)?|然而',raw):
   flat=re.sub(r'\s+','',sentence)
   hits=[t for t in terms if t in flat]
   if not hits:continue
   if b.get('type')=='table' and not re.search(r'\d',flat) and re.search(r'宽度|高度|口径|直径|深度',flat) and all(t in {'桥梁','护坡','护坡高度','管涵','涵管','圆管涵','道路宽度','路宽','沟渠'} for t in hits):continue
   if set(hits)<= {'道路宽度','路宽'} and b.get('type')=='table' and not re.search(r'道路宽度[^|]{0,8}\d',flat):continue
   if hits==['车辆'] and re.search(r'尾气|交通噪声|运营期|运营期间|行驶|通行|运输车辆|施工车辆|篷布|扬尘',flat) and not re.search(r'购置|购买|采购',flat):excluded.append(veto_evidence.ref(b,sentence.strip()));continue
   if hits==['管涵'] and '过路管涵' in flat and linked_pipes and len({x['parent'] for x in linked_pipes})==1 and not re.search(r'DN|[ΦφØ]|管径|口径|直径',flat,re.I) and all(x['value_mm']<=600 for x in linked_pipes):
    excluded.extend(x['evidence'] for x in linked_pipes);continue
   ref=veto_evidence.ref(b,sentence.strip())
   if veto_evidence.policy(b):excluded.append(ref);continue
   active=[]
   for term in hits:
    prefix=flat[max(0,flat.find(term)-30):flat.find(term)]
    # 否定只作用于同一分句，不能因“不购买车辆”吞掉后面的实际新建内容。
    local_prefix=re.split(r'[，,；;|]',prefix)[-1]
    if not any(n in local_prefix for n in neg):active.append(term)
   if not active:excluded.append(ref);continue
   hits=active
   chapter=' '.join(b.get('chapter_path') or [])
   actual=b.get('type')=='table' or bool(re.search(r'本项目|拟建|新建|购置|购买|建设内容|工程量|工程方案',chapter+' '+flat))
   if not actual:continue
   reasons=[]
   for t in hits:
    if t in batch and not re.search(r'批量|批量购买|批量修建|批量建设',flat):reasons.append(t+'：须确认是否批量，不能仅凭名称认定超投向')
   specs=[(r'桥梁.*?宽(?:度)?(?:为|[：:])?([\d.]+)米',conditions.get('bridge_width_gt_m',4),'桥宽','>'),(r'道路.*?宽(?:度)?(?:为|[：:])?([\d.]+)米',conditions.get('road_width_gt_m',6.5),'道路宽','>'),(r'护坡.*?高(?:度)?(?:为|[：:])?([\d.]+)米',conditions.get('slope_height_gt_m',6),'护坡高度','>'),(r'(?:DN|[ΦφØ])\s*([\d.]+)',conditions.get('pipe_diameter_gt_mm',600),'管涵口径毫米','>')]
   dimensions=[]
   for rx,cap,title,op in specs:
    m=re.search(rx,flat,re.I)
    if m:dimensions.append(f'{title}={m[1]}，附件阈值>{cap}，'+('超出' if float(m[1])>cap else '未超出'))
   if '沟渠' in hits:reasons.append('沟渠须同时核实开挖宽度≥1米且深度≥1米，不能只凭沟渠名称')
   if '桥梁' in hits and not any('桥宽' in x for x in dimensions):reasons.append('缺少可确认桥宽数据，附件条件为超过4米')
   if '护坡' in hits and not any('护坡高度' in x for x in dimensions):reasons.append('缺少可确认护坡高度，附件条件为超过6米')
   diameter=re.search(r'(?:管径|直径|口径)[：:为]?([\d.]+)(毫米|mm|米|m)',flat,re.I)
   if '管涵' in hits and diameter:
    mm=float(diameter[1])*(1000 if diameter[2].lower() in ('米','m') else 1);dimensions.append(f'管涵口径={mm:g}毫米，附件阈值>600，'+('超出' if mm>600 else '未超出'))
   if '管涵' in hits and not any('管涵口径' in x for x in dimensions):reasons.append('缺少可确认管径，附件条件为超过DN600MM')
   if any(t in hits for t in ['就业技能培训补贴','建后管护岗位补贴']):reasons.append('核实补贴资金渠道，不把技能培训活动或工资等同补贴')
   if re.search(r'车辆|机械设备',flat) and not re.search(r'购买|购置',flat):reasons.append('核实是否购置，施工机械使用不等于购置')
   reasons+=dimensions
   if dimensions and all('未超出' in x for x in dimensions) and all(t in ['桥梁','护坡','管涵','道路宽度'] for t in hits):excluded.append(ref);continue
   note='；'.join(reasons) or '须核实际内容与中央资金用途；不得凭关键词直接否决'
   leads.append({'terms':hits,'reason':note,'evidence':ref})
 cap=conditions.get('road_width_gt_m',6.5)
 for x in verified_road_rows:
  if x['value']>cap:leads.append({'terms':['道路宽度'],'reason':f"道路宽度={x['value']}米，超过附件1阈值{cap}米，需核专项说明",'evidence':x})
 if leads:
  grouped={}
  for x in leads:
   name='、'.join(x['terms'])+'：'+x['reason'];g=grouped.setdefault(name,[])
   if x['evidence']['page'] not in g:g.append(x['evidence']['page'])
  checks=[dict(name=name+'（相关页：'+ '、'.join('p'+str(p) for p in pages)+'）',ok=None,page=pages[0]) for name,pages in grouped.items()]
  r=result('manual','附件1相关建设/采购线索待核；核查可研及计划表备注是否说明符合规范、组织当地群众施工并保证质量。',checks,[x['evidence'] for x in leads]);r['negative_list_leads']=leads;r['policy_source']=cfg.get('policy_source');return r
 details=[dict(name='负面清单语境扫描：无待核命中；不要求补齐负面清单内容',ok=True,page=None)]
 if verified_road_rows:details.append(dict(name=f"道路宽度按米列读取，共{len(verified_road_rows)}行，范围{min(x['value'] for x in verified_road_rows):g}—{max(x['value'] for x in verified_road_rows):g}米，均未超过{cap}米",ok=True,page=verified_road_rows[0]['page']))
 return result('pass','已解析范围未发现可确认的附件1超投向建设或采购线索；已排除表头和通行车辆语境；扫描附件覆盖及实际资金用途另核。',details,verified_road_rows+excluded[:15])


def _v6_context(blocks):
 import negative_policy
 # 未核OCR和工程图不能混入正式文字核查。
 usable=[b for b in blocks if b.get('evidence_status')!='ocr_pending' and not b.get('review_candidate')]
 r=_v6_legacy(usable)
 measures=negative_policy.dimensions(usable)
 leads=r.get('negative_list_leads',[])
 dimension_terms={'桥梁','小桥','桥涵','护坡','护坡高度','管涵','涵管','圆管涵','道路宽度','路宽','沟渠','水泥硬化路'}
 remaining=[]
 for lead in leads:
  ev=lead['evidence']
  local=[m for m in measures if m['evidence'].get('block_id')==ev.get('block_id') and
         (negative_policy.flat(m['evidence']['quote'])==negative_policy.flat(ev['quote']))]
  if local and all(not m['exceeded'] for m in local) and set(lead['terms'])<=dimension_terms:
   continue
  remaining.append(lead)
 # 表格标题不必重复“桥梁宽度”，从列名取到的实测超限同样进入核查。
 for m in measures:
  if m['exceeded']:
   remaining.append({'terms':[m['title']],'reason':m['reason'],'evidence':m['evidence']})
 if remaining or leads:
  grouped={}
  for lead in remaining:
   key='、'.join(lead['terms'])+'：'+lead['reason']
   grouped.setdefault(key,[]).append(lead['evidence'])
  checks=[dict(name=name,ok=None,page=evs[0].get('page')) for name,evs in grouped.items()]
  checks.extend(dict(name=m['reason'],ok=True,page=m['evidence'].get('page')) for m in measures if not m['exceeded'])
  brief='；'.join(name+'（'+ '、'.join('p'+str(e.get('page')) for e in evs if e.get('page'))+'）' for name,evs in grouped.items())
  r=result('manual' if remaining else 'pass',
           '负面清单语境扫描：'+brief if remaining else '按原表单位核查，未命中附件1的尺寸条件。',
           checks,[lead['evidence'] for lead in remaining]+[m['evidence'] for m in measures])
 if not remaining and r['status']=='pass':
  summary='负面清单语境扫描：无待核命中；不要求补齐负面清单内容'
  checks=[dict(name=summary,ok=True,page=None)]+[d for d in r['detail'] if d['name']!=summary]
  r=result('pass','已解析范围未发现可确认的附件1超投向建设或采购线索；已排除政策引述、否定内容、方案比较表及施工通行车辆语境。扫描附件覆盖及实际资金用途另核。',checks,r['evidence'])
 r.update(negative_list_leads=remaining,parameter_checks=measures,
          exception_candidates=negative_policy.exception_evidence(usable),
          policy_source=rule_config.rule('V6').get('policy_source'),
          policy_source_sha256=rule_config.rule('V6').get('policy_source_sha256'))
 if remaining:
  guidance='专项说明待核：可研正文及投资建议计划备注须针对命中内容说明符合国家规范、组织当地群众施工的具体措施、保证质量；备注不少于30字。不得以通用承诺直接放行。'
  r['segs']['rules']=['上述具体内容须核实际建设/采购、中央资金用途及针对性专项说明；说明要求详见核验详情。']
  r['exception_review']={'status':'manual','reason':guidance,'candidates':r['exception_candidates']}
 return r

def v6(blocks,vols=None):
 import construction_scope
 import funding_destinations
 if vols:
  entries=vols.get('vols',list(vols.values())) if isinstance(vols,dict) else vols
  one_project=len(veto_evidence.project_names(blocks))==1
  merged=one_project and veto_evidence.volume_map(vols).get('cs_pf',{}).get('status')=='merged'
  ranges=[(('可研／初设合并阶段' if merged else '可研阶段' if v['key'] in ('ky_text','ky_pf') else '初设阶段') if one_project else v['title'],a,z) for v in entries if isinstance(v,dict) and v.get('key') in ('ky_text','cs_design','ky_pf','cs_pf') for a,z in v.get('pages',[])]
  blocks=[dict(b,_v6_stage=({'feasibility':'可研阶段','design':'初设阶段'}.get(b.get('stage')) if b.get('text_identity_verified') else None)
               or next((title for title,a,z in ranges if a<=b.get('page_pdf',0)<=z),'阶段未明确')) for b in blocks]
  if merged:
   name=veto_evidence.project_names(blocks)[0]
   blocks=[dict(b,_v6_stage='可研／初设合并阶段') if b['_v6_stage']=='阶段未明确' and name in re.sub(r'\s+','',veto_evidence.text(b)) else b for b in blocks]
 base=_v6_context(blocks)
 delivery={}
 if any('施工队' in re.sub(r'\s+','',veto_evidence.text(b)) for b in blocks if not veto_evidence.policy(b)):
  import v79_depth
  methods=v79_depth.v9(blocks,vols or {}).get('organization_contexts',{}).get('methods',[])
  self_build=[r for r in methods if r.get('method')=='村民自建' and not r.get('validity_pending')]
  external=[r for r in methods if r.get('method') in ('竞争性磋商','竞争性谈判','公开招标','邀请招标','招标','单一来源','委托代建')
            and not r.get('validity_pending')]
  explicit_no=[veto_evidence.ref(b) for b in blocks if veto_evidence.document_text(b)
               and re.search(r'(?:本项目|本工程)[^。；]{0,12}(?:不采用|未采用|不实行|不属于)村民自建',re.sub(r'\s+','',veto_evidence.text(b)))]
  explicit_self=[veto_evidence.ref(b) for b in blocks if veto_evidence.document_text(b)
                 and re.search(r'(?:本项目|本工程)(?:的施工|建设|施工)?(?:明确|实际|决定)?(?:采用|实行|按)村民自建(?:方式|模式|[。；，]|$)',re.sub(r'\s+','',veto_evidence.text(b)))]
  self_build+=explicit_self
  external+=explicit_no
  delivery=dict(mode='non_self' if external and not self_build else 'self' if self_build and not external else 'unknown',
                evidence=(external+self_build)[:4])
 items=funding_destinations.evaluate(blocks,base,delivery=delivery)
 ordered=sorted(enumerate(items,1),key=lambda pair: funding_destinations.policy_part(pair[1]['family']))
 items=[x for _,x in ordered]
 hits=[x for x in items if x['status']=='命中']
 pending=[x for x in items if x['status']=='待核']
 state='fail' if hits else 'manual' if pending or not items else 'pass'
 raw_count=len({(r['evidence'].get('block_id'),r['evidence'].get('row'),r['evidence'].get('quote')) for x in items for r in x.get('records',[])})
 inventory='、'.join(dict.fromkeys(x['family'] for x in items))
 verdict=f'命中负面清单{len(hits)}项，不通过。' if hits else f'未发现已确认命中项，仍有{len(pending)}项条件待确认，暂不认定全部通过。' if pending else '未命中负面清单，通过。'
 reason='本项目已识别的建设及支出内容：'+inventory+'。'+verdict if items else '未取得可确认的实际资金用途明细，无法完成负面清单核查；请核对建设内容、投资概算及采购清单。'
 issues=[]
 for x in hits+pending:
  problem=[c for c in x['checks'] if c['status']!='未命中']
  anchor=next((e for c in problem for e in c.get('evidence',[])),x['evidence'])
  issues.append(x['stage']+'·'+x['purpose']+f"（p{anchor.get('page')}）："+'；'.join(dict.fromkeys(c['reason'] for c in problem)))
 if issues:reason+=' '.join(issues)
 checks=[dict(name=x['purpose']+'；资金渠道：'+x['funding_source']+'；'+('金额：'+'、'.join(a['value']+a['unit'] for a in x['amounts'])+'；' if x['amounts'] else '本条未取得明确金额；')+'；'.join(c['reason'] for c in x['checks']),ok=False if x['status']=='命中' else None if x['status']=='待核' else True,page=x['evidence'].get('page')) for x in items]
 checks=list({(x['name'],x['ok']):x for x in checks}.values())
 out=result(state,reason,checks,[r for x in items for r in x.get('evidence_refs',[x['evidence']])])
 out.update({k:base[k] for k in ('parameter_checks','policy_source','policy_source_sha256','exception_candidates') if k in base})
 out['funding_destinations']=items
 out['construction_scope']=construction_scope.extract(blocks)
 out['business_checks']=[dict(id='V6-'+str(i),title=x['stage']+'·'+x['purpose'],status='fail' if x['status']=='命中' else 'needs_review' if x['status']=='待核' else 'supported',reason='；'.join(c['reason'] for c in x['checks']),evidence=x['evidence_refs'],policy_part=funding_destinations.policy_part(x['family'])) for i,x in ordered]
 if not any(x['family']=='施工队' for x in items):
  readable=any(veto_evidence.document_text(b) for b in blocks) or bool(items)
  out['business_checks'].insert(next((i for i,c in enumerate(out['business_checks']) if c['policy_part']>5),len(out['business_checks'])),
   dict(id='V6-construction-team',title='施工队',status='supported' if readable else 'needs_review',policy_part=5,
        reason='已解析的项目材料中未检出“施工队”。' if readable else '未取得可检索的项目材料。',evidence=[]))
 out['funding_summary']=dict(source_records=raw_count,grouped_items=len(items),hit_items=len(hits),pending_items=len(pending),categories=list(dict.fromkeys(x['family'] for x in items)))
 out['funding_review_protocol']=funding_destinations.PROTOCOL
 if any(x['family']!='施工队' for x in hits) or base.get('exception_candidates'):
  out['exception_review']={'status':'manual','reason':'命中内容的专项说明另行人工核验；备注不少于30字，通用承诺不能自动覆盖本次命中结论。','candidates':base['exception_candidates']}
 out['negative_list_leads']=[{'terms':[x['purpose']],'reason':'；'.join(c['reason'] for c in x['checks']),'evidence':x['evidence']} for x in items if x['status']!='未命中']
 out['segs']['concl']='命中负面清单，不通过' if hits else '资金用途或负面清单条件待人工核验' if state=='manual' else '已核用途未命中负面清单，通过'
 return out


def v1(blocks,vols,candidates=()):
 import preaudit
 # 使用配置别名与明确表列取数；供原有V1公式使用。
 original=preaudit.find_amount
 def finder(bs,key,limit=3):return amount_candidates(bs,key)[:limit] or original(bs,key,limit)
 proof=veto_evidence.fiscal_proof(blocks)
 text_only=any(e.get('validity_pending') for e in proof)
 r=preaudit._eval_v1(blocks,vols,amount_finder=finder,fiscal_refs=[] if text_only else proof)
 if proof and not text_only:
  r['detail'][2]['evidence']=proof
 if not proof or text_only:
  fiscal=[scan_precheck.cite(b,r'(?:不再|免[予于]|无需)(?:进行)?财政(?:预算)?评审') for b in candidates if b['material_kind']=='fiscal']
  # 保留试算结果，但不把“未检出”或条件试算展示成已满足的正式条件。
  r['detail'][2].update(name='财政评审报告或“不再评审”说明：两种材料有一份有效件即可，请人工核对。',ok=None)
  conditional=r['detail'][3]
  if conditional.get('ok') is not None:
   conditional.update(name='条件试算（仅在确认两种材料均未提供时适用）：'+conditional['name'],ok=None)
  r['ok']=sum(d['ok'] is True for d in r['detail'])
  r['reason']='；'.join(d['name'].rstrip('。') for d in r['detail'])+'。'
  r['segs']['data']=[d for d in r['segs']['data'] if not d['t'].startswith('评审材料：')]
  r['segs']['data'].append(dict(t='财评报告或“不再评审”说明：请人工核对',p=None,miss=True))
  r['segs']['rules']=[x for x in r['segs']['rules'] if '文件 / 评审报告' not in x]+['有有效财评报告或不再评审说明→不触发90%；二者确认均无→中央资金/建安费≤90%；当前材料状态未核实→条件试算待核']
  # 金额区间或40%真实不满足仍为fail；90%分支试算超标标为高风险待核
  independent_fail=any(x.get('ok') is False for x in r['detail'][:2])
  cond_over='超 ' in str(r['detail'][3].get('name','')) or any('→ 不满足' in x for x in r['segs']['rules'] if '≤' in x)
  if not independent_fail:
   r['status']='manual'
   if cond_over:
    r['risk_tier']='high_risk'
    r['segs']['concl']='高风险待核：中央资金占建安费超90%上限，若无财评报告或“不再评审”说明将触发一票否决'
   else:
    r['segs']['concl']='需人工核验财评材料状态；'+('90%分支试算未超标' if conditional.get('evidence') else '缺少试算所需金额')
   r['segs']['kind']='mid'
  else:
   r['risk_tier']='confirmed_fail'
   r['segs']['concl']='中央资金规模或劳务报酬比例不满足；90%分支仍仅为条件试算'
  if fiscal or text_only:
   if text_only:
    fiscal=proof
    msg=f"已识别本项目财评／免评说明 p{proof[0]['page']}；出具机关：{proof[0].get('issuer_name') or '见原文'}；正文已列本项目及免评决定，签章与豁免效力仍须核原件。"
    if (proof[0].get('ocr_provenance') or {}).get('stamp_candidate'):
     msg+=' 原图可见红色印章候选；仅定位图像，不认定印章真伪。'
   else:
    msg=f"{scan_precheck.LABEL}：{scan_precheck.describe(fiscal)}；请核所列项目、机关及签章。"
   r['detail'][2].update(name=msg,page=fiscal[0]['page'],quote=fiscal[0]['quote'],evidence=fiscal)
   r['segs']['data'][-1]=dict(t=msg,p=fiscal[0]['page'],q=fiscal[0]['quote'])
   r['reason']='；'.join(d['name'].rstrip('。') for d in r['detail'])+'。'
   r['evidence']=fiscal+r['evidence']
   r['need_human']=True
 # 深度核查1：校验可研批复正文是否明确载明申请中央资金额度
 vmap=veto_evidence.volume_map(vols)
 ky_pf_pages=veto_evidence.pages_of(vmap.get('ky_pf'))
 if ky_pf_pages:
  import v3_sources
  ky_pf_blks=v3_sources.documents(blocks).get('feasibility') or [b for b in blocks if b.get('page_pdf') in ky_pf_pages]
  pf_central=amount_candidates(ky_pf_blks,'central')
  if not pf_central:
   rx=r'(?:申请)?(?:中央|上级)(?:预算内)?(?:资金|投资)[：:为约]*[\d.]+万元'
   hits=[scan_precheck.cite(b,rx) for b in candidates if b['material_kind']=='approval' and b['stage']=='feasibility' and re.search(rx,scan_precheck.flat(b['text']))]
   msg=(f"批复资金条款（{scan_precheck.LABEL}，p{hits[0]['page']}）："+re.search(rx,scan_precheck.flat(hits[0]['quote']))[0] if hits else '可研批复正文未明确载明申请中央资金额度（限当前可读范围，请核批复原件）')
   page=hits[0]['page'] if hits else min(ky_pf_pages)
   r['evidence'].extend(hits)
   r['detail'].append(dict(name=msg,ok=None,page=page))
   r['segs']['data'].append(dict(t=msg,p=page))
   r['reason']=r['reason']+'；'+msg
 # 深度核查2：若同时包含可研与初设两阶段，分别测算各阶段中央资金/建安费比例（防阶段口径混算）
 ky_txt_pages=veto_evidence.pages_of(vmap.get('ky_text'))
 cs_txt_pages=veto_evidence.pages_of(vmap.get('cs_design'))
 if ky_txt_pages and cs_txt_pages:
  cap=Decimal(str(rule_config.threshold('central_to_build_max_percent',90)))
  fiscal_unknown=not proof or text_only
  phase_results=[]
  for label,code,pages in (('可研','feasibility',ky_txt_pages),('初设','design',cs_txt_pages)):
   stage=[b for b in blocks if b.get('page_pdf') in pages and not veto_evidence.policy(b)]
   # Prefer named report figures; table amounts remain usable when text does not state them.
   native_text=[b for b in stage if veto_evidence.document_text(b) and not re.search(r'批复的主要|批复内容|前期批复|可研批复(?:中|为|明确)',veto_evidence.text(b)[:100])]
   central=amount_candidates(native_text,'central') or amount_candidates(stage,'central')
   build=amount_candidates(native_text,'build') or amount_candidates(stage,'build')
   refs=[]
   status='manual'
   if central and build and build[0]['value']>0:
    # Same report, same stage. Keep both input roles in the evidence links.
    amount=Decimal(str(central[0]['value'])); base=Decimal(str(build[0]['value']))
    ratio=amount/base*100
    refs=[dict(central[0],input_name=label+'中央资金'),dict(build[0],input_name=label+'建安费')]
    reason=f'申请中央资金{amount:g}万元 ÷ 建安工程费{base:g}万元＝{ratio:.2f}%；{cap:g}%对应{base*cap/100:.2f}万元。'
    if ratio<=cap:
     status='pass'
     reason+='未超过该阶段90%条件上限。'
    elif not fiscal_unknown:
     status='not_applicable'
     reason+='已定位适用财评材料，比例条件未触发。'
    else:
     fiscal_absent=[]
     for block in native_text:
      for clause in re.split(r'[。；]',veto_evidence.text(block)):
       flat=re.sub(r'\s+','',clause)
       if (re.search(r'(?:本项目|本工程).{0,18}(?:未提供|未出具|未提交|未取得|未附)',flat)
               and re.search(r'财政(?:预算)?评审报告',flat) and re.search(r'不再(?:进行)?财政(?:预算)?评审',flat)
               and not re.search(r'若|如未|是否|待核|可提供',flat)):
        fiscal_absent.append(veto_evidence.ref(block,clause))
     if fiscal_absent:
      status='fail'
      reason+='材料明确这两类财评文件均未提供，且本阶段比例超限，不满足。'
      refs+=fiscal_absent[:1]
     else:
      reason+='在两类财评材料均未提供的条件下试算超限；有效财评材料尚待核实。'
   else:
    fields='、'.join(name for name,data in [('申请中央资金',central),('建安工程费',build)] if not data or name=='建安工程费' and data[0]['value']<=0)
    reason='未定位本阶段可计算的'+fields+'。'
   phase_results.append(dict(id='V1-limit-'+code,title=label+'阶段中央资金占建安费',status=status,
                             reason=reason,evidence=refs))
  r['stage_ratio_checks']=phase_results
 # 深度核查3：识别劳务报酬中“建设期 + 公益性岗位”拆分构成线索
 for b in blocks:
  if veto_evidence.policy(b):continue
  fl=re.sub(r'\s+','',veto_evidence.text(b))
  m_split=re.search(r'(?:建设期|中央资金)[^。；\n]{0,18}?(\d+(?:\.\d+)?)\s*万(?:元)?[^。；\n]{0,16}?[+＋加和与][^。；\n]{0,16}?公益性?岗位[^。；\n]{0,16}?(\d+(?:\.\d+)?)\s*万(?:元)?',fl)
  if m_split:
   sp_note=f'劳务报酬含公益岗位拆分线索：建设期/中央 {m_split.group(1)} 万元 + 公益岗位 {m_split.group(2)} 万元'
   r['detail'].append(dict(name=sp_note,ok=None,page=b.get('page_pdf')))
   r['segs']['data'].append(dict(t=sp_note,p=b.get('page_pdf'),q=m_split.group(0)))
   break
 # 只校验V1实际使用的区间及比例；不将其他工种分项金额混作总额冲突。
 return r

def _feasibility_approval(blocks,vols):
 """识别批复本体；卷别定位只是提示，仍须标题、发文与批复正文互证。"""
 import approval_ocr
 automatic=approval_ocr.proof(blocks)
 if automatic:return automatic
 # 原生PDF与扫描件共用同项目、同阶段的公文边界；不能让原生分块退回旧的题名关键词判定。
 import v3_sources
 document=v3_sources.documents(blocks).get('feasibility',[])
 if document:
  return dict(verified=True,text_verified=True,authenticity_verified=False,validity_pending=False,
              status='pass',missing_type=None,
              reason='已定位本项目可研批复题名、发文机关、文号及连续批准正文；确认文件存在，签章真实性与文书效力另核。',
              evidence=[veto_evidence.ref(b) for b in document])
 clean=[b for b in blocks if veto_evidence.document_text(b)]
 checked=[b for b in clean if b.get('ocr_provenance')]
 # 图纸目录专用 OCR 或尚未核准的候选不得进入旧的“标题+文号+正文”证明链。
 blocks=[b for b in clean if not b.get('ocr_provenance')]
 proof=veto_evidence.approval(blocks,vols)
 if proof['verified']:return proof
 report=veto_evidence.pages_of(veto_evidence.volume_map(vols).get('ky_text'))
 # 确认了首页文字可定位具体文件，但不表示已核准签章/原件效力。
 for b in checked:
  s=re.sub(r'\s+','',b['text'])
  head=re.split(r'[：:。；]',s,1)[0][:220]
  m=scan_precheck.APPROVAL.search(head)
  if (not m or m['subject'] not in ('可行性研究报告','可研报告') or
      re.search(r'《|目录|依据|引用|已取得|拟报|拟附',head[:m.start()]) or
      re.search(r'申请|请示',head[m.end():])):continue
  proj=veto_evidence.document_subjects(x for x in clean if x['page_pdf']!=b['page_pdf'] and
                                        (not report or x['page_pdf'] in report))
  source=veto_evidence.document_ref(b)
  match=len(proj)==1 and next(iter(proj)) in m[0]
  issuer=re.search(r'行政审批(?:服务管理|服务)?局|发展(?:和|与)?改革(?:局|委员会)|发改委|人民政府',head[:m.start()])
  number=re.search(r'[〔\[［（(]20\d{2}[〕\]］）)]\d+号',head[:m.start()])
  # 请示标题/发文号和抄送单位都不是批准决定；必须有本件的发文号、正文。
  body_text=re.sub(r'《[^》]{0,180}》','',s[m.end():])
  decision=any(re.search(r'(?:同意|批准|准予|予以批复)[^。；]{0,60}?(?:可行性研究报告|可研报告|项目建设)',c)
               and not re.search(r'不同意|未同意|不予|未获|请予|申请|拟同意|建议同意|提请',c)
               for c in re.split(r'[。；]',body_text))
  complete=bool(match and issuer and number and decision)
  reason=('已定位本项目可研批复的题名、发文机关、文号及批准正文' if complete else
          '已定位可研批复题名，仍需核实项目归属、发文机关、文号与批准正文')
  reason+=f"（p{b['page_pdf']}，OCR 文字已核对）；须核原件、签章与效力。"
  item=dict(proof,verified=False,text_verified=complete,validity_pending=True,status='manual',reason=reason,
            missing_type=None if complete else 'approval_details_unverified',evidence=[source])
  if complete:return item
  if not proof.get('validity_pending'):proof=item
 pages=veto_evidence.pages_of(veto_evidence.volume_map(vols).get('ky_pf'))
 candidates=[b for b in blocks if b.get('page_pdf') in pages and b.get('type')=='text'
             and not veto_evidence.policy(b)]
 if not candidates:return proof
 def flat(b):return re.sub(r'\s+','',veto_evidence.text(b))
 title_rx=r'关于([^。；]{4,100}?项目)(?:可行性研究报告|可研报告)的?批复'
 titles=[(b,m[1]) for b in candidates if (m:=re.search(title_rx,flat(b)))]
 if len({name for _,name in titles})!=1:return proof
 title,name=titles[0]
 scoped=[b for b in candidates if title['page_pdf']<=b['page_pdf']<=title['page_pdf']+2]
 issuer=[b for b in scoped if re.search(r'行政审批(?:服务管理)?局|发展和改革局|人民政府|发改委',flat(b))]
 number=[b for b in scoped if re.search(r'[〔\[（(]20\d{2}[〕\]）)]\d+号',flat(b))]
 body=[b for b in scoped if name in flat(b) and re.search(r'批复如下|同意.{0,28}(?:可研|可行性研究报告|建设)',flat(b))]
 report_pages=veto_evidence.pages_of(veto_evidence.volume_map(vols).get('ky_text'))
 # 可研首页的换行分块可能截去“目”，只允许该末字截断，不做模糊跨项目匹配。
 report_identity=any(b.get('type')=='text' and b.get('page_pdf') in report_pages
                     and not veto_evidence.policy(b)
                     and re.search(r'项目名称[：:]'+re.escape(name[:-1])+r'(?:目|$)',flat(b)) for b in blocks)
 if issuer and number and body and report_identity:
  refs=[veto_evidence.ref(b) for b in (title,number[0],body[0])]
  return dict(proof,verified=True,evidence=refs,status='pass',missing_type=None,validity_pending=False)
 return proof

def v2(blocks,item,vols,scan_candidates=()):
 import copy,legacy_veto
 base=copy.deepcopy(item);base['id']='V2_BASE'
 base['checks']=[c for c in base['checks'] if not any(any('图纸' in w for w in g) for g in c.get('groups',[]))]
 aux=[b for b in blocks if not (b.get('ocr_provenance') or {}).get('automatic_catalog_only')
      and b.get('evidence_status')!='ocr_pending' and not b.get('review_candidate')]
 out=legacy_veto.evaluate(aux,base,vols);proof=[];candidates=[]
 for b in blocks:
  text=veto_evidence.text(b);flat=re.sub(r'\s+','',text)
  title=bool(re.search(r'图纸目录|图纸清单|图册目录|设计图目录|施工图目录',flat))
  if title:candidates.append(veto_evidence.ref(b))
  if b.get('type')=='table':
   rows=(b.get('table') or {}).get('cells',[])
   for n,row in enumerate(rows[:8]):
    header=''.join(str(x or '') for x in row)
    if re.search(r'图名|图纸名称|图纸内容',header) and re.search(r'图号|图纸编号|序号',header) and any(any(str(x or '').strip() for x in child) for child in rows[n+1:]):proof.append(veto_evidence.ref(b));break
  elif title and len(re.findall(r'(?:平面图|剖面图|断面图|布置图|设计图|大样图|结构图)',text))>=2:proof.append(veto_evidence.ref(b))
 approval=_feasibility_approval(blocks,vols)
 core=approval['reason'] if approval.get('automatic_existence') else '已定位本项目可研批复的标题、文号及批复正文；签章与效力仍可核原件。' if approval['verified'] else '未取得可确认的本项目可研批复，请核对原件、文号、项目归属和扫描覆盖。'
 if approval.get('validity_pending'):core=approval['reason']
 titles=[scan_precheck.cite(b,r'关于.{2,135}?(?:可行性研究报告|可研报告).{0,24}?批复') for b in scan_candidates
         if b.get('stage')=='feasibility' and b['page_pdf']==b['title_page']]
 if titles and not approval['verified'] and not approval.get('validity_pending'):
  core=f"已定位可研批复题名（{scan_precheck.LABEL}，{scan_precheck.describe(titles)}）；请核项目归属、文号、批准正文、签章和效力。"
  approval['evidence']=titles+approval['evidence']
 detail=[{'name':'核心要件：'+core,'ok':True if approval['verified'] else None,
          'page':next((e['page'] for e in approval['evidence'] if e.get('page')),None)}]
 for d in out['detail']:
  if d['name']=='可研批复':continue
  detail.append({'name':f"辅助线索：{d['name']}"+('（有提及，不等于已核实深度）' if d['page'] else '（自动未定位）'),
                 'ok':None,'page':d['page']})
 detail.append({'name':('图纸清单：已定位条目，另核文件深度' if proof else '图纸清单：自动检索未检出，请人工核对；不单独改变本项结论'),
                'ok':True if proof else None,'page':proof[0]['page'] if proof else None})
 res=result('pass' if approval['verified'] else 'manual',core,detail,approval['evidence']+out['evidence']+proof+candidates)
 res['approval_review']=approval
 res['drawing_catalog']={'verified':bool(proof),'evidence':proof,'candidates':candidates,'missing_type':None if proof else 'parsing_or_material_unverified'}
 return res


def v4(blocks):
 checks=[]
 business=[]
 refs=[]
 for title,pattern,reason in (
  ('项目库入库',r'乡村振兴项目库|(?<!国家重大建设)项目库入库',
   '查询正式项目库，记录完整项目名称、项目编号、入库状态和查询日期。'),
  ('县级红灯状态',r'红灯|红色预警',
   '核对适用申报时点的县级红灯或预警状态，记录名单/调度文件及日期。'),
  ('省级重大建设项目',r'省级重大(?:建设)?项目|省重点(?:建设)?项目',
   '查询适用年度的省级重大建设项目正式清单，核对项目名称、项目代码及是否列入，记录来源和查询日期。'),
  ('国家重大建设项目库',r'国家重大建设项目库',
   '在国家重大建设项目库查询本项目，核对项目名称、项目代码及入库状态，记录查询结果和日期。'),
 ):
  matches=[veto_evidence.ref(b,s.strip()) for b in blocks if b.get('type')=='text' and not veto_evidence.policy(b)
           for s in re.split(r'[。；;]',veto_evidence.text(b)) if re.search(pattern,re.sub(r'\s+','',s))][:3]
  refs.extend(matches)
  checks.append({'name':title+'：'+reason,'ok':None,'page':matches[0]['page'] if matches else None})
  business.append(dict(id=f'V4-{len(checks)}',title=title,status='external',reason=reason,evidence=matches))
 out=result('external','待外部核验：乡村振兴项目库入库、县级红灯状态、省级重大建设项目、国家重大建设项目库。',checks,refs)
 out['business_checks']=business
 return out


def evaluate(blocks,item,vols,candidates=(),*,table_report=None):
 qid=item['id']
 import budget_nine
 if budget_nine.enabled():
  if qid=='V1':return budget_nine.v1(blocks,vols,candidates)
  if qid=='V2':return budget_nine.v2(blocks,item,vols,candidates)
  if qid=='V3':return budget_nine.v3(blocks,vols,candidates)
  if qid=='V9':return budget_nine.self_build(blocks,vols)
 if qid=='V1':return v1(blocks,vols,candidates)
 if qid=='V2':return v2(blocks,item,vols,candidates)
 if qid=='V3':
  import v3_depth
  return v3_depth.evaluate(blocks,vols,candidates)
 if qid=='V4':return v4(blocks)
 if qid=='V5':
  import v5_depth
  return v5_depth.evaluate(blocks,vols)
 if qid=='V6':return v6(blocks,vols)
 if qid=='V8':return v8(blocks)
 if qid in ('V7','V9'):
  import v79_depth
  return v79_depth.v7(blocks,vols) if qid=='V7' else v79_depth.v9(blocks,vols)
 if qid=='V10':
  import v10_depth
  return v10_depth.evaluate(blocks,candidates,volumes=vols,table_report=table_report)
 raise ValueError('未知否决项：'+str(qid))
