"""否决规则的明确关键词操作；V1-2表示两条规则，不是评分子项。"""
import re
import unicodedata


def prepare(message,cfg,selected):
    s=unicodedata.normalize('NFKC',message).replace('—','-').replace('–','-')
    if not re.search(r'关键词|关键字|词组',s):return None
    # 提示词正文中的“关键词”不能误操作关键词组。
    if re.search(r'AI\s*(?:复核)?提示词',s,re.I):return None
    if re.search(r'停用|启用|分值|满分',s):return None
    ids=[]
    prefix=re.split(r'(?:命中关键词|关键词|关键字)(?:补充|追加|添加)?\s*[:：]',s,maxsplit=1)[0]
    for m in re.finditer(r'(?<![A-Za-z0-9])V(\d+)(?:\s*[-~～至到]\s*V?(\d+))?',prefix,re.I):
        start=int(m[1]);end=int(m[2] or start)
        if not 1<=start<=end<=10:return [],'否决项范围无效，请明确V1至V10中的目标；草稿未修改。','rule_parser'
        ids.extend('V'+str(n) for n in range(start,end+1))
    if not ids:return None
    if selected:return [],'当前选择的是评分子项补词目标，请先清除选择再修改否决规则；草稿未修改。','rule_parser'
    ids=list(dict.fromkeys(ids))
    if any(r not in cfg['rules'] for r in ids):return [],'目标规则不存在，草稿未修改。','rule_parser'
    if re.search(r'删除|移除|清空|替换|改为|改成|不要|不用|不需要',prefix):
        return [],'这条不是追加操作，未按补词执行；请在对应字段修改，草稿未修改。','rule_parser'
    new_group=bool(re.search(r'(?:新增|添加|增加).{0,8}(?:关键词组|词组)',s))
    label_match=re.search(r'(?:词组名称|组名|名称)(?:为|是|叫|[:：])*\s*[“「\"]?([^，,；;。\n”」\"]+)',s)
    label=label_match[1].strip() if label_match else None
    named=re.search(r'[“\"]([^”\"]+)[”\"]\s*关键词组',s)
    if not label and named:label=named[1]
    if new_group and not label:
        return [],'请写明新词组名称，例如：给V1-V2新增关键词组，词组名称为“资料来源”，关键词：批复、正文。草稿未修改。','rule_parser'
    if not new_group and not re.search(r'补充|追加|添加|增加|新增|补上|补词',s):return None
    if not new_group and '关键词组' in s and not label:
        return [],'请明确要补充哪个关键词组，例如：给V1的“资金口径”关键词组补充：申请中央投资。草稿未修改。','rule_parser'
    terms=re.search(r'(?:命中关键词|关键词组|关键词|关键字)(?:补充|追加|添加)?\s*[:：]\s*(.+)$',s,re.S)
    if not terms and not new_group:
        terms=re.search(r'(?:命中关键词|关键词|关键字)(?:中|里|内)?\s*(?:补充|追加|添加|增加)\s*[:：]?\s*(.+)$',s,re.S)
    if not terms and not new_group:
        terms=re.search(r'(?:添加|新增|补充)(?:命中)?关键词\s+(.+)$',s,re.S)
    words=[]
    if terms:
        value=terms[1].strip()
        if re.search(r'新增(?:一个|词组|关键词组)|词组名称|然后|同时|给\s*[VS]\d|把\s*[VS]\d',value,re.I):
            return [],'词组内容与其他指令混在一起，请分开发送；本次草稿未修改。','rule_parser'
        words=[w.strip(' \t\r\n“”「」\"。') for w in re.split(r'[、，,；;\n]+',value)]
        words=list(dict.fromkeys(w for w in words if w))
    if not words and new_group:
        return [],'已识别新词组名称，但关键词组不能为空。请同时列出关键词，例如：给V1-V2新增关键词组，词组名称为“资料出处”，关键词：批准文件、批复正文。草稿未修改。','rule_parser'
    if not words and not new_group:
        return [],'请明确要补充的词，例如：给V1-V2补充关键词：批复、正文；本次草稿未修改。','rule_parser'
    return [dict(action='add_rule_keyword_group' if new_group else 'add_rule_keyword',rule_id=rid,
                 **({'group_label':label} if label else {}),keywords=words) for rid in ids],'','rule_parser'
