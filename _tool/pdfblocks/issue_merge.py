"""合并同一问题的重复记录，保留所有页码和原文，不改变判定。"""
import copy,re
def page_label(values):
    nums=sorted({int(v) for v in values if str(v).isdigit() and int(v)>0});out=[];i=0
    while i<len(nums):
        j=i
        while j+1<len(nums) and nums[j+1]==nums[j]+1:j+=1
        out.extend(['p'+str(nums[i])+'—p'+str(nums[j])] if j-i>=2 else ['p'+str(n) for n in nums[i:j+1]])
        i=j+1
    return '、'.join(out) or '未定位页码'
def normalize(text):
    text=re.sub(r'第\s*\d+\s*行|\bp\d+\b','',str(text or ''))
    return re.sub(r'\s+',' ',text).strip(' ：:，,；;')
def remediation(rows):
    grouped={}
    for original in rows:
        key=tuple(normalize(original.get(k,'')) for k in ('issue_type','requirement','observed'))
        if key not in grouped:
            grouped[key]=copy.deepcopy(original);grouped[key]['evidence']=[];grouped[key]['_pages']=set();grouped[key]['_actions']=[];grouped[key]['merged_records']=0
        row=grouped[key];row['merged_records']+=1
        for part in re.split(r'[；;\r\n]+',str(original.get('action',''))):
            part=part.strip(' 。；;')
            if part and part not in row['_actions']:row['_actions'].append(part)
        for page in re.findall(r'\bp(\d+)\b',str(original.get('location',''))):row['_pages'].add(int(page))
        for evidence in original.get('evidence',[]) or []:
            if evidence.get('page'):row['_pages'].add(evidence['page'])
            if not any(e.get('page')==evidence.get('page') and e.get('quote')==evidence.get('quote') for e in row['evidence']):row['evidence'].append(copy.deepcopy(evidence))
    result=[]
    for row in grouped.values():
        pages=row.pop('_pages')
        row['action']='；'.join(row.pop('_actions'))
        if pages:row['location']=page_label(pages)
        result.append(row)
    return result
