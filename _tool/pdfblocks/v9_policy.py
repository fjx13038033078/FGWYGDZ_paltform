"""V9主体职责补充取证，不能用组织方式一致替代完整核查。"""
import re
def enrich(result,blocks):
 # 在同一劳务组织语境下比较，物资采购和技术服务方式另行列示。
 core=[];other=[]
 aliases={'村民自建':r'村民自建|村集体自建|村级自建','招标':r'招投标|公开招标|招标','竞争性磋商':r'竞争性磋商','竞争性谈判':r'竞争性谈判','单一来源':r'单一来源','直接发包':r'直接发包','委托代建':r'委托代建'}
 for b in blocks:
  if b.get('type')!='text' or b.get('role') in ('policy_quote','toc'):continue
  for clause in re.split(r'[。；;\n]',(b.get('text') or '')):
   flat=re.sub(r'\s+','',clause)
   if not re.search(r'本项目|该项目|本工程',flat) or not re.search(r'采用|选择|确定|方式为',flat):continue
   if re.search(r'不得|不采用|不使用|可采用|可选择',flat):continue
   found=[key for key,rx in aliases.items() if re.search(rx,flat)]
   record={'page':b.get('page_pdf'),'quote':clause,'modes':found}
   if re.search(r'技术服务|物资采购|材料采购|设备采购|勘察设计|监理服务',flat):other.append(record)
   elif re.search(r'劳务组织|务工组织|组织模式|承接方式|施工组织方式',flat):core.append(record)
 modes={mode for e in core for mode in e['modes']}
 if core and modes:
  result['status']='pass' if len(modes)==1 else 'fail'
  result['reason']='本项目劳务组织模式一致：'+ '、'.join(sorted(modes)) if len(modes)==1 else '本项目劳务组织模式存在明确冲突：'+ '、'.join(sorted(modes))
  result['evidence']=core+other
 elif result['status']=='fail' and other:
  result['status']='manual';result['reason']='存在不同方式用语，但包含物资采购或技术服务语境，尚未确认属于同一劳务组织环节。'
 checks=[]
 patterns=[('业主单位',r'业主单位|建设单位|项目法人'),('实施主体',r'实施主体|实施单位|承接主体'),('人员职责及监督',r'岗位职责|议事规则|监督小组|理事会成员'),('禁止外包及技术服务范围',r'物资采购|务工组织|劳务报酬.*发放|外包|技术指导|质量检测|监理')]
 for index,(title,pattern) in enumerate(patterns,2):
  refs=[]
  for b in blocks:
   if b.get('type')!='text':continue
   for sentence in re.split(r'[。；;\n]',b.get('text') or ''):
    if re.search(pattern,re.sub(r'\s+','',sentence)):refs.append({'page':b.get('page_pdf'),'quote':sentence})
  checks.append({'id':'V9-'+str(index),'title':title,'status':'manual','evidence':refs,'reason':'已定位原文，需核本项目主体及职责适用性；政策要求、技术服务委托不得直接当实际外包' if refs else '未取得可确认的本项目主体或职责原文，需补充或核对解析覆盖'})
 result['business_checks']=checks
 result['organization_core']={'status':result['status'],'reason':result['reason']}
 result['organization_contexts']={'labor':core,'procurement_or_technical':other}
 result['supplementary_checks']=checks
 result['supplementary_pending']=True
 result['scope_note']='核心结论按Sheet1!E11、O11核组织方式一致性；主体职责及禁止外包按I11、K11另列扩展检查，未确认前不自动扩大V9否决范围。'
 for c in checks:
  for e in c['evidence']:
   if e not in result['evidence']:result['evidence'].append(e)
 return result
