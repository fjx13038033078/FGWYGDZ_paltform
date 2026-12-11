"""S3 证据口径：人口底数、用工计划、工程设计参数和部门附件分别核对。"""
import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path
from collections import defaultdict

import v5_depth
import v5_policy
import veto_evidence as ve


def _flat(text):
    return re.sub(r"\s+", "", str(text or ""))


def _usable(b):
    if b.get("type") == "text":
        return ve.document_text(b)
    return (b.get("type") == "table" and not ve.policy(b) and not b.get("review_candidate")
            and b.get("evidence_status") != "ocr_pending" and not (b.get("ocr_provenance") or {}).get("automatic_catalog_only")
            and (b.get("ocr_provenance") or {}).get("confirmed") is not False)


_DEPT = r"(?:农业农村|人力资源(?:和?社会保障)?|人社|民政|应急(?:管理)?|统计|退役军人事务|乡村振兴)"
_ISSUER = re.compile(r"^(?:(?:确认|填报|出具|审核|盖章|提供)(?:单位|部门)[：:])?"
                     r"[\u4e00-\u9fff]{0,20}" + _DEPT + r"(?:局|部门|中心)(?:[（(]?(?:盖章|公章)[)）]?)?$")
_FORM = re.compile(r"(?:劳动力|人员|人群|群众|就业|务工|群体)[^。；：:，,]{0,22}?(?:摸底(?:调查)?|调查|统计|基础数据|信息)(?:登记)?(?:表|截图|证明)|"
                   r"(?:人口|劳动力|重点群体|就业|务工)[^。；：:，,]{0,22}?情况(?:说明|证明)")
_CITATION = re.compile(r"正文|编制依据|[《》]|[.．…]{2,}|根据|通过|(?:已|拟|应|须|尚未)(?:提供|出具|盖章)|见下表|详见|参见")


def attachment_snapshot(blocks, scan, excluded=()):
    """可公开的页码和内容指纹，不把 OCR 全文、人员表或个人标识带进结果/远端。"""
    pages = defaultdict(list)
    mentions = []
    skip = set(excluded)
    scan_pages = {p["page"]: p for p in (scan or {}).get("pages") or [] if isinstance(p.get("page"), int) and p["page"] not in skip}
    for b in blocks:
        if not _usable(b) or not isinstance(b.get("page_pdf"), int) or b["page_pdf"] in skip:
            continue
        text = ve.text(b) if b.get("type") == "text" else (b.get("table") or {}).get("title") or ""
        for line in text.splitlines():
            pages[b.get("page_pdf")].append((_flat(line), b))
        compact = _flat(text)
        if len(mentions) < 2 and re.search(_DEPT, compact) and re.search(r"摸底|部门联合|调查有劳动能力|失业登记平台", compact):
            m = re.search(r"摸底|部门联合|调查有劳动能力|失业登记平台", compact)
            mentions.append(ve.ref(b, compact[max(0, m.start()-45):m.end()+25]))

    for pg, p in scan_pages.items():
        if p.get("status") == "OCR已提取" and not p.get("confirmed"):
            lines = (p.get("text") or "").splitlines()
            pages[pg].extend((_flat(line), {"page_pdf": pg, "block_id": f"p{pg:04d}-preocr",
                                             "evidence_status": "ocr_pending"}) for line in lines)
    project_names = ve.project_names(blocks)
    villages = {m[1] for name in project_names
                for m in re.finditer(r'(?:乡|镇)([\u4e00-\u9fff]{1,10}村)',name)}
    pending, digests = [], []
    for pg, lines in pages.items():
        title = next(((s, b) for s, b in lines if len(s) <= 90 and _FORM.search(s) and not _CITATION.search(s)
                      and not re.search(r"[，,。；;]|应当|缺少|是否|包括", s)), None)
        issuer = next(((s, b) for s, b in lines if _ISSUER.fullmatch(s)), None)
        if title and issuer:
            e = ve.ref(title[1], title[0])
            if any(b.get("evidence_status") == "ocr_pending" for _, b in (title, issuer)):
                e.update(evidence_status="ocr_pending", material="部门摸底佐证", page=pg,
                         ocr_provenance={"engine": scan_pages[pg].get("engine") or "本地OCR", "confirmed": False})
            e["issuing_department"] = issuer[0]
            page_text = ''.join(value for value,_ in lines)
            e["project_village_found"] = bool(villages and any(village in page_text for village in villages))
            e["statistical_data_found"] = bool(re.search(r'\d+人|(?:人数|劳动力|常住人口)[^。；]{0,15}\d{1,6}',page_text))
            e["validity_pending"] = True
            pending.append(e)
            # 即使标题、签章线索未变，页内数据或转录状态变动也要废止旧 AI 与人工依据签名。
            p = scan_pages.get(pg) or {}
            raw = (p.get("text") or "") + "\n" + "\n".join(s for s,_ in lines)
            digests.append((pg, bool(p.get("confirmed")), hashlib.sha256(raw.encode()).hexdigest()))
    scan_only = {b.get("page_pdf") for b in blocks if any(str(f).startswith("scan") for f in b.get("flags") or [])}
    unread = {pg for pg in scan_only if (scan_pages.get(pg) or {}).get("status") not in
              ("OCR已提取", "空白页", "数字文本已解析，表格完整性未确认")}
    unread.update(pg for pg, p in scan_pages.items() if p.get("status") == "OCR失败")
    unread.update(pg for pg, p in scan_pages.items() if pg in scan_only and p.get("status") == "OCR已提取" and not _flat(p.get("text")))
    pgs = sorted(p for p in unread if isinstance(p, int) and p not in skip)
    stamp = hashlib.sha256(json.dumps([sorted(digests), pgs], ensure_ascii=False).encode()).hexdigest()[:24]
    scope = {"form_pages": sorted({e["page"] for e in pending}),
             "unconfirmed_form_pages": sorted({e["page"] for e in pending if e.get("evidence_status") == "ocr_pending"}),
             "unread_pages": pgs, "stamp": stamp}
    return scope, pending, mentions


