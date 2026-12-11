"""S10/S11/S14：代发例外与前期承诺必须归到正确的原件；不推定签章效力。"""
import re
from collections import defaultdict

import scan_precheck as sc
import veto_evidence as ve


_FUND = 'fund'
_ROUTE = {'approval', 'simplification'}
_ISSUER = re.compile(r'人民政府|财政局|审批(?:服务管理)?局|发展(?:和)?改革(?:局|委员会)|发改局')
_ISSUED = re.compile(r'20\d{2}年(?:元|\d{1,2})月|[〔\[【（(]20\d{2}[〕\]】）)]\d+号')
_NEG = re.compile(r'(?:(?:尚?未(?:能|就|明确|确定|提供|承诺|落实)?|不能|无法|不予|并非|不同意|不承诺|不保证|不得|严禁|禁止|是否|待核|拟申请|如获批准|例如|举例)[^，,；。]{0,12}|不(?:再)?)$')
_UNRESOLVED = re.compile(r'^(?:的(?:时间|情况|安排|渠道))?(?:尚未|待定|未定|不明|待核)')
_CHANNEL = re.compile(r'(?:由(?:地方|本县|县|市|乡镇|省)(?:级)?财政(?:预算|资金)?(?:予以|统筹|配套)?(?:筹措|安排|解决|承担|拨付)'
                      r'|(?:所需|配套)(?:资金|经费)(?:全部)?由[\u4e00-\u9fff]{2,12}(?:县|市|区)财政(?:资金|预算)?(?:解决|安排|承担|拨付)'
                      r'|(?:配套资金|资金渠道|资金来源)(?:为|是|来自|[:：])(?:地方|县|市|乡镇|省)级?财政)')
_AMOUNT = re.compile(r'(?:地方|县级|市级)?(?:财政)?(?:配套(?:资金)?|自筹资金)(?:金额|合计)?[：:为共计]*(?:人民币)?\d[\d,]*(?:\.\d+)?(?:万元|元)')
_TIME = re.compile(r'(?:配套资金|财政资金|资金)(?:将|确保|保证)?(?:按期|按时|及时|按工程进度)(?:足额)?(?:拨付到位|落实到位|到位|到账)'
                   r'|(?:配套资金|资金)[^。，,；]{0,14}(?:开工|施工|20\d{2}年\d{1,2}月(?:\d{1,2}日)?)(?:前|之?前|底)(?:足额|拨付)?到位')
_SIMPLIFIED = re.compile(r'(?:同意|决定|批准|核准|准予|予以)(?:(?!申请|报请|建议|是否|不同意|不予)[^，,。；]){0,30}'
                         r'(?:简易审批|简化(?:审批|用地|手续)|合并(?:审批|办理|编报)|不再单独(?:审批|办理|编制))')
_ROUTE_MENTION = re.compile(r'简易审批|简化(?:审批|用地|手续)|合并办理')
_TITLE_END = {
    'fund': re.compile(r'(?:配套|自筹)资金[^。；：:]{0,14}承诺[函书]'),
    'approval': sc.APPROVAL,
    'simplification': re.compile(r'(?:简易审批|简化(?:审批|手续)|合并办理)[^。；：:]{0,24}?(?:证明|说明|决定|批复|复函)'),
}
_PAYER = re.compile(r'(?:由|交由|委托|发放主体[为是：:])?(?:本?项目)?(?:施工(?:单位|企业|方)|承包(?:单位|方))'
                    r'(?:直接|负责|统一|代为|通过(?:银行转账|银行|一卡通|银行卡)|向务工群众){0,4}(?:代发|发放|打卡|转入|支付)')
_CASH = re.compile(r'(?:确需|特殊情况|如需|经批准|例外)[^，,。；]{0,14}现金[^，,。；]{0,12}(?:发放|支付|领取)'
                   r'|(?:采取|采用|通过|以)现金(?:形式|方式)?(?:直接)?(?:发放|支付)(?:劳务报酬|工资)')


def _result(part, reason, refs, supported=False):
    pts = float(part['points'])
    return dict(id=part['id'], kind=part['kind'], label=part['label'], max_points=pts,
                status='pass' if supported else 'manual', earned=pts if supported else None,
                need_human=True, reason=reason, evidence=refs[:5])


def _ref(b, quote):
    return ve.ref(b, quote) if b.get('evidence_status') == 'ocr_pending' else ve.document_ref(b, quote)


