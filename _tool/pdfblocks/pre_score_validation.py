"""提前批模型子项复核的采纳边界。只判本次建议能否计数，不改首评或人工结论。

blocks 用于核材料资格；引文必须 *另外* 在本次最终序列化的 evidence 中逐字出现。
校验不从顶层证据、其他子项、首评分或模型自报总分补空位。
"""
from collections import defaultdict
from decimal import Decimal
import math
import re

import chapter_scoring
import payment_proof
import rule_config
import scan_precheck
import survey_ai_scope
import veto_evidence as ve


_MARKER = re.compile(r"^\[([^\s|\]]+)\|p(\d+)\|[^\]\n]*\] ?", re.M)
_DECORATION = re.compile(r"^\[(?:完整表格|表格节选)\]\n?")
_NONASSERTED = re.compile(r"未(?:能|明确|确定|提供|安排|取得|落实|建立|开展|进行|设置|组织|制定|实际|核实|决定|实施)|"
                          r"未(?=设|签|分列|采用|公示)|尚无|暂无|不(?:予|得|再|确定|明确|设|采用)|禁止|是否|"
                          r"待(?:核|定|确认)|取决于|假设|例如|示例|模板|征求意见")
_EXPLICIT_DEFECT = re.compile(r"(?:尚未|未|没有|暂无|无)(?:制定|规定|提供|附上?|提交|明确|出具|盖章|完成|分列|建立|设置|采用|办理|登记)"
                              r"|不(?:设|分列|包含|符合|满足)|低于|超过|不一致")
_UNCERTAIN = re.compile(r"未见|未(?:检出|搜索到|找到|定位到)|无法(?:判断|确认|确定)|不(?:确定|详|明)|待核|待确认|可能|疑似|仅凭|未送入")


def _number(value):
    # JSON booleans are not scores; never coerce strings, clamp, or turn null/NaN into zero.
    return type(value) in (int, float) and (type(value) is int or math.isfinite(value))


def _flat(s):
    return re.sub(r"\s+", "", str(s or ""))


def _row_text(row):
    return " | ".join(str(c if c is not None else "").replace("\n", " ").strip() for c in row)


def _sensitive(s):
    return bool(survey_ai_scope._IDENTIFIER.search(re.sub(r"[ \t]+", "", s or "")))


def _ocr_pending(b):
    origin = b.get("ocr_provenance") or {}
    return (b.get("evidence_status") == "ocr_pending" or b.get("review_candidate")
            or origin.get("automatic_catalog_only") or origin.get("confirmed") is False
            or (origin or b.get("ocr")) and not (origin.get("confirmed") is True or origin.get("confirmation_reason")))


def _source_map(evidence, blocks):
    """数字文本与原表行均按发送边界切开，标题和 [块号|页|章] 不是可引用的事实。"""
    native = {b.get("block_id"): b for b in blocks if b.get("block_id")}
    markers = list(_MARKER.finditer(evidence))
    sources, ambiguous = {}, set()
    for idx, m in enumerate(markers):
        bid = m[1]
        b = native.get(bid)
        if b is None:
            # 本机从原表生成的 -rN/-head 片段使用同一物理页原表的资格。
            pid = re.sub(r"-(?:head|r\d+)$", "", bid)
            parent = native.get(pid) if pid != bid else None
            if not parent or not parent.get("table"):
                continue
            b = parent
        elif b.get("parent_id"):
            b = native.get(b["parent_id"]) or b
        if bid in sources:
            ambiguous.add(bid)
            continue
        if type(b.get("page_pdf")) is not int or b["page_pdf"] != int(m[2]) or b["page_pdf"] <= 0:
            continue
        stop = markers[idx+1].start() if idx+1 < len(markers) else len(evidence)
        body = _DECORATION.sub("", evidence[m.end():stop].rstrip("\n"))
        sources[bid] = (b, body)
    return {k: v for k, v in sources.items() if k not in ambiguous}


