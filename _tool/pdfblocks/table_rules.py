"""独立的表格审核配置；不改写原24项评分规则。"""
from __future__ import annotations

import copy
import json
import math
import os
import re
from pathlib import Path

PATH = Path(__file__).with_name('rules') / 'table_review.json'

FIELDS = {
    'name': ['工序名称', '工程名称', '工程或费用', '工程或费用名称', '工程及费用名称', '项目名称', '工种', '岗位', '名称', '务工内容', '材料名称', '材料名'],
    'unit': ['计量单位', '单位'],
    'quantity': ['工程数量', '工程量', '数量'],
    'price': ['综合单价', '单价'],
    'amount': ['合价', '金额', '总造价', '合计费用', '合计（元）', '合计（万元）', '投资合计'],
    'wage': ['劳务报酬合计', '报酬金额', '劳务报酬', '人工费'],
    'days': ['总工日', '工时（工日）', '工时(工日)', '工日合计', '工日数量', '工日', '务工天数'],
    'rate': ['报酬标准', '发放标准', '工资标准', '日工资'],
    'note':['备注','口径说明','说明'], 'people': ['用工人数', '岗位人数', '人数', '用工数量'],
    'labor': ['人工费'], 'material': ['材料费'], 'machine': ['机械费', '机械使用费'],
    'identity': ['身份证号码', '身份证号', '身份证'],
    'work_content':['务工内容','务工岗位','拟务工岗位','务工工种'], 'person': ['姓名'], 'village': ['村组', '所在村', '村名', '所在镇村'],
    'category': ['人员类型', '人员类别', '群众类别', '人员性质'],
    'gender': ['性别'], 'age': ['年龄'], 'intention': ['意向工种', '意向岗位', '拟务工岗位'],
}

def defaults():
    return {
        'schema_version': 1, 'version': 'table-v1.1',
        'source': '表处理内容_V1.1_审核通路与表名对照.xlsx',
        'scope_note': '需求提到9张参考表，表名对照实际列出6类；其余3类未提供，不自行补造。',
        'tables': [
            {'id': 'T4', 'title': '投资概算（预算）表', 'aliases': ['投资概算表', '投资估算表', '概算(预算)表', '投资预算表', '投资汇总表', '劳务报酬汇总表', '总投资估算表', '投资估算及劳务报酬汇总表'], 'chapters': ['投资', '资金筹措', '概算'], 'kind': 'core', 'required': True, 'required_fields': ['name', 'wage']},
            {'id': 'T1', 'title': '主要工程量测算表', 'aliases': ['工程量测算表', '工程量汇总表', '工程量清单表', '主要工程量表', '分部分项工程量表'], 'chapters': ['工程量', '用工', '劳务报酬'], 'kind': 'core', 'required': True, 'required_fields': ['name', 'unit', 'quantity', 'price', 'amount']},
            {'id': 'T3', 'title': '用工需求及劳务报酬测算表', 'aliases': ['劳务报酬测算表', '用工需求表', '用工及报酬表', '务工岗位报酬表', '劳动力用工计划表'], 'chapters': ['用工', '劳务报酬'], 'kind': 'core', 'required': True, 'required_fields': ['name', 'days', 'rate', 'wage']},
            {'id': 'T5', 'title': '群众务工台账', 'aliases': ['劳动力摸底表', '务工人员台账', '群众务工花名册', '重点群体摸底表', '务工人员花名册', '人员摸底统计表', '务工人员摸底表'], 'chapters': ['摸底', '务工', '附件', '附表'], 'kind': 'ledger', 'required': True, 'required_fields': ['person', 'village', 'identity', 'work_content', 'category']},
            {'id': 'T2', 'title': '单位工程人材机测算表', 'aliases': ['人材机测算表', '人工费材料费机械费表', '单位工程成本测算表', '人材机汇总表'], 'chapters': ['工程量', '成本', '概算'], 'kind': 'extension', 'required': False, 'required_fields': ['labor', 'material', 'machine']},
            {'id': 'T6', 'title': '单位工程概算表', 'aliases': ['概算明细表', '定额子目表', '建筑工程概算表', '安装工程概算表', '主要材料汇总表'], 'chapters': ['概算', '附件'], 'kind': 'extension', 'required': False, 'required_fields': ['name']},
        ],
        'field_aliases': FIELDS,
        'thresholds': {'amount_tolerance_yuan': 100, 'cross_table_tolerance_yuan': 10000, 'cross_item_tolerance_yuan': 100, 'person_tolerance': 0, 'days_decimal_places': 2, 'labor_cost_ratio_percent': 100},
        'unit_defaults': {'quantity_price': 'yuan', 'days_rate': 'yuan', 'amount': '', 'wage': '', 'rate': '', 'price': ''},
        'labor_terms': ['人工', '普工', '技工', '砼工', '瓦工', '支模', '安装工'],
        'machine_terms': ['机械', '翻斗车', '汽车', '装载机', '挖掘机', '余方弃置', '材料转运', '台班'],
        'focus_terms': ['返乡农民工', '脱贫', '监测', '低保', '退役军人', '经济困难', '低收入', '失业', '易地搬迁'],
        'checks': {k: k != 'table_positions' for k in ['required_fields', 'quantity_price', 'days_rate', 'row_totals', 'cross_wage', 'people', 'machine_cost', 'days_precision', 'table_names', 'table_positions']},
        'local_rate_ranges': {}, 'daily_quantity_ranges': {}, 'source_requirements': [],
        'value_aliases': {'name':{},'project_name':{},'intention':{}},
    }

