"""V1-V10复核协议：规则、程序线索与模型意见分开，缺口必须具体可执行。"""
import pre_decision
import re

VERSION='veto-ai-answer-20261203-nine-v3'
DETAIL_VERSION='located-facts-20261202-v1'
POINTS={
 'V1':'核中央资金、建安费、劳务报酬及各自原页；复算资金区间和报酬比例。财评报告或不再评审说明须人工核对；90%仅按当前条件分支试算，不能自行认定例外材料不存在。',
 'V2':'核本项目可研批复题名、机关、文号、正文与续页。OCR定位不等于签章效力；图纸清单、概算和初设提及作为辅助，不把图纸清单未检出单独变成否决。',
 'V3':'先项目和文书身份，再阶段，再字段和单位；先可研批复对可研报告、初设批复对初设文件，跨阶段只核同项目总投资，按|初设－可研|÷可研×100%计算，10%以内含10%为满足。其他指标只与同阶段对应材料核对。逐字段列一致、差异、缺项，不能按相同金额挑批复版本。',
 'V4':'四项均需人工/外部核验。逐项列出乡村振兴项目库入库、县级红灯、省级重大建设项目、国家重大建设项目库的核验线索及所需凭证。不得把材料未提到当作未入库或存在红灯，不能代替正式查询。',
 'V5':'依次核查重点地区、重点群体、项目村常住人口与计划吸纳人数、建设地点相邻性、受灾附加要求、空心村。重点地区采用程序给出的本轮名单命中或同县近三年国家四级及以上正式响应依据。未经核验的受灾线索和多地相邻性写明待核依据。意愿摸底、计划吸纳、村情人口及工种构成分别列示。空心村为V5否决条件：（户籍－常住）÷户籍×100%≥40%判空心村、V5不通过；<40%仅此核查点通过。缺少可唯一确认的户籍人口或常住人口，也按当前规则判V5不通过，列明缺哪个字段及检索范围，不编造人数或声称已确认原件未提供。分母为零、负数或常住大于户籍是口径异常，列具体问题待核，不强算比例。不额外要求外出务工人数；灾害未触发不当作缺证明。',
 'V6':'“尽量不用专业施工队伍”、禁止或避免使用属于否定或政策语境，不能认定实际用了施工队。先用本项目承接材料判断是否村民自建。确认非村民自建且材料仍出现施工队才判该项不满足；村民自建的施工组织表述不触发，承接方式未证实只提示核实。先列本项目实际建设及资金用途，再核主体要求与附件1负面清单；政策引用、定额名称、施工机械使用不等于实际新建或采购。沟渠宽深均≥1米才命中沟渠条件；道路6.5米阈值不能用于沟渠，护地坝不能直接等同护坡。没有负面命中不要求补充负面清单专项说明；数值或实际用途确未取得才说明具体待核。',
 'V7':'仅核造价：按同一分项取单价，或同一行合价÷工程量推导，明确单位及基准来源。逐项核对附件2的金额、单位及适用条件，列已比对、超参考和待核分项，只有适用分项均已比较且均在参考范围才确认附件2符合。逐工种列出高于工日报酬提示值的岗位与金额，列入下一步建议。附件1负面清单仅在V6核查。配置计价文件先核专业、地区和年份适用性。附件2建议造价超参考列待核，工日报酬偏高仅提示。',
 'V8':'分别列总投资、中央资金、其他费用、预备费、建安工程费及各自原页，再复算两条严格大于公式。字段缺失写明缺哪个、影响哪条公式；阶段或版本金额分别计算。两条公式成立就明确其数值条件通过，不能再以要求逐项费用资金渠道标注等新增材料为本项否决条件。',
 'V9':'检查本项目已有实际组织模式表述是否统一，不强制两份独立文书。未发现冲突可写已检出范围内未见不一致；完全未取得实际方式仍是缺口。政策允许、附件引用不作实选冲突；方式与主体集合分别核对。',
 'V10':'公益岗位与产业/分红分支分开。先核同项目、同阶段的用工需求及劳务报酬测算表、续表与申报合计，结合资金来源确认是否计入。金额相同但用途不同不算命中，未取得完整表和汇总关系时只核是否计入。仅对已经计入的分支核岗位、人数、工资及计薪周期、人员来源、年度和三年测算、资金渠道及专项承诺。确认另行筹资且未计入的分支，只说明未触发否决。'
}


