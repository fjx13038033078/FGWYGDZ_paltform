"""V6实际用途清单：先取用途，再核附件1；未知参数不能当未命中。"""
import re
import negative_policy as policy
import veto_evidence as ve

PROTOCOL = 'v6-destinations-20261208-r3'
SUBJECT = r'道路|公路|路面|沟渠|排水沟|护坡|边坡|管线|管涵|涵管|桥梁|小桥|桥涵|温室|大棚|圈舍|用房|厂房|泵站|提灌站|电灌站|机井|水库|堤防|围墙|大门|院坝|顶棚|庭院|立面|花池|风雨亭|雕塑|彩绘|廊桥|篱笆|藤架|装饰|路灯|井盖|水表|垃圾桶|指示牌|配电箱|座椅|健身器材|车辆|机械设备|花草|树木|种苗|种畜|仔畜|仔禽|饲料|化肥|补贴|技能培训|土地平整|田间|灌溉|蓄水|涵洞'
SUBJECT += r'|交通工具|主体建筑物|路宽|场地硬化|雨水管网|污水管网'
NEGATION = r'不得|严禁|禁止|不包含|不购买|不购置|不建设|不安排|未采用|不采用|没有用于|未用于|不用于|(?:未|不)(?:使用|利用|动用|占用|购买|购置|采购|建设|安排)'


def _records(blocks):
    for b in blocks:
        if ve.policy(b) or b.get('role')=='drawing' or b.get('evidence_status')=='ocr_pending':continue
        if b.get('type')!='table':
            # 换行是PDF排版，不是建设事项的边界；保持同句的名称和参数。
            raw=ve.text(b)
            historical=re.search(r'可行性研究报告批复内容|对可行性研究报告批复意见的执行情况|可行性研究报告的主要审批结论',raw)
            if historical:raw=raw[:historical.start()]
            for text in re.split(r'[。；;]', raw):
                if text.strip():yield b,text,[],[],None
            continue
        header=[]
        for i,row in enumerate((b.get('table') or {}).get('cells') or []):
            text=' | '.join(str(c or '') for c in row)
            if re.search(r'序号|工程名称|工程或费用名称|项目名称|建设内容',text) and not re.search(r'\d',text):
                header=row;continue
            if not any(str(c or '').strip() for c in row):continue
            yield b,text,row,header,i+1


