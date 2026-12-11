"""为V3建立同项目同阶段批复来源，自动OCR仅作为可追溯识别值。"""
import re
from decimal import Decimal
import approval_ocr
import veto_evidence as ve


def current_text(raw):
    m=re.search(r'可行性研究报告批复内容|对可行性研究报告批复意见的执行情况|可行性研究报告的主要审批结论',raw)
    return raw[:m.start()] if m else raw


def main_scope(raw,clean):
    from decimal import Decimal
    s=clean(raw);found={}
    for m in re.finditer(r'(生产道路(?:的硬化)?|硬化生产道路|新建排水沟|排水沟|边坡支护|修复污水管线|污水管线)[,，]?(?:长|长度|的硬化)?(\d+(?:\.\d+)?)(公里|千米|km|米|m)(?![²³23])',s):
        if re.search(r'第[一二三四五六七八九十\d]+段$',s[max(0,m.start()-8):m.start()]):continue
        label={'生产道路的硬化':'生产道路','硬化生产道路':'生产道路','新建排水沟':'排水沟','修复污水管线':'污水管线'}.get(m[1],m[1])
        found.setdefault(label,set()).add(Decimal(m[2])*(1000 if m[3] in ('公里','千米','km') else 1))
    for m in re.finditer(r'(雨水管网(?:敷设)?|污水管网(?:敷设)?|水泥混凝土道路|场地硬化)[：:,，]*(?:总长|总面[积私]|长度|面积)?[：:]?(\d+(?:\.\d+)?)(公里|千米|km|米|m²|㎡|m2|m)(?![²³23])',s):
        name=m[1].replace('敷设','');unit='平方米' if m[3] in ('m²','㎡','m2') else '米'
        found.setdefault(name,set()).add(Decimal(m[2])*(1000 if m[3] in ('公里','千米','km') else 1))
    road=re.search(r'水泥混凝土道路[：:](.*?)(?=场地硬化|$)',s)
    if road:
        parts={Decimal(m[1]) for m in re.finditer(r'总长(\d+(?:\.\d+)?)米',road[1])}
        if len(parts)>1:found['水泥混凝土道路']={sum(parts)}
    for m in re.finditer(r'(污水管网|雨水管网|接户管|村庄道路|村内道路|田间道路|改建道路|道路全长|化粪池)[：:,，]*(?:全长|总长|长度|共约|共)?[：:]?(\d+(?:\.\d+)?)(公里|千米|km|米|m|座)(?![²³23])',s):
        name='道路工程' if m[1] in ('村庄道路','村内道路','田间道路','改建道路','道路全长') else m[1]
        found.setdefault(name,set()).add(Decimal(m[2])*(1000 if m[3] in ('公里','千米','km') else 1))
    if len(found)<2 or any(len(v)!=1 for v in found.values()):return None
    return tuple(sorted((k,'平方米' if k=='场地硬化' else '座' if k=='化粪池' else '米',next(iter(v))) for k,v in found.items()))


def document_text(raw):
    # Known OCR shape variants in document labels, never in project figures.
    return re.sub(r'\s+','',raw or '').replace('研宄报告','研究报告')


TITLE=re.compile(r'关于(?:对)?([^。；：:]{4,150}?(?:项目|工程))(可行性研究报告|可研报告|初步设计(?:及概算)?|初设文件)(?:[（(][^()（）]{2,24}[）)])?的?批复')
AUTHORITY=r'行政审批(?:服务管理)?局|发展(?:和|与)?改革(?:和科学技术)?(?:委员会|局)|发改委|人民政府'
DOC_NUMBER=re.compile(r'[^，。；：:《》()（）]{0,18}[〔\[［（(]20\d{2}[〕\]］）)]\d+号')


def new_document_start(text):
    """正文引用附件题名不等于换了一份文书，需有独立文书的页首特征。"""
    import scan_precheck
    if TITLE.search(text[:500]):return True
    if not scan_precheck.classify(text):return False
    return bool(re.match(r'^(?:关于|[^。；，,（）()《》]{2,40}(?:局|人民政府|委员会)(?:文件)?|建设项目环境影响登记表|环境影响登记表|配套资金承诺函|公益性岗位承诺函|财政评审报告)',text))


