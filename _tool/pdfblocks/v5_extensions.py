"""V5新增人口公式、重点群体检索和受灾证明链；不以关键词代替证明。"""
import re
from decimal import Decimal
import veto_evidence as ve


def population_check(household,resident,refs):
    missing=[name for name,value in [('项目村户籍人口',household),('项目村常住人口',resident)] if value is None]
    c=dict(id='V5-8',title='空心村核查（人口差额占比）',status='manual',evidence=refs,
           required=True,affects_decision=True,classification='无法判断',missing_fields=missing,
           formula='（户籍人口－常住人口）÷户籍人口×100%',household_total=household,resident_total=resident,threshold_percent=40)
    if missing:
        c.update(status='fail',reason='缺少可唯一确认的'+'、'.join(missing)+'；公式“'+c['formula']+'”无法计算，按当前空心村核查规则判V5不通过。当前解析未取得数据不等同于已确认原件未提供，不能以户籍人口替代常住人口。')
    elif household<0 or resident<0 or resident>household:
        c['reason']='人口数为负数或常住人口大于户籍人口，须核对统计范围和时点，暂不套用此公式。'
    elif household==0:
        c['reason']='户籍人口为0，分母为零，差额占比无法计算。'
    else:
        difference=household-resident;percent=Decimal(difference)/Decimal(household)*100;hollow=percent>=40
        c.update(status='fail' if hollow else 'pass',difference_people=difference,denominator_people=household,result_percent=float(percent),is_hollow_village=hollow,
                 classification='空心村' if hollow else '非空心村',
                 reason=f'（{household}－{resident}）÷{household}×100%＝{percent:.2f}%；'+('大于等于40%，为空心村，V5不通过。' if hollow else '小于40%，为非空心村，本核查点通过。'))
    c['reason']+=' 常住人口与带动就业人数及V5其他要求另行核查，非空心村不代表V5全部通过。'
    return c


def group_inventory(blocks,pattern):
    groups={}
    for b in blocks:
        raw=ve.text(b);ix=[i for i,c in enumerate(raw) if not c.isspace()];s=''.join(raw[i] for i in ix)
        for m in pattern.finditer(s):
            if re.search(r'例如|假设|上年度|往年',s[max(0,m.start()-12):m.start()]):continue
            ref=ve.ref(b,raw[ix[m.start()]:ix[m.end()-1]+1])
            groups.setdefault(m[1],[]).append({'count':int(m[2].replace(',','').replace('，','')),'evidence':ref})
    return {'groups':groups,'basis':'逐处检索人数及原文；含村情和拟吸纳等不同口径，不跨口径加总。缺类不补0；合并表述人数不拆成两类重复计数。'}


def disaster_check(blocks):
    leads=[];documents=[];before=[];after=[];narrative=[]
    for b in blocks:
        raw=ve.text(b);s=re.sub(r'\s+','',raw)
        if re.search(r'应提供|须提供|需提供|应当提供|例如|参考模板',s):continue
        if ve.policy(b):continue
        # 文号或文件题名是最低文书特征；正文一句“国家四级”仍只是引用线索。
        authority=re.search(r'国家防灾减灾救灾委员会|国家减灾委员会|应急管理部|国家防汛抗旱总指挥部',s)
        level=re.search(r'启动[^。；]{0,45}(?:国家[^。；]{0,12})?(?:[一二三四1234ⅠⅡⅢⅣ])级[^。；]{0,18}(?:救灾|救助|应急|响应)',s)
        formal=re.search(r'[〔\[（(]20\d{2}[〕\]）)]\d+号|关于[^。；]{2,100}(?:通知|决定|批复)',s)
        if authority and level and formal and not re.search(r'拟启动|建议启动|演练',s):documents.append(ve.ref(b,raw))
        # 按分句核对既成事件，将设计参数、政策列举和风险预案排除。
        for sentence in re.split(r'[。；]',s):
            if re.search(r'未受灾|没有受灾|不涉及受灾|不受水毁|避免|拟建|若发生|如发生|可能|防止|抵御|风险|抢险救灾或者',sentence):
                continue
            actual = re.search(
                r'(?:遭受|遭遇|受灾情况[：:])[^，。；]{0,22}(?:洪涝|洪水|暴雨|灾害|洪灾|水毁|地震|损[毁坏])'
                r'|(?:暴雨|洪水|洪涝|地震|灾害)[^。；]{0,24}(?:已?造成|导致)[^。；]{0,26}(?:损[毁坏]|冲毁|受灾|倒塌|中断|受损)'
                r'|(?:本项目|项目区|本村|该村)[^，。；]{0,20}(?:已经受灾|发生洪灾|发生水毁|受灾严重)',
                sentence)
            if actual:
                ref=ve.ref(b,sentence)
                leads.append(ref)
                narrative.append(ref)
            elif level and re.search(r'救灾|自然灾害救助',sentence):
                leads.append(ve.ref(b,sentence))
        for term,refs in [('灾前',before),('灾后',after)]:
            matches=list(re.finditer(r'(?:^|[。；，：:\n])\s*'+term+r'(?:情况|状况)?\s*[：:]?([^。；\n]{2,100})',raw))
            for m in matches:
                desc=re.sub(r'灾前|灾后|情况|状况|对比|[：:，,、（）()]','',m[1])
                if len(desc)>=3 and not re.search(r'待补|待填|尚未提供|详见附件|未提供',desc):
                    refs.append(ve.ref(b,raw));break
    triggered=bool(documents)
    if before and after and not leads:
        leads.extend(before[:1]+after[:1])
    missing=[]
    if not documents and leads:missing.append('国家启动四级及以上救灾应急响应的正式文件（含发文机关、级别及文号或题名），并核实适用地区和时间')
    if triggered or leads:
        if not narrative:missing.append('本项目受灾情况叙述')
        if not before:missing.append('灾前情况')
        if not after:missing.append('灾后情况')
    reason=('已定位国家四级及以上救灾应急响应文件，进入受灾项目核查；' if triggered else '已找到灾害相关线索，尚不能仅凭关键词定义为已证实受灾项目；' if leads else '自动检索未发现本项目受灾或国家救灾响应文件线索，本项未触发。')
    if missing:reason+='缺少：'+'、'.join(missing)+'。'
    if before and after:
        reason+='已定位灾前描述（'+ '、'.join('p'+str(x['page']) for x in before)+'）与灾后描述（'+'、'.join('p'+str(x['page']) for x in after)+'）；对比内容及是否为同一地点对象一并保留原文。'
    if triggered and not missing:reason+='已定位受灾叙述及灾前、灾后描述；需复核文件是否覆盖本项目地区、时间，以及前后描述是否确属同一对象。'
    return dict(id='V5-6',title='受灾项目附加核对',status='manual' if leads or triggered else 'not_applicable',reason=reason,
                disaster_document_located=triggered,missing_fields=missing,evidence=documents+narrative+before+after+leads[:4],
                comparison_located=bool(before and after),before_pages=sorted({x['page'] for x in before}),after_pages=sorted({x['page'] for x in after}),
                document_evidence=documents,before_evidence=before,after_evidence=after,lead_evidence=leads[:8],
                narrative_evidence=narrative[:8])
