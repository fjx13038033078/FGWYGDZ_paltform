"""提前批专章：先定位连续的正文区间，再在区间内按业务事实核对。"""
import re
from decimal import Decimal, ROUND_HALF_UP

import veto_evidence as ve


_CN = "一二三四五六七八九十百零〇两"
_PREFIX = re.compile(
    rf"^(?:第(?P<c>[{_CN}\d]+)章\s*|第[{_CN}\d]+节\s*|"
    rf"(?P<dec>\d+(?:[.．]\d+){{1,3}})[.．]?\s*|(?P<num>\d{{1,2}})\s+|"
    rf"[{_CN}]+[、.．]\s*|[（(][{_CN}]+[）)]\s*)"
)
_LEADER = re.compile(r"[.．·…]{2,}|[。]{3,}|目\s*录")
_SENTENCE = re.compile(r"[。；;：:，,、！？!?《》]")


def _flat(s):
    return re.sub(r"\s+", "", str(s or ""))


def _title(line):
    if not line or len(line) > 65 or _LEADER.search(line):
        return None
    line = line.strip()
    prefix = _PREFIX.match(line)
    subject = _flat(line[prefix.end():] if prefix else line)
    if not subject or subject[0].isdigit() or _SENTENCE.search(subject):
        return None
    if not prefix:
        return subject, None, None
    decimal = prefix["dec"]
    rank = (len(re.split(r"[.．]", decimal)) if decimal else
            1 if prefix["c"] or prefix["num"] else 2)
    major = int(re.split(r"[.．]", decimal)[0]) if decimal else int(prefix["num"]) if prefix["num"] else None
    return subject, rank, major


def _child_major(blocks, idx):
    """裸章名可能来自被拆走数字的标题；用紧邻的 N.1 子节确认，而非信任陈旧章树。"""
    page = blocks[idx].get("page_pdf") or 0
    for b in blocks[idx:idx + 10]:
        if (b.get("page_pdf") or 0) > page + 1:
            break
        if b.get("type") != "text" or ve.policy(b):
            continue
        for line in (b.get("text") or "").splitlines():
            m = re.match(r"^\s*(\d+)[.．]1(?:\s|(?=[\u4e00-\u9fff]))", line)
            if m and _title(line):
                return int(m[1])
    return None


def _key(title):
    return re.sub(r"^(?:本项目|项目)|和|及|与|的|分析", "", title)


def find_chapter(blocks, aliases):
    targets = {_key(_flat(a)) for a in aliases if _flat(a)}
    if not targets:
        return None, []
    # 优先核原文。目录排版会把“第七章………98”误留下作为若干页的 chapter_path。
    candidates = []
    for idx, b in enumerate(blocks):
        if b.get("type") != "text" or not ve.document_text(b) or b.get("role") == "caption":
            continue
        lines = (b.get("text") or "").strip().splitlines()
        for pos, line in enumerate(lines):
            title = _title(line)
            if not title or _key(title[0]) not in targets:
                continue
            _, rank, major = title
            if rank is None:
                if len(lines) != 1 and b.get("role") != "heading":
                    continue
                major = _child_major(blocks, idx)
                if major is None and b.get("role") != "heading" and not any(
                    (t := _title(seg)) and _key(t[0]) in targets for seg in b.get("chapter_path") or []
                ):
                    continue
                rank = 1
            candidates.append((rank, idx, pos, major, line.strip()))

    if not candidates:
        # 仅有章树而没有标题块时，只取首段连续且相同的章路径，不拼接别处同名标题。
        info, found = None, []
        for b in blocks:
            path = b.get("chapter_path") or []
            seg = next((s for s in path if (t := _title(s)) and _key(t[0]) in targets), None)
            if not seg or (info and seg != info["title"]):
                if found:
                    break
                continue
            if ve.policy(b) or _LEADER.search((b.get("text") or "").split("\n", 1)[0]):
                continue
            if info is None:
                info = dict(page=b.get("page_pdf"), block_id=b.get("block_id"), title=seg, level=_title(seg)[1] or 1)
            found.append(b)
        return info, found

    level, start, first, major, title = min(candidates, key=lambda x: x[:3])
    named_chapter = bool(re.match(rf"^第[{_CN}\d]+章", title))
    anchor = blocks[start]
    info = dict(page=anchor.get("page_pdf"), block_id=anchor.get("block_id"), title=title, level=level)
    collected = []
    for idx in range(start, len(blocks)):
        b = blocks[idx]
        if b.get("type") != "text":
            collected.append(b)
            continue
        lines = (b.get("text") or "").strip().splitlines()
        lo = first if idx == start else 0
        hi = len(lines)
        for j in range(lo + (idx == start), hi):
            t = _title(lines[j])
            if not t:
                continue
            _, rank, other = t
            numbered_item = _PREFIX.match(lines[j].strip())
            if named_chapter and numbered_item and numbered_item["num"]:
                continue
            if rank is None and major is not None and len(lines) == 1:
                next_major = _child_major(blocks, idx)
                if next_major is not None and next_major != major:
                    hi = j
                    break
            if rank is not None and (rank <= level or (major is not None and other is not None and other != major)):
                hi = j
                break
        if hi > lo:
            collected.append(b if lo == 0 and hi == len(lines) else dict(b, text="\n".join(lines[lo:hi])))
        if hi < len(lines):
            break
    return info, collected