def documents(blocks):
    import scan_precheck
    native=[b for b in blocks if not b.get('ocr_provenance') and not ve.policy(b)]
    names={approval_ocr.norm(n.split('|',1)[0]) for n in ve.project_names(native)}
    # 报告项目名称可位于键值表或换行字段中；从独立报告取名，不用批复自述证明自身归属。
    title_pages={b.get('page_pdf') for b in blocks if TITLE.search(document_text(ve.text(b))[:500])}
    for b in native:
        if b.get('page_pdf') in title_pages or b.get('source_kind') in ('approval','ky_pf','cs_pf') or b.get('role')=='toc':continue
        raw=ve.text(b)
        for m in re.finditer(r'(?:^|\n)\s*(?:\d+(?:\.\d+)*[.、．]?\s*)?项目名称(?:\s*[：:|｜]\s*|\s*\n\s*)([^。；：:|｜\n]{4,140}?(?:项目|工程))(?=\s*(?:$|[。；|｜\n]))',raw):
            if not re.search(r'XX|××|某某|某县',m[1],re.I):names.add(approval_ocr.norm(m[1]))
    if not names:
        reports=[b for b in blocks if (b.get('ocr_provenance') or {}).get('automatic_review_ocr')
                 and not TITLE.search(document_text(ve.text(b))[:500]) and not ve.policy(b)]
        names={approval_ocr.norm(n) for n in ve.document_subjects(reports)}
    by_page={}
    for b in blocks:
        if b.get('role')=='review_auto_ocr' or ve.policy(b) or b.get('role') in ('toc','header_footer'):continue
        if (b.get('ocr_provenance') or {}).get('automatic_catalog_only') or b.get('review_candidate'):continue
        if b.get('evidence_status')=='ocr_pending':continue
        by_page.setdefault(b.get('page_pdf'),[]).append(b)
    # 完整原生公文首页优先；乱码或缺少标题/机关/文号的图片页才用OCR替代。
    for n,bs in by_page.items():
        native_page=[b for b in bs if not b.get('ocr_provenance')]
        native_text=document_text(''.join(ve.text(b) for b in native_page))
        title=TITLE.search(native_text[:500])
        native_fields=re.findall(r'(?:项目总投资|工程建设其他费用|预备费|建设工期)[：:为]*(?:\d+(?:\.\d+)?)(?:万元|个月)',native_text)
        if (title and DOC_NUMBER.search(native_text[:title.start()]) and re.search(AUTHORITY,native_text[:title.start()])) or len(native_fields)>=2:
            by_page[n]=native_page
            continue
        auto=[b for b in bs if b.get('role')=='approval_auto_ocr']
        if auto:by_page[n]=auto
    if len(names)!=1:
        # 报告中可能另列历史方案名称；只用同时出现在本册项目名称和正式题名的全称。
        # 多个项目均有批复时继续保持未决，不能依金额相同选择版本。
        titled_names={approval_ocr.norm(m[1]) for bs in by_page.values()
                      for m in [TITLE.search(document_text(''.join(ve.text(b) for b in bs))[:500])] if m}
        names=names & titled_names
    if len(names)!=1:return {}
    name=next(iter(names))
    starts={}
    for n,bs in by_page.items():
        if not isinstance(n,int):continue
        text=''.join(ve.text(b) for b in bs);s=document_text(text)
        m=TITLE.search(s[:500])
        if not m:continue
        title_name=approval_ocr.norm(m[1])
        # A one-character title OCR omission is allowed only when the body
        # explicitly declares the complete exact project name as a field.
        declared=bool(re.search(r'项目名称[：:]?'+re.escape(name),approval_ocr.norm(s)))
        omission=(len(name)-len(title_name)==1 and any(name[:i]+name[i+1:]==title_name for i in range(len(name))))
        if title_name!=name and not (declared and omission):continue
        head=s[:m.start()];header=''.join(document_text(b.get('header_ocr','')) for b in bs)
        if re.search(r'请示|申请|依据|已取得|目录',head) or re.search(r'\.{4,}|…{2,}',s[:m.end()]):continue
        number=DOC_NUMBER.search(head)
        if not number:continue
        # Readable authority may be in a retried heading, not in the damaged
        # first OCR result. Keep that separate evidence rather than guessing it.
        if not re.search(AUTHORITY,head+header):continue
        linked=[]
        for page in range(n,n+6):
            members=by_page.get(page,[])
            if not members:break
            t=document_text(''.join(ve.text(b) for b in members))
            if page!=n and (new_document_start(t)
                    or re.search(r'^(?:附件|附表|目录|第[一二三四五六七八九十\d]+章)|关于.{2,130}(?:通知|复函|请示|承诺|说明)|招标方案|核准表',t[:220])):break
            linked.extend(members)
            if re.search(r'20\d{2}年\d{1,2}月\d{1,2}日',t[-130:]) or any((b.get('ocr_provenance') or {}).get('readable_date') for b in members):break
        body=document_text(''.join(ve.text(b) for b in linked))[m.end():]
        if re.search(r'不予批复|不同意',body):continue
        decision=re.search(r'(?:原则上?|经研究[，,]?)?同意[^。；]{0,160}(?:可行性研究报告|可研报告|初步设计|初设文件|实施.{2,100}项目)|经研究[^。；]{0,160}批复如下|(?:现|予以|如下|项目具体内容|就该项目)[^。；]{0,25}批复如下|予以批复',body)
        if not decision:continue
        stage='design' if m[2].startswith(('初步设计','初设文件')) else 'feasibility'
        no=re.search(r'[〔\[［（(]20\d{2}[〕\]］）)]\d+号',number[0])[0]
        prefix=re.search(r'([\u4e00-\u9fff]+)[〔\[［（(]',number[0])
        key=(no,prefix[1][-6:] if prefix else '')
        linked=[dict(b,document_project=name,document_stage=stage,document_number=no,
                     document_title=m[0],document_title_page=n) for b in linked]
        starts.setdefault(stage,{}).setdefault(key,[]).extend(linked)
    out={}
    for stage,versions in starts.items():
        if len(versions)!=1:continue  # Different document numbers remain unresolved.
        linked=next(iter(versions.values()));seen=set();out[stage]=[]
        for b in linked:
            key=(b.get('block_id'),b.get('page_pdf'))
            if key in seen:continue
            seen.add(key)
            out[stage].append(dict(b,stage=stage,source_kind='approval',role='approval_v3_ocr' if b.get('ocr_provenance') else b.get('role','text'),automatic_v3_document=True))
    return out


