"""S3/S4步骤清单：定位事实与业务认定分开，供所有入口共用。"""
import re

def build(blocks, report):
    summary=report['summary'];tables=report['tables']
    def refs(pattern):
        out=[]
        for b in blocks:
            text=b.get('text') or ''
            if b.get('type')!='text':continue
            for m in re.finditer(pattern,text):
                out.append({'table_id':b.get('block_id'),'block_id':b.get('block_id'),'page':b.get('page_pdf'),'row':0,'quote':text[max(0,m.start()-70):min(len(text),m.end()+220)]})
        return out
    def table_refs(types):
        return [{'table_id':t['id'],'page':t['page'],'quote':t['title']} for t in tables if t['standard_id'] in types and not t['placeholder']]
    def check(id,title,evidence,reason,status='待语义复核',values=None):
        return {'id':id,'title':title,'status':status if evidence else '解析结果未检出，不能直接认定原材料缺失','reason':reason,'evidence':evidence,'values':values or {},'automatic_score':False}
    population=refs(r'常\s*住\s*人\s*口|户籍人口|劳动力总数|重点群体')
    departments=refs(r'农业农村|人力资源|人社|应急管理|统计局|统计部门')
    organization=refs(r'村民自建|劳务合作社|经济合作社|项目理事会|村民理事会')
    ledger=table_refs(['T5']);wage=table_refs(['T3','T4'])
    planned=summary.get('narrative_people',[]);facts=summary.get('narrative_facts',[])
    s3=[
      check('S3-1','定位台账、正文分析和部门佐证',ledger+population+departments,'台账、正文、佐证分别取证；正文引用部门不代表附件存在。'),
      check('S3-2','常住人口及乡镇、村劳动力与重点群体口径',population,'逐村明确常住人口、劳动力、重点群体数量及统计时点；不能以户籍或意愿人数替代。'),
      check('S3-3','台账人员结构统计',ledger,'完整身份证格式去重，不等于身份真实性验证；类别未经语义确认不合并。','脚本统计已完成' if summary.get('unique_people') is not None else '未完成', {k:summary.get(k) for k in ['unique_people','groups','gender','age','intention','identity_missing_or_invalid']}),
      check('S3-4a','部门佐证文件及盖章情况',departments,'需关联实际附件、出具部门、数据口径及盖章页。纯文本不能验证印章；真实性与效力保留人工核验。'),
      check('S3-4b','村民自建适用性与合作社、理事会分析',organization,'先确认实施方式；明确不采用村民自建才标不适用，未知不能跳过。采用时核查组织名称、人员或职责及运行说明。'),
      check('S3-5','口径、佐证和分类缺口汇总',ledger+population+departments,'逐条列缺口；未取得解析证据不等于明确缺材料，涉及资格与盖章真实性须人工认定。')]
    s4=[
      check('S4-1','台账总人数、重点群体人数及占比',ledger,'脚本词典匹配统计，政策类别适用性待语义核实。','脚本统计已完成' if ledger else '未完成',{k:summary.get(k) for k in ['unique_people','focus_people','focus_percent']}),
      check('S4-2','岗位、工种、工日、标准与报酬',wage,'复用T3/T4逐行字段与程序复算，不再重复找表。','已定位测算表' if wage else '未完成'),
      check('S4-3','台账、岗位、正文人数三方印证',ledger+wage+planned,'岗位人数可能重复；先统一对象、时点和范围。未列岗位人数不能由工日倒推。','存在多值待核' if len({x['people'] for x in planned})>1 else '口径待核',{'ledger_people':summary.get('unique_people'),'planned_people':planned,'other_scopes':facts}),
      check('S4-4','增收效果和报酬比例测算',summary.get('wage_sources',[]),'人均增收分母须核实；不默认用摸底台账人数。重点群体台账占比不能当实际务工占比。', '部分复算完成，分母待核', {k:summary.get(k) for k in ['wage_total_yuan','focus_percent','wage_ratio_percent','average_wage_yuan','average_wage_note']}),
      check('S4-5','人数、报酬矛盾及重点群体覆盖',ledger+wage+planned,'复用已发现的差异；同口径才能定为矛盾，未列某类人群不能自动判违规。')]
    specs={
      'S6':(['T1','T2'],[
       ('定位主要工程量与人材机表','分别定位T1、T2；扩展表未提供不判模板缺项'),
       ('逐工序人工、机械和混合归属','按前缀、词典及费用列标注，混合工序交AI语义核对'),
       ('人工工序数量、单价、金额三要素','必须落到施工工序；缺值、未列与解析未覆盖分别标记'),
       ('机械费列及空值零值','机械相关分项机械费为空或0标疑；不直接定性造假'),
       ('人工费比例与量价合理性','人工费达到或超过分项造价标嫌疑；合理性需有当地定额依据'),
       ('逐行量价和工序合计勾稽','原表万元时数量乘元单价除10000；内部统一元，合计排除父子重复')]),
      'S7':(['T4','T1','T3'],[
       ('定位概算、估算或预算汇总表','保留原表名和归类依据'),
       ('分部分项及末级工序细化','核查层级；末级行无量价记录疑点，结合概算分册确认'),
       ('报酬列逐项填写与合计','检查单列或人工/机械工/合计拆分，逐项金额及合计'),
       ('工日精度及单日工程量','工日有效小数位提示；工程量除工日须同工序同单位并有本地基准'),
       ('T4与T3报酬合计勾稽','唯一明确合计、单位和口径下比较，超当前配置容差标疑')]),
      'S8':(['T3','T4','T1'],[
       ('岗位、用工数量、工日、标准和总额','逐项取数，缺字段分别列出；用工人数不能由工日倒推'),
       ('T3、T4、T1三表逻辑','按分项和工序关联；同名只是线索，不模糊强配'),
       ('逐行工日乘标准复算','工日为总工日时不再乘人数；元和万元归一后校验'),
       ('分工种标准与当地实际','记录普工、技工等标准区间，未提供当地依据不能判合理或违规'),
       ('缺项和矛盾清单','缺岗位、工日、标准、金额及跨表差异分别列明，人工最终定性')])}
    result={'S3':s3,'S4':s4}
    for rid,(types,steps) in specs.items():
        evidence=table_refs(types)
        result[rid]=[check(rid+'-'+str(i),title,evidence,reason,'脚本取证已执行，语义及适用性待复核',{'related_findings':[f['id'] for f in report['findings'] if rid in re.findall(r'S\d+',f.get('rule',''))]}) for i,(title,reason) in enumerate(steps,1)]
    return result