def collect(blocks):
    out=[]
    for b, text, row, header, index in _records(blocks):
        s=policy.flat(text)
        context=' '.join(b.get('chapter_path') or [])
        if re.search(r'备案编号|公示信息|备案专业|规划咨询|评估咨询|全过程工程咨询|营业执照|资质证书|经营范围|项目单位概况',context+s+' '+ve.text(b)[:250]) and not re.search(r'本项目(?:新建|拟建|改建|购置|采购)',s):continue
        if re.search(r'车型构成|折算系数|标准当量|代表车型|设计交通量',context+s) and not re.search(r'购置|购买|采购',s):continue
        if re.search(r'井盖|水表|路灯|垃圾桶',s) and re.search(r'平稳|防坠网|合格|验收|检验|质量标准',context+s) and not re.search(r'购置|购买|采购|批量|安装',s):continue
        if re.search(r'比较项目|比较内容|方案比较|方案比选', context+' '+ve.text(b)[:100]) and not re.search(r'采用|选用|推荐方案',s):continue
        if b.get('review_candidate') or not re.search(SUBJECT+'|楼堂馆所|停车场',s+' '+''.join(str(h or '') for h in header)):continue
        if re.search(r'参考模板|示例|负面清单',s):continue
        if re.search(r'现状照片|现状图|现状调查|施工安全|环境保护|环境影响|施工期污染',context+s) and not re.search(r'购置|购买|采购|新建|改建|建设内容|拟建',s):continue
        if re.search(r'不推荐|不采用|未采用|比选方案|备选方案',s) and not re.search(r'最终采用|最终选用',s):continue
        if re.search(r'原有道路|原有路面|现状道路|现状路面',s) and not re.search(r'改造后|新建路面|设计路宽|拟建路宽',s):continue
        if re.search(r'尾气|交通噪声|运输车辆|施工车辆|通行车辆|扬尘|运营期',s) and not re.search(r'购置|购买|采购',s):continue
        actual=bool(row or re.search(r'本项目|拟建|新建|改建|购置|购买|采购|建设内容|工程方案|投资估算|工程量',context+s)
                    or re.search('(?:'+SUBJECT+r')[^。；]{0,22}(?:长|宽|高度|总高|管径|长度|DN)[为：:]?\d',s) or re.search(r'路宽[为：:]?\d',s))
        if not actual:continue
        # 否定作用于各分句；不让“不购买车辆”吞掉后面的“新建办公用房”。
        clauses=re.split(r'[，,]|但是|然而',s) if not row else [s]
        positive=[];negative_list=False
        for c in clauses:
            if re.search(NEGATION,c):negative_list=True;continue
            # 通用节能、采购建议不等于本项目实际购置决定；并列建议继承本句的非实选语境。
            if re.search(r'(?:建议|尽量|宜|应当|应|可以|可|优先)(?:选用|采用|购买|购置|采购)',c):negative_list=True;continue
            if negative_list and re.search(r'新建|改建|修建|购置|购买|采购|用于建设',c):negative_list=False
            if negative_list:continue
            if row or re.search(SUBJECT+'|楼堂馆所|停车场',c):positive.append(c)
        if not positive:continue
        purpose='，'.join(positive)
        if row and not re.search(SUBJECT,purpose):purpose+='（列名：'+' / '.join(str(h or '') for h in header)+'）'
        source=ve.ref(b,text);source['row']=index
        funding='地方或其他资金' if re.search(r'(?:由|使用|安排|通过).{0,12}(?:地方财政|其他资金|自筹资金)|不占用中央资金',s) else '中央资金' if re.search(r'中央(?:预算内|财政)?(?:投资|资金)|以工代赈专项资金',s) else '项目资金（本行未分列资金来源）'
        amounts=[]
        if row:
            for j,h in enumerate(header):
                h=policy.flat(h)
                if j<len(row) and re.search(r'金额|合价|合计|投资|费用',h) and not re.search(r'比例|占比|单价|标准|%',h):
                    value=policy.flat(row[j])
                    if re.fullmatch(r'\d+(?:\.\d+)?',value):amounts.append({'column':str(header[j]),'value':value,'unit':'万元' if '万元' in h else '元' if '元' in h else '原列未标单位'})
        else:
            amounts=[{'value':m[1],'unit':m[2]} for m in re.finditer(r'(\d+(?:\.\d+)?)(万元|元)',text)]
        out.append({'purpose':purpose,'funding_source':funding,'amounts':amounts,'evidence':source,'block':b,
                    'stage':b.get('_v6_stage','阶段未明确')})
    return out


