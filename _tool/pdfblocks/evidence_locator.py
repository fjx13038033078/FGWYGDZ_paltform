"""页内按原文及来源表块定位；不把孤立数值匹配冒充精确证据。"""
import re
import unicodedata
import fitz


def compact(s):
    return ''.join(c for c in unicodedata.normalize('NFKC',str(s or '')) if not c.isspace() and c!='|')


def _boxes(page, rects, text):
    result=[]
    for rect in rects:
        r=(fitz.Rect(rect)*page.rotation_matrix)&page.rect
        if r.is_empty:continue
        result.append({'x':round(r.x0/page.rect.width*100,3),'y':round(r.y0/page.rect.height*100,3),
                       'w':round(r.width/page.rect.width*100,3),'h':round(r.height/page.rect.height*100,3),'text':text})
    return result


def _char_match(page, query, clip):
    target=compact(query)
    if len(target)<2:return [],''
    chars=[];letters=[]
    for block in page.get_text('rawdict',clip=clip).get('blocks',[]):
        for line in block.get('lines',[]):
            for span in line.get('spans',[]):
                for ch in span.get('chars',[]):
                    normalized=compact(ch['c'])
                    for letter in normalized:letters.append(letter);chars.append(ch['bbox'])
    text=''.join(letters);at=text.find(target)
    if at<0 or text.find(target,at+1)>=0:return [],''
    selected=chars[at:at+len(target)];lines=[]
    for box in selected:
        r=fitz.Rect(box)
        if lines and abs(lines[-1].y0-r.y0)<max(2,r.height*.3):lines[-1]|=r
        else:lines.append(r)
    return lines,query


def locate(source, blocks, page_number, query, block_id='', row=None):
    result={'precision':'none','boxes':[],'matched_text':'','message':'未能确认原文具体位置，请核对原页。'}
    page_blocks=[b for b in blocks if b.get('page_pdf')==page_number]
    source_block=next((b for b in page_blocks if b.get('block_id')==block_id),None) if block_id else None
    if block_id and source_block is None:
        result['message']='该证据表块不属于此页，请核对页码。';return result
    with fitz.open(source) as pdf:
        if not 1<=page_number<=len(pdf):return result
        page=pdf[page_number-1];clip=None
        if source_block and source_block.get('bbox'):
            clip=fitz.Rect(source_block['bbox'])*page.derotation_matrix
        if source_block and source_block.get('type')=='table':
            table=source_block.get('table') or {};cells=table.get('cells') or []
            matches=[i for i,r in enumerate(cells) if compact(' | '.join(str(c or '') for c in r))==compact(query)]
            if row is not None:
                index=row-1
                if 0<=index<len(cells) and (not query or index in matches):matches=[index]
                else:matches=[]
            if len(matches)==1:
                index=matches[0];boxes=table.get('row_bboxes') or []
                bounds=boxes[index] if index<len(boxes) else None
                native=None
                excerpt=' | '.join(str(c if c is not None else '') for c in cells[index])
                if bounds:native=fitz.Rect(bounds)*page.derotation_matrix
                else:
                    # 旧解析未保存行几何：原页重新取表，并以原行全文核实，不按行号猜。
                    found=page.find_tables()
                    candidates=[]
                    for candidate in found.tables:
                        if clip and (fitz.Rect(candidate.bbox)&clip).get_area()<fitz.Rect(candidate.bbox).get_area()*.6:continue
                        rows=candidate.extract()
                        for j,r in enumerate(rows):
                            if compact(' | '.join(str(c if c is not None else '') for c in r))==compact(excerpt):
                                rects=[fitz.Rect(c) for c in candidate.rows[j].cells if c]
                                if rects:
                                    rect=rects[0]
                                    for other in rects[1:]:rect|=other
                                    candidates.append(rect)
                    if len(candidates)==1:native=candidates[0]
                if native is not None:
                    return {'precision':'row','boxes':_boxes(page,[native],excerpt),'matched_text':excerpt,
                            'row':index+1,'message':f'已定位原表第{index+1}行；原图标黄，原文摘录加粗。'}
        rects,excerpt=_char_match(page,query,clip)
        if rects:
            image_text=bool(source_block and (source_block.get('ocr_provenance') or source_block.get('evidence_status')=='ocr_pending'))
            return {'precision':'ocr_text' if image_text else 'text','boxes':_boxes(page,rects,excerpt),'matched_text':excerpt,
                    'message':'已定位扫描文字；请核对原图及文书效力。' if image_text else '已定位原文具体位置；原图标黄，原文摘录加粗。'}
        if source_block and (source_block.get('ocr_provenance') or
                             source_block.get('evidence_status')=='ocr_pending') and query:
            import ocr_locator
            return ocr_locator.locate(source,page_number,query)
        if clip is not None:
            result.update(precision='block',boxes=_boxes(page,[clip],''),message='仅定位到来源表块，尚未确认具体原行；请核对原页。')
    return result
