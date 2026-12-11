"""一票否决汇总导出：复用本地Excel模板，无新增运行依赖或模型调用。"""
import copy
import datetime
import io
import math
import re
import unicodedata
import zipfile
from pathlib import Path
from urllib.parse import quote
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from review_exports import clean, STATUS
import veto_sections

NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
TEMPLATE = Path(__file__).with_name('templates') / 'veto_report.xlsx'
OPC_REL = 'http://schemas.openxmlformats.org/package/2006/relationships'
CONTENT_TYPES = 'http://schemas.openxmlformats.org/package/2006/content-types'
MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def item_status(item, verdict):
    rid = item['id']
    if rid in verdict.get('confirmed_veto_ids', []):
        return '人工确认否决'
    if item.get('status') == 'fail':
        return '初判不通过，待核验'
    if item.get('status') == 'pass' and rid in verdict.get('pending_ids', []):
        return '初判通过，待核验'
    return STATUS.get(item.get('status'), item.get('status') or '未确认')


def _page(evidence):
    value = str(evidence.get('page') or evidence.get('page_pdf') or '')
    return int(value) if value.isdecimal() and int(value) > 0 else None


def detail_records(item):
    report = item.get('report_item') or veto_sections.report_item(item)
    item_id = item.get('display_id', item['id'])
    rows = []
    requirement = clean(item.get('description'))
    if requirement:
        for offset in range(0,len(requirement),700):
            rows.append(dict(values=[item_id, '审查要求', '', requirement[offset:offset+700], '']))
    for check in report['rows']:
        pages = list(dict.fromkeys(page for ref in check['evidence'] if (page := _page(ref)) is not None))
        result = ' · '.join(filter(None, (check['status'], check['points'])))
        text = clean(check['text'])
        page = pages[0] if pages else None
        for offset in range(0,max(len(text),1),700):
            rows.append(dict(values=[item_id, check['label'] if not offset else check['label']+'（续）',
                                     result if not offset else '', text[offset:offset+700],
                                     f'p{page}' if page and not offset else ''],
                             page=page if not offset else None))
    if item['id'] == 'V7':
        for calc in item.get('calculation_evidence') or []:
            refs = calc.get('evidence') or []
            page = next((number for ref in refs if (number := _page(ref)) is not None), None)
            rows.append(dict(values=[item_id, calc.get('label') or calc.get('group') or '计算过程', '',
                                     calc.get('reason') or calc.get('expression') or calc.get('formula') or '',
                                     f'p{page}' if page else ''], page=page))
    for suggestion in report['suggestions']:
        rows.append(dict(values=[item_id, 'AI 下一步建议', '', suggestion, '']))
    if report['reason']:
        rows.append(dict(values=[item_id, '人工核验记录', '', report['reason'], '']))
    return rows


def _width(text):
    return sum(1.8 if unicodedata.east_asian_width(c) in ('W', 'F') else 1 for c in str(text))


def _height(values, widths):
    count = max(sum(max(1, math.ceil(_width(p) / max(6, width - 2))) for p in clean(value).split('\n')) for value, width in zip(values, widths))
    return max(30, count * 17 + 12)


def _cell(address, value, style):
    # All review text is stored as literal text, never as an executable formula.
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f'<c r="{address}" s="{style}" t="n"><v>{value}</v></c>'
    return f'<c r="{address}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{escape(clean(value))}</t></is></c>'