def _evaluate_records(blocks, legacy):
    uses=collect(blocks);measures=legacy.get('parameter_checks',[])
    findings=[]
    direct=[('主体建筑物',r'楼堂馆所|主体建筑物|主体厂房|办公用房|生产用房'),
            ('温室大棚',r'玻璃温室大棚|日光温室大棚'),
            ('泵站等设施',r'泵站|提灌站|电灌站|机井'),
            ('非集体基础设施',r'入户围墙|入户大门|院坝|房屋顶棚|民居立面改造|庭院改造'),
            ('景观设施',r'风雨亭|雕塑|墙面彩绘|廊桥|篱笆|瓜果藤架'),
            ('大中型水库配套堤防',r'大中型水库.{0,12}(?:堤防|堤坝)'),
            ('建筑装饰类',r'建筑装饰'),
            ('沥青路及停车场',r'沥青路|沥青道路|沥青铺面.{0,8}停车场|沥青混凝土路面')]
    for use in uses:
        s=use['purpose'];ref=use['evidence'];checks=[]
        if use['funding_source']=='地方或其他资金':
            checks.append(('待核','原文说明另有资金渠道，需核实该用途确未占用中央资金'))
        else:
            for title,rx in direct:
                if re.search(rx,s):checks.append(('命中','附件1：'+title+'；实际用途：'+s))
            for title,rx in [('批量购置资产或物资',r'井盖|水表|路灯|垃圾桶|指示牌|配电箱|座椅|健身器材|花草|树木|种苗|种畜|仔畜|仔禽|饲料|化肥'),('批量建设圈舍或管护用房',r'圈舍|管护用房')]:
                if re.search(rx,s):
                    material_table=bool(re.search(r'人材机|主要材料汇总|材料价差|材料汇总',policy.flat(str(use['block'].get('text') or '')+' '+ve.text(use['block']))[:240]))
                    if title=='批量购置资产或物资' and (re.search(r'安装|砌筑|浇筑|修复',s) or material_table) and not re.search(r'批量|购置|购买|采购',s):
                        checks.append(('未命中','原行是配套施工安装，不能仅凭设备名称判为批量购买资产'))
                    else:checks.append(('命中' if '批量' in s else '待核','附件1：'+title+'；'+('原文明确批量' if '批量' in s else '缺少是否批量的明确依据')))
            if re.search(r'车辆|交通工具|大中型机械设备',s):
                checks.append(('命中' if re.search(r'购置|购买|采购',s) else '待核','附件1：购买车辆等大中型机械设备；'+('原文明确购置' if re.search(r'购置|购买|采购',s) else '需区分购置与施工机械使用')))
            if re.search(r'就业技能培训补贴|建后管护岗位补贴',s):checks.append(('命中','附件1：就业技能培训补贴或建后管护岗位补贴'))
            # 只使用同一原行或同一句内的参数，不拿别处的尺寸来解除当前用途的疑点。
            local=[m for m in measures if m['evidence'].get('block_id')==ref.get('block_id') and policy.flat(m['evidence']['quote'])==policy.flat(ref['quote'])]
            for rx,title in [(r'沟渠|排水沟','沟渠宽深'),(r'护坡','护坡高度'),(r'桥梁|小桥|桥涵','桥梁宽度'),(r'管涵|涵管|圆管涵','管涵口径'),(r'道路|公路|水泥硬化路|路面','道路宽度')]:
                if not re.search(rx,s):continue
                xs=[m for m in local if m['title']==title]
                if xs:
                    checks.extend(('命中' if m['exceeded'] else '未命中','附件1：'+m['reason']) for m in xs)
                else:checks.append(('待核','附件1：'+title+'条件待核，缺少该用途可确认的完整尺寸及单位'))
            if re.search(r'大棚|温室',s) and not re.search(r'玻璃温室大棚|日光温室大棚',s):checks.append(('待核','附件1：缺少温室大棚具体类型，不能仅凭“大棚”认定命中'))
        if not checks:
            unresolved=[x for x in legacy.get('negative_list_leads',[]) if x['evidence'].get('block_id')==ref.get('block_id') and policy.flat(x['evidence']['quote'])==policy.flat(ref['quote'])]
            checks=[('待核',x['reason']) for x in unresolved] or [('未命中','已取得实际用途，未发现附件1对应禁止内容')]
        state='命中' if any(x[0]=='命中' for x in checks) else '待核' if any(x[0]=='待核' for x in checks) else '未命中'
        findings.append({k:v for k,v in use.items() if k!='block'}|{'status':state,'checks':[{'status':a,'reason':b} for a,b in checks]})
    return findings


