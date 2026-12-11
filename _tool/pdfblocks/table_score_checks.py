"""首评表格证据：在已识别的表里核对原始行；不把表名或异常提示本身当成分数。"""
from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal

import table_review as tr
import veto_evidence as ve


def _cell(row, col):
    return str(row[col] if row[col] is not None else '').strip() if col is not None and col < len(row) else ''


def _paths(raw, previous):
    """仅沿原PDF标识的表头合并范围传递列义，不能拿邻列单位猜本列。"""
    cells = raw['cells']
    width = max(map(len, cells), default=0)
    parts = [[] for _ in range(width)]
    start = 0
    for i, row in enumerate(cells[:8]):
        if any(tr.numeric(cell) is not None for cell in row):
            break
        if any(re.fullmatch(r'[一二三四五六七八九十]+[、.．]?', str(c or '').strip()) for c in row):
            break
        start += 1
        for j in range(width):
            label = _cell(row, j)
            if not label:
                for span in raw.get('merge_spans', []):
                    if (span['row_start'] <= i <= span['row_end']
                            and span['col_start'] <= j <= span['col_end']):
                        label = _cell(cells[span['row_start']], span['col_start'])
                        break
            if label and label not in parts[j]:
                parts[j].append(label)
    if start == 0 and previous and len(previous) == width:
        return previous, 0
    return [' / '.join(labels) for labels in parts], start


_FIELDS = {
    'name': r'^(?:工程或费用(?:名称|项目)?|工程及费用(?:名称)?|分项工程名称|工程名称|工序名称|分项名称|项目名称|工程项目|名称)$',
    'job': r'^(?:工种|工种名称|岗位|务工岗位|岗位名称)$',
    'serial': r'^(?:序号|编号|分项编号)$',
    'note': r'^(?:备注|说明|口径说明)$',
    'cost': r'总价|合价|金额|总造价|分项造价|估算造价|概算造价|合计费用|概算投资|估算投资|工程投资|投资额',
    'wage': r'劳务报酬|报酬金额|工资总额',
    'labor': r'人工费',
    'machine': r'机械(?:使用)?费',
}


def _col(paths, key):
    candidates = []
    for j, path in enumerate(paths):
        label = tr.compact(path)
        if not re.search(_FIELDS[key], label):
            continue
        if key in ('cost', 'wage', 'labor', 'machine'):
            if re.search('比例|占比|单价|标准|费率|工日|%|％|元[/／](?:人|天|工|台|方)', label):
                continue
            if key == 'cost' and re.search('劳务|报酬|人工费|机械费|材料费', label):
                continue
        candidates.append(j)
    if len(candidates) > 1 and key in ('cost', 'wage'):
        candidates = [j for j in candidates if re.search(r'(?:/|^)(?:合计|总计)(?:[(（].*?[)）])?$', tr.compact(paths[j]))]
    return candidates[0] if len(candidates) == 1 else None


def _amount(header, raw):
    """货币单位必须明示；不接受比例、混合数字、与列单位冲突的行值。"""
    h = tr.compact(header)
    if any(re.search(r'元[/／]|每(?:人|台|m|㎡|工日)', tr.compact(label), re.I) for label in header.split(' / ')):
        return None
    units = set(re.findall(r'亿元|万元|千元|元', h))
    val = tr.compact(raw).replace(',', '').replace('，', '')
    m = re.fullmatch(r'([+-]?\d+(?:\.\d+)?)(万元|元)?', val)
    if not m:
        return None
    if m[2]:
        units.add(m[2])
    if units not in ({'元'}, {'万元'}):
        return None
    return Decimal(m[1]) * (10000 if units == {'万元'} else 1)