def v10_gate(item):
    branches = (item.get('income_review') or {}).get('branches') or []
    if len(branches)!=1 or branches[0]['id']!='A':
        return None
    branch = branches[0]
    check = next((c for c in branch.get('checks',[]) if c['id']=='A_TABLE'),None)
    if check and branch['status'] in ('excluded','potential'):
        return branch['status'], check['reason']


def apply_v10_gate(item, answer):
    gate = v10_gate(item)
    if gate is None:
        return None
    state, reason = gate
    status = 'pass' if state=='excluded' else 'manual'
    for key in ('findings','missing','next_steps','located_items','risks','confirmed'):
        answer[key] = []
    answer.update(verdict=status,conclusion=status,reason=reason)
    answer['confirmed' if state=='excluded' else 'missing'] = [reason]
    if state=='potential':
        answer['next_steps'] = ['对照同阶段用工需求及劳务报酬测算表的续页、申报合计和资金来源，确认是否计入。']
    # A model opinion about an inapplicable requirement cannot create a conflicting judgment.
    answer.pop('conflict_with_script',None)
    answer.pop('manual_review_required',None)
    return status


def v10_scope_quotes(item, quotes):
    check = next((c for c in item.get('business_checks',[]) if c['id']=='A_TABLE'),{})
    def norm(value):
        return re.sub(r'\s+','',value or '')
    return [quote for quote in quotes if any(
        quote.get('block_id')==ref.get('block_id') and quote.get('page')==ref.get('page')
        and norm(quote.get('quote')) and norm(quote.get('quote')) in norm(ref.get('quote'))
        for ref in check.get('evidence',[]))]


def regional_investment_claim(text):
    """区域汇总额与单项目批复金额不构成 V3 同口径差异。"""
    return bool(re.search(r'(?:区域|全县|全市|全域|县域|统计公报).{0,22}重点项目|共确定重点项目|首批\s*\d+\s*个项目',text)
                and re.search(r'总投资|投资额|亿元|数量级|背景材料',text))


def mentioned_pages(text):
    return {int(a or b) for a,b in re.findall(r'(?<![A-Za-z])[Pp]\s*(\d+)|第\s*(\d+)\s*页',text)}


def v3_background_step(text, background):
    return regional_investment_claim(text) or (
        bool(mentioned_pages(text).intersection(page for claim in background for page in mentioned_pages(claim)))
        and bool(re.search(r'背景|移至附录|背景材料混入',text)))


