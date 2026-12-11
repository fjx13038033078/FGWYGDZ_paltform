"""提前批 S10–S14 的独立文本和文书核查。"""
import re

import veto_evidence as ve


def flat(value):
    return re.sub(r'\s+', '', str(value or ''))


def refs(blocks, pattern, *, matched_text=False, affirmative=False):
    found = []
    for block in blocks:
        if not ve.document_text(block) or block.get('role') in ('header_footer','policy_ref','drawing'):
            continue
        for clause in re.split(r'[。；！？]',ve.text(block)):
            if re.search(r'示例|样表|参考模板|历史项目',clause):
                continue
            text = flat(clause)
            for match in re.finditer(pattern, text):
                if affirmative and (
                    re.search(r'(?:尚未|未曾|未|不再|不得|禁止|无需|暂不|是否)$', text[:match.start()])
                    or re.match(r'(?:尚未|未定|待定|有待明确)', text[match.end():])
                ):
                    continue
                found.append(ve.ref(block, (match[0] if matched_text else clause.strip())[:350]))
                break
    return found


def fields(blocks, specs):
    return [(label,refs(blocks,pattern)) for label,pattern in specs]


def native(evidence):
    return [e for e in evidence if not e.get('validity_pending') and not e.get('navigation_only')]


def grade(out, points, values, *, pending=False):
    good = [(label,ev) for label,ev in values if native(ev)]
    names = {label for label,_ in good}
    missing = [label for label,_ in values if label not in names]
    evidence = [ev[0] for _,ev in values if ev]
    reason = '；'.join(label+'「'+ev[0]['quote'][:95]+'」' for label,ev in good)
    if not missing:
        result = out(points,'pass',reason+'。',evidence)
    elif pending or any(ev for label,ev in values if label in missing):
        result = out(None,'manual',(reason+'。' if reason else '')+'待核'+'、'.join(missing)+'。',evidence,True)
    else:
        result = out(points*len(good)/len(values),'partial' if good else 'fail',
                     (reason+'。' if reason else '')+'未检出'+'、'.join(missing)+'。',evidence)
    result['criteria'] = dict(earned=[label for label,_ in good],missing=missing)
    return result


def unread(blocks, ctx):
    return any(b.get('evidence_status')=='ocr_pending' for b in [*blocks,*(ctx.get('scan_candidates') or ())])


_STRUCTURE = r'组织架构图|组织结构图|组织机构图'
_TEAMS = ('班组设置', r'(?:设立|设置|组建|划分)[^。；]{0,25}(?:班组|施工组)|(?:施工|道路|砌筑|排水|运输)[^。；，]{0,8}(?:班组|施工组)[^。；，]{0,15}(?:负责|分工|人员|组长|\d+人)')
_FLOW = ('实施流程', r'(?:先|首先)[^。；]{0,60}(?:然后|其次|再)[^。；]{0,35}(?:施工|务工|签订)|报名[^。；]{0,50}(?:审核|遴选)[^。；]{0,50}(?:签订|上岗)')
_ROLES = ('组织架构说明', r'理事会[^。；]{0,25}(?:负责|职责)|(?:领导小组|建设专班)[^。；]{0,35}(?:组长|成员|构成|下设)|(?:组长|负责人)[^。；]{0,40}(?:副组长|成员)')
_SELF_BUILD_SUBJECT = r'(?:项目理事会|劳务合作社|股份经济合作社|村级合作社|村集体经济合作社)[^。；]{0,22}(?:负责组织实施|组织施工|承接施工|承担施工|履行承包人|作为实施主体)|实施(?:单位|主体)[（(：:由为]+[^。；]{0,32}(?:理事会|合作社)'


def _plan_steps(section):
    evidence = refs(section, _FLOW[1])
    if evidence:
        return evidence
    for b in section:
        if not ve.document_text(b):
            continue
        body = ve.text(b)
        heading = re.search(r'(?m)^\s*(?:\d+(?:\.\d+)+[.．]?\s*)?[^\n。；]{0,18}(?:实施方案流程|实施流程|自建流程)\s*$', body)
        if heading:
            steps = re.split(r'(?m)^\s*\d+(?:\.\d+)+[.．]?\s*[^\n]+', body[heading.end():], maxsplit=1)[0]
            lines = re.split(r'(?m)^\s*\d+[、．.]\s*', steps)[1:]
            actions = [line.strip() for line in lines if re.search(r'备案|签订|签署|招工|培训|公示|验收|审议|委托', line)]
            if len(actions) >= 2:
                return [ve.ref(b, '；'.join(flat(line)[:65] for line in actions[:3]))]
    return []


def _structure_figure(section):
    return [ve.ref(b, str(caption)) for b in section
            if b.get('type') in ('figure', 'image') and not unread([b], {})
            and not any(str(flag).startswith('scan') for flag in b.get('flags', []))
            and (caption := b.get('caption') or b.get('text'))
            and re.search(_STRUCTURE, str(caption))]


def _chapter_part(part, blocks, section, info, ctx, out):
    pid, points=part['id'],float(part['points'])
    if not info:
        if unread(blocks,ctx):
            return out(None,'manual','可研正文的独立章节仍待核对扫描页。',[],True)
        return out(0,'fail','可研正文未检出独立章节，零散表述不计专章分。',[])
    if part.get('kind')=='chapter_exists':
        pages=[b['page_pdf'] for b in section if b.get('page_pdf')]
        evidence=[dict(page=info['page'],block_id=info.get('block_id'),quote=info['title'])]
        if not any(len(flat(ve.text(b)))>len(flat(info['title'])) or b.get('type')=='table' for b in section):
            return out(0,'fail','已定位标题，未取得独立章节正文。',evidence)
        return out(points,'pass',f"「{info['title']}」p{min(pages or [info['page']])}–p{max(pages or [info['page']])}。",evidence)
    if pid=='S9-3':
        return grade(out,points,fields(section,[
            ('发放安排',r'(?:每月|按月|月度)[^。]{0,30}(?:发放|结算)|(?:通过|转入|打入)[^。]{0,25}(?:一卡通|银行卡|账户)'),
            ('监督管理',r'(?:报酬|工资|发放)[^。]{0,35}(?:监督|公示|台账|复核)|(?:监督|公示|台账)[^。]{0,35}(?:报酬|工资|发放)')]),
            pending=unread(section,ctx))
    return None


def _self_build_plan(pid,points,blocks,ctx,out):
    import chapter_scoring
    sources = ctx.get('organization_sources') or [('项目正文', blocks)]
    for material, source in sources:
        info, section = chapter_scoring.find_chapter(source, ['自建实施方案','村民自建实施方案','村级自建实施方案','村民自建项目实施方案'])
        if info and any(ve.document_text(b) and len(flat(ve.text(b))) > len(flat(info['title'])) for b in section):
            break
    else:
        info, section = None, []
    opening = [dict(page=info['page'],block_id=info.get('block_id'),quote=material+' · '+info['title'])] if info else []
    v9 = ctx.get('v9_result') or {}
    method = next((c for c in v9.get('business_checks',[]) if c['id']=='V9-self-build'),{})
    named_subject = refs(section, r'[\u4e00-\u9fff]{2,26}村(?:股份经济合作社|劳务合作社|集体经济合作社)[^。；，]{0,45}(?:承包人权利|承接施工|组织施工|组织实施)', matched_text=True)
    subject = named_subject or refs(section, _SELF_BUILD_SUBJECT)
    if pid in ('S2-1', 'S2-5'):
        value = ('自建实施方案独立章或节', opening) if pid=='S2-1' else ('自建模式与实施主体', subject)
        result = grade(out,points,[value],
                       pending=unread(section or [b for _, source in sources for b in source], {}))
        if pid=='S2-5' and subject and method.get('status')=='fail':
            result['reason'] += ' 自建方案与其他施工承接表述并存，实际采用方式见V3／V9核对。'
            result['evidence'].extend((method.get('evidence') or [])[:1])
        return result
    if not info:
        pending = any(unread(source, {}) for _, source in sources)
        return out(None if pending else 0,'manual' if pending else 'fail',
                   '未定位自建实施方案专章或专节，方案细节待取证。' if pending else '可核正文未定位自建实施方案专章或专节，未取得对应方案细节。',[],pending)
    if pid=='S2-2':
        values = [(_ROLES[0], refs(section, _ROLES[1], matched_text=True))]
    elif pid=='S2-6':
        values = [('组织结构图本体', _structure_figure(section))]
    elif pid=='S2-3':
        values = fields(section,[('工作任务和职责',r'(?:负责|职责|分工)[^。]{0,26}(?:施工|材料采购|资金管理|质量监督|务工组织|工程建设资料)')])
    elif pid=='S2-4':
        values = [(_FLOW[0], _plan_steps(section))]
    else:
        return _self_build_teams(section,points,out)
    return grade(out,points,values,pending=unread(section,{}))


