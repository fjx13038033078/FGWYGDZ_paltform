"""双文书核验的来源标注。无法唯一定位时保持空值，不以项目业主代替出具单位。"""
import re

import scan_precheck
import veto_evidence as ve


def describe(blocks, approval=False):
    names = set() if approval else ve.document_subjects(blocks)
    issuers = {b['issuer'] for b in blocks if b.get('issuer')}
    title_pages = set()
    if approval:
        for b in blocks:
            text = b.get('text') or ''
            if not (scan_precheck.classify(text) or ('',))[0] == 'approval':
                continue
            head = re.split(r'[：:。；]', scan_precheck.flat(text), 1)[0][:210]
            hit = scan_precheck.APPROVAL.search(head)
            if hit:
                names.add(hit[0][2:hit.start('subject') - hit.start()].strip('《》'))
                title_pages.add(b.get('page_pdf'))
    for b in blocks:
        if b.get('type') != 'text':
            continue
        if approval and b.get('page_pdf') in title_pages:
            hit = re.match(r'([^\d。；，：:《》]{2,32}?(?:审批(?:服务管理)?局|发展和改革局|'
                           r'发展和改革委员会|发改局|人民政府))(?:文件|关于|$)',
                           scan_precheck.flat(b.get('text')))
        elif not approval:
            hit = re.search(r'(?:^|\n)\s*(?:报告)?编制单位[：:]\s*([^\d。；\n：:]{2,45}'
                            r'(?:公司|研究院|设计院|中心))(?=\s|[。；]|$)', b.get('text') or '')
        else:
            continue
        if hit:
            issuers.add(hit[1].strip())
    return {'project': next(iter(names)) if len(names) == 1 else None,
            'issuer': next(iter(issuers)) if len(issuers) == 1 else None}