def _find(blocks, rx):
    """Return a verbatim occurrence with its context (not a compacted/rebuilt quote)."""
    for b in blocks:
        raw = ve.text(b)
        for sentence in re.finditer(r'[^。；;！？!?]+', raw):
            s = sentence[0]
            ix = [i for i, c in enumerate(s) if not c.isspace()]
            flat = ''.join(s[i] for i in ix)
            for m in rx.finditer(flat):
                before, after = flat[:m.start()], flat[m.end():]
                if _NEG.search(before) or _UNRESOLVED.match(after):
                    continue
                start, end = ix[max(0, m.start()-26)], ix[min(len(ix), m.end()+55)-1]+1
                return _ref(b, s[start:end])
    return None


def _docs(blocks, vols, candidates):
    """Never pool the clauses of different letters, list entries or nearby reports."""
    names = sc._report_names(blocks, vols) or ve.document_subjects(blocks)
    wanted = _ROUTE | {_FUND}
    pages = defaultdict(list)
    for b in blocks:
        if ve.document_text(b) and b.get('page_pdf') and b.get('role') not in ('header_footer', 'policy_ref'):
            pages[b['page_pdf']].append(b)
    docs = []
    def native_parts(page_blocks):
        # Two letters on one physical page must not supply each other's clauses.
        heads = [i for i, b in enumerate(page_blocks) if sc.classify(ve.text(b))]
        cuts = [0, *heads[1:], len(page_blocks)]
        return [page_blocks[i:j] for i, j in zip(cuts, cuts[1:])]

    def subject(head):
        return (len(names) == 1 and next(iter(names)) in head
                and not re.search(r'、|等(?:[两三四\d]个)?项目', head))

    for p, bs in ((p, bs) for p, page_blocks in pages.items() for bs in native_parts(page_blocks)):
        raw = '\n'.join(ve.text(b) for b in bs)
        located = sc.classify(raw)
        if not located or located[0] not in wanted:
            continue
        head = re.split(r'[：:。；;]', sc.flat(raw), 1)[0][:210]
        if re.search(r'拟附|参见|参考|依据|根据|目录|清单|取得|提供|详见|模板|示例|引述|引用|编制说明', head[:50]):
            continue
        # Binding is intentionally conservative: a later narrative mentioning
        # this project's name cannot validate a document titled for someone else.
        bound = subject(head)
        is_body = any(ve.source_of(b, vols) == 'report' and not re.search(r'附件|附录', '/'.join(b.get('chapter_path') or []))
                      for b in bs)
        authority = bool(not is_body and _ISSUER.search(head.split('关于', 1)[0]) and _ISSUED.search(sc.flat(raw)))
        docs.append((p, located[0], bs, bound, authority, any(b.get('ocr_provenance') for b in bs)))
    # A digital page and its scan are one source, not two independent letters.
    used = {(p, k) for p, k, *_ in docs}
    by_title = defaultdict(list)
    for b in candidates:
        if b.get('material_kind') in wanted:
            by_title[b.get('title_page'), b['material_kind']].append(b)
    for (p, kind), bs in by_title.items():
        bs = sorted(bs, key=lambda b: b['page_pdf'])
        title = next((b for b in bs if b['page_pdf'] == p), None)
        if not title or (p, kind) in used:
            continue
        head = re.split(r'[：:。；;]', sc.flat(ve.text(title)), 1)[0][:210]
        bound = subject(head) and title.get('identity') == 'full_name'
        docs.append((p, kind, bs, bound, False, True))
    return docs