def _self_build_teams(section,points,out):
    group_names = r'施工管理组|质量监督组|财务管理组|材料采购组|物资保管组|档案(?:收集|管理)组'
    assignments = refs(section,r'(?:项目理事会|理事会|本项目)[^。；]{0,30}(?:下设|设立|成立|设置)[^。；]{0,100}(?:'+group_names+r')')
    assignments = [e for e in assignments if not re.search(r'一般下设|原则上下设|可下设',flat(e['quote']))]
    team = refs(section,_TEAMS[1],affirmative=True)
    named_groups = refs(section,r'(?:领导小组|项目理事会)下设[二三四五六七八九十2-9]个(?:工作|管理)小组')
    work_duties = refs(section,r'(?:工作组|管理组|监督组)[。；：:]?[^。；]{0,8}(?:主要)?负责[^。；]{4,35}')
    if not assignments and named_groups:
        assignments = named_groups

    duties = refs(section,r'(?:'+group_names+r')[：:，]?[^。；]{0,22}(?:负责|职责|由[^。；]{2,20}(?:担任|负责))')
    members = refs(section,r'(?:各(?:管理)?小组|各组|'+group_names+r')[^。；]{0,32}(?:不少于[三3]人|[三四五六七八九3-9]人|[：:][^。；]{2,30}[、，][^。；]{2,10}[、，])')
    delegated = refs(section,r'(?:施工管理|质量监督)[^。；]{0,45}(?:聘请[^。；]{0,15}有资质|委托[^。；]{0,15}第三方机构)')
    procedure = refs(section,r'民主(?:议定|审议|表决)[^。；]{0,28}(?:公示|公开)|(?:公示|公开)[^。；]{0,32}民主(?:议定|审议|表决)')
    if not (assignments or team or delegated):
        return out(0,'fail','未定位本项目施工班组或理事会下设管理小组。',[])
    if delegated and procedure:
        return grade(out,points,[('施工管理／质量监督按民主议定、公示后聘用或委托',delegated+procedure),
                                  ('其余管理小组、人员和职责',assignments+duties+members if assignments and duties and members else [])])
    if assignments:
        return grade(out,points,[('下设管理小组',assignments),('小组人员及人数安排',members),('小组具体职责',duties or work_duties)])
    return grade(out,points,[('施工班组设置',team),('管理小组人员及职责',duties+members if duties and members else [])],
                 pending=unread(section,{}))


_ORGANIZATION_FIELDS = {
    'S15-4': [
        ('领导小组构成', r'(?:领导小组|建设专班)[^。；]{0,68}(?:副组长|成员|组成|下设)|以[^。；]{2,30}为组长[^。；]{0,55}(?:副组长|为成员)'),
        ('责任人或责任职务', r'[\u4e00-\u9fff]{2,24}(?:为|任|担任)(?:项目)?组长|(?:责任人|组长|负责人)(?:由|为|[：:])[\u4e00-\u9fff]{2,24}'),
    ],
    'S15-2': [
        ('宣传动员', r'(?:入户|进村|村务公示栏|微信群|广播|村民代表会议)[^。；]{0,35}(?:宣传|发布招工公告)|(?:组织|开展)[^。；]{0,12}宣传动员'),
        ('劳动力摸底', r'(?:开展|组织|入户|进行)[^。；]{0,28}(?:摸底|摸排|务工意愿调查)|(?:统计|登记)[^。；]{0,32}(?:务工意愿|劳动力|就业诉求)'),
        ('民主审议', r'(?:村民代表大会|村民代表会议|党员代表会议|村民会议)[^。；]{0,22}(?:审议|表决|议定|推选)[^。；，]{0,25}(?:人选|人员名单|人选名单|实施方案)|(?:审议|表决|议定)[^。；]{0,22}(?:务工人选|人员名单|实施方案)'),
    ],
    'S15-3': [
        ('报名与登记', r'(?:登记|审核)[^。；]{0,20}(?:务工人员名单|报名信息|人员信息)|(?:务工人员|劳动力|群众)[^。；]{0,22}报名|报名登记'),
        ('签订务工合同或协议', r'签[订定署][^。；]{0,20}(?:务工|用工|劳务|劳动|意向就业)(?:合同|协议)'),
        ('考勤记录', r'(?:负责|每日|每天|记录|做好|建立|审核)[^。；]{0,20}(?:考勤|出勤登记)|考勤(?:登记|记录|台账|管理|制度)'),
        ('务工监督', r'(?:核查|审核|核实|公示|督促)[^。；]{0,25}(?:考勤|出勤|务工台账|务工记录)|(?:务工台账|务工记录|考勤)[^。；]{0,10}(?:核实|核查|复核)|(?:督促|核查|监督|公示)[^。；]{0,30}(?:劳务报酬|务工信息)|(?:群众务工|务工管理|劳务报酬)[^。；]{0,20}(?:接受监督|监督检查|公示)'),
    ],
}


def _organization(part, blocks, ctx, out):
    pid,points=part['id'],float(part['points'])
    sources = ctx.get('organization_sources') or [('项目正文', blocks)]
    material, source = sources[0]
    subject = refs(source, _SELF_BUILD_SUBJECT, affirmative=True)
    for candidate_name, candidate in sources[1:]:
        if subject:
            break
        candidate_subject = refs(candidate, _SELF_BUILD_SUBJECT, affirmative=True)
        if candidate_subject:
            material, source, subject = candidate_name, candidate, candidate_subject
    check = next((c for c in (ctx.get('v9_result') or {}).get('business_checks',[]) if c['id']=='V9-self-build'),{})
    conflict = check.get('status') == 'fail'
    if pid == 'S15-1':
        result = grade(out,points,[('自建或合作社模式及对应主体',subject)],pending=unread(source,{}))
        if conflict:
            reason = ('自建或合作社实施与其他施工承接表述并存，尚不能认定最终采用的模式和主体，见V3／V9。'
                      if subject else check['reason'])
            return out(0,'fail',reason,
                       (check.get('evidence') or [])[:2]+subject[:1])
    else:
        values = [(label, refs(source, pattern, matched_text=True, affirmative=True)) for label, pattern in _ORGANIZATION_FIELDS[pid]]
        if pid=='S15-4':
            # 优先列确定了具体职务的原文，并让小组构成引用同一页。
            roles = values[1][1]
            roles.sort(key=lambda e: '或' in e['quote'])
            if roles:
                values[0][1].sort(key=lambda e: e['page'] != roles[0]['page'])
        if pid == 'S15-3':
            hire = refs(source, r'(?:确定|登记)[^。；]{0,30}(?:人选|务工人员名单)[^。；]{0,40}签[订定署][^。；]{0,22}(?:合同|协议)|务工人选确定后[^。；]{0,30}签[订定署][^。；]{0,22}(?:合同|协议)', matched_text=True, affirmative=True)
            oversight = refs(source, r'(?:核查|审核|核实|公示|督促)[^。；]{0,25}(?:考勤|出勤|务工台账)|(?:考勤|出勤|务工台账)[^。；]{0,10}(?:核实|核查|复核)', matched_text=True, affirmative=True)
            linked = (subject and all(native(ev) for _, ev in values)
                      and native(hire) and native(oversight)
                      and all(native(refs(source, pattern, affirmative=True)) for key, specs in _ORGANIZATION_FIELDS.items()
                              if key != 'S15-3' for _, pattern in specs))
            if not conflict:
                values.append(('模式、任务与务工流程的衔接依据', hire[:1]+oversight[:1] if linked else []))
            else:
                result = grade(out,points*0.8,values,pending=unread(source,{}))
                result['criteria']['missing'].append('模式、任务与务工流程的衔接依据')
                result['reason'] = f'{material}。'+result['reason']
                for lead in (hire, oversight):
                    if lead:
                        ref = lead[0]
                        result['reason'] += f" p{ref['page']}写明「{ref['quote']}」。"
                        if ref not in result['evidence']:
                            result['evidence'].append(ref)
                result['reason'] += f' 承接表述冲突，流程与最终实施主体的衔接未确认，衔接项扣{points / 5:g}分。'
                if result['earned'] is not None:
                    result['status'] = 'partial' if result['earned'] else 'fail'
                return result
        result = grade(out,points,values,pending=unread(source,{}))
    result['reason'] = f'{material}。'+result['reason']
    return result