FAMILIES = [
    ('生产道路／道路工程', r'生产道路|道路|公路|路面|水泥硬化路|路宽'),
    ('雨水管网',r'雨水管网'),('场地硬化',r'场地硬化'),
    ('排水沟／沟渠', r'排水沟|沟渠'), ('边坡支护', r'边坡|护坡|挡墙|挡土墙'),
    ('污水管线', r'污水管|污水管线|排污管'), ('管涵', r'管涵|涵管|圆管涵'),
    ('桥梁', r'桥梁|小桥|桥涵'), ('温室大棚', r'大棚|温室'),
    ('主体建筑物', r'楼堂馆所|主体建筑物|主体厂房|办公用房|生产用房'),
    ('泵站及机井', r'泵站|提灌站|电灌站|机井'), ('圈舍', r'圈舍'),
    ('管护用房', r'管护用房'), ('非集体基础设施', r'入户围墙|入户大门|院坝|房屋顶棚|庭院改造|民居立面'),
    ('景观设施', r'风雨亭|雕塑|彩绘|廊桥|篱笆|藤架'), ('水库配套堤防', r'水库|堤防|堤坝'),
    ('建筑装饰',r'建筑装饰'), ('停车场',r'停车场'),
    ('车辆及机械设备',r'车辆|交通工具|机械设备'), ('培训补贴',r'就业技能培训|技能培训补贴'),
    ('建后管护岗位补贴',r'建后管护岗位补贴'),
]
DIMENSION_FAMILY = {'生产道路／道路工程':'道路宽度', '排水沟／沟渠':'沟渠宽深', '边坡支护':'护坡高度', '管涵':'管涵口径','桥梁':'桥梁宽度'}
ASSETS = ('井盖','水表','路灯','垃圾桶','指示牌','配电箱','座椅','健身器材','花草','树木','种苗','种畜','仔畜','仔禽','饲料','化肥')
POLICY_PARTS = (
    ("主体建筑物",),
    ("车辆及机械设备", *ASSETS),
    ("培训补贴", "建后管护岗位补贴"),
    ("非集体基础设施", "泵站及机井", "水库配套堤防", "管护用房", "景观设施"),
    ("施工队",),
)


def policy_part(family):
    return next((number for number, members in enumerate(POLICY_PARTS, 1) if family in members), len(POLICY_PARTS)+1)


def _construction_team_hits(blocks, delivery=None):
    by_stage = {}
    for b in blocks:
        provenance = b.get('ocr_provenance') or {}
        if (ve.policy(b) or b.get('review_candidate') or b.get('evidence_status')=='ocr_pending'
                or provenance.get('automatic_review_ocr') or provenance.get('confirmed') is False):
            continue
        if b.get('type')=='table':
            entries = ((i,' | '.join(str(cell or '') for cell in row))
                       for i,row in enumerate((b.get('table') or {}).get('cells') or [],1))
        elif ve.document_text(b):
            entries = ((None,part) for part in re.split(r'[。；;]',ve.text(b)))
        else:
            continue
        for row,raw in entries:
            compact = policy.flat(raw)
            if '施工队' not in compact or re.match(r'^(?:【?参考(?:模板|示例)|填表示例|负面清单(?:第|[：:]))',compact):
                continue
            found = next((m for m in re.finditer(r'施\s*工\s*队',raw)
                          if not re.search(r'(?:不|未|不得|禁止|严禁|避免|杜绝)(?:适用|使用|采用|选用|用|聘用|聘请|雇用|委托|安排|引入|组织)?(?:外地|外部|专业|社会|当地)?(?:的)?\s*$',
                                           policy.flat(raw[max(0,m.start()-25):m.start()]))),None)
            if not found:
                continue
            excerpt = raw[max(0,found.start()-95):found.end()+95].strip() if found else raw[:200].strip()
            ref = dict(ve.ref(b,excerpt),row=row)
            stage = b.get('_v6_stage','阶段未明确')
            by_stage.setdefault(stage,[]).append(ref)
    for stage,refs in by_stage.items():
        refs = list({(r['page'],r['block_id'],r['row'],r['quote']):r for r in refs}.values())
        method = (delivery or {}).get('mode')
        known_refs = (delivery or {}).get('evidence', [])
        if method == 'non_self':
            status, reason = '命中', '已定位非村民自建的施工承接方式，且项目材料仍有“施工队”表述，命中第5条。'
        elif method == 'self':
            status, reason = '未命中', '已定位村民自建方式，“施工队”作为村民自建施工组织表述，本条未命中。'
        else:
            status, reason = '待核', '已定位“施工队”表述。施工承接方式未能确认，先核协议或审批材料，再判断第5条。'
        evidence = refs + known_refs[:2]
        yield dict(purpose='施工队',family='施工队',stage=stage,segment='',status=status,amounts=[],
                   funding_source='施工组织方式核查',records=[dict(evidence=r) for r in refs],
                   evidence=refs[0],evidence_refs=evidence,source_count=len(refs),
                   checks=[dict(status=status,reason=reason,evidence=evidence)])