def _doc_score(part, docs, blocks):
    code = part['id']
    fund = code != 'S14-1'
    label = '配套资金承诺函' if fund else '简化审批证明或批复'
    relevant = [d for d in docs if (d[1] == _FUND if fund else d[1] in _ROUTE)]
    fields = ([('资金渠道', _CHANNEL), ('资金及时到位或明确到位时限', _TIME)] if fund else
              [('审批部门对本项目简化或合并手续的明示决定', _SIMPLIFIED)])
    field = part.get('_fund_field')
    if fund and field and field!='combined':
        fields = {'channel':fields[:1], 'timing':fields[1:],
                  'debt':[('不新增地方债务',re.compile(r'(?:不|不会|不再)新增(?:地方政府|地方|政府)?(?:隐性)?债务'))]}[field]
    if code == 'S14-2' and part.get('_require_fund_amount',True):
        fields.insert(0, ('地方配套金额', _AMOUNT))
    if not relevant:
        lead = _find((b for b in blocks if ve.document_text(b)), _ROUTE_MENTION) if not fund else None
        hint = ('已定位相关正文/政策表述，但不能证明本项目获准简化手续。' if lead else
                '先核本项目是否有地方配套，再核对应函件。' if code == 'S14-2' else '')
        return _result(part, f'尚未定位可核的{label}原文。{hint}不能据此认定材料未提供，待核后定分。', [lead] if lead else [])

    found_docs = []
    for p, kind, bs, bound, official, ocr in relevant:
        # Search operative clauses only *after* the document title (which can
        # itself read “关于同意…简化审批的批复”). Quotes still point into one raw block.
        title = _ref(bs[0], ve.text(bs[0])[:140].strip())
        body = []
        for i, b in enumerate(bs):
            raw = ve.text(b)
            ix = [j for j, c in enumerate(raw) if not c.isspace()]
            m = _TITLE_END[kind].search(''.join(raw[j] for j in ix)[:220])
            if m:
                title = _ref(b, raw[:ix[m.end()-1]+1].strip())
                body = [dict(b, text=raw[ix[m.end()-1]+1:]), *bs[i+1:]]
                break
        hits = {key: _find(body, rx) for key, rx in fields}
        # A title (or a tender exemption / “可研代初设”) is not an operative decision.
        operative = not fund or bool(_find(body, re.compile(r'特此承诺|郑重承诺|我[县局方][^，,。；]{0,10}承诺|承诺(?:本项目|将|获取|按|在|于)')))
        found_docs.append((bound, sum(bool(x) for x in hits.values()), not ocr and official,
                           p, hits, title, ocr, operative))
    # If there are multiple equally applicable versions, never silently choose a
    # favorable one for the same undertaking. Keep the candidates for the reviewer.
    bound_docs = [x for x in found_docs if x[0]]
    best = max(bound_docs or found_docs, key=lambda x: (x[1], x[2], x[-1]))
    bound, _, official, page, hits, title, ocr, operative = best
    refs = [title]
    for ev in hits.values():
        if ev and ev not in refs:
            refs.append(ev)
    if len(bound_docs) > 1:
        for x in bound_docs:
            if x[5] not in refs:
                refs.append(x[5])
    missing = [s for s in hits if not hits[s]]
    found = [s for s in hits if hits[s]]
    prefix = (sc.LABEL+'：' if ocr and title.get('evidence_status') != 'ocr_text_confirmed' else
              'OCR 文字已核，文书效力待核：' if ocr else '')
    reasons = [f'{prefix}{label} p{page}。']
    if not bound:
        return _result(part, reasons[0]+'题名与项目全称的对应关系待核，不采作本项目的证明。', [title])
    if found:
        reasons.append('文中已定位：'+'；'.join(f'{name}「{sc.flat(hits[name]["quote"])[-95:]}」' for name in found)+'。')
    if missing:
        reasons.append('该页/已定位条款未读出：'+'、'.join(missing)+'。')
    if not fund and missing:
        reasons.append('批复题名“代初步设计”或不招标条款不等于简化手续证明。')
    if fund and not operative:
        reasons.append('须核发函主体的实际承诺，不能只看函名。')
    if len(bound_docs) > 1:
        reasons.append('有多份对应文书，请核适用范围及有效版本。')
    complete = [x for x in bound_docs if x[-1] and all(x[4].values())]
    repeated_clause = bool(complete and all(
        len({tuple(m[0] for m in rx.finditer(sc.flat(x[4][name]['quote']))) for x in complete})==1
        for name,rx in fields))
    ocr_assessment = bool(field and ocr and bound and operative and not missing and repeated_clause)
    ok = bool(not missing and official and bound and operative and len(bound_docs) == 1)
    if field=='combined':
        # Both clauses must be taken from one project-bound letter.
        available = [name for name,rx in fields if hits[name] and len({
            tuple(m[0] for m in rx.finditer(sc.flat(doc[4][name]['quote'])))
            for doc in bound_docs if doc[-1] and doc[4][name]
        }) == 1] if bound and operative and (official or ocr) else []
        earned = 0.75 * len(available)
        remaining = [name for name, _ in fields if name not in available]
        if remaining:
            reasons.append('补齐办法：提供同一份本项目承诺函，明确'+'、'.join(remaining)+'。')
        result = _result(part, ''.join(reasons), refs, earned==float(part['points']))
        result.update(earned=earned, status='pass' if earned==float(part['points']) else 'partial' if earned else 'fail',
                      provisional_score=ocr or bool(remaining),verified_fund_fields=available,missing_fund_fields=remaining)
        return result
    if ocr_assessment:
        result = _result(part, ''.join(reasons)+' 本字段按已归属本项目的正文给初评分，原件可另核。', refs, True)
        result['provisional_score']=True
        return result
    reasons.append('该子项仅按可核文本初判，签章与执行情况另行核实。' if ok else
                   '请核该文件原件、签章及相应条款后定分。')
    return _result(part, ''.join(reasons), refs, ok)


