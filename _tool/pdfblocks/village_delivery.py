"""V3/V9 共用施工承接、租购聘范围和村民自建附件取证。"""
import re

import veto_evidence as ve


PLAN = re.compile(r"租[（(]?购[、,，/／]?[聘][）)]?工作(?:建议)?方案|租[（(]?购[、,，/／]?聘[）)]?(?:工作|方案|事项)")
COMPETITION = re.compile(r"询价比价|竞争性磋商|竞争性谈判|公开招标|邀请招标|单一来源(?:采购)?|招投标|招标")
RENT = re.compile(r"租赁(?:机械|机具|设备)|(?:机械设备|施工机械|机械|机具|设备)租赁|"
                  r"(?:采购|购买|购置)(?:原材料|材料|物资|劳保用品|小型机具)|"
                  r"(?:工程材料|原材料|材料|小型机具|劳保用品|物资)(?:采购|购置|运输)|"
                  r"材料运输|(?:聘请|聘用)(?:专业技术人员|技术人员|施工管理[员人员]*|质量监督[员人员]*|档案管理[员人员]*)|"
                  r"(?:施工管理|质量监督|档案管理)(?:工作|服务|人员|员|事项)?(?:聘请|聘用|委托)|"
                  r"(?:聘请|委托)[^。；，,]{0,35}(?:承担|负责|开展|提供)(?:本项目)?(?:施工管理|质量监督)(?:工作|服务)?|"
                  r"委托(?:施工管理|质量监督)(?:工作|服务)?")
CONSTRUCTION = re.compile(r"(?:施工|建安工程|工程|项目)(?:的)?(?:承接方式|发包方式|施工方式|施工承包|总承包)|"
                          r"(?:实际)?施工方式|施工总承包|工程总承包|"
                          r"(?:整项|整个|全部|主体)(?:工程|项目|施工)|"
                          r"(?:承接|承建|承揽|实施|承担|负责)(?:本|该)?(?:项目|工程)(?:的)?施工|"
                          r"(?:工程施工|建安工程|本工程|本项目)(?:直接)?发包|"
                          r"(?:承建|承揽)(?:本|该)?(?:工程|项目)|"
                          r"(?:负责|承担)(?:本|该)?(?:项目|工程)?(?:实体施工|工程施工|全部施工)")
_OTHER = re.compile(r"政策示例|范本|参考模板|示范文本|非本项目|其他项目|同类项目|往年项目")
_OPTION = re.compile(r"例如|备选|拟定|供选择|可采用|可通过|可以采用|允许采用|不采用|未采用|不委托|未委托|不由|未由|没有施工|禁止|不得")
_ELECT = re.compile(r"(?:选举|表决|票决|民主议定)[^。；]{0,28}(?:产生|成立|组建|确定)(?:本村)?项目理事会|"
                    r"项目理事会(?:成员)?(?:已)?(?:由|经)[^。；]{0,28}(?:选举|表决|票决)(?:产生|确定)|"
                    r"(?:村民代表会议|党员代表会议)[^。；]{0,40}(?:选举|表决|票决)[^。；]{0,20}(?:理事会|理事长)")
_COOP = r"(?:村级|本村|[\u4e00-\u9fff]{1,15}村)?(?:劳务合作社|股份经济合作社|股份经济联合社|集体经济组织(?:领办的施工队)?|村级施工队|本村施工队)"
_COMPANY = r"(?:普通施工企业|施工企业|施工单位|[\u4e00-\u9fff]{2,24}(?:公司|施工企业))"
_WORK = r"(?:承接|承担|负责|组织)(?:本|该)?(?:项目|工程)?(?:的)?(?:全部)?(?:工程施工|实际施工|施工|建设任务)|(?:承建|承揽)(?:本|该)?(?:项目|工程)"
_AGREEMENT = re.compile(r"(?:已|正式|于[^。；]{0,16})?签订(?:了)?《?(?:工程)?施工协议|施工协议[书》]?(?:正文|[：:]|$)")
_DEMOCRACY = re.compile(r"(?:民主议定|民主决议|民主表决|经[^。；]{0,25}(?:会议|大会)(?:审议|表决|议定|通过))")
_DELEGATE = re.compile(r"(?:委托|聘请)([\u4e00-\u9fff]{2,30}?)(?:承担|负责|进行|开展|提供)(?:本项目)?(施工管理|质量监督|档案管理)(?:服务|工作)?")
_DELEGATE_DOC = re.compile(r"(?:委托(?:协议|书)|聘请协议|聘用协议|技术服务合同|委托方[：:]|受托方[：:]|甲方[：:].{0,80}乙方[：:])")
_ORGANIZER = (r"[\u4e00-\u9fff]{0,24}?(?:乡镇政府|人民政府|村民委员会|村委会|村集体经济组织|"
              r"股份经济合作社|劳务合作社|项目理事会|施工企业|施工单位|有限公司)")
