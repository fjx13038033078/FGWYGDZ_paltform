import re
from collections import OrderedDict
import review_exports,issue_merge
LABELS={'pass':'通过','fail':'不通过','partial':'部分符合','manual':'需确认','external':'需外部资料','insufficient':'资料不足','unknown':'资料不足'}
def plain(text):
    from report_layout import wording
    text=wording(text)
    text=re.sub(r'\*\*|#{1,6}\s*','',str(text or ''));text=re.sub(r'\s+',' ',text).strip()
    for old,new in [('勾稽','核对'),('口径缺口','统计范围未说明'),('待语义复核','需要结合正文确认'),('取证','查证'),('闭环','前后一致'),('颗粒度','细化程度'),('综上所述，',''),('根据所提供的材料，',''),('根据提供的证据，','')]:text=text.replace(old,new)
    return text
def action(item):
    if item['status']=='pass' and not item.get('requires_manual'):return '无须修改。'
    rid=item['id'];specific={'V1':'核对中央资金、建安费和劳务报酬的统计范围；调整不符合比例的金额，并补齐财政评审资料。','V2':'补齐原因中缺少的批复、概算或图纸清单；已有材料在附件目录写明文件名和页码。','V3':'统一报告、批复和申报表中同一指标的数据；不同阶段或范围的数据写明区别。','V4':'提供项目库入库及调度状态的查询记录，写明项目名称和查询日期。','V5':'按村列明常住人口、拟吸纳务工人数和重点群体人数，注明数据来源；补充所需地区证明。','V7':'列明单价采用的定额或本地造价依据，并解释差异。','S3':'补齐台账缺项，说明常住人口、劳动力和重点群体的统计范围，并附部门数据来源。','S4':'统一台账、用工表与正文的人数范围和统计时间，写清人均增收的计算依据。','S6':'按施工工序分清人工和机械，补齐数量、单价、金额；机械费用已包含在单价中的写明范围。','S7':'概算细化到分项，逐项单列劳务报酬，并与用工表核对总额。','S8':'逐项列明工种、工日、报酬标准和金额；重新核对工日乘标准及各表合计。','S14':'补充简化审批依据或配套资金承诺，核对文件出具单位、日期和有效性。'}
    if rid in specific:return specific[rid]
    missing=[plain(c.get('name')) for c in item.get('program_checks',[]) if not c.get('ok')]
    return '补齐或修正：'+'；'.join(missing)+'。已有内容请标明页码。' if missing else '按原因所列内容补充资料，说明数据来源和计算方法。'
def one_line_actions(values):
    """整改只放一个单元格、一行；相同要求不重复。"""
    result=[];seen=set()
    for value in values:
        for part in re.split(r'[；;\r\n]+',str(value or '')):
            part=plain(part).strip(' 。；;')
            key=re.sub(r'[\s，,。；;：:]','',part)
            if key and key not in seen:seen.add(key);result.append(part)
    return '；'.join(result)+('。' if result else '')

def merge_issues(issues):
    grouped=OrderedDict()
    for issue in issues:
        problem=plain(issue['problem']);normalized=issue_merge.normalize(problem)
        if any(s in problem for s in ('按别名或表头归类','未归类','表头推断')):continue
        family=(
          '各处人数不一致' if any(s in problem for s in ('人数','普工','瓦工')) and any(s in problem for s in ('差异','不一致','矛盾','不符')) else
          '报酬标准及费用范围需要说明' if any(s in problem for s in ('标准','单价','125元')) and any(s in problem for s in ('价差','差异','不一致','不符','口径差','同上')) else
          '用工和报酬测算要素不全' if any(s in problem for s in ('五要素','各岗位工日','人均务工天数','岗位工日','发放标准')) and any(s in problem for s in ('缺','未','不明','不全')) else
          '工种与工序需要对应' if any(s in problem for s in ('岗位','工种','工序')) and any(s in problem for s in ('匹配','适配','对应','别名')) else
          '人员台账信息不全' if any(s in problem for s in ('人员台账信息不全','身份证号','人员类型','村组,','村组、')) else
          '表格单位或金额范围不清' if any(s in problem for s in ('单位不明','单位未','单位缺','单位待','无法确认单位','单位未知')) else
          '人工和机械费用需要分清' if '机械' in problem and any(s in problem for s in ('未列','缺','为空','为0','为 0','大于','≥','混合','归属')) else
          '报酬金额或工日需要核对' if any(s in problem for s in ('报酬','工日')) and any(s in problem for s in ('差额','不一致','复算','不符','精度','小数','虚增','漏计','计入','倒推')) else
          '工程量和金额需要核对' if any(s in problem for s in ('数量','金额','单价','工程量')) and any(s in problem for s in ('差额','不一致','复算','不符','量价')) else
          '表格缺少计算所需字段' if any(s in problem for s in ('缺少字段','未列或空字段','缺列','缺项','缺少必要')) else
          '概算分项需要细化' if any(s in problem for s in ('未细化','末级','只有大类','只列大类')) else
          '表格名称或表头需要说明' if any(s in problem for s in ('表头','表题','表名')) else
          '部门数据来源或证明需要补充' if any(s in problem for s in ('部门','盖章','佐证')) else normalized)
        key=(family,)
        if key not in grouped:grouped[key]={'rules':set(),'pages':set(),'problem':family,'actions':[],'details':[]}
        g=grouped[key];g['rules'].update(str(issue.get('rules','')).split('、'))
        g['actions'].append(issue.get('action',''))
        if problem not in g['details']:g['details'].append(problem)
        label=issue.get('pages','')
        for start,end in re.findall(r'p(\d+)—p(\d+)',label):g['pages'].update(range(int(start),int(end)+1))
        g['pages'].update(int(p) for p in re.findall(r'p(\d+)',label))
    return [{'rules':'、'.join(sorted(g['rules'])),'pages':issue_merge.page_label(g['pages']),'problem':g['problem']+('。'+ '；'.join(g['details'][:2]) if g['details'] and g['details'][0]!=g['problem'] else ''),'action':one_line_actions(g['actions']),'details':g['details']} for g in grouped.values()]
def sheets(file,session,issues):
    summary=session.get('summary',{});issues=merge_issues(issues)
    overview=[['项目','结果'],['文件',file],['提前批得分或暂计分',str(summary.get('score_got',''))+'/100'],['否决项不通过',str(summary.get('veto_fail',''))+'/10'],['说明','下列结果包含程序检查和本次有效AI意见；需外部资料的事项直接列明，没有人工填写表。']]
    rows=[['编号','审查项','结果','具体原因','页码','怎么改']]
    for item in session['items']:
        refs=item.get('current_evidence',item.get('evidence',[]));rows.append([item['id'],item['title'],LABELS.get(item['status'],item['status']),plain(item['reason']),issue_merge.page_label([e.get('page') for e in refs]),action(item)])
    problems=[['涉及项目','问题','页码','怎么改']]+[[i['rules'],i['problem'],i['pages'],i['action']] for i in issues]
    return [('结果概览',overview),('提前批24项结果',rows),('合并后的表格问题',problems)]
def xlsx(file,session,issues):return review_exports.workbook(sheets(file,session,issues))
