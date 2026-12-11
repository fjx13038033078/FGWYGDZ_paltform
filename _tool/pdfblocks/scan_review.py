"""Windows原生OCR、逐页覆盖记录及人工核对后的共享数据。"""
import concurrent.futures,copy,hashlib,json,os,re,subprocess,tempfile,threading,time,statistics
from pathlib import Path
_LOCK=threading.RLock();_RUNNING=set()

def fingerprint(folder):
    p=Path(folder)/'source.pdf';s=p.stat()
    return str(s.st_size)+':'+str(s.st_mtime_ns)

def load(folder):
    if not (Path(folder)/'source.pdf').exists():return {'status':'原PDF未保留，继续使用已保存文字与表格；如需原页请补传原文件','pages':[]}
    p=Path(folder)/'scan_review.json'
    if not p.exists():return {'status':'未运行','pages':[]}
    with _LOCK:
        r=json.loads(p.read_text(encoding='utf-8'))
    if r.get('source_fingerprint')!=fingerprint(folder):return {'status':'源文件变化，旧OCR失效','pages':[]}
    return r

def save(folder,r):
    # Windows浏览器轮询、杀毒扫描等可能短暂持有目标文件；始终原子替换，禁止丢失旧进度。
    with _LOCK:
        p=Path(folder)/'scan_review.json'
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=str(p.parent),prefix='scan-progress-',suffix='.tmp',delete=False) as fh:
            temp=Path(fh.name);json.dump(r,fh,ensure_ascii=False,indent=2)
        try:
            for attempt in range(16):
                try:temp.replace(p);break
                except PermissionError:
                    if attempt==15:raise
                    time.sleep(.1+attempt*.02)
        finally:
            if temp.exists():temp.unlink(missing_ok=True)


def reconstruct(lines,aliases):
    words=[w for line in lines for w in line.get('words',[]) if w.get('text')]
    words.sort(key=lambda w:(w['y']+w['height']/2,w['x']))
    bands=[]
    for w in words:
        cy=w['y']+w['height']/2
        if bands and abs(cy-bands[-1]['cy'])<=max(5,w['height']*.45):bands[-1]['words'].append(w)
        else:bands.append({'cy':cy,'words':[w]})
    candidates=[]
    for idx,band in enumerate(bands):
        ws=sorted(band['words'],key=lambda w:w['x']);text=''.join(w['text'] for w in ws);chars=[]
        for w in ws:chars.extend([w['x']+(i+.5)*w['width']/len(w['text']) for i in range(len(w['text']))])
        anchors=[]
        for field,names in aliases.items():
            matches=[(text.find(a),a) for a in names if a and a in text]
            if matches:
                at,label=max(matches,key=lambda x:len(x[1]));anchors.append((at,at+len(label),(chars[at]+chars[at+len(label)-1])/2,label,field))
        selected=[]
        for at,end,x,label,field in sorted(anchors,key=lambda a:a[1]-a[0],reverse=True):
            if not any(at<old[1] and end>old[0] for old in selected):selected.append((at,end,x,label,field))
        anchors=sorted((x,label,field) for at,end,x,label,field in selected)
        fields={field for field,names in aliases.items() if any(alias in label for alias in names for x,label,f in anchors)}
        valid=({'person','identity'}<=fields or {'quantity','price','amount'}<=fields or {'days','rate','wage'}<=fields or {'labor','material','machine'}<=fields)
        if not valid or len(anchors)<3:continue
        # 别名只用于识别表头，不能丢掉序号、技能等未知列，否则人员数据会串列。
        char_width=statistics.median(w['width']/max(1,len(w['text'])) for w in ws)
        groups=[]
        for w in ws:
            if groups and w['x']-groups[-1][-1]['x']-groups[-1][-1]['width']<=max(4,char_width*1.1):groups[-1].append(w)
            else:groups.append([w])
        if len(groups)>=3:
            anchors=[((g[0]['x']+g[-1]['x']+g[-1]['width'])/2,''.join(w['text'] for w in g),'') for g in groups]
        elif sum(end-at for at,end,x,label,field in selected)<len(text):continue
        bounds=[(anchors[i][0]+anchors[i+1][0])/2 for i in range(len(anchors)-1)]
        cells=[[a[1] for a in anchors]]
        table_words=list(ws)
        for following in bands[idx+1:]:
            following_text=''.join(w['text'] for w in sorted(following['words'],key=lambda w:w['x']))
            following_fields={field for field,names in aliases.items() if any(a and a in following_text for a in names)}
            if len(following_fields)>=3 and ({'person','identity'}<=following_fields or {'days','rate','wage'}<=following_fields or {'quantity','price','amount'}<=following_fields):break
            row=['']*len(anchors)
            for w in sorted(following['words'],key=lambda w:w['x']):
                col=sum(w['x']+w['width']/2>b for b in bounds);row[col]+=(' ' if row[col] else '')+w['text']
            if any(row):cells.append(row);table_words.extend(following['words'])
        previous=[''.join(w['text'] for w in sorted(b['words'],key=lambda w:w['x'])) for b in bands[max(0,idx-4):idx]]
        title=next((x for x in reversed(previous) if '表' in x and len(x)<150),'扫描表候选（表名未确认）')
        bbox=[min(w['x'] for w in table_words),min(w['y'] for w in table_words),
              max(w['x']+w['width'] for w in table_words),max(w['y']+w['height'] for w in table_words)]
        candidates.append({'title':title,'cells':cells,'header':cells[0],'bbox_pixels':bbox,'origin':'windows_ocr','verified':False,'warning':'按文字坐标重建，列与换行须对照原图人工核对'})
    return candidates