def task(qid,item):
    if qid not in POINTS:return ''
    import budget_nine
    points = POINTS[qid]
    if budget_nine.enabled():
        points = {
            'V1':'核申请中央资金200—1000万元（含端点）及劳务报酬占比≥40%。分别列金额、原页、公式。另查本项目有效财政评审报告或政府／财政部门明确不再进行财政预算评审的说明，有任一有效件则不适用90%条件；确认均未提供时，中央资金÷建安费不得超过90%。材料未核实只标待核，比例只作条件试算，不把未检出当作没有。',
            'V2':'分别核本项目初步设计文本、图纸、概算册及初设批复；必须定位文件本体，正文提及不能替代；明确代初设的合并批复可列出处，签章效力另核。确认缺失列不满足，仅本次片段未检出列待核。',
            'V3':POINTS['V3']+' 劳务组织模式的文书一致性与方式合规性分别核查。本项目须采用村民自建，由项目理事会、村级劳务合作社或股份经济合作社承接。实际采用竞争性磋商、谈判或招标等施工方式，即使各文书一致也不满足。政策选项及材料采购不当作实际施工方式。',
            'V9':'必须村民自建，允许项目理事会、村级劳务合作社、股份经济合作社承接。实际采用竞争性磋商、谈判或招标等施工方式即不满足，即使跨材料一致也不能通过。先排除否定句、政策选项及材料/监理采购，再核实际方式及表述一致性。'
        }.get(qid, points)
    if qid == 'V7':
        points += ' 工日报酬高于程序提示值只填下一步建议，不列为不满足、待核或否决。'
    if qid=='V1':
        points += ' 可研与初设的90%检验须分两行。分别引用各阶段中央资金、建安费并计算；初设满足不冲销可研超限。已证实两类财评材料均未提供且阶段超限时列不满足，未核实财评材料时标明条件。'
    if qid=='V6':
        points += ' 同一建设事项、相同或能确认适用的阶段内优先使用已定位的其他原文尺寸。程序已有可对应的宽、深、高或口径时，不因概况未重写参数就另报缺项。不可借用无关工程或不同路段尺寸。'
    if qid=='V2':
        pages = item.get('drawing_pages') or []
        if pages:
            points += (' 程序已定位原件图纸页 '+ '、'.join('p'+str(p) for p in pages[:12])+
                       '。图幅没有进入文本片段时，沿用图纸存在结论，不得报告缺图；需要核图幅内容只写核查具体图幅的建议。')
        points += ' 核实整份批复的题名、文号、批准正文和落款，续页单页无签字公章不自动判失效。设计文本、概算册或图纸的每一页不要求公章签字影像。'
    if qid=='V3':
        points+=' 区域统计、全县重点项目合计投资及其他项目金额只属背景，同本项目批复金额不交叉比对，也不要求因此删改正文。'
    if qid=='V10' and (gate := v10_gate(item)):
        points += (' 本轮只核计入口径。优先引用同阶段测算表的合计行及资金来源说明，'
                   '不要把未触发的岗位、人员、工资、承诺函写成缺项。')
    if qid in ('V3', 'V9'):
        points += (' 仅在租购聘事项明确对应机械租赁、建设材料采购、材料运输、聘请专业人员或委托施工管理和质量监督时，'
                   '把询价比价、竞争性谈判、竞争性磋商与对应事项单列。明确用于确定施工承接方的竞争性方式判不满足。'
                   'V9按谁组织、谁施工、谁受托做什么分别列证据。同项目两份完整可比的组织主体组合有差异，直接列不满足及差异主体。')
    checks=item.get('business_checks') or []
    lines=[str(c.get('id',''))+' '+str(c.get('title',''))+'〔'+str(c.get('status','未定'))+'〕：'+str(c.get('reason',''))[:500] for c in checks[:35]]
    return ('\n【当前业务边界（内部规则ID）】'+points+
      '\n【逐项回答要求】结论使用通过、不通过、现阶段符合但待核、证据不足、需人工/外部核验。'
      '沿用程序核查点及判定条件，程序已判不满足时，不因本轮模型没有读到引文而另判待核。如果发现新的原文或证据差异，在 next_steps 指明对应核查点、出处及需要做的事。'
      '先简述已证实什么，再说明具体问题和缺少什么、补什么才能完成。未发现问题不等于证明所有未送入资料合规。'
      'confirmed仅列已取得及满足项；findings列明确数值超限、明确不一致及已确认缺失的必需材料；missing列尚未取得但未能确认全包缺失的字段或材料。护坡缺高度等无法比较列待核，不伪造尺寸。'
      '每点单独一条，先字段和短结论，再写实际数值或缺项，不把满足、不满足、待核塞入同一长段。'
      '同一事实只放located_items一次，confirmed不复述已列取数；同一原因只在findings或missing出现一次。'
      '可择一的材料须合在一个条件里说明。财评报告与不再评审说明有一份有效件即可，不能列成两项缺件。'
      '逐条复核程序标为 fail 的检查点。有原文可确认的不符合，须单独写入 findings，说明实际情况及违反的要求。若查证不支持或证据不足，写明该检查点与具体原因，禁止遗漏或照抄程序结论。'
      '不要仅回复“要素齐备”“需人工”；不得保证十项均通过。reason控制在180字左右；细节分别放confirmed、findings、missing、next_steps。'
      '不得新增本项规则未要求的证明或否决条件；不要把目录、定额、历史方案中的关键词当成本项目实际用途。'
      'conclusion填pass/fail/stage_pass/insufficient/manual；stage_pass时verdict必须manual，表示本次可见部分符合，仍有具体条件待核。'
      'evidence逐字复制送审块内连续短句（建议15—80字），块号和物理页必须相符；不得改写数字、重排表格或编造引文。'
      '\n【已找到必须展开】每一项已找到的事实必须填located_items：field为具体字段，content列实际名称、数值与单位、文号或具体表述，evidence列对应块号、物理页和逐字原句。'
      '禁止仅写“已找到岗位/批复/人员/测算”等笼统结论。岗位须列岗位名、人数和工资周期；文件须列题名、机关和文号（未取到的明确写未取得）；人口须列人群名称、人数和口径；计算须列每个基数、公式和结果及全部基数出处。'
      '不同阶段、总数与其中分项分开列；不能把程序线索直接当AI核实。每个located_items的evidence同时列入顶层evidence；未能取得可引用原句则放missing，不得编造内容。'
      '\n【程序分项线索，仅用于查证，不代替原文】\n'+'\n'.join(lines))