_APPROVAL_FIELDS = {
    'S12-1':[('政策要求',r'能用人工[^。]{0,30}机械|能用当地群众[^。]{0,25}专业队伍'),
             ('实际承接方式',r'不(?:采用|进行)?招(?:投)?标|简化(?:发包|承接)|(?:通过|采用|实行)(?:竞争性磋商|竞争性谈判|招标|单一来源)(?:确定|委托)?(?:的?施工企业)?|(?:承接方式|施工方式)[：:]?(?:为|采用)?[^。]{0,12}(?:竞争性磋商|竞争性谈判|招标|单一来源)'),
             ('村民自建务工组织模式',r'(?:务工组织模式|劳务组织模式)[^。]{0,18}(?:村民自建|村级自建)|(?:采取|采用|实行)(?:村民自建|村级自建)'),
             ('综合赈济模式',r'(?:综合)?赈济模式[^。]{0,32}(?:公益|产业)')],
    'S12-2':[('吸纳务工人数',r'(?:吸纳|带动)[^。]{0,25}\d+人'),
             ('重点群体分项',r'(?:脱贫人口|监测对象|低收入人口|返乡农民工|退役军人|高校毕业生)[^。；，]{0,12}\d+人'),
             ('劳务报酬金额',r'劳务报酬(?:规模|金额|总额|为|[：:]){0,3}\d+(?:[.．·，]\d+)?万元'),
             ('劳务报酬比例',r'(?:劳务报酬[^。；]{0,40}(?:占|比例)|占(?:申请)?中央资金)[^。；]{0,30}?\d+(?:[.．·，]\d+)?[%％]')],
}
_APPROVAL_REQUIREMENTS = {
    'S12-1': _APPROVAL_FIELDS['S12-1'][:1],
    'S12-4': _APPROVAL_FIELDS['S12-1'][1:2],
    'S12-5': _APPROVAL_FIELDS['S12-1'][2:3],
    'S12-6': _APPROVAL_FIELDS['S12-1'][3:],
    'S12-2': _APPROVAL_FIELDS['S12-2'][:2],
    'S12-7': _APPROVAL_FIELDS['S12-2'][2:],
}
_APPROVAL_COMPARISONS = {'S12-3':'labor','S12-8':'wage','S12-9':'total','S12-10':'central'}


def _scan_field_values(candidates,specs):
    import scan_precheck as sc
    found = []
    for label, pattern in specs:
        for b in candidates:
            body = b
            if b.get('material_kind')=='approval':
                body = dict(b,text=re.split(r'附\s*件\s*[：:]',b['text'],maxsplit=1)[0])
            compact = sc.flat(body['text'])
            matches = list(dict.fromkeys(m[0] for m in re.finditer(pattern,compact)
                                         if (b.get('material_kind')!='approval' or
                                             not re.search(r'(?:未|不得|不|是否|可选)$',compact[:m.start()]))))
            if matches:
                found.append((label,'、'.join(matches[:8]),sc.cite(body,pattern)))
    return found


def _append_scan_leads(result, leads, heading):
    if leads:
        result['reason'] += f' {heading}：'+'；'.join(f"p{e['page']} {label}「{quote}」" for label,quote,e in leads)+'。'
        result['evidence'].extend(e for _,_,e in leads)
    return result


def _approval_score(pid,points,blocks,ctx,out):
    import v3_depth
    vols=ctx['volumes']
    v3=ctx.get('v3_result') or {}
    if pid in _APPROVAL_REQUIREMENTS:
        checked=v3_depth.verified_approval_blocks(blocks,vols)
        sources=ve.volume_map(vols)
        scoped=[('可研批复',[b for b in checked if b.get('page_pdf') in ve.pages_of(sources.get('ky_pf')) or b.get('source_kind')=='ky_pf']),
                ('初设批复',[b for b in checked if b.get('page_pdf') in ve.pages_of(sources.get('cs_pf')) or b.get('source_kind')=='cs_pf'])]
        specs = _APPROVAL_REQUIREMENTS[pid]
        scans = [b for b in ctx.get('scan_candidates',[]) if b.get('material_kind')=='approval']
        values, stage_notes, ocr_evidence, ratios, stage_scores = [], [], [], {}, []
        for stage, body in scoped:
            stage_scans = [b for b in scans if b.get('material')==stage]
            leads = _scan_field_values(stage_scans,specs)
            stage_details, supported = [], 0
            for label, pattern in specs:
                verified = refs(body,pattern,matched_text=True,affirmative=pid!='S12-4')
                if pid=='S12-6' and verified:
                    modes = {m[0] for e in refs(body,r'赈济(?:模式|方式)[^。；]{0,42}',matched_text=True)
                             for m in re.finditer(r'公益(?:类)?|产业(?:类)?',e['quote'])}
                    normalized = {m[:2] for m in modes}
                    if len(normalized)>1:
                        stage_details.append('同时写有公益和产业模式，未明确二选一')
                        verified = []
                if verified:
                    supported += 1
                    values.extend(verified[:1])
                    ref=verified[0]
                    stage_details.append(f"p{ref['page']} {label}「{ref['quote']}」")
                    if label=='劳务报酬比例':
                        ratios[stage] = [e['quote'] for e in verified]
                else:
                    found = [(quote,e) for k,quote,e in leads if k==label]
                    if found:
                        stage_details.extend(f"p{e['page']} OCR线索 {label}「{quote}」" for quote,e in found)
                        ocr_evidence.extend(e for _,e in found)
                        usable = [(quote,e) for quote,e in found if e.get('identity')=='full_name']
                        if label=='综合赈济模式':
                            modes = {m[0] for quote,_ in usable for m in re.finditer(r'公益|产业',quote)}
                            if len(modes)!=1:
                                usable = []
                        if label in ('吸纳务工人数','劳务报酬金额','劳务报酬比例'):
                            units = {'吸纳务工人数':'人','劳务报酬金额':'万元','劳务报酬比例':'[%％]'}
                            nums = {m[0].replace('％','%').replace('．','.').replace('，','.').replace('·','.')
                                    for quote,_ in usable if (m:=re.search(r'\d+(?:[.．·，]\d+)?'+units[label],quote))}
                            if len(nums)!=1:
                                usable = []
                        if usable:
                            supported += 1
                        else:
                            stage_details.append(label+'的项目归属、数值或口径未确认，该字段计0分')
                        if label=='劳务报酬比例':
                            ratios[stage] = [quote for quote,_ in found]
                    else:
                        stage_details.append(label+'未定位'+('正文' if not body and not stage_scans else '条款'))
            stage_score = points * supported / (2 * len(specs))
            stage_notes.append(f'{stage}（{stage_score:g}／{points/2:g}分）：'+'；'.join(dict.fromkeys(stage_details))+'。')
            stage_scores.append(stage_score)
        earned = sum(stage_scores)
        result = out(earned,'pass' if earned==points else 'partial' if earned else 'fail','',values,bool(ocr_evidence))
        if earned!=points:
            result['provisional_score'] = True
        result['reason'] = '\n'.join(stage_notes)
        if ocr_evidence:
            result['reason'] += '\n已归属本项目且内容明确的OCR条款已计入初评分；文书原件可另行复核。'
            result['provisional_score'] = True
        if pid=='S12-7' and len(ratios)==2:
            amounts = {stage:{m[0].replace('％','%').replace('．','.').replace('，','.').replace('·','.')
                               for quote in quotes for m in re.finditer(r'\d+(?:[.．·，]\d+)?[%％]',quote)}
                       for stage,quotes in ratios.items()}
            if all(len(values)==1 for values in amounts.values()):
                first,last = (next(iter(amounts[stage])) for stage in ('可研批复','初设批复'))
                result['reason'] += f'\n跨阶段占比参照：可研{first}、初设{last}，'+('一致。' if first==last else '存在变动，核对调整依据。')
        result['evidence'].extend(ocr_evidence)
        return result
    return _approval_compare(_APPROVAL_COMPARISONS[pid],points,blocks,vols,v3,out)


