"""解析阶段自动检索图纸清单；OCR不确定时交人工，不猜测缺件。"""
import json,re
from pathlib import Path
import scan_review
VERSION='catalog-auto-20261126-r1'
def ocr_blocks(folder):
 data=scan_review.load(folder);out=[]
 for p in data.get('pages',[]):
  text=p.get('text') or ''
  if p.get('status')!='OCR已提取' or not re.search(r'图纸目录|图纸清单|图册目录|设计图目录|施工图目录',re.sub(r'\s+','',text)):continue
  out.append({'type':'text','page_pdf':p['page'],'block_id':'p%04d-auto-catalog'%p['page'],'chapter_path':[],'text':text,'ocr_provenance':{'engine':data.get('engine'),'automatic_catalog_only':True,'verified_identity':False}})
 return out

def fast_check(folder):
 folder=Path(folder)
 try:
  data=scan_review.load(folder)
  import current_veto,legacy_veto
  blocks=json.loads((folder/'blocks.json').read_text(encoding='utf-8'))['blocks']
  assessment=current_veto.v2(blocks+ocr_blocks(folder),next(i for i in legacy_veto.items() if i['id']=='V2'),{})['drawing_catalog']
  if assessment['verified']:
   result={'version':VERSION,'source_fingerprint':scan_review.fingerprint(folder),'status':'found','pages':sorted({e['page'] for e in assessment['evidence'] if e.get('page')}),'evidence':assessment['evidence'],'candidate_pages':sorted({e['page'] for e in assessment['candidates'] if e.get('page')}),'ocr_status':data.get('status') or '已从数字文本定位','processed_pages':len(data.get('pages',[])),'total_pages':data.get('total_pages'),'reason':'已定位图纸清单及条目，按原文页码核查'}
  elif data.get('status','').startswith('完成'):
   result={'version':VERSION,'source_fingerprint':scan_review.fingerprint(folder),'status':'manual','pages':[],'evidence':assessment['evidence'],'candidate_pages':sorted({e['page'] for e in assessment['candidates'] if e.get('page')}),'ocr_status':data.get('status'),'processed_pages':len(data.get('pages',[])),'total_pages':data.get('total_pages'),'reason':'图纸清单：自动检索未检出，请人工核对'}
  else:
   result={'version':VERSION,'source_fingerprint':scan_review.fingerprint(folder),'status':'manual','pages':[],'evidence':assessment['evidence'],'candidate_pages':sorted({e['page'] for e in assessment['candidates'] if e.get('page')}),'ocr_status':'后台识别中','processed_pages':len(data.get('pages',[])),'total_pages':data.get('total_pages'),'reason':'图纸清单：扫描附件后台识别中，可稍后刷新或人工核对'}
 except Exception as e:
  result={'version':VERSION,'status':'manual','pages':[],'reason':'图纸清单自动核查未完成，请人工核对','error':str(e)[:500]}
 p=folder/'drawing_catalog.json';p.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');return result

def run(folder):
 folder=Path(folder)
 try:
  data=scan_review.load(folder)
  if not data.get('status','').startswith('完成'):data=scan_review.run(folder)
  import current_veto,legacy_veto
  blocks=json.loads((folder/'blocks.json').read_text(encoding='utf-8'))['blocks']
  assessment=current_veto.v2(blocks+ocr_blocks(folder),next(i for i in legacy_veto.items() if i['id']=='V2'),{})['drawing_catalog']
  result={'version':VERSION,'source_fingerprint':scan_review.fingerprint(folder),'status':'found' if assessment['verified'] else 'manual','pages':sorted({e['page'] for e in assessment['evidence'] if e.get('page')}),'evidence':assessment['evidence'],'candidate_pages':sorted({e['page'] for e in assessment['candidates'] if e.get('page')}),'ocr_status':data.get('status'),'processed_pages':len(data.get('pages',[])),'total_pages':data.get('total_pages'),'reason':'已定位图纸清单及条目，按原文页码核查' if assessment['verified'] else '图纸清单：自动检索未检出，请人工核对'}
 except Exception as e:result={'version':VERSION,'status':'manual','pages':[],'reason':'图纸清单自动核查未完成，请人工核对','error':str(e)[:500]}
 p=folder/'drawing_catalog.json';p.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');return result