def _sheet(name, records, style, metadata, widths, links):
    rows = []
    size=len(widths);last_col=chr(65+size)
    def row(n, values, styles=None, height=None, attrs=''):
        values=list(values)+['']*max(0,size-len(values))
        styles = styles or [style['body']] * size
        if len(styles)<size:styles=list(styles)+[styles[-1]]*(size-len(styles))
        height = height or _height(values, widths)
        height = min(400,height)
        rows.append(f'<row r="{n}" ht="{height}" customHeight="1" {attrs}>' + ''.join(_cell(chr(66 + c) + str(n), v, styles[c]) for c, v in enumerate(values)) + '</row>')
    row(1, ['', '', '', '', ''], height=12)
    row(2, ['一票否决审查结论', '', '', '', ''], [style['title']] * 5, 30)
    row(3, [name, '', '', '', ''], height=22)
    row(4, ['', '', '', '', ''], height=8)
    row(5, [metadata['material'], '', '', '', ''], height=36)
    row(6, [metadata['conclusion'], '', '', '', ''], height=34)
    row(7, [metadata['stamp'], '', '', '', ''], height=34)
    row(8, ['', '', '', '', ''], height=8)
    headers = {
        '领导汇总':['序号','审查项','审查结论','满足','不满足／扣分','待核／提醒','AI 下一步建议'],
        '审查明细':['编号','核查点','结果与得分','核查依据','原文'],
        '复核意见对照':['编号','审查项','对照结果','脚本审核意见','AI 审核意见'],
    }
    row(9, headers[name], [style['header']]*size, 36)
    groups = []
    for n, rec in enumerate(records, 10):
        values = rec['values']
        styles = [style['header'] if rec.get('header') else style['group'] if rec.get('group') else style['stripe'] if n % 2 else style['body']] * size
        status = str(values[2])
        if '不通过' in status or '不满足' in status or status == '人工确认否决':
            styles[2] = style['fail']
        elif '待' in status or status in ('证据不足', '需外部核验'):
            styles[2] = style['pending']
        elif status == '通过' or status.startswith(('满足', '已取得／满足')):
            styles[2] = style['pass']
        if rec.get('location'):
            styles[1] = style['link']
        if rec.get('page') and metadata.get('base_url'):
            styles[4] = style['link']
        attrs = 'outlineLevel="1"' if rec.get('outline') else ''
        row(n, values, styles, height=10 if rec.get('spacer') else None, attrs=attrs)
        if rec.get('location'):
            links.append(f'<hyperlink ref="C{n}" location="{escape(rec["location"], {chr(34): "&quot;"})}" display="{escape(str(values[1]), {chr(34): "&quot;"})}"/>')
        if rec.get('page') and metadata.get('base_url'):
            target = metadata['base_url'] + '/api/source-pdf?doc=' + quote(metadata['doc']) + '#page=' + str(rec['page'])
            groups.append((f'F{n}', target))
    link_xml = list(links)
    relationships = []
    for n, (cell, url) in enumerate(groups, 1):
        link_xml.append(f'<hyperlink ref="{cell}" r:id="rId{n}"/>')
        relationships.append(f'<Relationship Id="rId{n}" Type="{REL}/hyperlink" Target="{escape(url, {chr(34): "&quot;"})}" TargetMode="External"/>')
    end = len(records) + 9
    xml = f'<worksheet xmlns="{NS}" xmlns:r="{REL}"><sheetPr><outlinePr summaryBelow="0"/><pageSetUpPr fitToPage="1"/></sheetPr><dimension ref="B2:{last_col}{end}"/><sheetViews><sheetView workbookViewId="0" showGridLines="0" showOutlineSymbols="1" zoomScale="100"><pane xSplit="3" ySplit="9" topLeftCell="D10" state="frozen" activePane="bottomRight"/></sheetView></sheetViews><sheetFormatPr defaultRowHeight="30" outlineLevelRow="1"/><cols><col min="1" max="1" width="2" customWidth="1"/>'
    xml += ''.join(f'<col min="{c}" max="{c}" width="{w}" customWidth="1"/>' for c, w in enumerate(widths, 2))
    xml += '</cols><sheetData>' + ''.join(rows) + '</sheetData><mergeCells count="5">'+''.join(f'<mergeCell ref="B{n}:{last_col}{n}"/>' for n in (2,3,5,6,7))+'</mergeCells>'
    if link_xml:
        xml += '<hyperlinks>' + ''.join(link_xml) + '</hyperlinks>'
    xml += '<printOptions horizontalCentered="1"/><pageMargins left="0.25" right="0.25" top="0.25" bottom="0.25" header="0.1" footer="0.1"/><pageSetup paperSize="'+('8' if size>5 else '9')+'" orientation="landscape" fitToWidth="1" fitToHeight="0"/><headerFooter><oddFooter>&amp;C第 &amp;P 页 / 共 &amp;N 页</oddFooter></headerFooter></worksheet>'
    rels = '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + ''.join(relationships) + '</Relationships>'
    return xml.encode('utf-8'), rels.encode('utf-8'), end