def _citations(raw, sources, private_pages):
    if not isinstance(raw, list) or not raw:
        return [], "须在本子项提供块号、物理页及逐字引文"
    out = []
    for e in raw:
        if not isinstance(e, dict):
            return [], "引文记录格式不正确"
        bid, pg, quote = e.get("block_id"), e.get("page"), e.get("quote")
        if not isinstance(bid, str) or bid not in sources or type(pg) is not int:
            return [], "块号/物理页不在本次送入的原文中"
        b, body = sources[bid]
        if pg != b["page_pdf"] or not isinstance(quote, str) or not quote.strip() or quote not in body:
            return [], "引文与该块本次实际送入的逐字原文或物理页不符"
        meaningful = re.sub(r"^R\d+:\s*", "", quote.strip())
        if not re.search(r"[\u3400-\u9fffA-Za-z0-9]", meaningful):
            return [], "表行标签或版式符号不是评分依据"
        if (pg in private_pages or _sensitive(quote)
                or survey_ai_scope._PERSON_FIELDS.search("|".join(map(str, (b.get("table") or {}).get("header") or [])))):
            return [], "含受保护字段或属于实名资料，仅限本机核原件"
        if _ocr_pending(b):
            return [], "候选或未核 OCR 只能导航，不能定分"
        if ve.policy(b) or b.get("role") in ("header_footer", "policy_ref", "toc"):
            return [], "目录、页眉或政策引述不证明本项目的安排"
        if not b.get("table") and not ve.document_text(b):
            return [], "该来源不是可核的项目正文或原表"
        out.append(dict(block_id=bid, page=pg, quote=quote))
    return out, ""


def _aliases(qid, parts):
    cfg = rule_config.rule(qid) or {}
    return list(dict.fromkeys([*(cfg.get("chapter_aliases") or []),
               *(s for p in parts if p.get("kind") == "chapter_exists" for s in (p.get("keywords") or []))]))


def _inside(e, chapter, sources):
    """同一原块也可能跨两章；不能只比较块号/页码。"""
    b = sources[e["block_id"]][0]
    for c in chapter:
        if c.get("block_id") != b.get("block_id") or c.get("page_pdf") != e["page"]:
            continue
        if c.get("table") or e["quote"] in re.sub(r"[ \t]+", " ", ve.text(c)):
            return True
    return False


def _table_rows(refs, sources):
    """只返回被逐字引用的原行（不把“备注”里的工序名借给其它行）。"""
    for e in refs:
        b, body = sources[e["block_id"]]
        t = b.get("table") or {}
        for n, row in enumerate(t.get("cells") or [], 1):
            line = _row_text(row)
            if line.strip() and line in e["quote"] and line in body:
                yield b, n, row, body


