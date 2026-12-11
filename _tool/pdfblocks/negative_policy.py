"""2026年5月附件1参数核查与附件2参考价；来源随规则配置保存。"""
import re
from decimal import Decimal
import rule_config
import veto_evidence as ve


def flat(value):
    return re.sub(r'\s+', '', str(value or ''))


def records(blocks):
    """逐原行取证，表头只提供列含义，不独立当作建设内容。"""
    for b in blocks:
        if ve.policy(b) or b.get('role') == 'drawing' or b.get('evidence_status') == 'ocr_pending':
            continue
        if b.get('type') == 'table':
            rows = (b.get('table') or {}).get('cells') or []
            header = []
            for i, row in enumerate(rows):
                text = ' | '.join(str(c or '') for c in row)
                if not re.search(r'\d', text) or re.search(r'序号|工程名称|项目名称', text):
                    if i < 6:
                        header = row
                    continue
                yield b, text, row, header, i + 1
        else:
            for clause in re.split(r'[。；;\n]', ve.text(b)):
                if clause.strip():
                    yield b, clause, [], [], None


def _measure(text, subject, dimension, header=(), row=()):
    # 米制与毫米、厘米均按原单位换算。无单位及长度列不推定为宽度/口径。
    unit = r'(毫米|厘米|mm|cm|米|m)(?![A-Za-z²³23])'
    rx = subject + r'[^。；|]{0,18}?' + dimension + r'(?:为|[：:=])?(\d+(?:\.\d+)?)' + unit
    m = re.search(rx, flat(text), re.I)
    if m:
        return float(m[1]) * {'毫米': .001, 'mm': .001, '厘米': .01, 'cm': .01, '米': 1, 'm': 1}[m[2].lower()]
    if subject == r'(?:管涵|涵管|圆管涵)':
        m = re.search(r'(?:DN|[ΦφØ])\s*(\d+(?:\.\d+)?)', text, re.I)
        if m:
            return float(m[1]) / 1000
    for j, h in enumerate(header):
        h = flat(h)
        if j >= len(row) or not re.search(dimension, h):
            continue
        if not re.search(subject, flat(text)) and not re.search(subject, h):
            continue
        um = re.search(r'[（(](毫米|厘米|mm|cm|米|m)[）)]', h, re.I)
        value = flat(row[j])
        if um and re.fullmatch(r'\d+(?:\.\d+)?', value):
            return float(value) * {'毫米': .001, 'mm': .001, '厘米': .01, 'cm': .01, '米': 1, 'm': 1}[um[1].lower()]
    import dimension_notation
    key='宽' if re.search('宽',dimension) else '深' if re.search('深',dimension) else '高' if re.search('高',dimension) else None
    if key:
        samples=[flat(text)]+[flat(text)+'；'+flat(h)+'='+str(row[j] or '') for j,h in enumerate(header) if j<len(row) and re.search('[×xX＊*]',str(h))]
        found={c['values'][key] for sample in samples for c in dimension_notation.parse(sample,subject) if key in c['values']}
        if len(found)==1:return next(iter(found))
    return None


def dimensions(blocks):
    cfg = rule_config.rule('V6').get('attachment_conditions') or {}
    specs = [
        ('桥梁宽度', r'(?:桥梁|小桥|桥涵)', r'(?:桥宽|宽度|净宽)', cfg.get('bridge_width_gt_m', 4), False),
        ('道路宽度', r'(?:道路|水泥硬化路|路面|公路)', r'(?:路宽|宽度)', cfg.get('road_width_gt_m', 6.5), False),
        ('护坡高度', r'护坡', r'(?:高度|高)', cfg.get('slope_height_gt_m', 6), False),
        ('管涵口径', r'(?:管涵|涵管|圆管涵)', r'(?:管径|直径|口径|公称直径)', cfg.get('pipe_diameter_gt_mm', 600) / 1000, False),
    ]
    out = []
    for b, text, row, header, index in records(blocks):
        s = flat(text)
        if re.search(r'不得|严禁|不建设|不采用|负面清单|参考模板|示例', s):
            continue
        if not row and not re.search(r'本项目|拟建|新建|改建|建设内容|工程方案', ' '.join(b.get('chapter_path') or []) + s):
            continue
        for title, subject, dimension, cap, inclusive in specs:
            value = _measure(text, subject, dimension, header, row)
            if value is None or not (re.search(subject, s) or any(re.search(subject, flat(h)) for h in header)):
                continue
            exceeded = value > cap
            out.append(dict(title=title, value_m=value, limit_m=cap, exceeded=exceeded,
                            reason=f'{title}={value:g}米，附件1条件为>{cap:g}米；' + ('超出，须核专项说明及资金用途' if exceeded else '未超出'),
                            evidence=dict(ve.ref(b, text), row=index)))
        if re.search('沟渠|排水沟',s):
            width = _measure(text, '(?:沟渠|排水沟)', '(?:开挖宽度|宽度|宽)', header, row)
            depth = _measure(text, '(?:沟渠|排水沟)', '(?:开挖深度|深度|深)', header, row)
            if width is not None and depth is not None:
                capw, capd = cfg.get('ditch_width_gte_m', 1), cfg.get('ditch_depth_gte_m', 1)
                exceeded = width >= capw and depth >= capd
                out.append(dict(title='沟渠宽深', width_m=width, depth_m=depth, exceeded=exceeded,
                                reason=f'沟渠宽={width:g}米、深={depth:g}米，须同时达到宽≥{capw:g}米且深≥{capd:g}米；' + ('命中，须核专项说明' if exceeded else '未同时达到'),
                                evidence=dict(ve.ref(b, text), row=index)))
    return out