def _approval_compare(field,points,blocks,vols,v3,out):
    from decimal import Decimal
    labels={'labor':r'(?:吸纳|带动)(?:务工|就业)?(?:人数|数)?','wage':r'(?:发放)?劳务报酬(?:规模|总额|金额)?',
            'total':r'(?:项目)?总投资','central':r'(?:申请)?中央(?:预算内)?(?:以工代赈)?(?:资金|投资)'}
    def candidates(body, field):
        hits={}
        for block in body:
            if block.get('type')=='table':
                entries=[]
                for n,row in enumerate((block.get('table') or {}).get('cells',[]),1):
                    if len(row)<2 or not re.fullmatch(labels[field],flat(row[0])):continue
                    entries.append((f'{row[0]}：{row[1]}',dict(ve.ref(block,' | '.join(str(c or '') for c in row)),row=n)))
            else:
                entries=[(ve.text(block),ve.ref(block))]
            for text,e in entries:
                for m in re.finditer(labels[field]+r'(?:为|[：:]|共计)?\s*(\d[\d,]*(?:\.\d+)?)\s*(万元|元|人)',flat(text)):
                    if (field=='labor')!=(m[2]=='人'):continue
                    value=Decimal(m[1].replace(',',''))
                    hits[value/10000 if m[2]=='元' else value]=e
        return hits
    checks=[c for c in v3.get('business_checks',[]) if c.get('comparison_scope')=='same_stage' and c.get('field')==field]
    notes, evidence = [], [e for c in checks for e in c.get('evidence',[])]
    for c in checks:
        evidence.extend(d['evidence'] for d in c.get('contradictions',[]) if d.get('evidence'))
    comparisons = {c['title'].split('·',1)[0]:c for c in checks}
    expected = {}
    earns = []
    stage_cap = points / 3
    form_cap = points / 6
    for stage in ('可研','初设'):
        check = comparisons.get(stage)
        if not check:
            notes.append(f'{stage}批复↔同阶段报告（0／{stage_cap:g}分）：未定位可比数据')
            continue
        same = check.get('comparison_result')=='same' and check.get('status') in ('pass','supported')
        earns.append(stage_cap if same else 0)
        notes.append(f'{stage}批复↔同阶段报告（{earns[-1]:g}／{stage_cap:g}分）：'+(check.get('reason') or ('一致' if same else '未取得一致依据')))
        value = check.get('values',{}).get('approval','')
        if (m := re.fullmatch(r'(\d[\d,]*(?:\.\d+)?)(万元|元|人)',value or '')):
            expected[stage] = Decimal(m[1].replace(',','')) / (10000 if m[2]=='元' else 1)
    unit = '人' if field=='labor' else '万元'
    if len(expected)==2:
        left,right = expected['可研'],expected['初设']
        notes.append(f'跨阶段批复参照：可研{left:f}{unit}、初设{right:f}{unit}，'+
                     ('数值相同' if left==right else f'变动{right-left:+f}{unit}，核对调整依据')+'（仅提示）')
    else:
        missing = '、'.join(stage for stage in ('可研','初设') if stage not in expected)
        notes.append(f'跨阶段批复参照：{missing}批复缺少唯一同口径值（仅提示）')
    for source,title in [('application','投资建议计划'),('basic','基本情况表')]:
        supplement=[b for b in blocks if ve.source_of(b,vols)==source and not ve.policy(b) and not b.get('review_candidate')]
        values=candidates(supplement,field)
        evidence.extend(values.values())
        if not values:
            notes.append(f'{title}（0／{form_cap:g}分）：本字段未定位')
            continue
        declared = set()
        for b in supplement:
            heading = ' '.join(b.get('chapter_path') or [])
            explicit = b.get('source_stage')
            if explicit in ('design','cs_design','初设') or re.search(r'(?:初设|初步设计)(?:阶段|口径)',heading):
                declared.add('初设')
            if explicit in ('feasibility','ky_text','可研') or re.search(r'(?:可研|可行性研究)(?:阶段|口径)',heading):
                declared.add('可研')
        target = expected.get(next(iter(declared))) if len(declared)==1 else (
            next(iter(expected.values())) if not declared and len(expected)==2 and len(set(expected.values()))==1 else None)
        found_text='、'.join(f'{n:f}{unit}' for n in values)
        if len(values)!=1 or target is None or not native(list(values.values())):
            notes.append(f'{title}（0／{form_cap:g}分）：{found_text}，来源、阶段或数值未确认')
        elif next(iter(values))!=target:
            notes.append(f'{title}（0／{form_cap:g}分）：{found_text}，对应批复为{target:f}{unit}，不一致')
        else:
            earns.append(form_cap)
            notes.append(f'{title}（{form_cap:g}／{form_cap:g}分）：{found_text}，与对应批复一致')
    reason = '\n'.join(note.rstrip('。')+'。' for note in notes)
    evidence = list({(e.get('page'),e.get('block_id'),e.get('table_row',e.get('row')),e.get('quote')):e
                     for e in evidence}.values())
    earned = sum(earns)
    result = out(earned,'pass' if earned==points else 'partial' if earned else 'fail',reason,evidence,earned!=points)
    result['provisional_score'] = earned!=points
    result['evidence'] = evidence
    return result


_OTHER_PERMITS = {
    'S13-3':('水土保持',r'水土保持|水保',r'水土保持方案[^。；]{0,25}(?:批复|批准|准予)|关于[^。；]{0,50}水土保持方案的批复'),
    'S13-7':('防洪',r'防洪|洪水影响',r'(?:防洪|洪水影响)[^。；]{0,35}(?:批复|批准|准予)'),
    'S13-8':('林地',r'林地',r'准予使用林地|使用林地行政许可'),
}