def _s6_proof(kind, earned, cap, refs, sources, sr, reason):
    rows = list(_table_rows(refs, sources))
    if not rows:
        return "须引用本项目工程量原表的完整表头或工序行（包括备注），不是文字转述"
    # 一行可有“含材料费”的真实备注；只在它被当作扣分依据时触发复核。
    risk = re.search(r"(?:机械工|司机|操作手|本地群众|当地群众|身份|户籍|综合单价|材料费|费用构成|费用口径)", reason)
    if earned < cap and risk and (re.search(r"当地|本地|归属|身份|户籍|含材料|包含材料|包括材料", reason) or _UNCERTAIN.search(reason)):
        return "机械工身份、综合单价含材料或费用口径未明只能列作提示；不能按疑点扣分"
    if kind == "table_machine_sanity":
        # 以本机同一工序、单位、金额、比例及适用阈值的复算为限。不因有提示就给半分。
        pairs = {(b.get("block_id"), n) for b, n, _, _ in rows}
        if (sr.get("status") not in ("pass", "fail") or sr.get("earned") != earned
                or earned not in (0, cap) or not sr.get("evidence")
                or not all((e.get("block_id"), e.get("row")) in pairs for e in sr["evidence"])):
            return "需引用费用专项已按同项人工费、机械费、总造价和单位核算的相应原行；风险线索不作扣分档"
        return ""
    # 按表头定位名称、数量、单价、金额。含标题的任意文字或单独表头不能证明量价金额已逐行填写。
    labor = machine = split_columns = labor_detail = explicit_gap = False
    for b, n, row, body in rows:
        header = b["table"].get("header") or []
        if not header:
            continue
        if _row_text(header) not in body:
            continue  # 模型没有收到列义；不能用本地未送入的表头补证
        def col(rx):
            hits = [i for i,h in enumerate(header) if re.fullmatch(rx, _flat(h))]
            return hits[0] if len(hits) == 1 and hits[0] < len(row) else None
        name = col(r"(?:分项|主要)?(?:工程|项目|工程或费用|工序|分项)(?:项目|名称)|(?:工序|分项|名称)")
        qty = col(r"(?:工程|工序)?(?:数量|工程量)(?:[（(].+?[）)])?")
        price = col(r"(?:综合|工序|预算)?单价(?:[（(].+?[）)])?")
        amount = col(r"(?:金额|合价|总价|合计金额|合计费用)(?:[（(].+?[）)])?")
        if name is None or qty is None:
            continue
        is_header = list(row) == list(header)
        if is_header:
            split_columns |= bool(any(re.search(r"人工(?:工程)?量|劳务工程量", _flat(h)) for h in header)
                                  and any(re.search(r"机械(?:工程量|费|台班)", _flat(h)) for h in header))
            continue
        def has_number(index):
            return index is not None and re.fullmatch(r"[\d,，]+(?:\.\d+)?(?:万元|元|m[²³23]|工日|台班)?", _flat(row[index]))
        is_labor = re.search(r"(?:人工|劳务)(?:开挖|挖|回填|填|搬运|砌|铺|夯|浇|清|整|抹|拆|运输|平整|修筑|工程)", _flat(row[name]))
        is_machine = re.search(r"机械(?:开挖|挖|回填|填|碾|摊铺|运|平整|施工|拆|整|装)|挖掘机|压路机|装载机|推土机", _flat(row[name]))
        if is_labor and has_number(qty):
            labor = True
            labor_detail |= bool(has_number(price) and has_number(amount))
        machine |= bool(is_machine and has_number(qty))
        explicit_gap |= bool(is_labor and all(i is not None for i in (qty, price, amount))
                             and any(_flat(row[i]) in ("", "未列", "未填", "未测算") for i in (qty, price, amount)))
    if kind == "table_labor_machine":
        if earned == cap and (split_columns or labor and machine):
            return ""
        if 0 < earned < cap and labor and sr.get("status") == "partial" and sr.get("earned") == earned:
            return ""
        return "须按工程量原表分别证明人工与机械工序；工种人数或个人身份不能代替工程量分列"
    if earned == cap and labor_detail or earned == 0 and explicit_gap:
        return ""
    return "需人工工序原行和已送入的对应数量、单价、金额列；未核费用构成不能任意折分"


def _contexts(ref, sources):
    """检查引文两端的同一句原文，防止从“未明确…”中只摘肯定的后半句。"""
    body = sources[ref["block_id"]][1]
    q = ref["quote"]
    for m in re.finditer(re.escape(q), body):
        prefix = re.split(r"[。；;！？!?]", body[:m.start()])[-1]
        suffix = re.split(r"[。；;！？!?]", body[m.end():], 1)[0]
        yield prefix + q + suffix


def _explicit_zero(refs, terms, sources):
    """同一原句明示不满足，不接受“这个包里没搜到”。"""
    for e in refs:
        for sentence in re.split(r"[。；;！？!?]", e["quote"]):
            if (_EXPLICIT_DEFECT.search(sentence) and not _UNCERTAIN.search(sentence)
                    and any(term in _flat(sentence) for term in terms)
                    and any(not re.search(r"假设|例如|示例|是否|若未|如未|不得未", c)
                            for c in _contexts(e, sources))):
                return True
    return False


def _asserted(e, sources):
    # 一句话中的未知、假设、否定，不因模型抄漏前后的字就变成肯定安排。
    return any(not _NONASSERTED.search(_flat(c)) for c in _contexts(e, sources))