# 每条提取的是角色/数量/行为之间的关系，不按标题、段落长短或同一个词出现几次计分。
_TRADE = r"(?:普工|技工|砼工|混凝土工|砌筑工|瓦工|支模工|模板工|机械工|安装工|钢筋工|木工|泥工|电工|特殊工种|特殊岗位|库管员|炊事员|门房)"
_JOB_COUNT = re.compile(_TRADE + r"[：:]?\d+(?:人|名)|\d+名" + _TRADE)
_ACTOR = r"(?:施工(?:单位|企业|方)|村委会|村民委员会|村集体|镇政府|乡政府|人民政府|项目业主|建设单位|理事会|合作社)"
_GROUP = r"(?:脱贫人口|监测对象|返乡农民工|低收入(?:群众|人口|群体)|弱劳力|半劳力|退役军人)"
_RULES = {
    "job_demand": [
        ("岗位与人数", _JOB_COUNT.pattern),
        ("用工时段或工日", _TRADE + r"[^。；]{0,65}\d+(?:个)?工日|(?:用工|务工)(?:时段|时间|工期)[：:为]?[^。；，,]{0,20}\d+(?:月|天|日)|人均(?:务工|用工)\d+(?:天|日|个工日)"),
    ],
    "org_model": [
        ("采用的组织模式", r"(?:本项目|本工程|该项目|项目建设)[^。；]{0,32}(?:采用|采取|实行|确定为)[^。；]{0,35}(?:村民自建|施工单位|村委会|劳务合作社|理事会)|施工(?:单位|企业)[+＋]村委会[+＋](?:当地|农村|务工)?群众"),
        ("组织主体及务工职责", r"(?:项目领导小组|建设专班|" + _ACTOR + r")[^。；]{0,16}(?:负责|牵头|组织|核实|认真对)[^。；]{0,32}(?:劳务组织|群众务工|招工|用工需求|摸底调查|班组|招募|岗位分配|岗位安排|现场组织)"),
    ],
    "staff_assignment": [
        ("人员与岗位", _GROUP + r"[^。；]{0,25}(?:从事|安排到|负责|分配到)[^。；]{0,18}(?:工种|岗位|" + _TRADE + r"|门卫|炊事)|" + _TRADE + r"\d+人[^。；]{0,24}(?:负责|从事|安排)|按(?:务工技能|工种|人员技能)[^。；]{0,40}(?:岗位分配|分配到)|优先安排[^。；]{0,80}" + _GROUP + r"[^。；]{0,45}务工岗位"),
        ("登记和遴选主体", r"(?:村党支部|村民代表大会|" + _ACTOR + r")[^。；]{0,23}(?:负责|指导|组织|核实|审核|集体审议|摸底调查)[^。；]{0,26}(?:报名|务工需求|务工人员|人选|名册|岗位分配)"),
    ],
    "worker_safety": [
        ("培训执行安排", _ACTOR + r"[^。；]{0,30}(?:开展|组织|负责|落实|进行|安排)[^。；]{0,20}(?:岗前培训|技能培训|安全培训|安全技术交底)|开展岗前(?:技能)?培训[^。；]{0,55}(?:安全教育|现场实操|施工技能)"),
        ("防护或保险安排", r"(?:购买|缴纳|统一办理|投保|配发|配备|发放)[^。；]{0,24}(?:保险|防护用具|防护用品|安全帽|劳保用品)"),
    ],
    "pay_supervision": [
        ("发放周期", r"(?:按月|每月|次月)\d{0,2}(?:日|号)?[^。；]{0,18}(?:兑付|支付|发放|结算)|发放周期[^。；]{0,12}\d+个月"),
        ("支付路径", r"(?:通过|转入|发放至|汇入|打卡到)[^。；]{0,20}(?:银行卡|一卡通|银行转账|群众账户)"),
        ("监督动作", r"(?:发放表|劳务报酬表|劳务报酬发放台账|银行转账凭证|务工台账)[^。；]{0,60}(?:公示|审定|核查|查验)|(?:建设单位|人民政府|业主单位|发展改革部门)[^。；]{0,35}(?:核查|审核|审定|抽查)[^。；]{0,18}(?:发放|账|凭证|劳务报酬)"),
    ],
}
_RULES = {key: [(label, re.compile(pattern)) for label, pattern in checks] for key, checks in _RULES.items()}
_NEG = re.compile(r"(?:尚?未(?:明确|提供|制定|安排|采用|核定)?|不(?:再|得|采用|安排)|是否|假设|例如|有待)[^，。；]{0,12}$")