def _permit(pid,points,blocks,ctx,out):
    vols=ve.volume_map(ctx['volumes'])
    if pid in ('S13-1','S13-2','S13-5','S13-6'):
        land=pid in ('S13-1','S13-5')
        signature=pid in ('S13-5','S13-6')
        key='yongdi' if land else 'huanping'
        body=[b for b in blocks if b.get('page_pdf') in ve.pages_of(vols.get(key))]
        agency=(r'自然资源(?:局|主管部门)|行政审批(?:服务管理)?局' if land
                else r'生态环境(?:局|主管部门)|行政审批(?:服务管理)?局')
        labels=([('永久基本农田',r'不(?:涉及|占用)永久基本农田'),
                 ('生态保护红线',r'不(?:涉及|占用|突破)生态保护红线'),
                 ('选址或免办意见',r'(?:原则)?同意[^。；]{0,15}选址|无[需须]办理[《〈“]?[^。；]{0,12}用地预审(?:和|及|与)?(?:规划)?选址[^。；]{0,8}')]
                if land else
                [('环评意见或登记表',r'无需办理[^。]{0,15}环评|不纳入[^。]{0,20}环境影响评价|建设项目环境影响登记表')])
        scans = [b for b in ctx.get('scan_candidates',[])
                 if b.get('material_kind')==('land' if land else 'environment')]
        verified = [b for b in [*body, *scans] if b.get('identity')=='full_name'
                    and b.get('material_kind')==('land' if land else 'environment')]
        import scan_precheck
        def permit_refs(items, pattern):
            found = []
            seen = set()
            for block in items:
                match = re.search(pattern, flat(ve.text(block)))
                if not match or match[0] in seen:
                    continue
                seen.add(match[0])
                found.append(scan_precheck.cite(block,pattern) if block.get('evidence_status') else
                             ve.ref(block, next((line.strip() for line in re.split(r'[。；\n]', ve.text(block))
                                                 if re.search(pattern,flat(line))),ve.text(block)[:150])))
            return found

        noprocedure = (r'无[需须]办理[《〈“]建设项目用地预审(?:和|及|与)?(?:规划)?选址意见书[》〉”]'
                       r'|(?:该|本)项目[^。；]{0,24}无[需须]办理(?:用地预审|规划选址)'
                       r'|(?:原则)?同意(?:本|该)?项目选址(?=[。；，、]|$)' if land else
                       r'无[需须]办理[^。；]{0,15}环评手续|不纳入[^。；]{0,20}环境影响评价管理')
        receipt = (r'备?案回执[：:]?[^。；]{0,45}备案|登记表[已己]经?[^。；]{0,8}完成备案'
                   r'|备案(?:号[：:]?[A-Za-z0-9-]{5,}|日期[：:]?\d{4})')
        forms = [b for b in verified if all(t in flat(ve.text(b)) for t in
                 ('建设项目环境影响登记表','建设单位','建设内容及规模'))]
        receipt_refs = permit_refs(forms,receipt)
        form_refs = permit_refs(forms, r'建设项目环境影响登记表')
        decision_refs = permit_refs(verified,noprocedure)
        authority = permit_refs(verified,agency)
        stamps = refs(verified,r'已加盖[^。；]{0,12}(?:公章|印章)|已盖章|(?:加盖|使用)电子印章')
        if signature:
            role = bool(authority or (not land and receipt_refs))
            evidence = [*authority, *receipt_refs]
            note = ('已定位出具机关' if authority else '已定位本项目登记表备案回执' if receipt_refs
                    else '未定位本项目出具机关' if land else '未定位主管机关或登记表备案依据')
            if role and stamps and (land or not form_refs):
                return out(points,'pass',note+'，并读到明确签章记录。',evidence[:2]+stamps[:1])
            result = out(points / 2 if role else None,'partial' if role else 'manual',
                         note+'。'+('登记表签字、盖章尚无可核证据。' if not land and form_refs else
                                      '正式印章尚无可核证据。'),
                         evidence[:2] or [ve.ref(b,ve.text(b)[:100]) for b in (verified or scans)[:2]],True)
            if role:
                result['provisional_score']=True
            return result
        if land:
            lines = [permit_refs(verified,pattern) for _,pattern in labels[:2]]
            states = [name+('已定位' if evidence else '未定位') for (name,_),evidence in zip(labels[:2],lines)]
            states.append('选址同意或免办决定'+('已定位' if decision_refs else '未定位'))
            evidence = decision_refs[:1]+[e for entries in lines for e in entries[:1]]
            accepted = bool(decision_refs or all(lines))
        else:
            states = ['主管部门免办意见'+('已定位' if decision_refs else '未定位'),
                      '已填写的环境影响登记表'+('已定位' if form_refs else '未定位')]
            evidence = decision_refs[:1]+form_refs[:1]+receipt_refs[:1]
            accepted = bool(decision_refs or form_refs)
        reason = '，'.join(states)+'。'
        if accepted:
            if evidence and all(e.get('evidence_status')=='ocr_pending' for e in evidence):
                result = out(points,'pass',reason+'按已归属本项目的扫描正文计分。',evidence,True)
                result['provisional_score']=True
                return result
            return out(points,'pass',reason,evidence)
        leads = _scan_field_values(scans,labels)
        return _append_scan_leads(out(None,'manual',reason+'本项目文件正文依据未取得。',
                                      evidence,True),leads,'OCR线索')
    if pid in _OTHER_PERMITS:
        scans = [b for b in ctx.get('scan_candidates',[]) if b.get('material_kind')=='other']
        label,topic,proof = _OTHER_PERMITS[pid]
        none = refs(blocks,r'(?:本项目|本工程)[^。；]{0,12}(?:不涉及|不占用|无需办理)[^。；]{0,9}(?:'+topic+r')')
        found = refs(blocks,proof)
        leads = _scan_field_values(scans,[(label,proof)])
        if native(none) and not found and not leads:
            return out(None,'not_applicable','正文明确不涉及'+label+'，按不适用口径核算。',none[:2],True)
        requirement = '用林行政许可及项目归属' if pid=='S13-8' else '是否触发、批复原件及是否在开工前取得'
        evidence = found[:2]+[e for _,_,e in leads]
        status = '已定位'+label+'审批线索' if evidence else '未定位'+label+'许可本件'
        return out(None,'manual',status+'；待核'+requirement+'。',evidence,True)
    return None


_NO_LOCAL_FUNDS = r'(?:本项目|本工程)[^。；]{0,18}(?:无地方配套资金|不安排地方配套资金|无需地方配套资金)'


def _fund_commitment(part,blocks,ctx,out):
    import payment_proof
    no_funds = refs(blocks,_NO_LOCAL_FUNDS)
    if native(no_funds):
        funding = dict(earned=1.5,reason='本项目明确无需地方配套资金。',evidence=no_funds[:1])
    else:
        funding = payment_proof.score({**part,'points':1.5,'_require_fund_amount':False,
                                        '_fund_field':'combined'},blocks,ctx['volumes'],ctx)
    debt = _county_debt(0.5,blocks,ctx,lambda earned,status,reason,evidence,*_:
                        dict(earned=earned,status=status,reason=reason,evidence=evidence))
    earned = (funding['earned'] or 0)+(debt['earned'] or 0)
    result = out(earned,'pass' if earned==2 else 'partial' if earned else 'fail',
                 funding['reason']+'\n'+debt['reason'],
                 funding['evidence'][:3]+debt['evidence'][:2],earned<2)
    if native(no_funds):
        brief = '项目明确无需地方配套资金。'
    elif not funding.get('evidence'):
        brief = '未定位本项目配套资金承诺函。须补充资金渠道和到位安排。'
    else:
        fields = funding.get('verified_fund_fields') or []
        brief = ('已定位承诺函及资金渠道。' if '资金渠道' in fields else '已定位承诺函线索，资金渠道未确认。')
        brief += ('已明确到位安排。' if any('到位' in f for f in fields) else '未定位到位时限，需补充。')
    if debt['status']=='fail':
        brief += '需补县级政府不新增地方债务说明。'
    elif debt['status']=='not_applicable':
        brief += '暂未确认触发县级债务说明。'
    else:
        brief += '已定位县级债务说明。'
    result['display_reason'] = brief
    if earned < 2 or funding.get('provisional_score'):
        result['provisional_score'] = True
    return result