def _exception(part, blocks, vols):
    # 条件式现金安排和参考表不等于实际已违规支付；先展示路径，再点明所需核证。
    texts = []
    for b in blocks:
        if not ve.document_text(b) or b.get('role') in ('header_footer','policy_ref'):
            continue
        raw = ve.text(b)
        if ve.source_of(b, vols) in ('approval','application','basic') or re.search(r'参考模板|填表示例|20[xX×]{2}年', raw):
            continue
        if re.search(r'劳务报酬|务工(?:工资|报酬)', sc.flat(raw+' '.join(b.get('chapter_path') or []))):
            texts.append(b)
    payer = part['id'] == 'S10-1'
    ev = _find(texts, _PAYER if payer else _CASH)
    if not ev:
        return None
    if payer:
        note = '文本涉及施工单位直接发放或代发。请核项目实施主体、授权或其他印证材料；不能凭同卷有“财政局”即判符合，也不因代发直接扣分。'
    else:
        note = '文本涉及例外现金发放，请核适用条件、本人签收及领款单。写有参考表、填单安排不代表实际已签领；例外本身不直接扣分。'
    return _result(part, f'p{ev["page"]}：{note}', [ev])


def score(part, blocks, vols, ctx):
    if part.get('kind') != 'scope_kw':
        return None
    if part['id'] in ('S10-1','S10-2'):
        return _exception(part, blocks, vols)
    if part['id'] not in ('S11-2','S14-1','S14-2'):
        return None
    if '_payment_docs' not in ctx:
        ctx['_payment_docs'] = _docs(blocks, vols, ctx.get('scan_candidates') or [])
    result = _doc_score(part, ctx['_payment_docs'], blocks)
    if part['id']=='S14-1' and result['status']!='pass':
        for b in ctx.get('scan_candidates') or []:
            if b.get('material_kind') not in ('land','environment'):
                continue
            lead = _find([b], re.compile(r'无[需须]办理[^。；]{0,18}(?:用地预审(?:和|与|及)?(?:规划)?选址|环评手续)'))
            if lead and lead.get('page') not in {e.get('page') for e in result['evidence']}:
                result['evidence'].append(lead)
                result['reason'] += f" p{lead['page']}有对应单项手续的免办文字线索，另核是否有合并审批决定及本件效力。"
    if (part['id'] in ('S14-2','S11-2') and part.get('_fund_field')!='combined' and result['status']!='pass'
            and not re.search(r'已定位：[^。]*资金渠道', result['reason'])):
        for b in ctx.get('scan_candidates') or []:
            if b.get('material_kind') != 'fund':
                continue
            source = _find([b], _CHANNEL)
            if not source:
                continue
            result['evidence'] = [source, *[e for e in result['evidence'] if e['page']!=source['page']]]
            when = _find([b], _TIME)
            result['reason'] = f'配套资金承诺函 OCR 线索 p{source["page"]}：{sc.flat(source["quote"])}。'
            if part.get('_fund_field')=='debt':
                debt = _find([b], re.compile(r'(?:不|不会|不再)新增(?:地方政府|地方|政府)?(?:隐性)?债务'))
                result['reason'] += ' 已定位债务条款，待核原件。' if debt else ' 该页未读到不新增地方债务条款，待核同一文书及续页。'
                if debt and debt not in result['evidence']:
                    result['evidence'].append(debt)
            elif part.get('_fund_field')!='channel':
                result['reason'] += (' 已读到到位条款，须核原件及项目归属。' if when else ' 该页未读到及时到位承诺或到位时限，须核同一份函件的原件及续页。')
            if when and when not in result['evidence']:
                result['evidence'].append(when)
            break
    return result


def after_exceptions(part):
    if part['id'] != 'S10-1' or part.get('kind') != 'scope_kw':
        return part
    # These five default risks are now assessed using the actual payout clause.
    # Do not deduct them again from an unrelated template/receipt/negative passage.
    handled = {'施工单位发放', '由施工单位直接发放', '施工方发放', '发放现金', '现金领款单'}
    return {**part, 'penalty_keywords': [k for k in part.get('penalty_keywords', []) if k not in handled]}