_OWNER = re.compile(r"(?:项目业主(?:单位)?|项目法人|项目建设单位|建设单位)[：:|]*(?:为|是)?("+_ORGANIZER+r")")
_ACTUAL_ORG = re.compile(
    r"(?:^|[，,：:、]|(?<=由))("+_ORGANIZER+r")(负责组织实施|负责组织施工|组织项目建设工作|牵头组织|牵头|负责建设)")
_APPOINTED_BUILDER = re.compile(
    r"(?:委托|确定的?|选定的?|选择)(?:由)?((?:当地|专业|本地|普通)?施工(?:企业|单位|队)|"
    r"[\u4e00-\u9fff]{2,25}?(?:有限公司|公司))")
_SERVICE = [
    ("质量监督", re.compile(r"委托([^。；，,、（）()]{2,24}?)(?:承担|负责|开展|进行|提供)(?:工程)?质量监督(?:管理)?")),
    ("工程监理", re.compile(r"委托([^。；，,、（）()]{2,26}?)(?:对工程)?(?:进行|负责|承担)?(?:全过程|工程|施工阶段)监理")),
    ("工程监理", re.compile(r"委托((?:第三方|有资质的|有相应资质的)?监理(?:单位|机构|人员))")),
    ("务工技能培训", re.compile(r"(?:委托|聘请)((?:有资质的)?(?:第三方(?:培训机构|机构)?|专业培训机构|培训机构))"
                            r"[^。；，,]{0,38}(?:技能培训|岗前培训|培训方式|采取室内培训)")),
]


def compact(text):
    return re.sub(r"\s+", "", str(text or ""))


def _around(text, start, end):
    left = re.split(r"[，,。；;]", text[max(0,start-65):start])[-1]
    right = re.split(r"[，,。；;]", text[end:end+75], maxsplit=1)[0]
    return left, right


def rental_target(text, start, end, previous="", following=""):
    left, right = _around(text,start,end)
    match = RENT.search(left + right) or RENT.search(previous) or RENT.search(following)
    return match[0].strip() if match else "方案内租购聘事项"


def scope(text, start, end, previous="", chapter="", following=""):
    """只继承相邻分句明确的采购对象；明确的施工发包语义优先。"""
    left, right = _around(text,start,end)
    context = left + right
    if CONSTRUCTION.search(context):
        return "construction"
    if RENT.search(context):
        return "rental"
    if re.search(r"施工(?:企业|单位|队)|承包人|工程承包", right):
        return "construction"
    if following and re.match(r"(?:用于|以便|负责)?(?:采购|购买|租赁|聘请|聘用|委托)",following):
        if CONSTRUCTION.search(following):
            return "construction"
        if RENT.search(following):
            return "rental"
    if RENT.search(previous) and not CONSTRUCTION.search(previous):
        return "rental"
    if PLAN.search(chapter + context) and re.search(r"租赁|材料|机具|聘请|聘用|质量监督|施工管理|采购对象", context):
        return "rental"
    return None


def rental_check(facts, rule_id):
    found = {}
    for ref in facts:
        found.setdefault((ref.get("rental_target") or "租购聘事项", ref["method"]), ref)
    accepted = {"询价比价", "竞争性谈判", "竞争性磋商"}
    extras = list(dict.fromkeys(m for _,m in found if m not in accepted))
    descriptions = "、".join(f"{target}采用{method}" for target,method in found)
    return dict(id=rule_id+"-rental", title="租购聘方式", status="manual" if extras else "pass" if found else "not_applicable",
                reason=(descriptions + "，按租购聘范围单列" +
                        ("，其中" + "、".join(extras) + "的适用依据待核。" if extras else "。")
                        if found else "当前材料未检出可确认采用采购方式的租购聘事项。"),
                evidence=list(found.values()), affects_decision=False, show_in_report=bool(found))