def _rows(blocks, report, volumes, roles):
    by_id = {b.get('block_id'): b for b in blocks if b.get('type') == 'table' and not ve.policy(b)}
    vols = ve.volume_map(volumes)
    stages = {label: ve.pages_of(vols.get(key)) for key, label in [('ky_text', '可研'), ('cs_design', '初设')]}
    layouts = {}
    records = []
    for t in report.get('tables', []):
        bid, role = t['id'], t.get('standard_id')
        b = by_id.get(bid)
        if role not in roles or t.get('placeholder') or not b or not isinstance(b.get('page_pdf'), int) or b['page_pdf'] < 1:
            continue
        raw = b.get('table') or {}
        if not raw.get('cells'):
            continue
        previous = layouts.get(t.get('continued_from'))
        if previous and previous[2] != role:
            previous = None
        paths, start = _paths(raw, previous[0] if previous else None)
        root = previous[1] if previous else bid
        layouts[bid] = paths, root, role
        columns = {key: _col(paths, key) for key in _FIELDS}
        if columns['name'] is None:
            continue
        money_keys = ('cost', 'wage', 'labor', 'machine')
        cells = raw['cells']
        spans = raw.get('merge_spans', [])
        page = b.get('page_pdf')
        stage_set = {label for label, pages in stages.items() if page in pages}
        if b.get('stage'):
            label = {'ky': '可研', 'feasibility': '可研', 'cs': '初设', 'design': '初设'}.get(b['stage'], b['stage'])
            stage_set.add(label)
        for term, label in [('可研', '可研'), ('可行性研究', '可研'), ('初设', '初设'), ('初步设计', '初设'), ('施工图', '施工图'), ('结算', '结算')]:
            if term in t.get('title', ''):
                stage_set.add(label)
        stage = next(iter(stage_set)) if len(stage_set) == 1 else ''
        origin = b.get('ocr_provenance') or {}
        ocr_pending = b.get('evidence_status') == 'ocr_pending' or (bool(origin) or b.get('ocr')) and not (
            origin.get('confirmed') is True or origin.get('confirmation_reason'))
        by_row = {r['row']: r for r in t.get('rows', [])}
        for i, cells_row in enumerate(cells[start:], start):
            item = by_row.get(i + 1) or {}
            if item.get('placeholder'):
                continue
            merged = {key: (s['row_start'], s['row_end']) for s in spans if s['row_start'] <= i <= s['row_end']
                      and s['row_start'] != s['row_end'] for key, col in columns.items()
                      if col is not None and s['col_start'] <= col <= s['col_end']}
            anchor = merged.get('name', (i, i))[0]
            name = tr.compact(_cell(cells[anchor], columns['name']))
            seq = tr.compact(_cell(cells_row, columns['serial'])).rstrip('、.．')
            # 只取明确总计/合计，不把建筑安装工程费、工程小计或一个分组的费用当成项目总报酬。
            total = any(re.fullmatch(r'(?:全项目|项目|劳务报酬|人工费用?|报酬金额)?(?:总计|合计)', s) for s in (name, seq))
            if (not name and not total or name == '名称' or len(name) > 100 or '小计' in name or
                    tr.numeric(name) is not None or (not total and re.search(r'总计|合计', name))):
                continue
            name = '项目报酬合计' if total else name
            note = tr.safe_text(_cell(cells_row, columns['note']))
            footnotes = '；'.join(ref.get('quote', '') for ref in t.get('footnotes', []))
            r = {'name': name, 'root': root, 'role': role, 'title': t['title'], 'columns': columns, 'paths': paths,
                 'page': page, 'block_id': bid, 'row': i + 1, 'quote': tr.safe_text(' | '.join(str(c or '') for c in cells_row)),
                 'doc': b.get('doc_id'), 'project': (t.get('project_context') or {}).get('project_name'),
                 'stage': stage, 'serial': seq, 'is_total': total,
                 'parent': bool((item.get('hierarchy') or {}).get('has_children')),
                 'job': _cell(cells_row, columns['job']), 'anchor': (bid, anchor), 'merged': merged,
                 'ocr_pending': ocr_pending, 'note': note, 'footnotes': footnotes, 'raw': {}, 'yuan': {}}
            for k in money_keys:
                j = columns[k]
                r['raw'][k] = _cell(cells_row, j)
                r['yuan'][k] = _amount(paths[j], r['raw'][k]) if j is not None else None
            records.append(r)
    # 首列可能是解析产生的空白列；只按有表头的序号列识别父子关系，含明确续表。
    seen = defaultdict(dict)
    sections = {}
    for r in records:
        seq = r['serial'].replace('．', '.')
        if re.fullmatch(r'[一二三四五六七八九十]+', seq):
            seen[r['root']].clear()
            sections[r['root']] = r['name']
        if re.fullmatch(r'\d+(?:\.\d+)*', seq):
            ancestors = seen[r['root']]
            parent = ancestors.get(seq.rpartition('.')[0])
            if parent:
                parent['parent'] = True
                r['parent_scope'] = (*parent.get('parent_scope', ()), parent['name'])
            elif '.' in seq:
                r['unresolved_parent'] = True
            elif r['root'] in sections:
                r['parent_scope'] = (sections[r['root']],)
            for key in [key for key in ancestors if key.startswith(seq + '.')]:
                del ancestors[key]   # 下一组重复使用1/1.1时，不能串到上一组子行
            ancestors[seq] = r
    return records