def _aligned(refs, sr, sources):
    """模型分同首评也须对应到该小项的原句或原行，不能只认同一页或同一个块号。"""
    rows = {(b.get("block_id"), n) for b, n, _, _ in _table_rows(refs, sources)}
    for se in sr.get("evidence") or []:
        bid, n = se.get("block_id"), se.get("row") or se.get("table_row")
        if n and (bid, n) in rows:
            return True
        a = _flat(se.get("quote")).removeprefix("表头：").strip("。，；：")
        for e in refs:
            b = _flat(e["quote"]).strip("。，；：")
            if (e["page"] == se.get("page") and (not bid or bid == sources[e["block_id"]][0].get("block_id"))
                    and min(len(a), len(b)) >= 4 and (a in b or b in a)):
                return True
    return False


def _permit_source(part, refs, sources, blocks, vols):
    """S13 用地/环评只接受同项目主管机关原件的实质条款，分卷只用于缩小查找范围。"""
    for_land = part["scope"] == "yongdi"
    kind = "land" if for_land else "environment"
    names = scan_precheck._report_names(blocks, vols) or ve.document_subjects(blocks)
    if len(names) != 1:
        return False
    name = next(iter(names))
    cited_pages = {e["page"] for e in refs}
    if len(cited_pages) != 1:
        return False  # 当前只能安全重建同页单份原函，跨页原件请人核起止与出具部门。
    page = next(iter(cited_pages))
    allowed_pages = ve.pages_of(ve.volume_map(vols).get(part["scope"]))
    if allowed_pages and page not in allowed_pages:
        return False
    same_page = [b for b in blocks if b.get("page_pdf") == page and ve.document_text(b)]
    if not same_page or any(b.get("ocr_provenance") or (ve.source_of(b, vols) == "report" and
                not re.search(r"附件|附录", "/".join(b.get("chapter_path") or []))) for b in same_page):
        return False
    raw = "\n".join(ve.text(b) for b in same_page)
    classified = scan_precheck.classify(raw)
    headers = [scan_precheck.classify(ve.text(b)) for b in same_page]
    if classified != (kind, None) or sum(bool(h) for h in headers) > 1:
        return False
    title = re.split(r"[。；;：:]", _flat(raw), 1)[0][:210]
    agency = r"自然资源(?:和规划)?局|规划和自然资源局" if for_land else r"生态环境(?:局|分局)"
    if (name not in title or not re.search(agency, title.split("关于", 1)[0]) or
            not payment_proof._ISSUED.search(_flat(raw)) or
            re.search(r"根据|清单|据称|详见|尚待|参考|拟报|待取得|转述", title[:60])):
        return False
    operative = (r"同意(?:本项目|该项目|其)?(?:选址|用地)|无需办理(?:用地|选址)|不占用(?:永久基本农田|生态保护红线)"
                 if for_land else r"(?:不纳入.{0,16}环境影响评价管理|无需办理(?:环评|环境影响评价)|予以批复|准予备案|备案号[：:]?\d+)")
    return any(re.search(operative, _flat(e["quote"])) and _asserted(e, sources) for e in refs)


_ACTION = re.compile(r"(?:通过|由|在|按|每月|每季|每年|人均|定期|负责|开展|落实|建立|委托|核准|决定|设置|明确|经|采用|安排|组织|公布)"
                     r".{1,40}(?:公示|公告|审核|核查|考勤|发放|支付|培训|合同|增收|登记|审议|监督|办理|组长|小组|责任人|台账|工程)"
                     r"|(?:公示|公告|报酬|增收|工日|工程量|计价|单价|数量|人口|人数|面积|备案号).{0,14}\d"
                     r"|(?:组长|监督主体|责任人|发放主体|资金渠道)[：:为由]"
                     r"|由.{2,30}(?:负责|牵头|实施|主持|审定)|(?:决定|同意|从事|采用|支付给|建立|签订|按月发放|按月结算).{1,30}")