def exception_evidence(blocks):
    """只登记说明候选；完整性、效力和针对性由AI/人工复核，不能据通用承诺放行。"""
    out = []
    for b in blocks:
        if ve.policy(b) or b.get('evidence_status') == 'ocr_pending':
            continue
        s = flat(ve.text(b))
        hits = [name for name, rx in (
            ('符合国家相关规范', r'符合.{0,12}(?:规范|标准)'),
            ('组织当地群众参与施工', r'(?:当地群众|当地村民|本地群众).{0,24}(?:施工|建设)|组织.{0,16}群众.{0,12}施工'),
            ('保证施工质量', r'(?:保证|保障|确保).{0,12}(?:施工质量|工程质量)')) if re.search(rx, s)]
        if hits:
            out.append(dict(ve.ref(b), matched_requirements=hits,
                            source_kind=b.get('source_kind') or 'unknown', candidate_only=True))
    return out


def reference_costs(blocks):
    """仅使用有明确单价及单位的原行；不拿总投资或行内最大数字猜分项造价。"""
    rules = rule_config.rule('V7').get('policy_reference_costs') or []
    comparisons = []
    for b, text, row, header, index in records(blocks):
        s = flat(text)
        for rule in rules:
            if not any(term in s for term in rule['terms']):
                continue
            if rule.get('width_min') is not None:
                width = _measure(text, r'(?:道路|公路|路面)', r'(?:路宽|宽度)', header, row)
                import cost_evidence
                if width is None or not cost_evidence.width_fits(rule, width):
                    continue
            value = None
            calculation = None
            unit = rule['unit']
            # 原文明确表达“单位造价X万元/单位”。仅提及参考建议不能当实际值。
            if re.search(r'建议|参考上限|不超过|不得超过', s):
                continue
            m = re.search(r'(?:单位造价|综合单价|单价|亩均造价|每' + re.escape(unit) + r'造价)(?:为|[：:=])?(\d+(?:\.\d+)?)(万元|元)[/／]' + re.escape(unit), s)
            if m:
                value = Decimal(m[1]) / (10000 if m[2] == '元' else 1)
                if m[2] == '元':
                    calculation = f'{m[1]} 元/{unit} ÷ 10000 = {value} 万元/{unit}'
            for j, h in enumerate(header):
                h = flat(h)
                if j < len(row) and re.search(r'单价|单位造价', h) and re.search(r'[/／]' + re.escape(unit), h):
                    raw = flat(row[j])
                    if re.fullmatch(r'\d+(?:\.\d+)?', raw) and '元' in h:
                        value = Decimal(raw) / (1 if '万元' in h else 10000)
                        if '万元' not in h:
                            calculation = f'{raw} 元/{unit} ÷ 10000 = {value} 万元/{unit}'
            if value is not None:
                cap = rule['max_wan']
                above = value > Decimal(str(cap))
                comparisons.append(dict(rule_id=rule['id'], name=rule['name'], actual_wan=float(value),
                                        max_wan=cap, unit=unit, exceeds_reference=above, calculation=calculation,
                                        reason=f"{rule['name']}：{value:g}万元/{unit}，附件2建议不超过{cap:g}万元/{unit}；" + ('超过参考，须核详细说明和适用条件' if above else '未超过参考，合理性仍结合当地条件核验'),
                                        evidence=dict(ve.ref(b, text), row=index)))
    return comparisons