def _families(text):
    names=[name for name, rx in FAMILIES if re.search(rx,text)]
    vehicle_use='车辆及机械设备' in names and re.search(r'错车|通行|运输|租赁|询价',text) and not re.search(r'购置|购买|采购',text)
    if vehicle_use:names.remove('车辆及机械设备')
    for term in ASSETS:
        if term in text:names.append(term)
    return names or ([] if vehicle_use else [m[0] for m in re.finditer(SUBJECT,text)])


def _segment(text, family):
    if family=='生产道路／道路工程':
        parts=sorted(set(re.findall(r'(?:生产道路|道路|公路)([A-ZＡ-Ｚ](?![A-Za-z])|第[一二三四五六七八九十\d]+段)',text)))
        return '、'.join(parts)
    return ''


def _dimensions(use):
    """尺寸只在该事项原句/原行内抽取；名称和参数跨排版行可以同句关联。"""
    b=use['block'];s=policy.flat(use['evidence']['quote'])
    original=use['evidence']
    synthetic=dict(b,type='text',text=s,chapter_path=['本项目建设内容'])
    found=policy.dimensions([synthetic])
    if re.search(r'边坡|护坡|挡墙|挡土墙',s):
        m=re.search(r'(?:边坡|护坡|挡墙|挡土墙)[^。；]{0,65}?(?:总高|高度|墙高|高)(?:为|[：:])?(\d+(?:\.\d+)?)(米|m)(?![²³23])',s,re.I)
        if m:
            value=float(m[1]);cap=6
            import rule_config
            cap=rule_config.rule('V6').get('attachment_conditions',{}).get('slope_height_gt_m',6)
            found.append(dict(title='护坡高度',value_m=value,limit_m=cap,exceeded=value>cap,
                applicability_pending=value>cap and '护坡' not in s,
                reason=f'边坡支护原文高度={value:g}米；附件1护坡高度条件为>{cap:g}米；'+('超出，支护形式及条款适用性须核' if value>cap else '未超出，本条通过')))
    if re.search(r'道路|路面|公路|路宽',s):
        road_measures=[]
        for chunk in re.split(r'(?=(?:生产道路|道路|公路)[A-ZＡ-Ｚ](?![A-Za-z]))',s):
            m=re.search(r'(?:(?:道路|路面|公路)[^。；]{0,55}?(?:路宽|宽度|宽)|路宽)(?:为|[：:])?(\d+(?:\.\d+)?)(?:[-—–~～至](\d+(?:\.\d+)?))?(毫米|厘米|mm|cm|米|m)(?![²³23])',chunk,re.I)
            if not m:continue
            value=max(float(m[1]),float(m[2] or m[1]))*{'毫米':.001,'厘米':.01,'mm':.001,'cm':.01,'米':1,'m':1}[m[3].lower()]
            import rule_config
            cap=rule_config.rule('V6').get('attachment_conditions',{}).get('road_width_gt_m',6.5)
            road_measures.append(dict(title='道路宽度',value_m=value,limit_m=cap,exceeded=value>cap,segment=_segment(chunk,'生产道路／道路工程'),
                reason=(f'原文路宽区间{m[1]}—{m[2]}{m[3]}，按上界核对；' if m[2] else '')+f'道路宽度={value:g}米，附件1条件为>{cap:g}米；'+('命中' if value>cap else '未超出')))
        if road_measures:found=[m for m in found if m['title']!='道路宽度']+road_measures
    for m in found:
        m['evidence']=original
        if m['title']=='沟渠宽深' and re.search(r'净宽|净深',s) and not re.search(r'开挖宽|开挖深',s):
            m['reason']=f"原文沟渠净宽={m['width_m']:g}米、净深={m['depth_m']:g}米；按本项原文宽深核对，须同时达到宽≥1米且深≥1米；"+('达到条件，命中，不通过' if m['exceeded'] else '未同时达到，未命中，本条通过')
    return found