# 账户是支付路径，不是领取资格；岗位/优先招工是用工范围，不是报酬的发放范围。
# 可用明示的发放对象，也可用把实际参工/考勤等条件与领取报酬直接绑定的条款。
_WORKER = r"(?:务工群众|务工人员|参工群众|参工人员|劳动者|工人|村民|农户|人员|群众|农民工)"
_ACTUAL = (r"(?:实际(?:参与|参加|参工|务工|出勤)|(?:参与|参加)(?:本|该)项目(?:建设|施工|务工)"
           r"|(?:经|按)(?:实名登记|考勤(?:记录)?|考核|审核|验收)(?:确认|核实|合格)?"
           r"|完成(?:约定|相应)?(?:工日|劳动|工作量)|已签订(?:务工|用工|劳务)合同)")
_PAYEE_RULES = [
    re.compile(r"务工(?:人员|群众)(?:的)?劳务报酬(?:按|根据)合同约定[^。；]{0,25}(?:支付|发放)|务工(?:人员|群众)(?:的)?劳务报酬发放(?:按|根据)合同约定[^。；]{0,25}(?:支付|发放)"),
    re.compile(r"(?:发放|支付|领取|兑付)(?:的)?(?:对象|范围)(?:[：:]|为|是|包括|限于|仅限)+"
               r"(?:(?!优先|组织|拟招|报名|意愿|意向)[^。；;，,]){0,52}?"
               r"(?:务工群众|务工人员|参工群众|参工人员|" + _ACTUAL + r"[^。；;，,]{0,20}?" + _WORKER + r")"),
    re.compile(r"(?:发放给|支付给|兑付给|(?:向|对))[^。；;，,]{0,7}?" + _ACTUAL
               + r"[^。；;，,]{0,30}?" + _WORKER + r"[^。；;，,]{0,16}?(?:支付|发放|兑付)(?:工资|报酬|劳务报酬)"),
    re.compile(r"(?:工资|劳务报酬)(?:仅|只|应)?(?:支付|发放|兑付)(?:给|至)[^。；;，,]{0,8}?"
               + _ACTUAL + r"[^。；;，,]{0,35}?" + _WORKER),
    re.compile(_ACTUAL + r"[^。；;，,]{0,35}?" + _WORKER + r"(?:方可|可|可以|按(?:实际)?工日)?(?:领取|获得|享受)(?:工资|报酬|劳务报酬)"),
]
_NONOPERATIVE_PAYEE = re.compile(r"未(?:明确|制定|确定|提供)|不(?:明确|确定)|是否|尚待|暂无|假设|例如|举例|示例|模板|征求意见")
_PAYEE_SUBJECT = r"(?:发放对象|领取对象|领取条件|领取资格)"
_NO_PAYEE_RULE = re.compile(r"(?:本章|本方案|本项目)(?:尚未|未|没有)(?:明确|规定|制定|确定)(?:劳务报酬|报酬)?(?:的)?" + _PAYEE_SUBJECT
                            + r"|" + _PAYEE_SUBJECT + r"(?:在本章|在本方案中|目前)?(?:尚未|未)(?:作出规定|明确|规定|确定)")