def validate(c):
    if not isinstance(c, dict) or c.get('schema_version') != 1:
        raise ValueError('表格规则必须为schema_version=1的对象')
    for field,groups in c.get('value_aliases',{}).items():
        if field not in ('name','project_name','intention') or not isinstance(groups,dict):raise ValueError('工序工种别名字段无效')
        for label,aliases in groups.items():
            if not label or not isinstance(aliases,list) or not all(isinstance(x,str) and x.strip() for x in aliases):raise ValueError('工序工种别名须为标准名对应字符串数组')
    if not str(c.get('version', '')).strip():
        raise ValueError('表格规则版本不能为空')
    ids = set()
    if not isinstance(c.get('tables'), list) or not c['tables']:
        raise ValueError('标准表清单不能为空')
    for t in c['tables']:
        if not isinstance(t, dict) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', str(t.get('id', ''))) or t['id'] in ids:
            raise ValueError('标准表编号必须唯一且只含字母数字下划线')
        ids.add(t['id'])
        if not str(t.get('title', '')).strip() or t.get('kind') not in ('core', 'ledger', 'extension'):
            raise ValueError('标准表名称或类别无效')
        for k in ['aliases', 'chapters', 'required_fields']:
            if not isinstance(t.get(k), list) or not all(isinstance(x, str) and x.strip() for x in t[k]):
                raise ValueError(f'{t["id"]}.{k}必须为非空字符串列表')
        if not isinstance(t.get('required'), bool):
            raise ValueError('是否必需必须为布尔值')
    if not isinstance(c.get('field_aliases'), dict): raise ValueError('缺少字段词典')
    for k, v in c['field_aliases'].items():
        if not isinstance(v, list) or not v or not all(isinstance(x, str) and x.strip() for x in v):
            raise ValueError(f'字段{k}的别名不能为空')
    for t in c['tables']:
        if any(k not in c['field_aliases'] for k in t['required_fields']): raise ValueError('必需字段不在字段词典中')
    if isinstance(c.get('thresholds'),dict):
        c['thresholds'].setdefault('cross_item_tolerance_yuan',100)
    for k in defaults()['thresholds']:
        v = c.get('thresholds', {}).get(k)
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or v < 0:
            raise ValueError(f'阈值{k}必须为有限非负数')
    for k in defaults()['checks']:
        if not isinstance(c.get('checks', {}).get(k), bool): raise ValueError(f'检查开关{k}无效')
    for k in ['labor_terms', 'machine_terms', 'focus_terms']:
        if not isinstance(c.get(k), list) or not all(isinstance(x, str) and x for x in c[k]): raise ValueError(k+'必须是词组列表')
    for k, v in c.get('unit_defaults', {}).items():
        if v not in ('', 'yuan', 'wan'): raise ValueError('单位默认值仅支持空、yuan、wan')
    for kind in ['local_rate_ranges', 'daily_quantity_ranges']:
        for name, r in c.get(kind, {}).items():
            if not isinstance(r, list) or len(r) != 2 or not all(isinstance(n, (int, float)) and not isinstance(n, bool) and math.isfinite(n) for n in r) or r[0] < 0 or r[1] < r[0]:
                raise ValueError(kind+'区间必须是[非负下限,上限]')
    return c

def load():
    return validate(json.loads(PATH.read_text(encoding='utf-8'))) if PATH.exists() else defaults()

def save(value):
    c = validate(copy.deepcopy(value))
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix('.tmp')
    tmp.write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding='utf-8')
    if PATH.exists(): PATH.with_suffix('.json.bak').write_bytes(PATH.read_bytes())
    os.replace(tmp, PATH)
    return c

def import_excel(raw, name):
    import io
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True, read_only=True)
    c = load()
    rows = list(wb.active.iter_rows(values_only=True))
    if not rows or '评分项目' not in str(rows[0][0]): raise ValueError('不是表处理审核通路格式，请使用表处理内容V1.1工作簿')
    c['source'] = name
    c['source_requirements'] = [{'title': str(r[0]), 'standard': str(r[2] or ''), 'steps': str(r[3] or ''), 'implementation': str(r[4] or ''), 'source_row': i} for i,r in enumerate(rows,1) if len(r)>4 and i in range(2,7) and r[0]]
    if len(c['source_requirements'])!=5 or len({r['title'] for r in c['source_requirements']})!=5:
        raise ValueError('审核通路必须包含五项不重复要求，拒绝部分导入冒充完整')
    ids=['T4','T1','T3','T5','T2','T6']
    imported=0
    for i,r in enumerate(rows,1):
        if len(r)<8 or not str(r[0] or '').isdigit() or not r[1]:continue
        seq=int(r[0]);rid=ids[seq-1] if 1<=seq<=len(ids) else 'EXTRA'+str(seq)
        t=next((t for t in c['tables'] if t['id']==rid),None)
        if t is None:
            t={'id':rid,'title':'','aliases':[],'chapters':[],'kind':'extension','required':False,'required_fields':[]};c['tables'].append(t)
        t['title']=str(r[1]).strip()
        terms=re.split(r'[、，,；;\n]+',str(r[5] or ''))
        t['aliases']=list(dict.fromkeys(x.strip() for x in terms if x.strip() and not x.strip().startswith('前缀')))
        t['template_ref']=str(r[3] or '');t['source_location']=str(r[6] or '');t['normative_notes']=str(r[7] or '')
        t['source_row']=i;imported+=1
    if not imported:raise ValueError('未找到表名对照行，拒绝覆盖配置')
    c['scope_note']=f'需求提到9张参考表，本次表名对照列出{imported}类。'+('未提供的表类不自行补造。' if imported!=9 else '已登记9类，适用性仍按项目核对。')
    wb.close()
    return c