def _ref(r, field):
    col = r['columns'][field]
    header = r['paths'][col] if col is not None else '金额列/单位未明确'
    ref = {'page': r['page'], 'block_id': r['block_id'], 'row': r['row'], 'table_title': r['title'],
           'field': header, 'value_yuan': float(r['yuan'][field]) if r['yuan'][field] is not None else None,
           'quote': f"{r['title']}｜第{r['row']}行 {r['name']}｜{header}：{r['raw'][field] or '空白'}；原行：{r['quote']}"}
    if r['note'] or r['footnotes']:
        ref['quote'] += '；备注/表注：' + '；'.join(filter(None, [r['note'], r['footnotes']]))
    if r['ocr_pending']:
        ref['evidence_status'] = 'ocr_pending'
    return ref


def _wan(yuan):
    return format((yuan / Decimal(10000)).normalize(), 'f')


_COST_UMBRELLAS={'工程费用','建安费','建安费用','建安工程费','建筑安装工程费','建筑安装工程费用','工程建设费'}
_SCOPE_NOTE=re.compile(r'包含|包括|不含|含税|未含|另计|不计|并入|计入|扣除|折算|调整|以.+为准|仅限|暂列|分摊|口径|结算|一期|二期|三期')
_NON_WAGE_BUDGET=re.compile(r'^(?:工程建设其他费(?:用)?|其他费用|预备费|基本预备费|价差预备费|设备购置费|建设工程监理费|工程监理费|监理费|勘察费|设计费|勘察设计费|招标代理(?:服务)?费|建设单位管理费|前期工作费)$')


