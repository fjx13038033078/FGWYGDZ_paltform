"""解析阶段图片及图文混排OCR，共享V1-V10取证；不认定签章真实性。"""
import json
import re
import threading
import time
from pathlib import Path
import veto_evidence as ve

VERSION='review-ocr-documents-20261201-r10'
_LOCK=threading.RLock()


def target_pages(pdf, native_blocks):
    """Use native evidence gaps and document neighbourhoods before invoking OCR."""
    texts={i+1:p.get_text('text') for i,p in enumerate(pdf)}
    compact={p:re.sub(r'\s+','',t) for p,t in texts.items()}
    corpus='\n'.join(ve.text(b) for b in native_blocks)
    corpus=re.sub(r'\s+','',corpus)
    gaps=[]
    for pattern,hint in [(r'常住人口[^。；]{0,12}\d+人',r'人口|劳动力|摸底'),
                         (r'户籍人口[^。；]{0,12}\d+',r'人口|劳动力|村情'),
                         (r'(?:带动|吸纳)[^。；]{0,12}\d+人',r'务工|用工|劳动力|就业'),
                         (r'总投资[^。；]{0,12}\d+(?:\.\d+)?',r'投资|概算|预算|资金'),
                         (r'中央[^。；]{0,25}\d+(?:\.\d+)?万元',r'投资|概算|预算|资金'),
                         (r'(?:建安|建筑安装|工程建设费)[^。；]{0,12}\d+',r'投资|概算|预算|资金'),
                         (r'其他费[^。；]{0,12}\d+',r'投资|概算|预算|资金'),
                         (r'劳务报酬[^。；]{0,12}\d+(?:\.\d+)?万元',r'报酬|用工|投资|概算'),
                         (r'预备费[^。；]{0,12}\d+(?:\.\d+)?',r'投资|概算|预算|资金'),
                         (r'(?:护坡|边坡)[^。；]{0,40}(?:高|高度)[为：:]?\d',r'边坡|护坡|支护|断面'),
                         (r'(?:公益.{0,8}岗位|管护岗位)[^。；]{0,100}\d+元',r'公益|管护|产业运营'),
                         (r'竞争性磋商|村民自建|招标方式|施工承接',r'组织方式|施工组织|招标'),
                         (r'道路[^。；]{0,20}(?:宽|宽度)[为：:]?\d',r'道路|路面|断面'),
                         (r'(?:沟渠|排水沟)[^。；]{0,25}(?:宽|深)[为：:]?\d',r'沟渠|排水沟|断面'),
                         (r'(?:DN|管径)[为：:]?\d+',r'管线|管涵|涵管|污水'),
                         (r'计价依据|预算定额|晋建科字',r'造价|计价|概算|预算')]:
        if not re.search(pattern,corpus):gaps.append(hint)
    doc_rx=r'批复|承诺函|财政.{0,8}评审|不再评审|受灾证明|救灾应急响应|核准表'
    anchors={p for p,t in compact.items() if re.search(doc_rx,t[:300])}
    targets={p:'首页及前置文书候选' for p in texts if p<=12}
    for anchor in anchors:
        for p in range(max(1,anchor-4),min(len(texts),anchor+4)+1):targets[p]='批复、证明或承诺材料相关页'
    for b in native_blocks:
        p=b.get('page_pdf');context=' '.join((b.get('chapter_path') or [])[-2:])
        if p and gaps and any(re.search(rx,context+' '+compact.get(p,'')[:180]) for rx in gaps):
            targets.setdefault(p,'必要字段存在缺口，补查对应章节图片')
    # A wholly scanned document has no reliable text index: establishing its text
    # layer is necessary, rather than pretending unknown later pages were searched.
    if texts and sum(len(t)<40 for t in compact.values())/len(texts)>.7:
        for p,t in compact.items():
            if len(t)<40:targets[p]='纯扫描材料需建立文字层（串行缓存）'
    return targets


def candidate_reason(page):
    native=page.get_text('text').strip()
    images=page.get_images()
    if images:
        if len(native)<40:return '文字层不足的图片页'
        area=max(1,float(page.rect.width*page.rect.height))
        infos=page.get_image_info()
        ratio=sum(max(0,min(x['bbox'][2],page.rect.x1)-max(x['bbox'][0],page.rect.x0))*
                  max(0,min(x['bbox'][3],page.rect.y1)-max(x['bbox'][1],page.rect.y0)) for x in infos)/area
        if ratio>=.08:return '图文混排页含显著图片区域'
        if '\ufffd' in native:return '文字层异常且含图片'
        return '含小幅图片，补充OCR避免漏掉嵌入文书或说明'
    if len(native)<40 and len(page.get_drawings())>10:return '可能为矢量转曲文字页'
    return None