_PAY = r'劳务报酬|务工报酬|农民工工资|务工工资|工资发放|报酬发放'
_PAYER_ROLE = r'(?:县财政局|乡镇财政所|财政部门|劳务合作社|股份经济合作社|项目理事会|村委会|村民委员会|乡镇政府|项目业主单位|建设单位|项目实施单位|施工单位|施工企业)'
_PAYER = re.compile(r'(?:由|发放主体[：:]|支付主体[：:])('+_PAYER_ROLE+r'(?:或'+_PAYER_ROLE+r')?)(?=(?:(?:统一|按月|直接|及时|足额|负责|代为|代))*?(?:通过|发放|支付|代发)|[。；，]|$)')
_CHANNEL = r'(?:通过|转入|打入|拨付至)[^。；，]{0,28}(?:一卡通[”"]?|银行卡|银行账户|银行转账)[^。；，]{0,8}(?:发放|支付|兑付)|(?:银行卡|一卡通)[^。；，]{0,8}(?:发放|支付)'
_MONTHLY = r'(?:按月|每月|逐月|月结)[^。；]{0,28}(?:发放|支付|结算)|发放(?:周期|频次)(?:[：:]|最长)?(?:不超过|为)?(?:1|一)(?:个)?月'


def _payments(pid, points, blocks, ctx, out):
    import chapter_scoring
    report = ctx.get('scoring_chapter_source', blocks)
    _, chapter = chapter_scoring.find_chapter(report,['劳务报酬发放','劳务报酬发放方案','报酬发放'])
    chapter_ids = {b.get('block_id') for b in chapter}
    ordered = chapter+[b for b in report if b.get('block_id') not in chapter_ids]
    pay = [b for b in ordered if re.search(_PAY,flat(ve.text(b))+' '.join(b.get('chapter_path') or []))]
    payer_refs = refs(pay,_PAYER.pattern,affirmative=True)
    if pid=='S10-1':
        if not native(payer_refs):
            import payment_proof
            exception = payment_proof.score(ctx['active_part'], pay, ctx.get('volumes',{}), ctx) if 'active_part' in ctx else None
            if exception:
                return exception
            return grade(out,points,[('发放主体',payer_refs)],pending=unread(report,{}))
        roles = {}
        for ref in native(payer_refs):
            for m in _PAYER.finditer(flat(ref['quote'])):
                roles.setdefault(m[1],ref)
        if len(roles)>1:
            branches = next((e for e in payer_refs if '原则上' in e['quote'] and '确需' in e['quote']), None)
            if branches and all(name in flat(branches['quote']) for name in roles):
                return out(points,'pass','发放主体及适用条件已写明：'+flat(branches['quote']),[branches])
            return out(None,'manual','核到多个发放主体：'+'、'.join(roles)+'。需核其适用条件或职责。',list(roles.values()),True)
        return out(points,'pass','发放主体为'+'、'.join(roles)+'。',list(roles.values()))
    if pid=='S10-2':
        amount = refs(pay,r'(?:发放|支付)(?:的|建设期|农民工)?劳务报酬(?:总额|合计|金额|共计|为|[：:]){0,4}\d+(?:\.\d+)?万元|(?:发放金额|应发金额)[：:为]?\d+(?:\.\d+)?元',matched_text=True,affirmative=True)
        channels = refs(pay,_CHANNEL,matched_text=True,affirmative=True)
        if not channels and not amount and 'active_part' in ctx:
            import payment_proof
            exception = payment_proof.score(ctx['active_part'], pay, ctx.get('volumes',{}), ctx)
            if exception:
                return exception
        result = grade(out,points,[('发放金额',amount),('发放方式',channels)],pending=unread(report,{}))
        alternative = refs(pay,r'(?:确需|确实需要|特殊情况)[^。；]{0,45}现金发放')
        if alternative:
            result['reason'] += ' 另有现金例外条款，适用条件和实际签领需按原文核对。'
            result['evidence'].extend(alternative[:1])
        return result
    if pid=='S10-4':
        checks = {c['id']:c for c in (ctx.get('v9_result') or {}).get('business_checks',[])}
        builder, organizer = checks.get('V9-builder',{}), checks.get('V9-organizer',{})
        builder_refs, org_refs = builder.get('evidence',[]), organizer.get('evidence',[])
        construction = refs(report,r'(?:由|委托|确定|选择)([^，。；]{2,38}?)(?:承接施工|承担本项目施工|承建|负责施工|组织村民施工)',affirmative=True)
        def clean_roles(items,pattern):
            found = {}
            for ref in native(items):
                for match in re.finditer(pattern,flat(ref.get('quote'))):
                    found.setdefault(match[1],ref)
            return found
        role = r'[^，。；：:、]{0,12}?(?:股份经济合作社|劳务合作社|项目理事会|人民政府|村民委员会|村委会|有限公司|施工企业|施工单位|建设单位|项目实施单位|项目业主单位)'
        builders = clean_roles(construction+[e for e in builder_refs if e.get('page') in {b.get('page_pdf') for b in report}],
                               r'(?:委托|确定|由|选择|^)(?:(?:当地|本地))?('+role+r')(?:承接|负责施工|承建|组织村民施工|[。；，]|$)')
        organizers = clean_roles(org_refs,r'(?:由|^|[。；，])('+role+r')(?:负责|牵头|组织实施|为项目实施主体)')
        payers = clean_roles(payer_refs,_PAYER.pattern)
        delegated = refs(pay,r'(?:委托|授权)[^。；]{2,26}(?:代发|发放|支付)',affirmative=True)
        parties = set(builders)|set(organizers)
        same = bool(parties & set(payers))
        linked = [e for e in delegated if any(n in flat(e['quote']) for n in parties)
                  and any(p in flat(e['quote']) for p in payers if p not in parties)]
        eligible = bool(parties and payers and
                        all(name in parties or any(name in flat(e['quote']) for e in linked) for name in payers))
        builder_note = '、'.join(builders) or builder.get('reason') or '未定位施工承接方'
        organizer_note = '、'.join(organizers) or organizer.get('reason') or '未定位组织主体'
        detail = f'承接方：{builder_note}。组织方：{organizer_note}。发放方：{"、".join(payers) or "未定位"}。'
        conclusion = ('已明确同一责任主体直接发放。' if eligible and same and not linked else '已明确授权代发关系。'
                      if eligible else '未定位能证明发放方与承接方或组织方对应的职责条款或代发授权。')
        return out(points if eligible else 0,'pass' if eligible else 'fail',detail+conclusion,
                   (list(builders.values()) or builder_refs[:1])+(list(organizers.values()) or org_refs[:1])+list(payers.values())+linked)
    monthly = refs(pay,_MONTHLY,matched_text=True,affirmative=True)
    used = refs(report,r'(?:使用|启用|通过|应用)(?:“)?以工代赈务工小程序[^。；]{0,28}(?:登记|考勤|发放|录入|实名|管理)',matched_text=True,affirmative=True)
    unused = refs(report,r'(?:未|尚未|不)(?:使用|启用|应用)(?:“)?(?:以工代赈)?务工小程序',matched_text=True)
    mention = used or unused or refs(report,r'(?:以工代赈)?务工小程序',matched_text=True)
    result = grade(out,points,[('按月或最长不超过一个月发放',monthly)],pending=unread(report,{}))
    app_state = '有应用安排' if used and not unused else '明确未使用' if unused and not used else '有提及，使用情况待核' if mention else '未检出应用安排'
    result['reason'] += ' 务工小程序'+app_state+'。'
    result['evidence'].extend(mention[:1])
    return result


_NOTICE_FIELDS = [
    ('务工人员名单', r'务工人员名单|务工人员姓名|务工名单|姓名[、，]'),
    ('出勤或工时', r'出勤|考勤|工时|务工天数|工日'),
    ('报酬', r'(?:劳务)?报酬(?:发放情况|明细|金额)|发放金额|应发金额'),
    ('公示方式', r'张榜|张贴|公开栏|公示栏|在施工现场[^。；]{0,40}公示|网站发布'),
    ('公示地点', r'村务公开栏|乡镇政务公开栏|村级公示栏|施工现场|项目现场'),
    ('公示时限', r'持续公开到项目建成(?:且公示期(?:不得少于|不少于)\d{1,2}天)?|公示(?:期)?(?:一般)?(?:不得少于|不少于|至少|为)?\d{1,2}(?:个工作日|工作日|天|日)'),
]