def evaluate(blocks, legacy, *, delivery=None):
    """每个阶段、建设类别和明确路段核查一次，原行与原参数不丢弃。"""
    uses=collect(blocks)
    extra=[m for use in uses for m in _dimensions(use)]
    raw=_evaluate_records(blocks,dict(legacy,parameter_checks=legacy.get('parameter_checks',[])+extra))
    groups={}
    for use, finding in zip(uses,raw):
        for family in dict.fromkeys(_families(use['purpose'])):
            segment=_segment(use['purpose'],family)
            key=(use['stage'],family,segment)
            g=groups.setdefault(key,dict(purpose=family+('（'+segment+'）' if segment else ''),family=family,
                stage=use['stage'],segment=segment,records=[],checks=[],amounts=[],funding_sources=[],evidence=use['evidence']))
            g['records'].append(finding)
            if use['funding_source'] not in g['funding_sources']:g['funding_sources'].append(use['funding_source'])
            for amount in use['amounts']:
                a=dict(amount)
                if a not in g['amounts']:g['amounts'].append(a)
    enriched={(m['title'],m['evidence'].get('block_id'),policy.flat(m['evidence'].get('quote'))) for m in extra}
    measures=[m for m in legacy.get('parameter_checks',[]) if (m['title'],m['evidence'].get('block_id'),policy.flat(m['evidence'].get('quote'))) not in enriched]+extra
    for g in groups.values():
        wanted=DIMENSION_FAMILY.get(g['family'])
        refs=[r['evidence'] for r in g['records']]
        related=[]
        for m in measures:
            if m['title']!=wanted:continue
            if any(m['evidence'].get('block_id')==r.get('block_id') and policy.flat(m['evidence'].get('quote'))==policy.flat(r.get('quote')) for r in refs):
                related.append(m)
        # Use source measures already resolved for the same family and scope, without
        # applying one named road segment's width to another.
        if wanted and (not related or not g['segment'] or '、' in g['segment']):
            alternatives = []
            for other in groups.values():
                if other is g or other['family']!=g['family']:
                    continue
                if g['segment'] and other['segment'] not in g['segment'].split('、'):
                    continue
                weak_stage = '阶段未明确' in (other['stage'],g['stage'])
                same_family_inventory = not g['segment'] and not other['segment'] and wanted=='护坡高度'
                if other['stage']!=g['stage'] and not (weak_stage or same_family_inventory):
                    continue
                for m in measures:
                    if m['title']!=wanted or not any(
                            m['evidence'].get('block_id')==r['evidence'].get('block_id')
                            and policy.flat(m['evidence'].get('quote'))==policy.flat(r['evidence'].get('quote'))
                            for r in other['records']):
                        continue
                    alternatives.append((other['stage'],m))
            # A stage-less inventory row does not create a second finding when all linked
            # measurements already establish the same result. Conflicting stages stay distinct.
            outcomes = {(m['exceeded'],bool(m.get('applicability_pending'))) for _,m in alternatives}
            related.extend(m for stage,m in alternatives if stage==g['stage'] or len(outcomes)==1)
        candidates=[]
        for record in g['records']:
            for c in record['checks']:
                # Recompute dimensional checks once with this group's linked evidence.
                if re.search(r'沟渠宽|沟渠深|道路宽|护坡高|管涵口径|桥梁宽',c['reason']):continue
                # A record can name several works. A rule belongs to its matched work,
                # not every other work mentioned in the same sentence.
                reason=c['reason']
                if '购买车辆等大中型机械设备' in reason and g['family']!='车辆及机械设备':continue
                rule_families={'主体建筑物':'主体建筑物','温室大棚':'温室大棚','泵站等设施':'泵站及机井','非集体基础设施':'非集体基础设施',
                    '景观设施':'景观设施','大中型水库配套堤防':'水库配套堤防','建筑装饰类':'建筑装饰','沥青路及停车场':'生产道路／道路工程'}
                belongs=next((f for title,f in rule_families.items() if reason.startswith('附件1：'+title+'；')),None)
                if belongs and g['family']!=belongs and not (belongs=='生产道路／道路工程' and g['family']=='停车场'):continue
                relevant= ('未发现附件1对应禁止内容' not in reason and (
                    len(_families(record['purpose']))==1 or
                    g['family'] in reason or
                    (g['family'] in ('井盖','水表','路灯','垃圾桶','指示牌','配电箱','座椅','健身器材','花草','树木','种苗','种畜','仔畜','仔禽','饲料','化肥') and re.search(r'资产|物资|安装',reason)) or
                    (g['family']=='车辆及机械设备' and '车辆' in reason) or
                    (g['family']=='温室大棚' and '温室' in reason) or
                    '另有资金渠道' in reason))
                if relevant:candidates.append(dict(c,evidence=[record['evidence']]))
        if wanted:
            if related:
                for m in related:
                    candidates.append(dict(status='待核' if m.get('applicability_pending') else '命中' if m['exceeded'] else '未命中',reason=m['reason'],evidence=[m['evidence']]))
            else:
                specs={'沟渠宽深':[(r'沟渠|排水沟',r'开挖宽度|宽度|宽','宽度'),(r'沟渠|排水沟',r'开挖深度|深度|深','深度')],
                       '护坡高度':[(r'护坡|边坡|挡墙|挡土墙',r'高度|总高|高','高度')],
                       '桥梁宽度':[(r'桥梁|小桥|桥涵',r'桥宽|宽度|净宽','桥宽')],
                       '道路宽度':[(r'道路|路面|公路',r'路宽|宽度|宽','道路宽度')],
                       '管涵口径':[(r'管涵|涵管|圆管涵',r'管径|直径|口径|公称直径','管径')]}
                missing=[];known=[]
                for subj,axis,label in specs.get(wanted,[]):
                    values={v for r in refs for v in [policy._measure(r.get('quote',''),'(?:'+subj+')','(?:'+axis+')')] if v is not None}
                    if len(values)==1:known.append(label+'='+str(next(iter(values)))+'米')
                    else:missing.append(label+'（含单位）' if not values else label+'的唯一对应值')
                why=('已取得'+ '、'.join(known)+'；' if known else '')+('缺少可对应的'+'、'.join(missing) if missing else '已有分散尺寸线索，但尚未唯一对应同一建设事项')
                candidates.append(dict(status='待核',reason=wanted+'：'+why+'；需核正文、对应表格和图纸，不以土方体积推定尺寸。',evidence=refs[:1]))
            if '、' in g['segment']:
                covered={m.get('segment') for m in related}
                missing=[s for s in g['segment'].split('、') if s not in covered]
                if missing:candidates.append(dict(status='待核',reason='路段'+ '、'.join(missing)+'未取得可对应的尺寸；不能用其他路段的数值代替。',evidence=refs[:1]))
        if not candidates:candidates=[dict(status='未命中',reason='已取得本项实际用途，未发现主体要求或附件1对应禁止内容。',evidence=refs[:1])]
        dedup={}
        for c in candidates:
            k=(c['status'],c['reason']);dest=dedup.setdefault(k,dict(c,evidence=[]))
            for ref in c['evidence']:
                if ref not in dest['evidence']:dest['evidence'].append(ref)
        g['checks']=list(dedup.values())
        g['status']='命中' if any(c['status']=='命中' for c in g['checks']) else '待核' if any(c['status']=='待核' for c in g['checks']) else '未命中'
        g['funding_source']='；'.join(g['funding_sources'])
        g['evidence_refs']=list({(r.get('page'),r.get('block_id'),r.get('row'),r.get('quote')):r for r in [*(e for c in g['checks'] for e in c['evidence']),*refs]}.values())
        g['source_count']=len(g['evidence_refs'])
    return [*groups.values(),*_construction_team_hits(blocks, delivery)]