@lru_cache(maxsize=128)
def _seal_region(source, source_stat, page):
    import fitz
    from approval_ocr import stamp_candidate
    with fitz.open(source) as pdf:
        if 1<=page<=len(pdf):
            return stamp_candidate(pdf[page-1],top=0)
    return None


def stamp(blocks, scan, out, *, folder=None, points=0):
    scope, pending, mentions = attachment_snapshot(blocks, scan)
    if pending:
        source = Path(folder)/'source.pdf' if folder else None
        if source and source.is_file():
            stat = source.stat()
            for ref in pending[:6]:
                try:
                    seal = _seal_region(str(source),(stat.st_mtime_ns,stat.st_size),ref['page'])
                except (OSError,RuntimeError,ValueError):
                    seal = None
                if seal:
                    ref['seal_candidate'] = seal
        marked = [ref for ref in pending if ref.get('seal_candidate')]
        names = '、'.join(dict.fromkeys(ref['issuing_department'] for ref in pending))
        detail = ('原图检测到红色印章候选（'+'、'.join(f"p{ref['page']}" for ref in marked)+'）。'
                  if marked else '原图尚未定位到可确认的章印。')
        matched = [ref for ref in marked if ref['project_village_found'] and ref['statistical_data_found']]
        result = out(points/2 if matched else 0,'partial' if matched else 'manual',
                     f'已定位摸底材料题名和出具部门（{names}）。'+detail+'结合项目村、统计时点和部门章名核验。',
                     marked or pending,True)
        result.update(survey_scope=scope,provisional_score=True,
                      survey_attachment_leads=[{'page':ref['page'],'department':ref['issuing_department'],
                                                'has_seal_candidate':bool(ref.get('seal_candidate'))} for ref in pending[:6]])
        if not matched:
            result['earned']=None
        return result
    unread = scope["unread_pages"]
    if unread:
        refs = [dict(page=p, quote="此扫描页未完成识别，须查看原图。") for p in unread[:3]]
        return {**out(0, "manual", "还有扫描页未覆盖，未定位盖章依据；不能判为项目未附文件，须核原图。", refs + mentions, True),
                "earned": None, "survey_scope": scope}
    result = out(0, "fail", ("正文记载了部门调查或数据平台，但自述不是盖章附件。" if mentions else "")
                 + "当前可核文字未定位到题名与部门落款齐备的摸底材料；本子项不据此给分，原件可人工补核。", mentions, True)
    return {**result, "survey_scope": scope}


