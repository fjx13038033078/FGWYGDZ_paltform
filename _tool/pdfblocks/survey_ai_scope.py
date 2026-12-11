"""S3 的送审边界。资料登记可在本机核查；模型不需要实名名册、身份证、电话或银行卡。"""
import re


_IDENTIFIER = re.compile(r"(?<!\d)(?:\d{17}[\dXx]|\d{15}|1[3-9]\d{9}|\d{16,19})(?!\d)")
_PERSON_FIELDS = re.compile(r"姓\s*名|身份证|证件号|手机(?:号|号码)|联系电话|联系方式|银行(?:卡号|账号)|家庭住址")
_REGISTER = re.compile(r"(?:人员|群众|劳动力|务工|人群|农民工)[^。；]{0,15}(?:花名册|实名制清单|人员明细表)")


def scan_private_pages(scan):
    """全卷 OCR 仅在本机标出限制页。其它条款无需、也不得借此获得全卷 OCR 原文。"""
    private=set()
    for p in (scan or {}).get('pages') or []:
        pg=p.get('page')
        if type(pg) is not int or pg < 1:continue
        text=p.get('text') or ''
        for t in p.get('tables') or []:
            text+='\n'+str(t.get('title') or '')+'\n'+'|'.join(map(str,t.get('header') or []))
            text+='\n'+'\n'.join('|'.join(str(c or '') for c in row) for row in t.get('cells') or [])
        if _PERSON_FIELDS.search(text) or _REGISTER.search(text) or _IDENTIFIER.search(re.sub(r'[ \t]+','',text)):
            private.add(pg)
    return private


def select(blocks, scope, *, withhold_unconfirmed=True, private=()):
    form_pages = set((scope or {}).get("form_pages") or [])
    withheld_pages, tables = set(private) | form_pages, {}
    for b in blocks:
        bid, pg = b.get("block_id"), b.get("page_pdf")
        if not bid or not pg:
            continue
        table = b.get("table") or {}
        if table:
            tables[bid] = b
        headers = "|".join(map(str,table.get("header") or []))
        raw = b.get("text") or ""
        if table:
            raw += "\n" + "\n".join(" | ".join(str(c or "") for c in row) for row in table.get("cells") or [])
        if (_PERSON_FIELDS.search(headers + raw) or _IDENTIFIER.search(re.sub(r"[ \t]+","",raw))
                or _REGISTER.search(str(table.get("title") or "")) or pg in form_pages
                or (withhold_unconfirmed and (b.get("review_candidate") or b.get("evidence_status") == "ocr_pending"
                    or (b.get("ocr_provenance") or {}).get("confirmed") is False))):
            withheld_pages.add(pg)
    # 续表常无表头，回溯/跟进有解析链接的整条同表链；同页正文也可能是名册的重复文字层。
    neighbours = {}
    for b in tables.values():
        pg=b['page_pdf']
        for key in ("continued_from","continued_to"):
            other = b["table"].get(key)
            if other in tables:
                p2=tables[other]['page_pdf']
                neighbours.setdefault(pg,set()).add(p2)
                neighbours.setdefault(p2,set()).add(pg)
    queue = list(withheld_pages)
    while queue:
        for pg in neighbours.get(queue.pop(), ()):
            if pg not in withheld_pages:
                withheld_pages.add(pg)
                queue.append(pg)
    return [b for b in blocks if b.get("page_pdf") not in withheld_pages], sorted(withheld_pages)


def coverage(cov, scope, withheld, check_stamp):
    info = scope or {}
    forms = list(info.get("form_pages") or [])
    unconfirmed = list(info.get("unconfirmed_form_pages") or [])
    unread = list(info.get("unread_pages") or [])
    def page_hint(pages):
        return "（" + "、".join("p"+str(p) for p in pages[:6]) + ("等页）" if len(pages)>6 else "）") if pages else ""
    gaps = list(cov["source_gaps"])
    if check_stamp:
        if forms:
            gaps.append("摸底证明仅有题名/署名线索" + page_hint(forms) + "，原页及签章未送审，请人工核原图")
        elif unread:
            gaps.append("部分扫描页未识别" + page_hint(unread) + "，部门摸底证明尚待人工核验")
        else:
            gaps.append("本次未定位可核验签章的部门摸底证明，请核对附件原图")
    if withheld:
        gaps.append("为保护个人信息，人员名册或含私密字段的页及关联原页" + page_hint(withheld) + "未送审，请在本机核对")
    cov.update(source_gaps=gaps, survey_form_pages=forms, survey_unconfirmed_not_sent=unconfirmed,
               survey_private_pages_not_sent=withheld, survey_unread_pages=unread)
    if gaps or withheld:
        cov["all_source_content_sent"] = False
