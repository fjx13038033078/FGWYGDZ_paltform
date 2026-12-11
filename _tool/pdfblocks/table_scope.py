"""将可研、初设卷册边界作为取数维度；不按同名字段跨卷累加。"""
import copy
import json
from pathlib import Path


def annotate(blocks, volumes=None):
    rows=(volumes or {}).get('vols',[]) if isinstance(volumes,dict) else volumes or []
    ranges=[]
    for v in rows:
        if v.get('key') not in ('ky_text','cs_design'):
            continue
        for span in v.get('pages',[]):
            if isinstance(span,(list,tuple)) and len(span)==2:
                ranges.append((span[0],span[1],v))
    out=[]
    for raw in blocks:
        b=dict(raw)
        if b.get('review_scope'):
            out.append(b);continue
        matches=[v for lo,hi,v in ranges if lo <= (b.get('page_pdf') or 0) <= hi]
        if len(matches)==1:
            v=matches[0]
            b['review_scope']={'id':v['key'],'label':v.get('title',v['key']),
                               'basis':'已登记卷册页码范围','ranges':copy.deepcopy(v['pages'])}
        elif ranges:
            b['review_scope']={'id':'unassigned','label':'卷册归属未确认','basis':'未落入唯一已登记卷册'}
        elif b.get('source_kind') in ('ky_text','cs_design','report','application'):
            k=b['source_kind'];b['review_scope']={'id':k,'label':k,'basis':'材料明确来源标记'}
        else:
            b['review_scope']={'id':'document','label':'当前文档（未区分卷册）','basis':'仅限同文档对照；不能解释为可研初设已区分'}
        out.append(b)
    return out


def from_folder(blocks, folder):
    path=Path(folder)/'result.json'
    try:
        volumes=json.loads(path.read_text(encoding='utf-8')).get('volumes',{})
    except (OSError,ValueError):
        volumes={}
    return annotate(blocks,volumes)