def _clauses(blocks):
    for block in blocks:
        if (ve.policy(block) or block.get("review_candidate") or block.get("role") in ("header_footer", "drawing")
                or block.get("evidence_status") == "ocr_pending"):
            continue
        if block.get("type") == "table":
            for n, row in enumerate((block.get("table") or {}).get("cells") or [], 1):
                raw = " | ".join(str(c or "") for c in row)
                yield compact(raw), dict(ve.ref(block, raw), table_row=n)
        elif ve.document_text(block):
            for raw in re.split(r"[。；！？]", ve.text(block)):
                if raw.strip():
                    yield compact(raw), ve.ref(block, raw.strip())


def _trusted(ref):
    return not (ref.get("navigation_only") or ref.get("validity_pending"))


def _row(id_, title, status, reason, refs=()):
    evidence = list({(e.get("block_id"), e.get("table_row"), e.get("quote")): e for e in refs}.values())
    return dict(id=id_, title=title, status=status, reason=reason, evidence=evidence[:8])


def _organization_details(records):
    owners, duties = {}, {}
    actions = {"牵头":"牵头", "牵头组织":"牵头组织", "负责组织实施":"负责组织实施",
               "负责组织施工":"负责组织施工", "组织项目建设工作":"组织项目建设", "负责建设":"负责建设"}
    for text, ref in records:
        for m in _OWNER.finditer(text):
            name = m[1]
            if (name not in ("施工单位","施工企业","施工队","项目理事会","劳务合作社","股份经济合作社")
                    and not re.search(r"^(?:应|须|指导|督促|协调|在|与|由|将|按照|负责|监督|组织|要求|概况|为|是)", name)
                    and not re.search(r"建设单位|项目业主|项目法人|主要负责人", name)):
                owners.setdefault(name, ref)
        if not _OPTION.search(text):
            for m in _ACTUAL_ORG.finditer(text):
                role = re.sub(r"^(?:本项目|该项目|建设单位|项目业主(?:单位)?|项目法人|由)+", "", m[1])
                if role and not re.search(r"^(?:应|须|指导|督促|协调|在|与|将|按照|监督|指定|明确|实行)", role):
                    duties.setdefault((role, actions[m[2]]), ref)
    # 同一单位的简称和完整名称合并，保留原文中的全称。
    unique_owners = {name: ref for name,ref in owners.items()
                     if not any(other != name and other.endswith(name) for other in owners)}
    descriptions = ["项目业主为"+name for name in unique_owners]
    described_duties = set()
    for (name, action) in duties:
        name = next((full for full in unique_owners if full.endswith(name)),name)
        if (name, action) in described_duties:
            continue
        described_duties.add((name, action))
        description = name+action
        owner_label = "项目业主为"+name
        if action.startswith("牵头") and owner_label in descriptions:
            descriptions[descriptions.index(owner_label)] = "项目业主"+description
        elif description not in descriptions:
            descriptions.append(description)
    return descriptions, list(duties.values()) + list(unique_owners.values())


def _service_details(records):
    results = {}
    for text,ref in records:
        for task, pattern in _SERVICE:
            for match in pattern.finditer(text):
                actor = match[1]
                if re.search(r"^(?:未|不)|^[0-9]",actor):
                    continue
                if task == "工程监理" and re.fullmatch(r"(?:有(?:相应)?(?:监理)?资质的)?监理", actor):
                    actor = "具备资质的监理方"
                label = "全过程监理" if task == "工程监理" and "全过程监理" in text else task
                # 不把“可委托”改写成已经签约，也不把培训归作施工委托。
                planned = bool(re.search(r"可|拟|计划|应",text[max(0,match.start()-3):match.start()]))
                item = results.setdefault(task, (actor, planned, ref, label))
                if (item[1] and not planned or planned==item[1] and
                        (label=="全过程监理" and item[3]!=label or label==item[3] and len(actor)>len(item[0]))):
                    results[task] = (actor, planned, ref, label)
    return results