def _cross_pair(a, b, left_rows, right_rows, field, tolerance):
    # a/b 均为同名分项；T3只合并同一名称合并单元格内各自独立的岗位报酬，不合计父子或跨表。
    def in_group(r):
        return r['anchor'] == a['anchor'] and r['job'] and 'wage' not in r['merged']
    jobs = [r for r in left_rows if in_group(r)] if a['role'] == 'T3' else []
    total_rows=[r for r in left_rows if r['job'] in ('小计','合计','总计')] if a['role']=='T3' else []
    if len(total_rows)==1 and all(r['anchor']==total_rows[0]['anchor'] for r in left_rows):
        chosen=total_rows
        unique_left=True
        a=chosen[0]
    elif len(jobs) > 1 and len({r['job'] for r in jobs}) == len(jobs):
        chosen = jobs
        unique_left=len(left_rows)==len(chosen)
    else:
        chosen = [a]
        unique_left=len(left_rows)==1
    ay = sum((r['yuan'][field] for r in chosen), Decimal(0)) if all(r['yuan'][field] is not None for r in chosen) else None
    by = b['yuan'][field]
    delta = abs(ay - by) if ay is not None and by is not None else None
    why = []
    if not unique_left or len(right_rows) != 1:
        why.append('同名分项有多个来源/版本，不能强配或累加')
    def scope(row):
        return tuple(name for name in row.get('parent_scope',()) if name not in _COST_UMBRELLAS)
    if (any(r['parent'] or r.get('unresolved_parent') for r in chosen + [b])
            or scope(a)!=scope(b)):
        why.append('父行、子项或所属分组范围待核')
    stage_marks = {mark for r in (a, b) if r['columns'][field] is not None
                   for mark in re.findall(r'可研|初设|施工图|一期|二期|三期|送审|审定|结算',
                                          r['paths'][r['columns'][field]])}
    if not a['stage'] or a['stage'] != b['stage'] or (stage_marks and any(
            r['columns'][field] is None or any(mark not in r['paths'][r['columns'][field]] for mark in stage_marks)
            for r in (a, b))):
        why.append('阶段不明或不同')
    if a['doc'] != b['doc'] or a['project'] != b['project']:
        why.append('项目归属待核')
    if any(r['ocr_pending'] or field in r['merged'] for r in chosen + [b]):
        why.append('OCR未确认或合并金额为组值')
    if any(_SCOPE_NOTE.search(r['note']+' '+r['footnotes']) for r in chosen + [b]):
        why.append('须核行备注或表注的适用范围')
    if delta is None:
        why.append('金额/币种单位缺失或不唯一，未计算差额')
    metric = '分项造价' if field == 'cost' else '劳务报酬'
    label_b=b['paths'][b['columns'][field]] if b['columns'][field] is not None else ''
    label_a=a['paths'][a['columns'][field]] if a['columns'][field] is not None else ''
    msg = f"{a['name']}·{metric}：p{b['page']}第{b['row']}行"
    if by is not None:
        msg += f" {_wan(by)}万元"
    msg += f"，p{a['page']}第{a['row']}行" + (f"起{len(chosen)}个岗位" if len(chosen) > 1 else '')
    if ay is not None:
        msg += f" {_wan(ay)}万元"
    if delta is not None:
        msg += f"，相差{_wan(delta)}万元（容差{_wan(tolerance)}万元）"
    if label_b and label_a:
        msg += f"。取列「{label_b}」与「{label_a}」"
    optional_blank=(len(chosen)==1 and len(left_rows)==len(right_rows)==1 and
                    all(r['columns'][field] is not None and not r['ocr_pending'] and
                        (tr.blank_cell(r['raw'][field]) or r['yuan'][field] is not None) for r in (a,b)) and
                    any(tr.blank_cell(r['raw'][field]) for r in (a,b)))
    status = 'skipped' if optional_blank else 'manual' if why else 'fail' if delta > tolerance else 'pass'
    return {'name': a['name'], 'metric': metric, 'status': status, 'left_yuan': float(by) if by is not None else None,
            'right_yuan': float(ay) if ay is not None else None, 'difference_yuan': float(delta) if delta is not None else None,
            'stage': a['stage'] if a['stage']==b['stage'] else '', 'tolerance_yuan': float(tolerance),
            'reason': msg + '；' + ('；'.join(why) if why else '同阶段同口径，已逐行复算') + '。',
            'evidence': [_ref(b, field)] + [_ref(r, field) for r in chosen]}