_COUNT = r"(?:共计|共|有|为|数量|总数|人数|约|达|计|[：:])*" + v5_depth.NUMBER + r"人(?!次)"
_LABOR = re.compile(r"(?:劳动力(?:人口|资源|总人数|总量|总数)?|有劳动能力人口)" + _COUNT)
_GROUP = re.compile(r"(脱贫(?:人口|户)|防(?:止返|返)贫(?:致贫)?监测对象|监测(?:对象|户)|返乡农民工|"
                    r"(?:农村)?低收入(?:人口|群众)|未就业退役军人|退役军人|(?:家庭经济困难)?高校毕业生)"
                    r"(?:[：:为共计]|\d+户[、，,]?)*" + v5_depth.NUMBER + r"人(?!次)")
_DESIGN = re.compile(r"(?:设计|服务|受益|供水|饮水|用水|灌溉|排水|预测)人口|设计用水|设计年限|饮水范围|供水范围|m[³3]/d", re.I)
_NON_STOCK = re.compile(r"拟(?:用工|吸纳|带动)|计划(?:吸纳|带动|务工|培训)|预计(?:吸纳|带动)|可吸纳|"
                        r"(?:吸纳|带动)(?:当地|项目村|重点群体|农村|群众|劳动力)|有(?:就业|务工)?意(?:向|愿)|务工意(?:向|愿)|务工计划|培训人数|例如|假设|尚未(?:明确|核实)")


def _locations(blocks):
    # V5 的地点字段可跨行；去掉地址末尾的括注（如“包括……自然庄”），不拿邻村/受益村猜建设地点。
    slim = []
    for b in blocks:
        if b.get("type") != "text" or not _usable(b):
            continue
        t = b.get("text") or ""
        if not re.search(r"建设地点|项目所在地|项目涉及|涉及\s*\d+\s*个(?:行政)?村", t):
            continue
        slim.append(dict(b, text=re.sub(r"(村)\s*[（(](?:包括|含)[^()（）]{1,50}[)）]", r"\1", t)))
    base = v5_policy.review(slim, [])
    return ({s["village"] for s in base["sites"]}, {s["town"] for s in base["sites"] if s["town"]},
            base["declared_village_counts"])


def _subject(before, villages, towns, heading):
    clause = re.split(r"[；;。]", before)[-1]
    lead = clause[-140:]
    # 只有明确对象可从前面短句向后继承，另一主体出现时从此处切换。
    labels = sorted(villages | towns | {"本项目村", "项目村", "本村", "该村", "全村", "项目所在乡镇", "本乡", "本镇", "全乡", "全镇", "全县"},
                    key=len, reverse=True)
    # “甲村作为乙乡辖区内村庄”中的乙乡修饰甲村，不是数值的主语。
    lead = re.sub(r"(村)(?:作为|隶属(?:于)?|位于)[^，,；;。]{1,24}?[乡镇](?:辖区内村庄|所辖行政村|辖区|境内)?", r"\1", lead)
    tokens = list(re.finditer("|".join(map(re.escape, labels)), lead))
    unknown = list(re.finditer(r"(?:^|[，,：:])([\u4e00-\u9fff]{1,18}?(?:村|乡|镇))"
                               r"(?=现有|共有|户籍|常住|劳动力|有|为|[，,：:]|$)", lead))
    if unknown and (not tokens or unknown[-1].end() > tokens[-1].end()):
        return None, None
    if tokens:
        token = tokens[-1][0]
        if token in towns:
            return "town", token
        if token in ("全乡", "全镇", "本乡", "本镇", "项目所在乡镇"):
            return ("town", next(iter(towns))) if len(towns) == 1 else (("town", "项目所在乡镇") if not towns and token == "项目所在乡镇" else (None, None))
        if token == "全县":
            return None, None
        if token in villages:
            return "village", token
        if not villages and token in ("本项目村", "项目村"):
            return "village", "项目村"
    name = v5_depth._village_before(before, len(before), villages, heading)
    return ("village", name) if name else (None, None)