def payee_clause(raw):
    """返回原样的资格条款。识别时可忽略换行，引用本身不压缩空格、不拼标点。"""
    for clause in re.split(r"[。；;！？!?]", raw or ""):
        s = _flat(clause)
        if (_NONOPERATIVE_PAYEE.search(s) or re.search(r"(?:优先|计划|拟)(?:组织|安排|吸纳|招募)", s)
                or re.search(r"(?:不得|不予|不再|不属于)[^，,]{0,14}(?:发放|支付|领取|兑付)", s)):
            continue
        if any(rx.search(s) for rx in _PAYEE_RULES):
            return clause.strip()
    return None


def _payee_result(part, chapter_blocks, out, search_terms):
    if not chapter_blocks:
        return out(None, "manual", "未定位报酬发放专章，无法核对本章的领取对象规定。请核原页。", [], True)
    usable = [b for b in chapter_blocks if ve.document_text(b) and b.get("role") not in ("header_footer", "policy_ref")]
    found, absent = [], []
    for b in usable:
        rule = payee_clause(ve.text(b))
        if rule:
            found.append((b, rule))
        for clause in re.split(r"[。；;！？!?]", ve.text(b)):
            if _NO_PAYEE_RULE.search(_flat(clause)) and not re.search(r"示例|模板|假设|是否|不得|如(?:果)?", clause):
                absent.append(ve.document_ref(b, clause.strip()))
    if found and absent:
        return out(None, "manual", "本章同时有领取条件及未明确的表述，需核适用对象与版本。", [ve.document_ref(*found[0]), absent[0]], True)
    if found:
        req = part.get("required_phrases") or []
        limited = req and not search_terms([dict(b, text=rule) for b, rule in found], req)[0]
        return out(float(part["points"]) * (.5 if limited else 1), "partial" if limited else "pass",
                   "本章明确了报酬领取对象或实际参工资格。" + ("尚缺配置限定的表述。" if limited else ""),
                   [ve.document_ref(b, rule) for b, rule in found[:2]])
    if absent:
        return out(0, "fail", "本章原文明确说明尚未规定领取对象/条件，该子项据此不计分。", absent[:2])
    # 检索未命中不等于完整核过了原章。页间缺块、参考表、折行或不同措辞都可能使
    # 自动定位遗漏，不能用银行账户/台账公示/优先招工直接判定给分或确证缺项。
    _, mentions = search_terms(usable, part.get("keywords") or [])
    pages = sorted({b["page_pdf"] for b in chapter_blocks if isinstance(b.get("page_pdf"), int)})
    gap = next(((a,b) for a,b in zip(pages, pages[1:]) if b > a+1), None)
    hint = f"章内 p{gap[0]+1} 起有未定位块的原页。" if gap else ""
    nav = ([dict(page=gap[0]+1, evidence_status="unread_page", navigation_only=True,
                 quote="仅原图定位：本章内该物理页无可核文本块，未读取内容。")] if gap else [])
    return out(None, "manual", hint+"已定位文字未直接说明哪些人有资格领取报酬；优先招工、台账审核与银行卡路径不能单独证明领取对象，也不能证明章内没有规定。请核原章后定分。", nav+mentions[:2], True)


def _job_rows(block):
    """只从已填数量的工种行取数；不把人员明细行或表名当作岗位测算表。"""
    table = block.get("table") or {}
    header = [_flat(cell) for cell in table.get("header") or []]
    def col(rx):
        hits = [i for i,h in enumerate(header) if re.fullmatch(rx, h)]
        return hits[0] if len(hits) == 1 else None
    trade = col(r"(?:拟)?(?:务工)?工种|岗位(?:名称|类别)?")
    people = col(r"(?:所需|需求|用工|计划)?人数(?:[（(]人[)）])?")
    days = col(r"(?:总|用工|计划)?工日(?:数|数量)?(?:[（(]工日[)）])?")
    if trade is None or people is None and days is None:
        return
    for i,row in enumerate(table.get("cells") or [], 1):
        if len(row) != len(header) or not _flat(row[trade]) or re.search(r"计|合计|工种|岗位名称", _flat(row[trade])):
            continue
        for label, idx, unit in (("岗位与人数", people, "人"), ("用工时段或工日", days, "工日")):
            if idx is None or not re.fullmatch(r"[1-9]\d*(?:\.\d+)?(?:" + unit + ")?", _flat(row[idx])):
                continue
            yield label, dict(ve.ref(block, f"{header[trade]}：{row[trade]} | {header[idx]}：{row[idx]}"), table_row=i)