def cross_check(blocks, report, volumes):
    if not report or report.get('scoring_checks', {}).get('cross_wage') is False:
        return 'manual', '未取得启用勾稽的表格复核报告，不能按表名认定一致。', [], {}
    tol = Decimal(str(report.get('scoring_thresholds', {}).get('cross_table_tolerance_yuan', 10000)))
    part_tol = Decimal(str(report.get('scoring_thresholds', {}).get('cross_item_tolerance_yuan',100)))
    groups = defaultdict(lambda: defaultdict(list))
    for r in _rows(blocks, report, volumes, {'T1', 'T3', 'T4'}):
        groups[r['name']][r['role']].append(r)
    checks = []
    gaps = []
    covered = set()
    skipped = 0
    for name, roles in groups.items():
        for role, field in [('T1', 'cost'), ('T3', 'wage')]:
            if name == '项目报酬合计' and field != 'wage':
                continue
            budgets = [r for r in roles['T4'] if not tr.blank_cell(r['raw'][field])]
            if not budgets and roles[role]:
                budgets = [r for r in roles['T4'] if r['columns'][field] is None or not r['parent']]
            primary = [r for r in budgets if r['columns']['wage'] is not None]
            # T4优先项目投资及报酬汇总表；同名的概算分册是旁证，不能拿它替换申报表。
            budgets = primary or budgets
            other = [r for r in roles[role] if r['raw'][field] or r['columns'][field] is None
                     or (role == 'T3' and r['job'])]
            if not budgets or not other:
                present = budgets or other
                known = next((r for r in present if not r['parent'] and not _BUDGET_CATEGORY.fullmatch(name)), None)
                if known:
                    missing = role if budgets else 'T4'
                    target = {'T1': 'T1主要工程量表', 'T3': 'T3用工报酬表', 'T4': 'T4投资概算表'}[missing]
                    metric = '分项造价' if field == 'cost' else '劳务报酬'
                    gaps.append({'name': name, 'metric': metric, 'missing_table': missing, 'evidence': [_ref(known, field)],
                                 'reason': f"“{name}”的{metric}已定位p{known['page']}第{known['row']}行；"
                                           f'还需在{target}核对同口径分项。'})
                continue
            versions = defaultdict(lambda: ([], []))
            for side, rows in enumerate((other, budgets)):
                for row in rows:
                    versions[row['doc'],row['project'],row['stage']][side].append(row)
            if any(left and right for left,right in versions.values()):
                candidates = versions.values()
            else:
                # 两侧只有不同阶段的记载时，保留两处出处并说明阶段差异。
                candidates = [(other,budgets)]
            for left,right in candidates:
                if not left or not right:
                    if _BUDGET_CATEGORY.fullmatch(name):
                        continue
                    row = (left or right)[0]
                    missing = 'T4' if left else role
                    metric = '分项造价' if field == 'cost' else '劳务报酬'
                    gaps.append(dict(name=name,metric=metric,missing_table=missing,evidence=[_ref(row,field)],
                        reason=f'“{name}”在p{row["page"]}第{row["row"]}行有{metric}，同项目同阶段的{missing}对应行未定位。'))
                    continue
                # 同阶段还有重复来源时，仍保留口径说明。
                result = _cross_pair(left[0],right[0],left,right,field,tol if name=='项目报酬合计' else part_tol)
                if result['status']=='skipped':
                    skipped+=1
                    continue
                checks.append(result)
                if result['status'] == 'pass' and name != '项目报酬合计':
                    covered.add(role)
    # 旧表核验器有时从单个大类当“合计”或按配置默认单位换算。
    # 没有直接对应的两条项目合计行时，不略去既有异常，也不把它当成已证实的扣分。
    for calc in report.get('calculations', []):
        if calc.get('formula') != 'T3劳务报酬合计−T4劳务报酬合计' or calc.get('status') != '不一致':
            continue
        if any(c['name'] == '项目报酬合计' for c in checks):
            continue
        refs = [dict(s, block_id=s['table_id'], quote=f"报酬合计候选值（换算{ s.get('value_yuan') }元，原列单位待核）；原行：{s.get('quote', '')}")
                for s in calc.get('sources', [])
                if s.get('table_id') and s.get('row') and s.get('page')]
        if len(refs) != 2:
            continue
        diff = abs(calc['difference_yuan'])
        checks.append({'name': '项目报酬合计', 'metric': '合计线索', 'status': 'manual',
                       'difference_yuan': diff, 'evidence': refs,
                       'reason': f"p{refs[0]['page']}与p{refs[1]['page']}报酬汇总候选值相差{_wan(Decimal(str(diff)))}万元；"
                                 '须先核对是否均为全项目报酬合计及原始列单位。'})
    def priority(c):
        return (c['status'] != 'fail', not (c['difference_yuan'] is not None and c['difference_yuan'] > tol),
                c['status'] == 'pass', c['evidence'][0]['page'], c['evidence'][0]['row'])
    checks.sort(key=priority)
    missing_checks={'T1','T3'}-covered
    required_gaps=[g for g in gaps if ('T1' if g['metric']=='分项造价' else 'T3') in missing_checks]
    e = checks[0]['evidence'][:5] if checks else required_gaps[0]['evidence'] if required_gaps else []
    extra = {'table_comparisons': checks, 'table_unmatched': required_gaps, 'table_coverage': {'pairs': len(checks), 'unmatched': len(required_gaps), 'skipped_blank': skipped,
             'tolerance_yuan': float(part_tol), 'total_wage_tolerance_yuan':float(tol)}}
    if checks and checks[0]['status'] == 'fail':
        return 'fail', checks[0]['reason'] + '该一致性子项不满足。', e, extra
    if not checks or missing_checks or any(c['status'] == 'manual' for c in checks):
        prefix = checks[0]['reason'] if checks else '未取得两侧同名分项及金额列。'
        if required_gaps and (not checks or checks[0]['status'] == 'pass'):
            prefix += required_gaps[0]['reason']
            if checks and len(e) < 5:
                e = [*e, *required_gaps[0]['evidence']][:5]
        if missing_checks:
            missing_labels='、'.join(label for kind,label in [('T1','分项造价'),('T3','劳务报酬')] if kind in missing_checks)
            prefix += f'本评分点仍缺可确认的{missing_labels}对照。'
        return 'manual', prefix, e, extra
    return 'pass', f'已对{len(checks)}组分项的工程造价和劳务报酬分别核算，均在容差内。'+(f'{skipped}组同名分项有空值，未计入比较。' if skipped else ''), e, extra