def _population_facts(blocks):
    villages, towns, declared = _locations(blocks)
    data = defaultdict(lambda: defaultdict(lambda: defaultdict(dict)))
    excluded = []
    where, heading = None, None
    for b in blocks:
        if not _usable(b):
            continue
        if b.get("type") == "table":
            table = b.get("table") or {}
            header = [_flat(h) for h in table.get("header") or []]
            loc = next((i for i,h in enumerate(header) if h in ("村名","行政村","乡镇","项目村","乡镇名称")), None)
            if loc is None or _DESIGN.search(_flat(table.get("title"))):
                continue
            for row_no, row in enumerate(table.get("cells") or [], 1):
                if len(row) != len(header):
                    continue
                name = _flat(row[loc])
                tier = "village" if name in villages else "town" if name in towns else None
                if not tier:
                    continue
                for h, cell in zip(header,row):
                    label = re.sub(r"[（(]人[)）]$", "", h)
                    if not (label in ("劳动力总数", "劳动力人数", "常住人口") or _GROUP.fullmatch(label+"0人")):
                        continue
                    m = re.fullmatch(v5_depth.NUMBER + r"(人?)", _flat(cell))
                    if not m or not m[2] and h == label:
                        continue
                    key = "劳动力" if label.startswith("劳动力") else label
                    data[tier,name][key][v5_depth._int(m[1])] = dict(ve.ref(b, f"{name} | {h}：{cell}"), table_row=row_no)
            continue
        raw = _flat(b.get("text"))
        group = b.get("page_pdf"), tuple(b.get("chapter_path") or [])
        if group != where:
            heading = None
        where = group
        h = v5_depth._profile_heading(raw, villages)
        if h is not None or b.get("role") == "heading":
            heading = h
        for sentence in re.split(r"[；;。]", raw):
            if _DESIGN.search(sentence) or _DESIGN.search(" ".join(b.get("chapter_path") or [])):
                if v5_depth.RESIDENT.search(sentence) or "常住人口" in sentence:
                    at = sentence.find("常住人口")
                    excluded.append(ve.ref(b, sentence[max(0, at-25):at+40]))
                continue
            # 计划要招多少人，不是村里原有多少人。相邻的镇情/村情片段不因此作废。
            non_stock = _NON_STOCK.search(sentence)
            if non_stock:
                sentence = sentence[:non_stock.start()]
            for rx, key in ((v5_depth.RESIDENT, "常住人口"), (_LABOR, "劳动力"), (_GROUP, "重点群体")):
                for m in rx.finditer(sentence):
                    before = sentence[:m.start()]
                    if key == "劳动力" and re.search(r"(?:闲置|剩余|弱|半|吸纳|外出|带动|意向|有就业意愿的)$", before):
                        continue
                    if key == "重点群体" and re.search(r"(?:吸纳|带动|计划|安排|拟用)$", before):
                        continue
                    tier, name = _subject(before, villages, towns, heading)
                    if not tier:
                        continue
                    if key == "常住人口" and tier == "town":  # 不是项目村人口分母
                        continue
                    label = m[1] if key == "重点群体" else key
                    val = v5_depth._int(m[2] if key == "重点群体" else m[1])
                    data[tier,name][label][val] = ve.ref(b, sentence[max(0, m.start()-35):m.end()+6])
    return villages, towns, declared, data, excluded