def _generic_grade(part, earned, refs, sources, sr):
    """通用规则不理解的新证据或分档交给评审核实，不把若干关键词当成自由裁量分。"""
    import score_engine
    positives = [e for e in refs if _asserted(e, sources)]
    terms = part.get("keywords") or []
    facts = [e for e in positives if _ACTION.search(_flat(e["quote"])) or (
            sources[e["block_id"]][0].get("table") and re.search(r"\d", re.sub(r"^R\d+:\s*", "", e["quote"])))]
    if not facts:
        return "引文仅有词语、标题、模板或否定/待定表述，未证明本项目具体安排"
    if sr and sr.get("earned") == earned and _aligned(facts, sr, sources):
        return ""
    # 对规则明确的关键词分档，允许使用新增的、独立可核的正面安排。用同一判据重算
    # *所引* 句，只接受有据且可复算的满分；不从仅送一段推断其它要素不存在或应折分。
    if ((part.get("kind") or "scope_kw") == "scope_kw" and part.get("scope", "full") == "full"
            and terms and earned == part["points"] and not part.get("penalty_keywords")
            and (not sr or sr.get("earned") == 0 or sr.get("status") == "partial" or sr.get("earned") == earned)):
        excerpted = [dict(block_id=e["block_id"], type="text", page_pdf=e["page"], text=e["quote"]) for e in facts]
        result = score_engine._eval_part({**part, "label":part.get("label") or part["id"]}, excerpted, {}, None, [], {})
        if result.get("status") == "pass" and result.get("earned") == earned:
            return ""
    return "所报分档未对应本子项已有的同档事实/原行，亦不能按配置从本次可核原句独立证成；不任意折分"


def _fund_or_route(part, refs, sources, blocks, vols, earned, cap):
    pid = part["id"]
    # 沿用首评对题名、项目、阶段、出具主体、成文、同函条款的约束。
    # 不把“原件/签章待核”的 OCR 或只读到县财政渠道的半份函件升格，不自造部分分档。
    proof_part = part if pid != "S13-4" else {**part, "id": "S11-2"}
    proof = payment_proof.score(proof_part, blocks, vols, {})
    if not proof or proof["status"] != "pass" or earned != cap:
        return "须核本项目有权机关对应的函件/批复本体及明示条款；部分要素和文字转录不自动定分"
    allowed = {e.get("block_id") for e in proof["evidence"]}
    if any(sources[e["block_id"]][0].get("block_id") not in allowed for e in refs):
        return "使用了本项目该份函件/决定以外的引用，不能从正文或另一份函借用条款"
    if pid == "S14-1":
        fields = [("准予简化手续的决定", payment_proof._SIMPLIFIED)]
    else:
        fields = [("资金渠道", payment_proof._CHANNEL), ("财政资金及时到位或到位时限", payment_proof._TIME)]
        if pid == "S14-2":
            fields.append(("地方配套金额", payment_proof._AMOUNT))
        if pid == "S13-4":
            fields.append(("不新增地方债务", re.compile(r"不新增(?:地方政府|地方|政府)?(?:隐性|隐形)?债务")))
    citations = [dict(sources[e["block_id"]][0], text=e["quote"]) for e in refs]
    missing = [name for name, rx in fields if not payment_proof._find(citations, rx)]
    return ("本子项引文须直接给出同函的" + "、".join(missing) + "；工资支付周期不是资金拨付。") if missing else ""