_DOMINANT = re.compile(r'^(?:机械(?:开挖|挖|回填|填|碾压|摊铺|拆除|运输|装运|铺筑|平整|整形|施工)|(?:挖掘机|压路机|推土机|装载机|翻斗车)(?:开挖|挖|碾压|推|铲装|装|运))')
_MANUAL_WORK = re.compile(r'^人工(?:开挖|挖|填|回填|清|砌|拌|搬|装|运|整|修|夯|铺|浇|养护|凿|勾|抹|平)')
_BUDGET_CATEGORY = re.compile(r'^(?:工程费用|建安(?:工程)?费(?:用)?|工程建设其他费(?:用)?|其他费用|预备费|设备购置费|项目总投资|总投资)$')


def work_quantity(report, volumes=None):
    """只读取有名称和实填数值的工程量/人材机行。"""
    manual, mechanical, complete, incomplete = [], [], [], []
    vols = ve.volume_map(volumes)
    phases = [(key,ve.pages_of(vols.get(key))) for key in ('ky_text','cs_design')]
    for t in (report or {}).get('tables', []):
        if t.get('standard_id') not in ('T1','T2') or t.get('placeholder'):
            continue
        if (t.get('ocr_provenance') or {}).get('confirmed') is False:
            continue
        for row in t.get('rows',[]):
            if row.get('total') or row.get('placeholder') or (row.get('hierarchy') or {}).get('has_children'):
                continue
            v = row['values']
            name = tr.compact(v.get('name'))
            if not name:
                continue
            qty,price,amount,labor,machine = [tr.numeric(v.get(k)) for k in ('quantity','price','amount','labor','machine')]
            stages = [name for name,pages in phases if t['page'] in pages]
            ref = dict(page=t['page'],block_id=t['id'],row=row['row'],quote=tr.safe_text(row['raw']),
                       quantity_scope=stages[0] if len(stages)==1 else t.get('continued_from') or t['id'])
            if (_MANUAL_WORK.search(name) and qty is not None and qty>0) or (labor is not None and labor>0):
                manual.append(ref)
            if (_DOMINANT.search(name) and qty is not None and qty>0) or (machine is not None and machine>0):
                mechanical.append(ref)
            if _MANUAL_WORK.search(name):
                required = v.get('unit') and all(x is not None and x>0 for x in (qty,price,amount))
                merged = set(row.get('merge_references',{})) & {'quantity','price','amount'}
                (complete if required and not merged else incomplete).append(ref)
    return manual,mechanical,complete,incomplete


