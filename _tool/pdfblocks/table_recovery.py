"""补提旧批次误当图纸的横向数字估算表，原始PDF和blocks不改写。"""
import json,re
from pathlib import Path

def recover(folder):
    import fitz
    from kytool.extract import normalize_rotated_page,has_table_signature,find_tables,extract_text_blocks,extract_table_blocks
    from kytool.pdfdoc import PageInfo
    import scan_review
    folder=Path(folder);source=folder/'source.pdf';original=json.loads((folder/'blocks.json').read_text(encoding='utf-8'))
    blocks=original['blocks'] if isinstance(original,dict) else original
    existing={b['page_pdf'] for b in blocks if b['type']=='table'}
    extra=[];pages=[]
    with fitz.open(source) as doc:
        for index in range(len(doc)):
            if index+1 in existing:continue
            if not has_table_signature(doc[index].get_text('text')):continue
            page,temporary=normalize_rotated_page(doc,index)
            try:
                tables=find_tables(page)
                if not tables:continue
                info=PageInfo(index+1,None,page.rect.width,page.rect.height,len(page.get_text('text')),True,0,len(page.get_drawings()))
                docid=next((b.get('doc_id') for b in blocks if b.get('doc_id')),folder.name)
                text_blocks=extract_text_blocks(page,info,docid,table_rects=[fitz.Rect(t['bbox']) for t in tables])
                table_blocks=extract_table_blocks(page,info,docid,tables=tables)
                converted=[b.to_dict() for b in text_blocks+table_blocks]
                for b in converted:b['recovery_origin']='横向表格页面已内存归正；原PDF未改写'
                extra.extend(converted);pages.append(index+1)
            finally:
                if temporary is not None:temporary.close()
    result={'source_fingerprint':scan_review.fingerprint(folder),'pages':pages,'blocks':extra,'status':'数字横向表补提完成','table_count':sum(b['type']=='table' for b in extra)}
    p=folder/'table_recovery.json'
    previous=json.loads(p.read_text(encoding='utf-8')) if p.exists() else None
    p.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    if pages and previous!=result:scan_review.invalidate_reviews(folder)
    return result

def augment(blocks,folder):
    import scan_review
    if not (Path(folder)/'source.pdf').exists():return list(blocks)
    p=Path(folder)/'table_recovery.json'
    if not p.exists():return list(blocks)
    data=json.loads(p.read_text(encoding='utf-8'))
    if data.get('source_fingerprint')!=scan_review.fingerprint(folder):return list(blocks)
    pages=set(data['pages'])
    return [b for b in blocks if b.get('page_pdf') not in pages]+data['blocks']