def checks(blocks, construction_methods=()):
    records = [(text, ref) for text, ref in _clauses(blocks) if not _OTHER.search(text)]
    elections = [ref for text, ref in records if _ELECT.search(text) and not re.search(r"拟|计划|尚未|应当|须", text[:60])]
    council = [ref for text, ref in records if "项目理事会" in text and re.search(r"组织(?:实施|施工)|负责(?:建设|施工)|成立|组建|选举", text)]
    council_duty = [ref for text,ref in records if re.search(r"项目理事会[^。；]{0,22}(?:负责(?:建设|施工)|组织(?:实施|施工)|作为项目实施主体)",text)]
    parties, party_refs = _organization_details(records)
    named_roles = "；".join(parties[:4])
    if elections:
        duties_verified = any(map(_trusted,council_duty))
        organized = _row("V9-organizer", "谁组织", "pass" if any(map(_trusted,elections)) and duties_verified else "manual",
                         (named_roles+"；" if named_roles else "") +
                         ("项目理事会经会议选举产生，负责组织实施。" if duties_verified else "项目理事会经会议选举产生，职责待核。"), elections + council_duty + party_refs)
    elif council:
        planned = all(re.search(r"拟|计划|将|应当|须", e.get("quote","")) for e in council)
        organized = _row("V9-organizer", "谁组织", "manual",
                         (named_roles+"；" if named_roles else "") +
                         ("拟成立项目理事会，实际成立情况待核。" if planned else "材料提到项目理事会，成立方式和会议依据待核。"), party_refs+council)
    else:
        other = [(m[1],ref) for text,ref in records if not _OPTION.search(text)
                 for m in re.finditer(r"((?:[\u4e00-\u9fff]{1,12})?(?:乡镇政府|人民政府|村民委员会|村委会))"
                                      r"(?:负责|牵头)(?:本项目)?(?:组织施工|组织实施|实施建设)",text)]
        organized = _row("V9-organizer", "谁组织", "manual",
                         (named_roles+"；未检出项目理事会成立依据。" if named_roles else
                          f"材料列明{other[0][0]}负责组织，项目理事会成立及职责依据待核。"
                          if other else "未检出本项目组织主体及理事会成立依据。"),
                         party_refs+[ref for _,ref in other])

    contractors = [(m[1], ref) for text, ref in records
                   if not _OPTION.search(text) and not RENT.search(text)
                   for m in re.finditer(r"("+_COMPANY+r")[^。；]{0,12}"+_WORK, text)]
    cooperative = [(m[1], ref) for text, ref in records if not _OPTION.search(text)
                   for m in re.finditer(r"(?:由|确定|委托|选择)?("+_COOP+r")(?:作为(?:工程)?实施主体|[^。；]{0,8}"+_WORK+r")", text)]
    agreement = [(text, ref) for text, ref in records if _AGREEMENT.search(text) and not re.search(r"拟签订|应签订|须签订|尚未签订", text)]
    forbidden = [e for e in construction_methods if e["method"] not in ("村民自建", "直接发包")]
    if forbidden or contractors:
        public_methods = "、".join(dict.fromkeys(e["method"] for e in forbidden))
        contractors_text = "、".join(dict.fromkeys(n for n, _ in contractors))
        refs = forbidden + [ref for _, ref in contractors]
        if not contractors_text:
            names = [match[1] for e in forbidden for match in _APPOINTED_BUILDER.finditer(compact(e.get("quote")))]
            contractors_text = next((n for n in names if n.endswith("公司")),
                                   next((n for n in names if n.startswith(("当地","本地"))), "")) or (names[0] if names else "")
        sentence = (f"通过{public_methods}确定{contractors_text or '施工承接方'}承建" if public_methods and contractors_text
                    else f"{contractors_text}承担本项目施工" if contractors_text
                    else f"采用{public_methods}确定本项目施工承接方")
        if contractors_text and not contractors_text.endswith("公司") and not contractors:
            sentence += "，已定位的承接表述未列企业名称"
        builder = _row("V9-builder", "谁施工", "fail" if any(map(_trusted, refs)) else "manual",
                       sentence + ("，与村民自建要求冲突。" if any(map(_trusted, refs)) else "，须对照原图确认。"), refs)
    elif cooperative:
        actor, ref = cooperative[0]
        linked = [e for text, e in agreement if actor in text and "项目理事会" in text]
        meeting = [e for text, e in records if actor in text and _DEMOCRACY.search(text)]
        complete = linked and meeting and all(any(map(_trusted, entries)) for entries in (linked, meeting, [ref]))
        missing = "、".join(k for k, matches in (("施工协议", linked), ("民主议定依据", meeting)) if not matches)
        builder = _row("V9-builder", "谁施工", "pass" if complete else "manual",
                       f"{actor}承接施工，"+("已取得民主议定和与理事会签订施工协议的依据。" if complete else
                       f"{missing}待核。" if missing else "须核对会议及协议原图。"), [ref]+linked+meeting)
    else:
        direct = [e for text,e in records if re.search(
            r"项目理事会(?:直接|自主|自行)(?:组织)?施工|项目理事会(?:直接|自主|自行)?组织(?:当地|本村|本地)?(?:村民|群众)施工",
            text) and not _OPTION.search(text)]
        builder = _row("V9-builder", "谁施工", ("pass" if any(map(_trusted,direct)) else "manual"),
                       "项目理事会直接组织村民施工。" if direct else "未检出实际施工主体或对应施工协议。", direct)

    delegates = [(m[1],m[2],ref) for text,ref in records if not _OPTION.search(text) for m in _DELEGATE.finditer(text)]
    explicit_none = [ref for text,ref in records if re.search(r"不(?:对外|另行|再)?委托(?:第三方|机构|任何单位)|无对外委托|不涉及对外委托",text)]
    outsourced = [(m[1],ref) for text,ref in records if not _OPTION.search(text) and not RENT.search(text)
                  for m in re.finditer(r"委托("+_COMPANY+r")(?:承担|承接|负责|实施|组织)?(?:本|该)?(?:项目|工程)?(?:全部施工|工程施工|施工|承建)",text)]
    if outsourced:
        actor, ref = outsourced[0]
        delegated = _row("V9-delegate", "谁受托做什么", "fail" if _trusted(ref) else "manual",
                         f"{actor}受托承担工程施工，已超出本轮租购聘允许的服务范围。", [e for _,e in outsourced])
    elif delegates:
        descriptions, refs = [], []
        fully_verified = not explicit_none
        for (actor, task), ref in {(actor,task): ref for actor,task,ref in delegates}.items():
            linked = [e for text,e in records if actor in text and task in text and _DELEGATE_DOC.search(text)]
            public = [e for text,e in records if (actor in text or task in text) and re.search(r"已公示|公示期满|公示记录|公开公示",text)]
            qualified = [e for text,e in records if actor in text and re.search(r"资质证书|资质等级|具备[^。；]{0,16}资质|资格证书",text)]
            meeting = [e for text,e in records if (actor in text or task in text) and _DEMOCRACY.search(text)]
            missing = "、".join(k for k, entries in (("委托材料",linked),("议定依据",meeting),("公示",public),("资质",qualified)) if not entries)
            complete = not missing and all(any(map(_trusted, entries)) for entries in ([ref], linked, meeting, public, qualified))
            fully_verified &= complete
            descriptions.append(f"{actor}受托承担{task}"+(f"（{missing}待核）" if missing else ""))
            refs.extend([ref]+linked+meeting+public+qualified)
        delegated = _row("V9-delegate", "谁受托做什么", "pass" if fully_verified else "manual",
                         "；".join(descriptions)+("，已取得委托及程序依据。" if fully_verified else "。"),
                         refs+explicit_none)
    else:
        leads = [e for text,e in records if _DELEGATE_DOC.search(text) or re.search(r"(?:委托|聘请)(?:第三方|专业人员|专业机构)",text)]
        services = _service_details(records)
        if services:
            concrete = "；".join(f"{('可委托' if planned else '委托')}{actor}承担{label}"
                                for actor,planned,_,label in services.values())
            delegated = _row("V9-delegate","谁受托做什么","manual",
                             concrete+"；具体受托单位或委托文书待核。",
                             [e for _,_,e,_ in services.values()]+leads+explicit_none)
            return [organized, builder, delegated]
        no_delegate = explicit_none and not leads
        delegated = _row("V9-delegate", "谁受托做什么", "not_applicable" if no_delegate else "manual",
                         "材料明确不涉及对外委托。" if no_delegate else
                         "检出委托安排线索，受托方、委托范围或对应文书待核。" if leads else "未检出可确认的对外委托安排，是否涉及委托待核。",
                         explicit_none+leads)
    return [organized, builder, delegated]