def budget_structure(blocks, report, volumes):
    rows = _rows(blocks, report or {}, volumes, {'T4'})
    # 同一张概算及其被确认的续表作一组，避免用别册合计补本表。
    groups = defaultdict(list)
    for row in rows:
        if not row['ocr_pending']:
            groups[row['root']].append(row)
    results = []
    for group in groups.values():
        details = [r for r in group if not r['parent'] and not r['is_total'] and not _BUDGET_CATEGORY.fullmatch(r['name'])
                   and (r['yuan']['cost'] is not None or r['yuan']['wage'] is not None)]
        eligible = [r for r in details if not tr.blank_cell(r['raw']['wage']) or
                    not any(_NON_WAGE_BUDGET.fullmatch(name) for name in (r['name'],*r.get('parent_scope',())))]
        wage_rows = [r for r in eligible if r['columns']['wage'] is not None and 'wage' not in r['merged']]
        filled = [r for r in wage_rows if r['yuan']['wage'] is not None]
        ordered = [r for r in group if (r['is_total'] or re.fullmatch(r'(?:项目)?总投资',r['name']))
                   and r['yuan']['wage'] is not None and 'wage' not in r['merged']]
        totals = {r['yuan']['wage'] for r in ordered}
        raw_labor = sum((r['yuan']['wage'] for r in filled),Decimal(0))
        # 此处比较人工报酬列而不是工程造价列；明确0为已填值。
        agrees = bool(eligible and len(filled)==len(eligible) and len(totals)==1 and
                      abs(raw_labor-next(iter(totals)))<=Decimal(str((report or {}).get('scoring_thresholds',{}).get('amount_tolerance_yuan',1))))
        results.append(dict(details=details,wage_eligible=eligible,filled=filled,totals=ordered,agrees=agrees,computed=raw_labor,
                            witness=next((r for r in group if r['columns']['wage'] is not None),group[0])))
    return results


def machine_sanity(blocks, report):
    if not report or report.get('scoring_checks', {}).get('machine_cost') is False:
        return 'manual', '未取得机械费用专项复核结果，比例不能定分。', []
    threshold = Decimal(str(report.get('scoring_thresholds', {}).get('labor_cost_ratio_percent', 100)))
    hints = [f for f in report.get('findings', []) if f['code'] in ('MACHINE_COST', 'LABOR_GE_COST', 'WAGE_GT_COST')]
    pending, checked = [], []
    for r in _rows(blocks, report, {}, {'T1', 'T2', 'T4'}):
        if r['is_total'] or r['parent'] or not _DOMINANT.search(r['name']) or re.search(r'配合|辅助|混合|兼用|人工', r['name']):
            continue
        labor, cost, machine = (r['yuan'][k] for k in ('labor', 'cost', 'machine'))
        ref = _ref(r, 'cost')
        if (r['ocr_pending'] or r['note'] or r['footnotes'] or set(r['merged']) & {'cost', 'labor', 'machine'}
                or labor is None or cost is None or cost <= 0 or labor < 0):
            pending.append(ref)
            continue
        ratio = labor / cost * 100
        ref['quote'] += f"；人工费{_wan(labor)}万元÷分项造价{_wan(cost)}万元={ratio:.2f}%"
        if ratio >= threshold:
            return 'fail', f"p{r['page']}第{r['row']}行“{r['name']}”：人工费{_wan(labor)}万元、总造价{_wan(cost)}万元，比例{ratio:.2f}%达到配置阈值{threshold}%；仅认定该行数值异常，不据此认定造假。", [ref]
        if machine is None or machine <= 0:
            pending.append(ref)
        else:
            checked.append(ref)
    if hints or pending or not checked:
        for f in hints:
            if f.get('page') and f.get('row') and f.get('table_id'):
                ref = {'page': f['page'], 'block_id': f['table_id'], 'row': f['row'], 'quote': f"{f['message']}；原行：{f.get('quote', '')}"}
                if not any(e['block_id'] == ref['block_id'] and e['row'] == ref['row'] for e in pending):
                    pending.append(ref)
        reason = ('机械主导分项的机械费、人工费和同项造价未能完整对应，本轮没有足够数据核算费用比例。'
                  if hints or pending else '未定位列有费用构成的机械主导分项。')
        if pending:
            reason += f'原行示例 p{pending[0]["page"]} 第{pending[0]["row"]}行。'
        return 'manual', (f'有{len(hints)}条费用提示。' if hints else '') + reason, pending[:5]
    return 'pass', f'已复算{len(checked)}个明确机械工序的人工费与同项造价之比，并核有机械费；未达配置异常阈值。', checked[:5]