def include_located_evidence(obj):
    """结构化事实的引用也必须走既有逐字原文校验。"""
    evidence=list(obj.get('evidence') or []) if isinstance(obj.get('evidence'),list) else []
    rows=obj.get('located_items') if isinstance(obj.get('located_items'),list) else []
    for row in rows[:40]:
        if not isinstance(row,dict):continue
        for ref in row.get('evidence',[]) if isinstance(row.get('evidence'),list) else []:
            if isinstance(ref,dict) and ref not in evidence:evidence.append(ref)
    obj['evidence']=evidence
    return obj


def located_items(obj,checked_quotes):
    """只展示能关联到本次已校验引文的提取项；内容仍为AI提取，不冒充人工确认。"""
    from audit_ai import normalize_block_ref
    result=[];issues=[]
    rows=obj.get('located_items') if isinstance(obj.get('located_items'),list) else []
    for row in rows[:40]:
        if not isinstance(row,dict):continue
        field=pre_decision.safe_prose(row.get('field'),100)
        content=pre_decision.safe_prose(row.get('content'),900)
        matches=[]
        for ref in row.get('evidence',[]) if isinstance(row.get('evidence'),list) else []:
            if not isinstance(ref,dict):continue
            for checked in checked_quotes:
                identified=checked.get('recovered_from') or checked
                if str(ref.get('quote') or '').strip()!=identified.get('quote'):continue
                if (str(ref.get('page'))==str(identified.get('page')) and
                        normalize_block_ref(ref.get('block_id'))==identified.get('block_id') and checked not in matches):
                    matches.append(checked)
        if field and content and matches:
            result.append(dict(field=field,content=content,evidence=matches))
        elif field or content:issues.append('AI提取项“'+(field or '未命名字段')+'”未返回可核对的完整内容及原句，未列为已找到事实')
    return result,issues


def presentation(obj,issues,*,private=False,qid=None):
    if private:return None
    clean=lambda s:pre_decision.safe_prose(s,300)
    def values(key):
        xs=obj.get(key)
        return [clean(s) for s in xs[:10] if isinstance(s,str) and clean(s)] if isinstance(xs,list) else []
    conclusion=obj.get('conclusion')
    if conclusion not in ('pass','fail','stage_pass','insufficient','manual'):conclusion=obj.get('verdict')
    findings=values('findings')
    steps=values('next_steps')
    if qid=='V3':
        background=[s for s in findings if regional_investment_claim(s)]
        findings=[s for s in findings if s not in background]
        steps=[s for s in steps if not v3_background_step(s,background)]
    return dict(conclusion=conclusion,summary=clean(obj.get('reason')),
                confirmed=values('confirmed'),findings=findings,missing=values('missing'),
                next_steps=steps,validation_pending=bool(issues),
                validation_issues=list(issues))


def verdict(obj,normalize):
    value=obj.get('verdict') or obj.get('ai_result') or obj.get('conclusion')
    key=str(value or '').strip().lower()
    if key in ('stage_pass','conditional_pass','现阶段符合','现阶段通过','阶段性通过','有条件通过'):
        obj['conclusion']='stage_pass'
        return 'manual'
    if key in ('需人工核验','需要人工核验','请人工核对','待核','需外部核验','需要外部核验'):
        obj.setdefault('conclusion','manual')
        return 'manual'
    if key in ('not_applicable','not_triggered','未触发','不适用'):
        return 'manual'  # 触发与否须结合正式规则，不把任意模型“不适用”变成通过。
    return normalize(value)