def run(folder):
    import fitz,table_rules
    folder=Path(folder);source=folder/'source.pdf';fp=fingerprint(folder);cfg=table_rules.load()
    r={'source_fingerprint':fp,'status':'运行中','engine':'Windows.Media.Ocr','pages':[],'started_at':time.strftime('%Y-%m-%d %H:%M:%S'),'all_tables_verified':False}
    old=load(folder)
    reusable={p['page']:p for p in old.get('pages',[]) if p.get('status') in ('数字文本已解析，表格完整性未确认','OCR已提取','空白页')}
    with fitz.open(source) as pdf:
        r['total_pages']=len(pdf)
        for i in range(len(pdf)):
            number=i+1
            if number in reusable:r['pages'].append(reusable[number]);continue
            page=pdf[i];text=page.get_text('text');img_infos=page.get_image_info();images=any(min(x['bbox'][2]-x['bbox'][0],x['bbox'][3]-x['bbox'][1])>=3 for x in img_infos)
            page_area=max(1.0,page.rect.width*page.rect.height);large_image=any(((x['bbox'][2]-x['bbox'][0])*(x['bbox'][3]-x['bbox'][1]))/page_area>=0.20 for x in img_infos)
            record={'page':number,'digital_characters':len(text.strip()),'has_images':images,'confirmed':False}
            if (not images and len(text.strip())>=50) or (len(text.strip())>=150 and not large_image):record['status']='数字文本已解析，表格完整性未确认'
            elif not images and not text.strip() and not page.get_drawings():record['status']='空白页'
            else:
                try:
                    with tempfile.TemporaryDirectory(prefix='pdf-ocr-') as tmp:
                        image=Path(tmp)/'page.png';scale=min(150/72,2400/max(page.rect.width,page.rect.height));pix=page.get_pixmap(matrix=fitz.Matrix(scale,scale));pix.save(image)
                        if os.name=='nt':
                            import ocr as local_ocr
                            ocr=local_ocr.windows_png(pix.tobytes('png'))
                        else:
                            import ocr as local_ocr
                            items,_=local_ocr._engine()(pix.tobytes('png'))
                            lines=[]
                            for box,text,confidence in items or []:
                                xs=[point[0] for point in box];ys=[point[1] for point in box]
                                lines.append({'text':text,'words':[{'text':text,'x':min(xs),'y':min(ys),'width':max(xs)-min(xs),'height':max(ys)-min(ys)}]})
                            ocr={'text':'\n'.join(line['text'] for line in lines),'lines':lines,'engine':'RapidOCR'}
                        record.update(ocr)
                        record['tables']=reconstruct(ocr.get('lines',[]),cfg['field_aliases']);record['status']='OCR已提取'
                        record['pixel_scale']=pix.width/page.rect.width
                except Exception as exc:record['status']='OCR失败';record['error']=type(exc).__name__+': '+str(exc)[:350]
            r['pages'].append(record)
            if record['status'] in ('OCR已提取','OCR失败') or number%25==0:save(folder,r)
            if record['status'] in ('OCR已提取','OCR失败'):print('[本机OCR] page '+str(number)+' '+record['status'],flush=True)
    r['status']='完成，有失败页' if any(p['status']=='OCR失败' for p in r['pages']) else '完成，OCR文字及表格须核原图'
    r['processed_pages']=len(r['pages']);save(folder,r);return r

