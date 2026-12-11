"""On-demand OCR word geometry for image evidence, independent of its legal validity."""
import csv,io,json,re,subprocess,threading,unicodedata
from pathlib import Path
import fitz
import ocr
from review_storage import write_json

_LOCK=threading.RLock()


def normalized(text):
    text=unicodedata.normalize('NFKC',str(text or ''))
    text=re.sub(r'(?<=\d)[·．](?=\d)', '.',text)
    return ''.join(c for i,c in enumerate(text) if c.isalnum() or (c=='.' and i>0 and i+1<len(text) and text[i-1].isdigit() and text[i+1].isdigit()))


def match_words(layout,query):
    words=layout.get('words',[]);letters=[];positions=[]
    for i,w in enumerate(words):
        value=normalized(w['text']);letters.extend(value);positions.extend([i]*len(value))
    text=''.join(letters)
    queries=[query]
    compact = re.sub(r'\s+', '',query)
    # Registration-form OCR may reorder fields; its full title remains an exact anchor.
    for m in re.finditer(r'建设项目环境影响登记表|无[需须]办理[《〈]建设项目用地预审(?:与|和|及)(?:规划)?选址意见书',compact):
        queries.append(m[0])
    # Only field+value fallbacks, never a bare number or generic keyword.
    for m in re.finditer(r'(?:建设工期|施工工期|建设期限|总投资|工程建设费|建安费|中央资金|劳务报酬)[：:为\s]*(?:\d[\d.]*)(?:\s*(?:个)?月|\s*万元|\s*元|\s*人)',query):queries.append(m[0])
    for m in re.finditer(r'(?:对这两个项目)?不再进行财政预算评审|原则同意[^。；]{2,45}可行性研究报告',query):queries.append(m[0])
    if len(normalized(query))>=20:
        # Full-page OCR quotations often contain line breaks or recognition noise.
        # Only use intact substantive snippets and report the matched snippet itself.
        snippets = re.split(r'[\n。；！？]+',query)
        queries.extend(s.strip() for s in snippets if 10<=len(normalized(s))<=90
                       and re.search(r'批复|建设工期|建设内容|用地|选址|自然资源|环境影响|环评|登记表|发文字号|万元|负责人',re.sub(r'\s+','',s)))
    for candidate in queries:
        target=normalized(candidate)
        if len(target)<4:continue
        at=text.find(target)
        if at<0 or text.find(target,at+1)>=0:continue
        ids=sorted(set(positions[at:at+len(target)]));selected=[words[i] for i in ids];boxes=[]
        for word in selected:
            r=fitz.Rect(word['bbox'])
            if boxes and abs(boxes[-1].y0-r.y0)<max(3,r.height*.5):boxes[-1]|=r
            else:boxes.append(r)
        width,height=layout['width'],layout['height']
        return dict(precision='ocr_text',matched_text=candidate,
            boxes=[dict(x=round(r.x0/width*100,3),y=round(r.y0/height*100,3),w=round(r.width/width*100,3),h=round(r.height/height*100,3),text=candidate) for r in boxes],
            message='已定位图片中OCR文字对应区域；请核对原图，定位不代表文字或签章效力已核验。')
    return dict(precision='none',boxes=[],matched_text='',message='该页未找到可唯一匹配的原文片段，请核对原页。')


def locate(source,page_number,query):
    path=Path(source);cache=path.with_name('ocr_word_positions.json');stat=path.stat()
    stamp=[stat.st_size,stat.st_mtime_ns]
    with _LOCK:
        try:data=json.loads(cache.read_text(encoding='utf-8'))
        except (OSError,ValueError):data={}
        if data.get('source_stamp')!=stamp:data=dict(source_stamp=stamp,pages={})
        layout=data['pages'].get(str(page_number))
        if not layout:
            with fitz.open(source) as pdf:
                if not 1<=page_number<=len(pdf):
                    return dict(precision='none',boxes=[],matched_text='',message='页码超出原件范围。')
                page=pdf[page_number-1];scale=1800/max(1,page.rect.width)
                pix=page.get_pixmap(matrix=fitz.Matrix(scale,scale),alpha=False)
                engine=ocr.backend_status()['engine'];words=[]
                if engine=='windows_ocr':
                    result=ocr.windows_png(pix.tobytes('png'))
                    for line in result.get('lines',[]):
                        for w in line.get('words',[]):
                            words.append(dict(text=w['text'],bbox=[w['x'],w['y'],w['x']+w['width'],w['y']+w['height']]))
                elif engine=='rapidocr_onnxruntime':
                    result,_=ocr._engine()(pix.tobytes('png'))
                    for box,text,*_ in result or []:
                        words.append(dict(text=text,bbox=[min(p[0] for p in box),min(p[1] for p in box),max(p[0] for p in box),max(p[1] for p in box)]))
                elif engine=='tesseract':
                    raw=subprocess.run(['tesseract','stdin','stdout','-l','chi_sim','tsv'],
                                       input=pix.tobytes('png'),capture_output=True,timeout=45)
                    if raw.returncode==0:
                        for word in csv.DictReader(io.StringIO(raw.stdout.decode('utf-8')),delimiter='\t'):
                            if not word.get('text','').strip() or word.get('level')!='5':
                                continue
                            x,y,w,h=(int(word[k]) for k in ('left','top','width','height'))
                            words.append(dict(text=word['text'],bbox=[x,y,x+w,y+h]))
                layout=dict(width=pix.width,height=pix.height,engine=engine,words=words)
            data['pages'][str(page_number)]=layout
            if words:
                write_json(cache,data)
    return match_words(layout,query)