def _unit_estimate_labor(blocks, report, volumes):
    raw = {b['block_id']: b.get('table',{}) for b in blocks if b.get('type')=='table' and not ve.policy(b)}
    groups = defaultdict(dict)
    invalid = set()
    for t in (report or {}).get('tables',[]):
        scope = (t.get('review_scope') or {}).get('id')
        stage = {'ky_text':'可研','cs_design':'初设'}.get(scope)
        if not stage or t.get('standard_id')!='T6' or not re.search(r'单位工程概算表|单位工程预算表',t['title']):
            continue
        group = t.get('logical_table_id') or t['id']
        headers = t.get('header') or []
        columns = [i for i,h in enumerate(headers) if re.search(r'人工市场价|人工费',tr.compact(h))
                   and not re.search(r'单价|比例|工日',h)]
        origin = t.get('ocr_provenance') or {}
        if origin and not (origin.get('confirmed') or origin.get('confirmation_reason')):
            continue
        if len(columns)!=1:
            continue
        col = columns[0]
        cells = raw.get(t['id'],{}).get('cells',[])
        for index, row in enumerate(cells,1):
            if not any(tr.compact(cell)=='总计' for cell in row) or col>=len(row):
                continue
            amount = _amount(headers[col],str(row[col] or ''))
            if amount is None or amount<0:
                invalid.add((stage,group))
                continue
            totals = groups[stage].setdefault(group,{})
            totals[amount] = dict(page=t['page'],block_id=t['id'],table_row=index,
                                  quote=tr.safe_text(' | '.join(str(cell or '') for cell in row)),
                                  field=headers[col],value_yuan=float(amount))
    return {stage:[next(iter(values.items())) for root,values in group.items()]
            for stage,group in groups.items()
            if all(len(values)==1 and (stage,root) not in invalid for root,values in group.items())}

def project_labor_ratio(blocks, report, volumes):
    """Only compare project totals with the same accounting stage and explicit units."""
    rows = _rows(blocks, report or {}, volumes, {'T1','T3','T4'})
    stages = defaultdict(lambda: {'labor':{},'wage':{}})
    for row in rows:
        if not row['stage'] or not row['is_total'] or row['ocr_pending'] or row['job'] or row['parent']:
            continue
        for field in ('labor','wage'):
            amount = row['yuan'][field]
            if amount is not None and amount >= 0 and field not in row['merged']:
                stages[row['stage']][field].setdefault(amount,row)
    units = _unit_estimate_labor(blocks,report,volumes)
    notes, evidence = [], []
    for stage, fields in stages.items():
        unit_totals = units.get(stage,[]) if not fields['labor'] else []
        if unit_totals:
            fields['labor'][sum((value for value,_ in unit_totals),Decimal(0))] = None
        gaps = [label+('未定位' if not fields[key] else '存在多个口径') for key,label in
                [('labor','人工费用总计'),('wage','劳务报酬总额')] if len(fields[key])!=1]
        if gaps:
            notes.append(f"{stage}：{'、'.join(gaps)}，无法计算。")
            continue
        labor, wage = (next(iter(fields[k])) for k in ('labor','wage'))
        if wage <= 0:
            notes.append(f"{stage}：劳务报酬总额为0，无法计算。")
            continue
        basis = f'（{len(unit_totals)}张单位工程概算表的人工费总计行）' if unit_totals else ''
        notes.append(f"{stage}：人工费用总计{labor/10000:g}万元{basis} ÷ 劳务报酬总额{wage/10000:g}万元 × 100% = {labor/wage*100:.2f}%。")
        if unit_totals:
            notes.append('人工费用取自已定位单位工程概算的人工费或人工市场价列。')
            evidence.extend(ref for _,ref in unit_totals[:4])
        for key, value in [('labor',labor),('wage',wage)]:
            row = fields[key][value]
            if row:
                evidence.append({**_ref(row,key),'quote':row['quote']})
    return ('\n'.join(notes) or '未定位同一阶段、单位明确的人工费用总计和劳务报酬总额。',evidence)