def project_labor(blocks):
    villages, _, declared, data, _ = _population_facts(blocks)
    if not villages or declared and set(declared)!={len(villages)}:
        return None,[]
    pools = [data['village',name].get('劳动力',{}) for name in sorted(villages)]
    if any(len(values)!=1 for values in pools):
        return None,[]
    return sum(next(iter(values)) for values in pools),[next(iter(values.values())) for values in pools]


def population(blocks, part, out):
    villages, towns, declared, data, excluded = _population_facts(blocks)
    summaries, ev, gaps, conflicts, conflict_refs = [], [], [], [], []
    for tier, targets in (("village", villages or {"项目村"}), ("town", towns or {"项目所在乡镇"})):
        for name in sorted(targets):
            facts = data[tier,name]
            for key in ((["常住人口"] if tier == "village" else []) + ["劳动力", "重点群体"]):
                labels = ([key] if key in facts else []) if key != "重点群体" else [
                    k for k in facts if k not in ("劳动力", "常住人口")]
                if not labels or key == "重点群体" and len(labels) < 2:
                    gaps.append(name + key + ("分类人数" if key == "重点群体" else "总数"))
                for label in labels:
                    values = facts[label]
                    origins = "、".join(f"p{pg}" for pg in dict.fromkeys(e.get("page") for e in values.values()) if pg)
                    summaries.append(name + label + "/".join(str(n) for n in sorted(values)) + f"人（{origins}）")
                    ev.extend(values.values())
                    if len(values) > 1:
                        conflicts.append(name + label)
                        conflict_refs.extend(values.values())
    if len(declared) > 1 or declared and declared[0] != len(villages):
        gaps.append("项目涉及村清单与各村数据的覆盖关系")
    pts = float(part["points"])
    if conflicts:
        # 同一村同一指标的值不唯一时，不选择“看起来更合适”的版本。
        return {**out(0, "manual", "同一范围的" + "、".join(conflicts) + "有多个记载，需核时点与单位：" + "；".join(summaries[:10]) + "。", conflict_refs + [e for e in ev if e not in conflict_refs], True), "earned": None}
    reason = ("已定位：" + "；".join(summaries[:10]) + "。" if summaries else "") + (
        "仍需核对：" + "、".join(gaps[:8]) + "。" if gaps else "两级劳动力规模及分类人数齐备。")
    if excluded:
        reason += f"p{excluded[0]['page']} 的常住人口属于工程设计参数，不作劳动力摸底底数。"
    has_denominator = any(facts.get("常住人口") for (tier, _), facts in data.items() if tier == "village")
    ratio = (0 if not has_denominator else .5 if gaps else 1)
    return out(pts * ratio, "fail" if not ratio else "partial" if gaps else "pass", reason, ev + excluded[:1], bool(gaps))


def survey_organization(blocks, part, out):
    villages, _, _ = _locations(blocks)
    for b in blocks:
        if b.get("type") != "text" or not _usable(b):
            continue
        for clause in re.split(r"[。；;\n]", _flat(ve.text(b))):
            match = re.search(
                r"(?P<subject>[\u4e00-\u9fff]{0,35}(?:劳务合作社|经济合作社|项目理事会))"
                r"(?P<practice>[^，、]{0,13}(?:共有|现有|成员|承担|负责|组织实施|由.{1,25}(?:选举|产生|组建))[^，]{0,45})",
                clause,
            )
            if not match or re.search(r"附件清单|应当|可以|鼓励|拟成立|拟组建", clause):
                continue
            subject = match["subject"]
            if not (any(v in subject for v in villages)
                    or re.search(r"本(?:项目(?:村)?|村)", subject)
                    or subject.endswith("项目理事会") and re.search(r"村民|村代表|本项目", match["practice"])):
                continue
            if re.search(r"未成立|未组建|尚未|暂无", clause):
                continue
            return out(part["points"], "pass", f"已定位项目村组织情况：{match[0]}。", [ve.ref(b, match[0])])
    return out(0, "fail", "未定位本项目村合作社或理事会的人员、成立过程或实际职责。", [])