def _payout_notice(report):
    best = [(name, []) for name, _ in _NOTICE_FIELDS]
    supplemental = []
    for b in report:
        if not ve.document_text(b):
            continue
        sections = re.split(r'(?:\n|\b)(?=\s*(?:[（(]\d+[）)]|\d+[、.．])\s*)', ve.text(b))
        for section in sections:
            text = flat(section)
            if (not re.search(r'公示|公告', text) or
                    not re.search(r'月应发劳务报酬表|劳务报酬发放情况|(?:劳务报酬|报酬明细)[^。]{0,35}(?:公示|张榜)|公示[^。]{0,25}(?:劳务报酬|发放金额)', text)
                    or re.search(r'样表|示例|参考模板|20[xX×]{2}年',text)):
                continue
            values = []
            for name, pattern in _NOTICE_FIELDS:
                match = re.search(pattern,text)
                values.append((name,[ve.ref(b,match[0])] if match else []))
            if sum(bool(ev) for _,ev in values)>sum(bool(ev) for _,ev in best):
                best = values
            if re.search('月应发劳务报酬表', text) and (place := re.search(r'在[^。；]{0,38}公开栏[^。；]{0,14}公示[^。；]{0,32}',text)):
                supplemental.append(ve.ref(b,place[0]))
    return best,supplemental


def _payment_controls(part, blocks, ctx, out):
    pid,points = part['id'],float(part['points'])
    report = ctx.get('scoring_chapter_source',blocks)
    if pid=='S11-1':
        values, supplement = _payout_notice(report)
        result = grade(out,points,values,pending=unread(report,{}))
        if supplement:
            lead = supplement[0]
            result['reason'] += f" 发放前月度报酬表另有公示安排（p{lead['page']}）：「{lead['quote']}」。"
            result['evidence'].append(lead)
        return result
    if pid=='S11-2':
        account = refs(report,r'(?:开立|设立|建立)[^。；]{0,23}专用账户[^。；]{0,25}(?:劳务报酬|工资)|(?:工资|劳务报酬)专户[^。；]{0,30}(?:专款专用|拨付|兑付)',affirmative=True)
        safeguards = refs(report,r'(?:劳务报酬发放|工资支付)[^。；]{0,28}(?:及时、足额|按时足额|及时足额)|(?:共同审核|联合监管)[^。；]{0,44}(?:拨付|薪酬|专款专用)|(?:专户储存|专款专用)[^。；]{0,24}(?:专款专用|专账核算|严禁挪用)',affirmative=True)
        if not account and not safeguards:
            import payment_proof
            proof = payment_proof.score(part,blocks,ctx.get('volumes',{}),ctx)
            if proof:
                return proof
        return grade(out,points,[('劳务报酬资金专户或专项保障',account),('及时足额支付或资金监管安排',safeguards)],pending=unread(report,{}))
    oversight = refs(report,r'(?:项目业主单位|监理单位|县级发展改革部门|县级发改部门)[^。；]{0,65}(?:加强项目监管|对[^。；]{0,25}台账[^。；]{0,30}核查|共同审核)',affirmative=True)
    records = refs(report,r'(?:根据|核对|核查)[^。；]{0,30}(?:务工考勤|务工台账)[^。；]{0,45}(?:发放台账|劳务报酬表|发放明细)|(?:劳务报酬发放台账|劳务报酬表)[^。；]{0,26}(?:签字|按手印|银行转账凭证|审定)',affirmative=True)
    direct = refs(report,r'(?:通过|转入|打入)[^。；]{0,16}(?:本人银行卡|本人“一卡通”)[^。；，]{0,16}(?:支付|发放)|(?:通过|转入|打入)[^。；]{0,25}(?:本人银行卡|本人“一卡通”)',matched_text=True,affirmative=True)
    return grade(out,points,[('监督检查机制',oversight),('考勤和发放记录',records),('直达务工群众本人',direct)],pending=unread(report,{}))


def _county_debt(points,blocks,ctx,out):
    not_applicable=refs(blocks,r'本项目[^。]{0,18}(?:不属于抽查项目|未列入抽查)|本省不属于地方债务高风险省份')
    if native(not_applicable):
        return out(points,'not_applicable','材料明确未触发县级政府债务说明。',not_applicable)
    high=refs(blocks,r'(?:本省|项目所在省份)(?:为|属于)地方债务高风险省份')
    sampled=refs(blocks,r'本项目(?:已|被)?(?:列入|纳入|确定为)[^。]{0,12}抽查项目|本项目属于抽查项目')
    docs={}
    for block in blocks:
        if ve.document_text(block):
            docs.setdefault(block.get('page_pdf'),[]).append(block)
    names=ve.document_subjects(blocks)
    proof=[]
    for body in docs.values():
        text=flat(''.join(ve.text(b) for b in body))
        if (re.search(r'(?:县|区)人民政府',text[:170]) and re.search(r'关于[^。；]{0,145}不新增[^。；]{0,30}债务[^。；]{0,16}(?:情况说明|说明)',text[:230])
                and re.search(r'(?:不|不会)新增(?:地方政府|地方)?(?:隐性)?债务',text)
                and any(flat(name) in text for name in names)):
            proof.extend(refs(body,r'情况说明|(?:不|不会)新增'))
    if native(high) and native(sampled) and native(proof):
        return out(points,'pass','已取得县级政府出具、指向本项目的不新增地方债务说明。',proof)
    if not native(high) or not native(sampled):
        return out(points,'not_applicable','未确认同时属于高风险省份和抽查项目。先补核风险类别及抽查名单，确认适用后再核县级政府说明。',high+sampled+proof)
    return out(0,'fail','已触发县级政府债务说明要求。补齐办法：附县级政府出具的本项目不新增地方债务情况说明。',high+sampled+proof)


_PAYROLL_TOTAL = r'(?:预计|计划|拟)?(?P<prefix>共计|共)?(?:发放|支付)?(?:本项目|建设期)?劳务报酬(?P<label>(?:总额|合计|规模|金额|为|[：:]){0,4})(?P<amount>\d+(?:\.\d+)?)(?P<unit>万元|元)'


def _payroll_values(blocks):
    from decimal import Decimal
    import chapter_scoring as sc
    values = {}
    explicit = {}
    for b in blocks:
        if not ve.document_text(b):
            continue
        for clause in re.split(r'[。；]',flat(ve.text(b))):
            for m in re.finditer(_PAYROLL_TOTAL,clause):
                marked = bool(m['prefix'] or re.search(r'总额|合计|规模',m['label']) or '建设期' in m[0])
                if not marked and re.search(sc._TRADE+r'[^，。；]{0,15}|元[/／]人[/／]天|元[/／]工日', clause[:m.start()]):
                    continue
                yuan = Decimal(m['amount'])*(10000 if m['unit']=='万元' else 1)
                (explicit if marked else values).setdefault(yuan,ve.ref(b,m[0]))
    return explicit or values