def start(folder):
    folder=str(Path(folder).resolve())
    with _LOCK:
        if folder in _RUNNING:return load(folder)
        progress=load(folder);progress.update(source_fingerprint=fingerprint(folder),status='运行中',error=None)
        save(folder,progress);_RUNNING.add(folder)
    def worker():
        try:run(folder)
        except Exception as e:
            progress=load(folder);progress.update(source_fingerprint=fingerprint(folder),status='失败',error=str(e)[:500])
            save(folder,progress)
        finally:
            with _LOCK:_RUNNING.discard(folder)
    threading.Thread(target=worker,daemon=True).start();return {'status':'已启动','pages':[]}

def confirm(folder,page,reason):
    if not reason or not str(reason).strip():raise ValueError('必须填写原图核对依据')
    r=load(folder)
    if not r.get('status','').startswith('完成'):raise ValueError('请先等待本轮OCR完成，再核对纳入')
    record=next((p for p in r['pages'] if p['page']==page),None)
    if not record or record['status']!='OCR已提取':raise ValueError('此页尚无可核对OCR结果')
    record['confirmed']=True;record['confirmation_reason']=str(reason).strip();record['confirmed_at']=time.strftime('%Y-%m-%d %H:%M:%S');save(folder,r);invalidate_reviews(folder);return record

def augment(blocks,folder,scan=None):
    import table_recovery
    blocks=table_recovery.augment(blocks,folder)
    r=load(folder) if scan is None else scan;out=list(blocks)
    for p in r.get('pages',[]):
        if not p.get('confirmed'):continue
        number=p['page'];origin={'engine':p.get('engine') or r.get('engine'),'confirmation_reason':p['confirmation_reason'],'note':'人工核对OCR准确性，不等于文件或印章真实性验证'}
        text=re.sub(r'(?<=[\u4e00-\u9fff])[ \t]+(?=[\u4e00-\u9fff])','',p.get('text',''))
        out.append({'block_id':'p%04d-ocrtext'%number,'type':'text','page_pdf':number,'bbox':[0,0,0,0],'text':text,'chapter_path':[],'ocr_provenance':origin})
        def grid(cells):
            return tuple(tuple(re.sub(r'\s+','',str('' if v is None else v)) for v in row) for row in cells)
        existing=[(grid((b.get('table') or {}).get('cells',[])),b.get('bbox')) for b in out
                  if b.get('page_pdf')==number and b.get('type')=='table']
        for i,t in enumerate(p.get('tables',[])):
            cells=t.get('cells') or []
            if not cells:continue
            box=[v/p['pixel_scale'] for v in t['bbox_pixels']] if t.get('bbox_pixels') and p.get('pixel_scale') else None
            signature=grid(cells)
            if any(sig==signature and (not box or not old or not any(old) or
                   (min(box[2],old[2])>max(box[0],old[0]) and min(box[3],old[3])>max(box[1],old[1]))) for sig,old in existing):continue
            existing.append((signature,box))
            out.append({'block_id':'p%04d-ocrt%02d'%(number,i),'type':'table','page_pdf':number,'bbox':box or [0,0,0,0],'text':'\n'.join(' | '.join(row) for row in cells),'chapter_path':[],'ocr_provenance':origin,'table':{'title':t['title'],'cells':cells,'header':cells[0],'continued_from':None,'continued_to':None}})
    return out


def invalidate_reviews(folder):
    import shutil
    folder=Path(folder).resolve();names=['pre_ai.json','audit_ai.json','pre_adjust.json','table_review_adjustments.json','global_review.json']
    files=[folder/n for n in names if (folder/n).exists()]+list(folder.glob('table_review_ai*.json'))
    if not files:return
    archive=folder/'review_history'/str(time.time_ns());archive.mkdir(parents=True)
    for p in files:p.rename(archive/p.name)
    (archive/'reason.txt').write_text('人工核对OCR已新增共享证据，原AI与终审记录归档，须按新证据重新审核。',encoding='utf-8')