_S1_REPORT_SUPPORT = {
    "org_model": ("采用的组织模式", "报告另载施工承接方式",
                  r"通过竞争性(?:磋商|谈判)(?:方式)?委托[^，。；]{0,18}施工企业|(?:采用|采取|实行)村民自建方式"),
    "worker_safety": ("防护或保险安排", "报告另载防护培训或佩戴要求",
                      r"个人防护用品[（(][^）)]{2,35}[）)]正确佩戴|正确佩戴劳动防护用品"),
}


def _job_demand_review(part, chapter_blocks, report_blocks, out):
    """Compare actual extracted people, days per worker, and total worker-days."""
    _, measurement = find_chapter(report_blocks, ["项目用工需求与劳务报酬测算", "项目用工需求和劳务报酬测算",
                                                 "用工需求和劳务报酬测算"])
    groups = (("务工组织专章", chapter_blocks), ("测算专章", measurement))
    refs, trades, per_trade, facts = [], {}, {}, {key:{} for key in ('people','average','total','period','trade_days')}
    job_totals = {}
    patterns = {
        'people': r'(?:预计|计划|拟)?(?:可)?(?:带动|吸纳)(?:本地|当地|农村|脱贫|项目区|群众|农民|务工人员|劳动力|就业|用工){0,6}(\d+)(?:人|名)',
        'average': r'(?:人均|每人)(?:计划|预计)?(?:务工|用工|工作)(\d+(?:\.\d+)?)(?:个)?(?:工日|天|日)',
        'total': r'(?:总用工|总工日|总用工工日|用工总工日|用工共计|合计用工)[：:为约共]*(\d+(?:\.\d+)?)(?:个)?工日',
        'period': r'(?:用工|务工)(?:时段|期限|时间)[：:为]([^，。；]{1,24})',
    }
    for stage, source in groups:
        for block in source:
            if not ve.document_text(block):
                if (block.get('type')=='table' and not ve.policy(block) and not block.get('review_candidate')
                        and block.get('evidence_status')!='ocr_pending'):
                    for label, ref in _job_rows(block):
                        if label=='岗位与人数':
                            trades.setdefault(stage,ref['quote'])
                            refs.append(ref)
                        elif label=='用工时段或工日':
                            facts['trade_days'].setdefault(ref['quote'],(stage,ref))
                    table=(block.get('table') or {})
                    header=[_flat(x) for x in table.get('header') or []]
                    days=[i for i,h in enumerate(header) if re.fullmatch(r'总工日|工时[（(]工日[）)]|(?:总)?工日[（(]工日[）)]',h)]
                    for i,row in enumerate(table.get('cells') or [],1):
                        if len(days)==1 and len(row)==len(header) and any(_flat(x) in ('合计','总计') for x in row[:2]):
                            value=_flat(row[days[0]]).replace(',','')
                            if re.fullmatch(r'\d+(?:\.\d+)?',value):
                                facts['total'].setdefault(Decimal(value),(stage,dict(ve.ref(block,' | '.join(map(str,row))),table_row=i)))
                continue
            for sentence in re.split(r'[。；！？]',ve.text(block)):
                s=_flat(sentence)
                if re.search(r'^(?:尚未|未明确|未提供|假设|例如|是否)|(?:工日|人)(?:尚未确定|待定)',s):
                    continue
                for key, pattern in patterns.items():
                    for m in re.finditer(pattern,s):
                        value=m[1] if key=='period' else Decimal(m[1])
                        hit=ve.ref(block,m[0])
                        facts[key].setdefault(value, (stage,hit))
                jobs=list(_JOB_COUNT.finditer(s))
                if jobs:
                    quote=s[:360] if len(jobs)>1 else jobs[0][0]
                    trades.setdefault(stage,quote)
                    refs.append(ve.ref(block,quote))
                    counted = list(_JOB_COUNT.finditer(s.split('其中',1)[0]))
                    if len(counted)>1:
                        job_totals.setdefault(stage,sum(int(re.search(r'\d+',m[0])[0]) for m in counted))
                    if not any(re.search(pattern,s) for pattern in (patterns['total'],patterns['average'])):
                        for match in re.finditer(r'\d+(?:\.\d+)?(?:个)?工日',s):
                            facts['trade_days'].setdefault(match[0],(stage,ve.ref(block,match[0])))
                for m in re.finditer(r'('+_TRADE+r')[：:]?(\d+)(?:名|人)[，,、]?(?:人均|每人)(?:务工|用工|工作)(\d+(?:\.\d+)?)(?:个)?(?:天|日|工日)',s):
                    per_trade.setdefault(m[1],set()).add((Decimal(m[2]),Decimal(m[3])))
                    refs.append(ve.ref(block,m[0]))

    def show(key, unit):
        return '、'.join(f'{value}{unit}（{stage} p{ref["page"]}）' for value,(stage,ref) in facts[key].items())

    def only(key):
        return next(iter(facts[key])) if len(facts[key])==1 else None

    people, average, total = (only(k) for k in ('people','average','total'))
    calc = []
    consistent = False
    if people and average and total is not None:
        product = people*average
        consistent = product==total
        calc.append(f'{people}人 × 人均{average}天 = {product}工日，表列或正文总工日{total}，差{product-total}工日'
                    + ('，同口径一致' if product==total else '，请核人均天数精度和用工范围'))
        if product!=total:
            implied = (total/people).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
            calc.append(f'{total}工日 ÷ {people}人 ≈ 人均{implied}天')
    elif any(len(facts[k])>1 for k in ('people','average','total')):
        calc.append('存在多个候选值，需先核对项目范围及用工口径')
    if per_trade:
        if any(len(values)!=1 for values in per_trade.values()):
            calc.append('部分工种存在不同人数或人均天数，暂不汇总')
        else:
            work=[(trade,*next(iter(values))) for trade, values in per_trade.items()]
            covered=sum(n for _,n,_ in work)
            subtotal=sum(n*d for _,n,d in work)
            equation='＋'.join(f'{trade}{n}人×{d}天' for trade,n,d in work)
            conclusion = ('，与原列总工日一致' if subtotal==total else f'，与原列{total}工日相差{subtotal-total}工日') if people==covered and total is not None else '，仅为已核工种小计'
            calc.append(f'{equation}＝{subtotal}工日{conclusion}')
            if people==covered and total is not None:
                consistent = subtotal==total and (average is None or consistent)
    source = next(iter(trades),None)
    total_note = (f'；列明工种人数合计{job_totals[source]}人（“其中”子项未重复相加）'
                  if source in job_totals and people is not None else '')
    summary = [
        '1. 岗位与人数：'+((f'{source}：{trades[source]}'+total_note) if source else show('people','人') or '未定位岗位和人数'),
        '2. 用工时段与工日：'+('；'.join(s for s in (show('period',''),show('average','天/人'),show('total','工日'),
                                               show('trade_days','') if not facts['total'] else '') if s) or '未定位明确用工时段或工日'),
        '3. 人数与工日复算：'+('；'.join(calc) or '缺同口径的人数、人均天数或总工日，暂无法对账'),
    ]
    refs.extend(ref for values in facts.values() for _,ref in values.values())
    refs=list({(ref.get('page'),ref.get('block_id'),ref.get('quote')):ref for ref in refs}.values())
    count_agrees = source not in job_totals or people is None or job_totals[source]==people
    checks=sum((bool(trades) and count_agrees, any(facts[k] for k in ('average','total','period','trade_days')), consistent))
    return out(float(part['points'])*checks/3,'pass' if checks==3 else 'partial' if checks else 'fail','\n'.join(summary),refs)