def correct_volumes(blocks,vols):
    """Verified document pages and explicit first design chapter outrank TOC guesses."""
    out={k:dict(v) for k,v in ve.volume_map(vols).items()}
    def spans(pages):
        out=[]
        for p in sorted(pages):
            if out and p==out[-1][1]+1:out[-1][1]=p
            else:out.append([p,p])
        return out
    docs=documents(blocks)
    for stage,bs in docs.items():
        key='ky_pf' if stage=='feasibility' else 'cs_pf'
        pages={b['page_pdf'] for b in bs}
        out[key]={**out.get(key,{}),'key':key,'title':'可研批复' if key=='ky_pf' else '初设批复',
                  'pages':spans(pages),'page':min(pages),'status':'ok','identity_source':'document_body'}
    starts=[]
    for b in blocks:
        if b.get('type')!='text' or b.get('role') in ('toc','policy_quote'):continue
        t=document_text(ve.text(b))
        if re.match(r'^\d{0,4}第[一1]章(?:设计总说明|初步设计说明)',t) and '项目名称' in t[:600] and not re.search(r'\.{4,}|…{2,}',t[:120]):starts.append(b['page_pdf'])
    if starts:
        start=min(starts)
        ky=ve.pages_of(out.get('ky_text'));cs=ve.pages_of(out.get('cs_design'))
        if ky and min(ky)<start and start<max(ky|cs):
            out['ky_text']={**out['ky_text'],'pages':spans({p for p in ky if p<start})}
            out['cs_design']={**out.get('cs_design',{}),'key':'cs_design','title':'初步设计（含概算图纸）',
                              'pages':[[start,max(ky|cs)]],'page':start,'status':'ok','identity_source':'explicit_design_chapter'}
    return out


def ratio_facts(blocks,notes,clean):
    out=[]
    for b in blocks:
        raw=current_text(ve.text(b))
        for clause in re.split('[。；]',raw):
            s=clean(clause)
            if re.search(r'不得低于|不低于|最低|原批复|批复意见的执行',s):continue
            for m in re.finditer(r'占(?:申请|投入)?(?:上级|中央)?(?:预算内)?(?:以工代赈)?(?:专项)?(?:资金|投资)(?:的|比重|比例|为|[：:])*([0-9]+(?:\.[0-9]+)?)[%％]',s):
                from decimal import Decimal
                out.append(notes(b,clause,Decimal(m[1])))
    return out



def cross_checks(fe,de,refs,display,*,source='批复'):
    """Only compare the same type of project total, relative to the feasibility baseline."""
    a,b = [x for x in fe.get('total',[]) if x.get('value') is not None], [x for x in de.get('total',[]) if x.get('value') is not None]
    av,bv = {x['value'] for x in a},{x['value'] for x in b}
    side = 'approval' if source=='批复' else 'report'
    result = dict(id='V3-cross-total',field='total',title='跨阶段·项目总投资',comparison_scope='cross_stage',
                  status='needs_review',
                  values={'feasibility':'、'.join(display(v,'万元') for v in sorted(av)) or '未明确',
                          'design':'、'.join(display(v,'万元') for v in sorted(bv)) or '未明确'},
                  evidence=refs([dict(x,stage='feasibility',side=side) for x in a],
                                [dict(x,stage='design',side=side) for x in b]))
    if len(av)!=1 or len(bv)!=1 or next(iter(av),0)<=0:
        result.update(comparison_result='missing' if not av or not bv else 'ambiguous',
                      reason=f'可研与初设{source}未同时取得唯一且可比较的项目总投资，暂未计算浮动比例。')
        return [result]
    first,second = Decimal(str(next(iter(av)))),Decimal(str(next(iter(bv))))
    delta = second-first
    pct = abs(delta)/first*100
    result.update(status='supported' if pct<=10 else 'fail',
                  comparison_result='same' if not delta else 'within_tolerance' if pct<=10 else 'exceeds_tolerance',
                  difference=str(delta),difference_unit='万元',variation_percent=float(pct),
                  reason=f'可研{source}{first:g}万元，初设{source}{second:g}万元，浮动比例＝|{second:g}－{first:g}|÷{first:g}×100%＝{pct:.2f}%，'
                         +('在10%以内，满足。' if pct<=10 else '超过10%，不满足。'))
    return [result]