def looks_like_scanned_document(page):
    """Cheap grayscale thumbnail screening, without loading a model or full-size photo."""
    if not page.get_images():return False
    if len(page.get_text('text').strip())>=40:
        area=max(1,page.rect.width*page.rect.height)
        if not any((x['bbox'][2]-x['bbox'][0])*(x['bbox'][3]-x['bbox'][1])>=area*.25 for x in page.get_image_info()):return False
    import fitz
    pix=page.get_pixmap(matrix=fitz.Matrix(128/max(1,page.rect.width),128/max(1,page.rect.width)),colorspace=fitz.csGRAY,alpha=False)
    data=pix.samples
    white=sum(v>=235 for v in data)/max(1,len(data))
    ink=sum(v<170 for v in data)/max(1,len(data))
    return white>=.5 and .008<=ink<=.36


def stamp_candidate(page, *, top=0.45):
    """Visible red mark only, never seal authenticity or a fabricated issuer name."""
    import fitz
    scale=800/max(1,page.rect.width)
    pix=page.get_pixmap(matrix=fitz.Matrix(scale,scale),colorspace=fitz.csRGB,alpha=False)
    data=pix.samples;coords=[]
    for y in range(int(pix.height*top),pix.height):
        for x in range(pix.width):
            i=(y*pix.width+x)*3;r,g,b=data[i:i+3]
            if r>90 and r-g>45 and r-b>35:coords.append((x,y))
    if len(coords)<60:return None
    cells={}
    for x,y in coords:cells.setdefault((x//8,y//8),[]).append((x,y))
    todo={key for key,points in cells.items() if len(points)>=2};candidates=[]
    while todo:
        stack=[todo.pop()];points=[]
        while stack:
            x,y=stack.pop();points.extend(cells[(x,y)])
            for dx in (-1,0,1):
                for dy in (-1,0,1):
                    key=(x+dx,y+dy)
                    if key in todo:todo.remove(key);stack.append(key)
        if len(points)<60:continue
        x0=min(x for x,y in points);x1=max(x for x,y in points);y0=min(y for x,y in points);y1=max(y for x,y in points)
        w=x1-x0+1;h=y1-y0+1
        if .5<=w/max(1,h)<=2 and 30<=w/scale<=230 and 30<=h/scale<=230:
            candidates.append((y1,len(points),[round(v/scale,2) for v in (x0,y0,x1,y1)]))
    if not candidates:return None
    return dict(kind='可见红色印章候选',bbox=max(candidates)[2],authenticity_verified=False)


def refine_documents(pdf,pages):
    import fitz,ocr
    targets=set()
    for p in pages:
        s=re.sub(r'\s+','',p['text'])
        if re.search(r'关于.{2,180}(?:批复|评审|承诺)|财政.{0,30}评审',s[:420]):
            targets.update(range(p['page'],min(len(pdf),p['page']+5)+1))
    for p in pages:
        if p['page'] not in targets or p.get('document_regions_version')=='r6':continue
        page=pdf[p['page']-1];p['document_regions_done']=True;p['document_regions_version']='r6'
        s=re.sub(r'\s+','',p['text'])
        if re.search(r'总投资|劳务报酬|资金来源',s) and re.search(r'\d[IlLoO]\d|\d[．.]万元|资全来源|预费',s):
            try:
                retry=ocr.region_text(page,page.rect,width=2400,remove_red=True)
                if retry.strip():
                    p['first_pass_text']=p['text'];p['text']=retry
                    p['body_retry']='关键金额疑似残缺，高清去红重识别，保留首轮原文'
                    s=re.sub(r'\s+','',p['text'])
            except Exception as exc:p['body_retry_error']=str(exc)[:200]
        if re.search(r'关于.{2,180}(?:批复|评审|承诺)',s[:420]):
            # A damaged red-letter heading must not prevent the readable body
            # from being indexed. Retry just the heading, never invent its issuer.
            try:
                header=ocr.region_text(page,fitz.Rect(0,0,page.rect.width,page.rect.height*.4),width=2200)
                p['header_ocr']=header
                if not re.search(r'行政审批(?:服务管理)?局|发展(?:和|与)?改革(?:委员会|局)|财政局',re.sub(r'\s+','',header)):
                    red=ocr.region_text(page,fitz.Rect(0,0,page.rect.width,page.rect.height*.35),width=1800,red_letters=True)
                    p['red_heading_ocr']=red
                    p['header_ocr']+='\n'+red
            except Exception as exc:p['header_error']=str(exc)[:200]
        p['stamp_candidate']=stamp_candidate(page)
        if not p['stamp_candidate']:continue
        try:
            box=fitz.Rect(0,page.rect.height*.65,page.rect.width,page.rect.height)
            footer=ocr.region_text(page,box,remove_red=True)
            p['footer_ocr']=footer
            s=re.sub(r'\s+','',footer)
            m=re.search(r'(20\d{2})[：:；;，,]*年(\d{1,2})月(\d{1,2})日',s)
            if m:
                date=m[1]+'年'+m[2]+'月'+m[3]+'日'
                p['readable_date']=date
                if date not in re.sub(r'\s+','',p['text']):p['text']+='\n'+date
        except Exception as exc:p['region_error']=str(exc)[:200]


def prepare(folder):
    with _LOCK:
        cached=load(folder)
        if cached and cached.get('status')=='completed':return cached
        if cached and cached.get('status')=='partial' and time.time()-cached.get('attempted_at',0)<60:return cached
        return _prepare(folder)


def _prepare(folder):
    import fitz,ocr,scan_review
    folder=Path(folder);source=folder/'source.pdf';fp=scan_review.fingerprint(folder)
    old=load(folder)
    if not old and (folder/'approval_ocr.json').exists():
        try:
            previous=json.loads((folder/'approval_ocr.json').read_text(encoding='utf-8'))
            if previous.get('source_fingerprint')==fp:old=previous
        except (ValueError,OSError):pass
    cache={p['page']:p for p in old.get('pages',[]) if p.get('text')}
    # 重试期间保留全部已识别页，不能把缓存暂时清空/截短供并发页面读取。
    entries=dict(cache)
    data={'version':VERSION,'source_fingerprint':fp,'status':'running','pages':list(entries.values()),'errors':[],'attempted_at':time.time()}
    def keep(entry):
        entries[entry['page']]=entry
        data['pages']=[entries[n] for n in sorted(entries)]
    path=folder/'approval_ocr.json'
    def save():
        temp=path.with_suffix('.tmp');temp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8');temp.replace(path)
    with fitz.open(source) as pdf:
        try:native=json.loads((folder/'blocks.json').read_text(encoding='utf-8'))['blocks']
        except (OSError,ValueError,KeyError):native=[]
        targets=target_pages(pdf,native)
        for i,page in enumerate(pdf):
            if i+1 not in targets and looks_like_scanned_document(page):
                targets[i+1]='文字层缺失且缩略图具有纸质文书特征'
        # Cached text gives document identity at no further OCR cost.
        for n,p in cache.items():
            if re.search(r'批复|承诺函|评审报告|不再评审|救灾应急响应',re.sub(r'\s+','',p['text'])[:350]):
                for k in range(max(1,n-1),min(len(pdf),n+2)+1):targets.setdefault(k,'已缓存文书身份及相邻续页')
        for i,page in enumerate(pdf):
            if i+1 not in targets:continue
            reason=candidate_reason(page)
            if not reason:continue
            reason=targets[i+1]+'；'+reason
            n=i+1
            if n in cache:
                entry=cache[n];keep(entry)
            else:
                entry=None
                try:
                    text=ocr.page_text(str(source),n,width=1800)
                    if not text.strip():raise RuntimeError('OCR未取得文字，请核原页及中文OCR后端')
                    entry={'page':n,'text':text,'engine':ocr.backend_status()['engine'],'candidate_reason':reason}
                    keep(entry)
                except Exception as exc:data['errors'].append({'page':n,'error':str(exc)[:350]})
            # Expand in the SAME parse: continuation pages may be dense/dark
            # scans which fail thumbnail screening. Do not wait for a re-upload.
            if entry and re.search(r'关于.{2,180}(?:批复|评审|承诺)|财政.{0,30}评审',re.sub(r'\s+','',entry['text'])[:420]):
                for k in range(n+1,min(len(pdf),n+5)+1):targets.setdefault(k,'新识别文书的连续正文及签章候选页')
            save();print('[自动图片OCR] p'+str(n),flush=True)
        refine_documents(pdf,data['pages'])
    data['status']='partial' if data['errors'] else 'completed';save()
    # 与卷册目录共享文字缓存，旧空缓存不阻止此次成功识别。
    cp=folder/'ocr_pages.json'
    try:values=json.loads(cp.read_text(encoding='utf-8')) if cp.exists() else {}
    except ValueError:values={}
    values.update({str(p['page']):p['text'] for p in data['pages']})
    cp.write_text(json.dumps(values,ensure_ascii=False),encoding='utf-8')
    return data


def review_blocks(folder,native):
    """Shared OCR text for V1-V10; no invented table columns or human confirmation."""
    source={}
    for b in native:
        source.setdefault(b.get('page_pdf'),[]).append(b)
    out=[]
    for p in load(folder).get('pages',[]):
        siblings=source.get(p['page'],[])
        existing=re.sub(r'\s+','', ''.join(ve.text(b) for b in siblings))
        normalized=re.sub(r'(?<=[\u4e00-\u9fff\d])[ \t]+(?=[\u4e00-\u9fff\d])','',p['text'])
        lines=[s for s in normalized.splitlines() if s.strip() and not
               (len(re.sub(r'\s+','',s))>=6 and re.sub(r'\s+','',s) in existing)]
        if not lines:continue
        parent=next((b for b in siblings if b.get('chapter_path')), {})
        out.append(dict(type='text',block_id=f"p{p['page']:04d}-review-auto",page_pdf=p['page'],
            text='\n'.join(lines),chapter_path=parent.get('chapter_path',[]),role='review_auto_ocr',
            ocr_provenance={'automatic_review_ocr':True,'engine':p['engine'],'confirmed':False,
                            'stamp_candidate':p.get('stamp_candidate'),'readable_date':p.get('readable_date')}))
    import v3_sources
    documents=v3_sources.documents(native+blocks(folder)+out)
    stages={b['page_pdf']:stage for stage,bs in documents.items() for b in bs}
    for b in out:
        if b['page_pdf'] in stages:
            b.update(stage=stages[b['page_pdf']],source_kind='approval',text_identity_verified=True)
    return out


def load(folder):
    import scan_review
    folder=Path(folder);p=folder/'approval_ocr.json'
    if not p.exists():return {}
    try:d=json.loads(p.read_text(encoding='utf-8'))
    except (OSError,ValueError):return {}
    # r8/r9和r10的逐页文字结构相同；规则升级不应丢弃同一原件已取得的OCR。
    # 仅复用文字缓存，文书归属和批准正文每次仍由当前规则重新核查。
    compatible={VERSION,'review-ocr-documents-20261201-r8','review-ocr-documents-20261201-r9'}
    valid_pages=isinstance(d.get('pages'),list) and all(isinstance(p,dict) and isinstance(p.get('page'),int)
                    and isinstance(p.get('text'),str) and p.get('engine') for p in d.get('pages',[]))
    return d if d.get('version') in compatible and valid_pages and d.get('source_fingerprint')==scan_review.fingerprint(folder) else {}


def blocks(folder):
    return [dict(type='text',block_id=f"p{p['page']:04d}-approval-auto",page_pdf=p['page'],text=p['text'],
                 role='approval_auto_ocr',ocr_provenance={'automatic_document_only':True,'automatic_review_ocr':True,'confirmed':False,'engine':p['engine'],
                    'stamp_candidate':p.get('stamp_candidate'),'readable_date':p.get('readable_date')},
                 header_ocr=p.get('header_ocr',''))
            for p in load(folder).get('pages',[])]


def norm(s):
    # 此类项目题名常省略“基础设施建设”的“建设”，仅归一这一已知项目类型。
    return re.sub(r'\s+','',s).replace('基础设施建设项目','基础设施项目').replace('《','').replace('》','')


def proof(all_blocks):
    import v3_sources
    docs=v3_sources.documents(all_blocks)
    bs=docs.get('feasibility',[])
    if not bs or not any(b.get('ocr_provenance') for b in bs):return None
    refs=[dict(ve.ref(b),navigation_only=bool(b.get('ocr_provenance')),automatic_document_only=True) for b in bs]
    for b,ref in zip(bs,refs):
        origin=b.get('ocr_provenance') or {}
        if origin.get('confirmed') is True or origin.get('confirmation_reason'):
            ref.update(evidence_status='ocr_text_confirmed',ocr_provenance=origin)
    return dict(verified=True,text_verified=True,automatic_existence=True,authenticity_verified=False,
                validity_pending=False,status='pass',missing_type=None,
                reason='自动OCR已定位本项目可研批复的题名、发文机关、文号和批准正文，并关联连续正文；本项确认文件存在，不代表印章真实性或文书效力已核验。',
                evidence=refs)
