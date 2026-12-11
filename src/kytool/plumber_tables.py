"""可选pdfplumber几何抽表；不套用财政公开表号及空值转0规则。"""
import importlib.util
import sys
import json
import re
from pathlib import Path


def open_optional(path):
    local = Path(__file__).resolve().parents[2] / '_tableengine'
    if local.is_dir() and str(local) not in sys.path:
        sys.path.append(str(local))
    if importlib.util.find_spec('pdfplumber') is None:
        return None
    import pdfplumber
    return pdfplumber.open(path)


def _catalog():
    path=Path(__file__).resolve().parents[2]/'_tool/pdfblocks/rules/table_review.json'
    try:return json.loads(path.read_text(encoding='utf-8')).get('tables',[])
    except (OSError,ValueError):return []


def title_bounds(page):
    """借鉴年报项目的标题几何定位；仅定位六类已配置表名及别名。"""
    text=re.sub(r'\s+','',page.extract_text() or '')
    hits=[];seen=set()
    for standard in _catalog():
        for alias in [standard['title']]+standard.get('aliases',[]):
            compact=re.sub(r'\s+','',alias)
            if compact not in text:continue
            pattern=r'\s*'.join(re.escape(c) for c in compact)
            for match in page.search(pattern,regex=True) or []:
                key=(round(match['top'],1),standard['id'])
                if key in seen:continue
                seen.add(key)
                line=page.crop((0,max(0,match['top']-2),page.width,min(page.height,match['bottom']+2))).extract_text() or match['text']
                if len(line)>180 or re.search(r'[。；]|详见|参见|应提供|须提供',line):continue
                hits.append({'standard_id':standard['id'],'alias':alias,'title':line.strip(),
                             'bbox':[match['x0'],match['top'],match['x1'],match['bottom']]})
    return sorted(hits,key=lambda h:h['bbox'][1])


def extract(page):
    result = []
    titles=title_bounds(page)
    for table in page.find_tables():
        rows = [[str(c).strip() if c is not None else '' for c in row] for row in table.extract()]
        width = max((len(row) for row in rows), default=0)
        if width < 2 or not rows or (len(rows)==1 and sum(bool(c.strip()) for c in rows[0])<3):
            continue
        rows = [row+['']*(width-len(row)) for row in rows]
        # 从几何跨度保存明确合并关系；没有边界时不推断合并。
        rects = [c for c in table.cells if c is not None]
        xs = sorted({round(float(c[i]),1) for c in rects for i in (0,2)})
        ys = sorted({round(float(c[i]),1) for c in rects for i in (1,3)})
        spans = []
        for cell in rects:
            x0,y0,x1,y1 = [round(float(v),1) for v in cell]
            c0,c1,r0,r1 = xs.index(x0),xs.index(x1)-1,ys.index(y0),ys.index(y1)-1
            if c1>c0 or r1>r0:
                spans.append(dict(row_start=r0,row_end=r1,col_start=c0,col_end=c1))
        boxes=[]
        for row in table.rows:
            cells=[c for c in row.cells if c]
            boxes.append([min(c[0] for c in cells),min(c[1] for c in cells),max(c[2] for c in cells),max(c[3] for c in cells)] if cells else None)
        preceding=[h for h in titles if 0<=table.bbox[1]-h['bbox'][3]<140]
        title=preceding[-1] if preceding else None
        result.append(dict(bbox=tuple(round(float(v),1) for v in table.bbox), cells=rows,
                           n_rows=len(rows),n_cols=width,header=rows[0],merge_spans=spans,extractor='pdfplumber',
                           row_bboxes=boxes,title=title['title'] if title else '',title_source=title))
    return result


def supplement(original, recovered):
    # 重叠表保留既有几何和数值，避免两套引擎把同表重复计入。
    out = [dict(t,extractor=t.get('extractor','pymupdf'),
                checked_extractors=list(t.get('checked_extractors') or [t.get('extractor','pymupdf')])) for t in original]
    for candidate in recovered:
        a = candidate['bbox']
        duplicate = False
        for existing in out:
            b = existing['bbox']
            overlap = max(0,min(a[2],b[2])-max(a[0],b[0]))*max(0,min(a[3],b[3])-max(a[1],b[1]))
            area = min((a[2]-a[0])*(a[3]-a[1]),(b[2]-b[0])*(b[3]-b[1]))
            if area and overlap/area > .6:
                engine=candidate.get('extractor','pdfplumber')
                if engine not in existing['checked_extractors']:
                    existing['checked_extractors'].append(engine)
                if not existing.get('title') and candidate.get('title'):
                    existing['title']=candidate['title'];existing['title_source']=candidate.get('title_source')
                if len(existing.get('cells',[]))==len(candidate.get('cells',[])):
                    # 行文本一致才复用行几何，防止不同拆行方式造成错位定位。
                    left=[re.sub(r'\s+','',''.join(str(c or '') for c in row)) for row in existing['cells']]
                    right=[re.sub(r'\s+','',''.join(str(c or '') for c in row)) for row in candidate['cells']]
                    if left==right:existing['row_bboxes']=candidate.get('row_bboxes',[])
                duplicate = True
                break
        if not duplicate:
            out.append(dict(candidate,checked_extractors=[candidate.get('extractor','pdfplumber')]))
    return sorted(out,key=lambda t:(t['bbox'][1],t['bbox'][0]))