def _meaning(part, earned, refs, sources, *, qid, parts, blocks, vols, sr, reason, chapter_info, chapter):
    kind, pid, cap = part.get("kind"), part["id"], part["points"]
    terms = [x for x in (part.get("keywords") or []) if x]
    if sr and (sr.get("earned") is None or sr.get("status") in ("manual", "insufficient", "external")):
        return "该子项的原图、文书、口径或必要比对尚待核实；不能以模型分替代本机待核结论"
    if part.get("kind") == "manual":
        return "规则指定人工核实"
    if kind == "dept_stamp_check":
        # 现有确认只确认 OCR 文字；没有“签章效力已人工核验”的数据字段。
        if earned == 0 and _explicit_zero(refs, ["盖章", "签章"], sources) and any(
                re.search(r"摸底|劳动力|统计证明", e["quote"]) for e in refs):
            return ""
        return "正文调查自述、题名、落款或 OCR 不能证明部门实盖印章；应在本机核原图，不能给象征性部分分或把未送审记零"
    if kind == "scope_kw" and pid in ("S11-2", "S13-4", "S14-1", "S14-2"):
        return _fund_or_route(part, refs, sources, blocks, vols, earned, cap)
    # 严格章内条款检查原文切出的连续章，包括段中紧随的下一章。
    if kind == "chapter_exists":
        if earned > 0 and chapter_info and any(
                e["page"] == chapter_info.get("page") and sources[e["block_id"]][0].get("block_id") == chapter_info.get("block_id")
                and _flat(chapter_info["title"]) in _flat(e["quote"]) for e in refs):
            return "" if not sr or sr.get("earned") == earned else "章标题/正文完整度与已有原页核验不一致，请核本章而非套入他章节分数"
        if earned == 0 and _explicit_zero(refs, terms, sources):
            return ""
        return "须引用实际专章或专节标题；目录或他章的重复表述不证明本章存在"
    if (kind == "chapter_kw" or part.get("scope") == "chapter") and (
            not chapter or any(not _inside(e, chapter, sources) for e in refs)):
        return "本章小项须引用本章连续范围内的原句/原表；章外信息不能顶替"
    profile = part.get("evidence_profile")
    if profile == "payee":
        if earned == 0:
            return "" if _explicit_zero(refs, ["发放对象", "领取对象", "领取条件", "领取资格"], sources) else "仅有招工或支付方式不能证明原章确无对象规定，零分也须有据"
        if not any(chapter_scoring.payee_clause(e["quote"]) and any(chapter_scoring.payee_clause(c)
                   for c in _contexts(e, sources)) for e in refs):
            return "须引用发放专章中谁有资格领取报酬的条款，不能只引优先参与、岗位人数或支付路径"
        if sr and sr.get("earned") != earned:
            return "与已定位的对象条款/配置分档不一致，须逐项核原章"
        if earned < cap and not sr:
            return "缺少可支持该部分分档的依据"
        return ""
    if part.get("scope") == "tables" and any(not sources[e["block_id"]][0].get("table") for e in refs):
        return "表格判据必须直接引用相应原表；叙述段、题名不是已填写的原行"
    if kind in ("table_labor_machine", "table_labor_detail", "table_machine_sanity"):
        return _s6_proof(kind, earned, cap, refs, sources, sr, reason)
    if kind == "table_cross_check":
        pairs = {(b.get("block_id"), n) for b, n, _, _ in _table_rows(refs, sources)}
        groups = [c for c in sr.get("table_comparisons", []) if c.get("status") == sr.get("status")]
        def paired(c):
            ev = c.get("evidence") or []
            return len(ev) >= 2 and all((e.get("block_id"), e.get("row")) in pairs for e in ev)
        if earned != sr.get("earned") or not groups or not (
                any(map(paired, groups)) if sr.get("status") == "fail" else all(map(paired, groups))):
            return "需引用同项目同阶段的勾稽双方原行，与本机可核的金额、单位和备注相符"
        return ""
    if kind == "v3_consistency_link":
        approved = {e.get("block_id") for e in sr.get("evidence") or [] if e.get("block_id")}
        cited = {sources[e["block_id"]][0].get("block_id") for e in refs}
        if len(cited & approved) < 2 or earned != sr.get("earned"):
            return "须有本项目对应阶段批复与报告两侧核对依据，并与 V3 已核的相应字段相符"
        return ""
    if kind == "volume_kw" and part.get("scope") == "approval":
        import v3_depth
        approved = v3_depth.verified_approval_blocks(blocks, vols)
        if not approved or not all(_inside(e, approved, sources) for e in refs):
            return "须引用归属于本项目的对应批复正文；报告、模板或分卷题名不证明批复规定"
    if kind == "volume_kw" and part.get("scope") in ("yongdi", "huanping"):
        if not _permit_source(part, refs, sources, blocks, vols):
            return "须有本项目主管机关用地/环评原函的实质决定；分卷题名、报告转述或别项文书不能定分"
    elif kind == "volume_kw" and part.get("scope") == "qita":
        valid_pages = ve.pages_of(ve.volume_map(vols).get(part["scope"]))
        if not valid_pages or any(e["page"] not in valid_pages for e in refs):
            return "未能将原句定位到对应要件原卷，不接受正文或前后若干页的关键词代证"
    if earned == 0:
        if _explicit_zero(refs, terms, sources):
            return ""
        return "零分须有本子项明确不满足的原句或可复算的差错；“本包未见”不是已证实缺项"

    claims = [_flat(e["quote"]) for e in refs]
    if profile in chapter_scoring._RULES:
        checks = chapter_scoring._RULES[profile]
        positives = [_flat(e["quote"]) for e in refs if _asserted(e, sources)]
        hits = sum(any(rx.search(t) for t in positives) for _, rx in checks)
        if profile == "job_demand" and not hits:
            # 定向复用首评已按工种列、人数/工日列核过的具体表行，不拿任意数字算分。
            cited = {(b.get("block_id"), n) for b, n, _, _ in _table_rows(refs, sources)}
            aligned = sr.get("evidence") or []
            if aligned and earned == sr.get("earned") and all((e.get("block_id"), e.get("table_row")) in cited for e in aligned):
                return ""
        if not hits or earned == cap and hits != len(checks):
            return "本子项引文未直接证明" + ("全部" if earned == cap else "相应") + "章内业务要素（" + "、".join(name for name,_ in checks) + "）"
        # 此类判据的明示部分档为半分值（缺部分事实或配置条件）。不能因为只
        # 引了其中一个事实，就反过来推定章中没有其它安排或指定任意折扣。
        if earned < cap and (earned != cap / 2 or sr.get("earned") != earned or not _aligned(refs, sr, sources)):
            return "缺项的范围和部分分档需与本章已有核验及当前规则相符，不能任意折分"
        req = part.get("required_phrases") or []
        if earned == cap and req and not any(_flat(term) in t for term in req for t in positives):
            return "当前配置的附加必要表述未出现在本项的支持引文中"
        if profile == "org_model" and earned == cap and any("村民自建" in t for t in positives):
            if not all(any(any(k in t for k in terms) for t in positives)
                       for terms in (["班组"], ["组织架构图","组织结构图"], ["实施流程","实施步骤"])):
                return "村民自建需同时核对班组、组织架构及实施流程"
        return ""
    if kind == "resident_pop_check":
        if (not sr or sr.get("earned") != earned or
                not any(re.search(r"常住人口[^。；]{0,12}[\d一二三四五六七八九十百千万]+人", t)
                        and not re.search(r"供水|设计人口|受益人口|设计用水", t) for t in claims)):
            return "须有本项目村常住人口口径原数，工程设计人口/拟用工人数和他村数据不能顶替"
        cited = {sources[e["block_id"]][0].get("block_id") for e in refs}
        if not any(e.get("block_id") in cited and "常住人口" in e.get("quote","") for e in sr.get("evidence", [])):
            return "常住人口引文与已核的项目村原数来源不一致"
        if earned == cap and not all(any(re.search(rx, t) for t in claims) for rx in (r"劳动力[^。；]{0,12}[\d一二三四五六七八九十]+人", r"脱贫|监测|返乡|低收入|退役|毕业生")):
            return "满分须有乡镇、村劳动力及重点群体分类人数的证据"
        return ""
    if kind == "survey_ledger" and not any(
            re.search(r"(?:合作社|理事会)(?:现有|共有|由|成员共|成员有)\d+(?:人|名).{0,40}(?:承担|负责|组织)", t) for t in claims):
        return "人员台账只在本机核；模型可引非实名的合作社/理事会人数与职责原句，不能从题名给分"
    if kind == "v9_consistency_link" and sr.get("earned") != earned:
        return "承接方式须与本项目 V9 已核依据相互印证"
    required = part.get("required_phrases") or []
    if terms:
        hits = sum(any(_flat(term) in t for t in claims) for term in terms)
        threshold = min(len(terms), int(part.get("min_hits") or 1)) if earned == cap else 1
        if hits < threshold:
            return "本子项引文未覆盖其适用的取证要素，不能借其他子项的引用给分"
    if earned == cap and required and not any(_flat(term) in t for t in claims for term in required):
        return "本子项满分缺少已配置的必备表述"
    return _generic_grade(part, earned, refs, sources, sr)