def _measurement(plan, report, ctx, part, out):
    import chapter_scoring as sc
    import table_review as tr
    from decimal import Decimal
    dimensions = [('people','人数',sc._JOB_COUNT.pattern),
                  ('days','工日',sc._TRADE+r'[：:]?\d+(?:\.\d+)?(?:个)?工日(?![率])'),
                  ('rate','报酬标准',sc._TRADE+r'[：:]?\d+(?:\.\d+)?元[/／](?:人[·•])?(?:工日|天|日)')]
    records = {key:{} for key,_,_ in dimensions}
    usable_pages = {b.get('page_pdf') for b in plan}
    for b in plan:
        if not ve.document_text(b) or re.search(r'参考模板|填表示例|历史项目',ve.text(b)):
            continue
        compact = flat(ve.text(b))
        for key,_,pattern in dimensions:
            for m in re.finditer(pattern,compact):
                trade = re.search(sc._TRADE,m[0])
                if trade and not re.search(r'(?:未|不|禁止|待定)$',compact[:m.start()]):
                    records[key].setdefault(trade[0],ve.ref(b,m[0]))
    totals = _payroll_values(plan)
    for table in (ctx.get('table_report') or {}).get('tables',[]):
        if table.get('standard_id')!='T3' or table.get('placeholder') or table['page'] not in usable_pages:
            continue
        if (table.get('ocr_provenance') or {}).get('confirmed') is False:
            continue
        for row in table['rows']:
            v = row['values']
            if row.get('total') or row.get('placeholder') or not v.get('name'):
                continue
            for key,label,_ in dimensions:
                value=tr.numeric(v.get(key))
                trade=flat(v['name'])
                if value is not None and value>0 and key not in row.get('merge_references',{}):
                    records[key].setdefault(trade,dict(page=table['page'],block_id=table['id'],table_row=row['row'],quote=f"{trade}｜{label}：{v[key]}"))
    points = float(part['points'])
    if part['id'] in ('S5-2','S8-1'):
        jobs = set(records['people'])
        if not jobs:
            jobs = set(records['days']) | set(records['rate'])
        if not jobs and len(totals)!=1:
            return out(0,'fail','未定位能直接计分的岗位人数、工日、标准或项目报酬总额。',[])
        notes, evidence, units = [], [], Decimal(0)
        missing_by_dimension = []
        for key,label,_ in dimensions:
            found = [job for job in sorted(jobs) if job in records[key]]
            if jobs:
                units += Decimal(len(found))/Decimal(len(jobs))
            notes.append(f'{label}已定位{len(found)}/{len(jobs)}类工种')
            evidence.extend(records[key][job] for job in found)
            missing = sorted(jobs - set(found))
            if missing:
                missing_by_dimension.append(f'{label}未定位：{"、".join(missing)}')
        if len(totals)==1:
            total=next(iter(totals))/Decimal(10000)
            units += 1
            notes.append(f'项目报酬{total:g}万元')
        else:
            notes.append('项目报酬总额未定位唯一值')
        evidence = list(totals.values())[:2] + evidence
        p = points*float(units)/4
        reason = '；'.join(notes)+'。'
        if missing_by_dimension:
            reason += '\n'+'；'.join(missing_by_dimension)+'。'
        return out(p,'pass' if units==4 else 'partial' if units else 'fail',reason,evidence)
    import table_score_checks as checks
    _, payout = sc.find_chapter(report,['劳务报酬发放','劳务报酬发放方案'])
    disbursement = _payroll_values(payout)
    page_set = {b.get('page_pdf') for b in report}
    budgets = checks.budget_structure(report,ctx.get('table_report'),ctx.get('volumes',{}))
    summary_rows = [r for g in budgets for r in g['totals'] if r['page'] in page_set]
    amounts = {r['yuan']['wage'] for r in summary_rows}
    notes, evidence = [], list(totals.values())
    matched = 0
    for label, values, refs_found in [
        ('概算或估算',amounts,[checks._ref(r,'wage') for r in summary_rows[:2]]),
        ('发放安排',set(disbursement),list(disbursement.values()))]:
        evidence.extend(refs_found)
        if len(totals)==len(values)==1 and set(totals)==values:
            amount = next(iter(totals))/Decimal(10000)
            notes.append(f'{label}与测算均为{amount:g}万元')
            matched += 1
        elif len(totals)==len(values)==1:
            notes.append(f'{label}{next(iter(values))/Decimal(10000):g}万元，与测算{next(iter(totals))/Decimal(10000):g}万元不同')
        elif len(totals)!=1:
            notes.append(f'未定位唯一测算总额，无法核对{label}')
        elif not values:
            notes.append(f'{label}未定位同阶段报酬总额')
        else:
            numbers = '、'.join(f'{x/Decimal(10000):g}' for x in sorted(values))
            notes.append(f'{label}有多个报酬金额（{numbers}万元），需核对金额范围')
    return out(points*matched/2,'pass' if matched==2 else 'partial' if matched else 'fail','；'.join(notes)+'。',evidence)


def _work_income(blocks,report,points,out):
    import labor_survey
    observations = {}
    for ref in refs(report,r'(?:计划|预计|拟|可)?(?:吸纳|带动)[^。；，]{0,27}?\d+人',matched_text=True,affirmative=True):
        if re.search('培训|周边|间接',ref['quote']):
            continue
        number = re.search(r'(\d+)人$',ref['quote'])
        observations.setdefault(int(number[1]),ref)
    population, survey = labor_survey.project_labor(blocks)
    income = refs(report,r'(?:人均(?:务工)?增收|人均务工收入)(?:可|约|为|达|[：:]){0,3}\d+(?:\.\d+)?(?:万元|元)',matched_text=True,affirmative=True)
    people = next(iter(observations)) if len(observations)==1 else None
    cross = survey if population is not None and people is not None and people<=population else []
    if population is not None and people is not None and people>population:
        cross_note = f'拟带动{people}人，超过项目村已定位劳动力{population}人，需核人员来源。'
    elif cross:
        cross_note = f'拟带动{people}人，项目村摸底劳动力{population}人。'
    else:
        cross_note = '未定位可与申报带动人数同范围核对的项目村劳动力底数。'
    result = grade(out,points,[('计划吸纳人数',list(observations.values()) if people is not None else []),
                               ('与摸底底数互证',cross),('定量增收',income)])
    result['reason'] += ' '+cross_note
    if len(observations)>1:
        result['reason'] += ' 正文有多个带动人数：'+'、'.join(str(n)+'人' for n in observations)+'。'
    result['evidence'].extend(e for e in [*observations.values(),*survey] if e not in result['evidence'])
    return result


def evaluate(part, blocks, chapter_blocks, chapter_info, ctx, out):
    if part['id'].split('-')[0] in ('S1','S9'):
        return _chapter_part(part,blocks,chapter_blocks,chapter_info,ctx,out)
    if part['id'] in ('S2-1','S2-2','S2-3','S2-4','S2-5','S2-6','S2-7'):
        return _self_build_plan(part['id'],float(part['points']),blocks,ctx,out)
    if part['id'] in ('S15-1', 'S15-2', 'S15-3', 'S15-4') and part.get('kind')=='scope_kw':
        return _organization(part,blocks,ctx,out)
    if part['id']=='S4-1':
        return _work_income(blocks,ctx.get('scoring_chapter_source',blocks),float(part['points']),out)
    if part['id'] in ('S5-2','S5-3','S8-1'):
        import chapter_scoring
        report = ctx.get('scoring_chapter_source',blocks)
        _, plan = chapter_scoring.find_chapter(report,['项目用工需求与劳务报酬测算','用工需求分析及劳务报酬测算',
                                                       '项目用工需求和劳务报酬测算','用工需求及劳务报酬测算','劳务报酬测算'])
        return _measurement(plan or (report if part['id']=='S8-1' else []),report,ctx,part,out)
    if part['id'] in ('S10-1','S10-2','S10-3','S10-4'):
        return _payments(part['id'],float(part['points']),blocks,{**ctx,'active_part':part},out)
    if part['id'] in ('S11-1','S11-2','S11-3'):
        return _payment_controls(part,blocks,ctx,out)
    if part['id'].startswith('S12-'):
        return _approval_score(part['id'],float(part['points']),blocks,ctx,out)
    if part['id'].startswith('S13-'):
        return _permit(part['id'],float(part['points']),blocks,{**ctx,'active_part':part},out)
    if part['id']=='S14-2':
        return _fund_commitment(part,blocks,ctx,out)
    return None


def applicability(part, blocks):
    pattern=r'(?:本项目|本工程)[^。；]{0,18}(?:采用常规审批|按常规审批程序办理|不适用简化审批)' if part['id']=='S14-1' else None
    found=native(refs(blocks,pattern)) if pattern else []
    if not found:
        return None
    label='简化审批' if part['id']=='S14-1' else '地方配套资金承诺'
    return dict(id=part['id'],label=part['label'],kind=part.get('kind'),max_points=float(part['points']),earned=None,
                status='not_applicable',reason=label+'不适用，分值待按评分口径确认。',evidence=found[:3],need_human=True)