def render(data, base_url=''):
    data = copy.deepcopy(data)
    items = [i for i in data.get('items', []) if (i.get('cat') or i.get('category')) in ('否决', '打分')]
    if not any((i.get('cat') or i.get('category')) == '否决' for i in items):
        raise ValueError('尚无一票否决结果，不能导出空报告')
    verdict = data.get('veto_conclusion') or {}
    meta = data.get('meta') or {}
    material = meta.get('name') or meta.get('file_name') or data.get('material') or data.get('doc')
    version = data.get('rule_version') or next((i.get('rule_version') for i in items if i.get('rule_version')), '未记录')
    now = datetime.datetime.now().astimezone().strftime('%Y-%m-%d %H:%M')
    conclusion=verdict.get('conclusion') or verdict.get('text') or '尚未形成总体结论'
    progress=data.get('auto_veto_review') or {}
    if progress.get('scope') in ('veto','pre') and progress.get('status') in ('queued','running','partial','failed','interrupted'):
        conclusion+='｜评审 AI：'+('后台复核中' if progress['status'] in ('queued','running') else '复核未全部完成')
    scoring = [i for i in items if (i.get('cat') or i.get('category')) == '打分']
    if scoring:
        total = sum(i.get('points') or 0 for i in scoring)
        earned = sum(i.get('score') if i.get('score') is not None else (i.get('known_score') or 0) for i in scoring)
        pending = sum(i.get('pending_points') or 0 for i in scoring if i.get('score') is None)
        conclusion += f'｜评分{"暂计" if pending else "合计"} {earned:g}／{total:g} 分'
        if pending:
            conclusion += f'，另有 {pending:g} 分待定'
    metadata = dict(doc=data['doc'], material=material, conclusion=conclusion, stamp='生成：' + now + '  规则：' + str(version), base_url=base_url if re.fullmatch(r'https?://[A-Za-z0-9.\[\]:-]+', base_url) else '')
    summary_rows, detail_rows, opinion_rows = [], [], []
    for n, item in enumerate(items, 1):
        start = len(detail_rows) + 10
        report = item.get('report_item') or veto_sections.report_item(item)
        brief = report['brief']
        advisory = report['advisory']
        satisfied = brief['satisfied']
        failed = brief['failed']
        pending = [*brief['pending'],*advisory[:1]]
        comparison = report.get('comparison') or veto_sections.review_comparison(item)
        if comparison['state']=='disputed':
            pending.insert(0,comparison['label']+'。'+comparison.get('note',''))
        elif comparison['state']=='agree':
            pending.insert(0,'程序与 AI 复核结果一致。')
        advice = '\n'.join(veto_sections.without_pages(text) for text in report['suggestions'])
        opinion_rows.append(dict(values=[item.get('display_id',item['id']),item['title'],
                              comparison['label'],comparison['program'] or '—',comparison['ai'] or '—']))
        status = item_status(item, verdict)
        if (item.get('cat') or item.get('category')) == '打分':
            score, cap = item.get('score'), item.get('points') or 0
            status = f'{score:g}／{cap:g} 分' if score is not None else f'待定（满分 {cap:g}）'
        title = item['title'].strip()
        summary_rows.append(dict(values=[n, item.get('display_id',item['id']) + '\n' + title, status,
                                         '\n'.join(satisfied) or '—', '\n'.join(failed) or '—', '\n'.join(pending) or '—', advice or '—'], location=f"'审查明细'!B{start}"))
        records = detail_records(item)
        detail_rows.append(dict(values=[item.get('display_id',item['id']), item['title'], status, '分项核查与原文', ''], group=True))
        detail_rows.append(dict(values=['编号','核查点','结果与得分','核查依据','原文'], header=True))
        detail_rows.extend(dict(rec, outline=True) for rec in records)
        detail_rows.append(dict(values=['','','','',''], spacer=True))
    with zipfile.ZipFile(TEMPLATE) as z:
        parts = {n: z.read(n) for n in z.namelist()}
    def styles(sheet):
        root = ET.fromstring(parts[f'xl/worksheets/sheet{sheet}.xml'])
        cells = {c.get('r'): c.get('s', '0') for c in root.findall('.//{' + NS + '}c')}
        return {name: cells[cell] for name, cell in [('title', 'B2'), ('header', 'B9'), ('body', 'B10'), ('stripe', 'B11'), ('group', 'B12'), ('fail', 'D13'), ('pending', 'D14'), ('pass', 'D15'), ('link', 'B16')]}
    last_rows = []
    sheets=[('领导汇总', summary_rows, [7, 22, 20, 49, 49, 49, 40]),
            ('审查明细', detail_rows, [10,23,20,74,18]),
            ('复核意见对照', opinion_rows,[10,24,30,64,64])]
    for n, (name, rows, widths) in enumerate(sheets, 1):
        xml, rels, end = _sheet(name, rows, styles(1 if n==1 else 2), metadata, widths, [])
        parts[f'xl/worksheets/sheet{n}.xml'] = xml
        parts[f'xl/worksheets/_rels/sheet{n}.xml.rels'] = rels
        last_rows.append(end)
    wb = ET.fromstring(parts['xl/workbook.xml'])
    ET.SubElement(wb.find('{'+NS+'}sheets'),'{'+NS+'}sheet',
                  {'name':'复核意见对照','sheetId':'3','{'+REL+'}id':'rIdReviewOpinions'})
    relation_path='xl/_rels/workbook.xml.rels'
    relations=ET.fromstring(parts[relation_path])
    ET.SubElement(relations,'{'+OPC_REL+'}Relationship',
                  {'Id':'rIdReviewOpinions','Type':REL+'/worksheet','Target':'worksheets/sheet3.xml'})
    parts[relation_path]=ET.tostring(relations,encoding='utf-8',xml_declaration=True)
    content_path='[Content_Types].xml'
    content=ET.fromstring(parts[content_path])
    ET.SubElement(content,'{'+CONTENT_TYPES+'}Override',
                  {'PartName':'/xl/worksheets/sheet3.xml','ContentType':'application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml'})
    parts[content_path]=ET.tostring(content,encoding='utf-8',xml_declaration=True)
    for element in list(wb):
        if element.tag in ('{' + NS + '}definedNames', '{' + NS + '}calcPr'):
            wb.remove(element)
    names = ET.SubElement(wb, '{' + NS + '}definedNames')
    for n, (sheet, end) in enumerate(zip((sheet[0] for sheet in sheets), last_rows)):
        ET.SubElement(names, '{' + NS + '}definedName', name='_xlnm.Print_Area', localSheetId=str(n)).text = f"'{sheet}'!$B$2:${'H' if n==0 else 'F'}${end}"
        ET.SubElement(names, '{' + NS + '}definedName', name='_xlnm.Print_Titles', localSheetId=str(n)).text = f"'{sheet}'!$9:$9"
    ET.SubElement(wb, '{' + NS + '}calcPr', calcMode='autoNoTable', iterate='1', iterateCount='100', iterateDelta='0.001')
    parts['xl/workbook.xml'] = ET.tostring(wb, encoding='utf-8', xml_declaration=True)
    # Include the relationships parts even for a sheet with internal links only.
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, content in parts.items():
            z.writestr(name, content)
    return stream.getvalue()