def validate_sub_scores(raw_sub_scores, score_parts, *, qid, item, evidence, blocks, vols=None, coverage=None):
    """逐启用 ID 验证。sub_total 仅在全部有效时生成；known_score 仅为已证分小计。"""
    parts = [p for p in score_parts if p.get("enabled", True)]
    cap_sum = sum((Decimal(str(p["points"])) for p in parts if _number(p.get("points"))), Decimal(0))
    ids = [p.get("id") for p in parts]
    valid_config = (parts and all(isinstance(pid, str) and pid for pid in ids) and len(set(ids)) == len(ids)
                    and all(_number(p.get("points")) and p["points"] >= 0 for p in parts)
                    and cap_sum > 0 and _number(item.get("points")) and item["points"] > 0)
    if not valid_config:
        return dict(sub_scores=[], sub_total=None, known_score=None, issues=["启用评分细则缺失、重复或满分无效；请核规则配置"])
    issues = []
    grouped = defaultdict(list)
    if not isinstance(raw_sub_scores, list):
        issues.append("未按约定返回子项列表")
    else:
        for row in raw_sub_scores:
            if not isinstance(row, dict) or not isinstance(row.get("id"), str) or row["id"] not in ids:
                issues.append("存在未知、停用、缺少准确 ID 或格式错误的子项")
            else:
                grouped[row["id"]].append(row)
    sources = _source_map(evidence or "", blocks)
    coverage = coverage or {}
    private = set(coverage.get("survey_private_pages_not_sent") or []) | set(coverage.get("private_pages_not_sent") or [])
    if qid == "S3":
        private.update(survey_ai_scope.select(blocks, item.get("survey_scope"))[1])
    script = {s.get("id"):s for s in item.get("sub_results") or [] if isinstance(s, dict)}
    chap, body = (chapter_scoring.find_chapter(blocks, _aliases(qid, parts))
                  if any(p.get("kind") in ("chapter_kw", "chapter_exists") or p.get("scope") == "chapter" for p in parts)
                  else (None, []))
    validated = []
    for p in parts:
        pid, cap = p["id"], p["points"]
        entries = grouped[pid]
        result = dict(id=pid, label=p.get("label") or pid, max=cap, earned=None, status="manual",
                      validation_status="invalid", reason="", evidence=[])
        def fail(message, *, pending=False):
            result["reason"] = message
            result["validation_status"] = "pending" if pending else "invalid"
            issues.append(pid + "：" + message)
        if len(entries) != 1:
            fail("未返回此启用子项" if not entries else "同一启用 ID 有多个结果，全部不采分")
        else:
            row = entries[0]
            num, reason = row.get("earned"), row.get("reason")
            if "earned" not in row:
                fail("缺少 earned；未知须明确返回 null")
            elif "max" in row and (not _number(row["max"]) or row["max"] != cap):
                fail("所报子项满分与生效配置不一致")
            elif num is not None and (not _number(num) or not 0 <= num <= cap):
                fail("分值须是范围内的有限 JSON 数值，不能钳制、取整或用布尔值代替")
            elif not isinstance(reason, str) or not reason.strip() or _sensitive(reason):
                fail("须说明本子项的可核事实或待核原因，且不得含个人标识")
            else:
                refs, why = _citations(row.get("evidence"), sources, private) if num is not None or row.get("evidence") else ([], "")
                result["evidence"] = refs
                if why:
                    fail(why)
                elif num is None:
                    fail(reason.strip(), pending=True)
                else:
                    why = _meaning(p, num, refs, sources, qid=qid, parts=parts, blocks=blocks, vols=vols or {},
                                   sr=script.get(pid) or {}, reason=reason.strip(), chapter_info=chap, chapter=body)
                    if why:
                        fail(why, pending=True)
                    else:
                        result.update(earned=num, status="pass" if num == cap else "fail" if num == 0 else "partial",
                                      validation_status="supported", reason=reason.strip())
        validated.append(result)
    known = [Decimal(str(r["earned"])) for r in validated if r["earned"] is not None]
    subtotal = float(round(sum(known) * Decimal(str(item["points"])) / cap_sum, 2)) if known else None
    return dict(sub_scores=validated, known_score=subtotal, sub_total=subtotal if not issues else None,
                issues=list(dict.fromkeys(issues)))