def profile_result(profile, part, blocks, chapter_blocks, out, search_terms, *, report_blocks=()):
    if profile == "payee":
        return _payee_result(part, chapter_blocks, out, search_terms)
    if profile == "job_demand" and chapter_blocks:
        return _job_demand_review(part, chapter_blocks, report_blocks, out)
    checks = _RULES.get(profile)
    if not checks:
        return None
    pool = chapter_blocks or blocks
    seen = {}
    for b in pool:
        if ve.policy(b) or b.get("type") not in ("text", "table"):
            continue
        if b.get("type") == "text" and not ve.document_text(b):
            continue
        if b.get("type") == "table":
            if (b.get("evidence_status") == "ocr_pending" or b.get("review_candidate")
                    or (b.get("ocr_provenance") or {}).get("confirmed") is False):
                continue
            if profile == "job_demand":
                for label, ref in _job_rows(b):
                    seen.setdefault(label, ref)
            # 人员花名册不是岗位需求汇总表，不能向评分理由披露个人信息。
            if any("姓名" in _flat(h) for h in (b.get("table") or {}).get("header") or []):
                continue
        raw = ve.text(b)
        # 先串起同段的排版折行；不跨句、不跨表格的行拿两个数字拼事实。
        pieces = raw.splitlines() if b.get("type") == "table" else re.split(r"[。；;！？]", raw)
        for piece in pieces:
            s = _flat(piece)
            for label, rx in checks:
                if label in seen:
                    continue
                for m in rx.finditer(s):
                    before, claim = s[max(0,m.start()-30):m.start()], m[0]
                    if (_NEG.search(before) or re.search(r"(?:尚未|暂不|不得|未(?:明确|安排|确定|采用))", claim)
                            or re.match(r"(?:尚未|待定|未确定|未明确)", s[m.end():])):
                        continue
                    if profile == "job_demand" and label == "岗位与人数" and len(list(_JOB_COUNT.finditer(s))) > 1:
                        quote = s[:260]
                    elif profile in _S1_REPORT_SUPPORT or profile == "staff_assignment":
                        quote = m[0]
                    else:
                        quote = s[max(0,m.start()-16):m.end()+14]
                    seen[label] = ve.ref(b, quote)
                    break
    pts = float(part["points"])
    missing = [label for label, _ in checks if label not in seen]
    prefix = "本章" if chapter_blocks else "未定位独立专章；在其他正文中"
    ev = list(seen.values())
    supplement = ""
    if chapter_blocks and profile in _S1_REPORT_SUPPORT:
        label, caption, pattern = _S1_REPORT_SUPPORT[profile]
        chapter_pages = {b.get("page_pdf") for b in chapter_blocks}
        if label in missing:
            for b in report_blocks:
                if b.get("page_pdf") in chapter_pages or not ve.document_text(b) or ve.policy(b):
                    continue
                claim = _flat(ve.text(b))
                match = re.search(pattern, claim)
                if match and not _NEG.search(claim[max(0, match.start()-24):match.start()]):
                    ev.append(ve.ref(b, match[0]))
                    supplement += f"{caption}（p{b['page_pdf']}）：{match[0]}。"
                    break
    if not seen:
        hits, mentions = search_terms(pool, part.get("keywords") or [])
        return out(0, "fail", prefix + ("仅提到" + "、".join(hits[:3]) + "；" if hits else "未取得相关具体安排；")
                   + "需定位：" + "、".join(missing) + "。" + supplement, mentions[:2]+ev)
    # 可配置的关键词/必含词是附加限制，不可放宽事实门槛；同义约定写入配置。
    req = part.get("required_phrases") or []
    if req and not search_terms(pool, req)[0]:
        missing.append("配置的必备表述（" + "／".join(req[:3]) + "）")
    ratio = .5 if missing or not chapter_blocks else 1
    if profile == "org_model" and any("村民自建" in e["quote"] for e in ev):
        for detail, terms in (("自建班组", ["班组"]), ("组织架构图", ["组织架构图", "组织结构图"]), ("自建实施流程", ["实施流程", "实施步骤"])):
            if not search_terms(pool, terms)[0]:
                missing.append(detail)
                ratio = .5
    summary = "、".join(seen)
    if profile in ("job_demand", "org_model", "staff_assignment", "worker_safety"):
        summary = "；".join(f"{label}（{ref['quote']}）" for label, ref in seen.items())
    return out(pts * ratio, "pass" if ratio == 1 else "partial",
               prefix + "已定位：" + summary + "。" + (prefix + "仍需核对：" + "、".join(missing) + "。" if missing else "") + supplement,
               ev)
