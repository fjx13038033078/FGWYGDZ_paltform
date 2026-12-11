"""导出版式和用语；仅处理展示，不改变原始证据、结论或分数。"""
import math,re,unicodedata

def wording(value):
    text=str(value or '')
    for old,new in [('未定位到','未找到'),('未定位','未找到'),('未检出','未找到'),('未命中','未找到'),('已定位于','内容在'),('已定位到','有'),('已定位','有'),('已检出','有'),('已找到','有'),('命中关键词','有相关表述'),('关键词命中','有相关表述'),('命中','有'),('勾稽','核对'),('颗粒度','细化程度')]:
        text=text.replace(old,new)
    return text

def width(header):
    if header in ('编号','审查项','物理页','原行'):return 13 if header!='审查项' else 16
    if header in ('结果','核验状态','核验说明','分数或暂计分','理由来源'):return 18
    if header in ('名称',):return 30
    if header in ('表块',):return 26
    if header in ('项目',):return 26
    if header in ('原文位置','涉及位置'):return 34
    if '整改' in header:return 66
    if '理由' in header or '依据' in header or header in ('原文','内容','已保存核验记录') or '原文开头' in header:return 80
    if '原因' in header:return 46
    return 36

def visual_width(text):
    return sum(2 if unicodedata.east_asian_width(c) in ('W','F') else 1 for c in text)

def lines(text,width):
    return sum(max(1,math.ceil(visual_width(p)/max(8,width-3))) for p in str(text).split('\n'))

def split_cell(text,width,max_lines=20):
    """仅对证据和计算明细续行，完整保留每个字符，避免Excel行高上限遮挡。"""
    result=[];start=0;used=0;line_count=1;limit=max(8,width-3)
    for i,c in enumerate(text):
        size=2 if unicodedata.east_asian_width(c) in ('W','F') else 1
        if c=='\n':line_count+=1;used=0
        elif used+size>limit:line_count+=1;used=size
        else:used+=size
        if line_count>max_lines:
            result.append(text[start:i]);start=i;used=size;line_count=1
    result.append(text[start:]);return result

def prepare(name,rows):
    headers=[str(x or '') for x in rows[0]];widths=[width(h) for h in headers]
    if name=='核算及判定过程':widths=[16]+[96]*(len(headers)-1)
    output=[rows[0]]
    for row in rows[1:]:
        parts=[split_cell(str(v),widths[c]) if name in ('原文证据','核算及判定过程') else [str(v)] for c,v in enumerate(row)]
        for n in range(max(map(len,parts))):
            cells=[p[n] if n<len(p) else '' for p in parts]
            if n:cells[0]=str(row[0])+'（续'+str(n+1)+'）'
            output.append(cells)
    return output,widths

def row_height(row,widths,header=False):
    if header:return 34
    return min(405,max(30,18*max(lines(v,widths[c]) for c,v in enumerate(row))+12))
