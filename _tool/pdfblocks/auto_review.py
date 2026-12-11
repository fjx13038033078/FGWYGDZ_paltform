"""解析后自动复核；项目间并行，项目内逐项落盘。"""
import json
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from review_storage import write_json

_POOL = ThreadPoolExecutor(max_workers=3, thread_name_prefix="pdf-veto-review")
_LOCK = threading.Lock()
_ACTIVE = set()
VETO_IDS = tuple(f"V{i}" for i in range(1, 11))
REVIEW_IDS = VETO_IDS + tuple(f'S{i}' for i in range(1,16))


def pipeline_version():
    import approval_ocr,preaudit
    return approval_ocr.VERSION+'|'+preaudit.PRE_IMPLEMENTATION


def ensure_current(doc,root):
    """轮询只读，任务由解析发布后的服务进程启动。"""
    return status(doc,root)


def _path(doc, root):
    if not re.fullmatch(r'[0-9A-Za-z-]{4,40}', doc or ''):
        raise ValueError('文档编号无效')
    folder = Path(root) / doc
    if not (folder / 'blocks.json').is_file():
        raise ValueError('解析材料不存在')
    return folder / 'auto_review.json'


def _save(path, value):
    value['updated_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
    write_json(path, value, indent=2)


def status(doc, root):
    path = _path(doc, root)
    if not path.exists():
        return {'status':'not_started','label':'本材料尚未启动自动AI复核'}
    value = json.loads(path.read_text(encoding='utf-8'))
    if value.get('status') in ('queued','running') and doc not in _ACTIVE:
        value.update(status='interrupted', label='服务曾重启，自动复核中断；请运行AI复核重试未完成项')
    return value


def _tasks(doc, root):
    import audit, audit_ai, preaudit, preaudit_ai, global_review
    yield '表格五项AI复核与全局归并', lambda: global_review.run(doc, root)
    for i, item in enumerate(preaudit.run(doc)['items']):
        yield '提前批 '+item['id']+' '+item['title'], lambda i=i: preaudit_ai.run_one(doc, i)
    for question in audit.QS:
        def run_script(q=question):
            value = audit_ai.run(doc, qids=[q['qid']], out_root=root)
            return {'ok':True, 'result':value['items'][q['qid']]}
        yield '脚本 '+question['qid']+' '+question.get('title',''), run_script


def _veto_tasks(doc, root, *, full=False):
    import preaudit, preaudit_ai
    if Path(root).resolve()!=Path(preaudit.OUT_ROOT).resolve() or Path(root).resolve()!=Path(preaudit_ai.OUT_ROOT).resolve():
        raise ValueError('一票否决 AI 复核的项目存储目录不一致')
    import budget_nine
    data = budget_nine.display(preaudit.run(doc))
    items = {item.get('display_id',item['id']): (index,item['id'],item['title']) for index,item in enumerate(data['items'])}
    for display_id in REVIEW_IDS if full else VETO_IDS:
        qid = display_id
        if qid not in items:
            yield qid, lambda: {'ok':False,'error':'本次规则结果缺少该审查项'}
            continue
        index, qid, title = items[display_id]
        def run_item(index=index, qid=qid):
            result = preaudit_ai.run_one(doc, index) or {}
            if result.get('ok') is False:
                return result
            entry = result.get('result') or {}
            if qid=='V4' and entry.get('qid')==qid and entry.get('review_summary') and entry.get('execution_status')=='not_called':
                return {**result,'skipped':False}
            if (result.get('skipped') or entry.get('qid') != qid or not entry.get('attempt_id')
                    or entry.get('execution_status') in ('failed','not_called')):
                return {'ok':False,'error':result.get('reason') or '未取得该项的有效 AI 复核意见'}
            return result
        yield display_id+' '+title, run_item


def unreported_veto_ids(doc, root, state):
    """Require both a successful execution record and a receipt used by the item view."""
    completed = {item['label'].split()[0] for item in state.get('items', [])
                 if item.get('status') == 'completed' and item.get('label')}
    path = Path(root) / doc / 'pre_ai.json'
    try:
        cache = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        cache = {}
    entries = cache.get('items', cache)
    import rule_config
    display = (rule_config.load().get('review_profile') or {}).get('display_ids') or {}
    internal = {value:key for key,value in display.items()}
    expected = REVIEW_IDS if state.get('scope') == 'pre' else VETO_IDS
    return [name for name in expected if name not in completed
            or not (entry := entries.get(qid:=internal.get(name,name))) or entry.get('qid') != qid
            or not entry.get('attempt_id') or not entry.get('review_summary')
            or entry.get('execution_status')=='failed' or entry.get('execution_status')=='not_called' and qid!='V4']


def work(doc, root, prepare=None, tasks=None, *, veto_only=False, pre_only=False):
    path = _path(doc, root)
    state = {'doc':doc,'pid':os.getpid(),'status':'running','label':'正在准备复核','pipeline_version':pipeline_version(),
             'scope':'pre' if pre_only else 'veto' if veto_only else 'all',
             'total':0,'completed':0,'failed':0,'skipped':0,'items':[],
             'note':'AI调用完成不代表审核通过；模板按现有规则检查，外部/人工核验仍需补录。'}
    _save(path, state)
    try:
        if prepare:
            prepare()
        jobs = list(tasks if tasks is not None else _veto_tasks(doc,root,full=pre_only) if veto_only or pre_only else _tasks(doc,root))
        state['total'] = len(jobs)
        for label, callback in jobs:
            state['label'] = label
            state['current'] = len(state['items'])+1
            _save(path, state)
            started = time.time()
            auth_error = False
            try:
                result = callback() or {}
                auth_error = result.get('error_code')=='ai_auth'
                if result.get('ok') is False or result.get('errors') or result.get('missing_rules'):
                    raise RuntimeError(result.get('error') or json.dumps(result.get('errors') or result.get('missing_rules'), ensure_ascii=False))
                skipped = result.get('skipped', False)
                state['skipped' if skipped else 'completed'] += 1
                item = {'label':label,'status':'skipped' if skipped else 'completed', 'reason':result.get('reason','')}
            except Exception as exc:
                state['failed'] += 1
                message = re.sub(r'(?:sk-|gw-)[A-Za-z0-9_.-]+', '[密钥已隐藏]', str(exc))[:400]
                item = {'label':label,'status':'failed','reason':message}
            item['elapsed_seconds'] = round(time.time()-started,1)
            state['items'].append(item)
            if auth_error:
                state['skipped']+=len(jobs)-state['current']
                state['error']=item['reason']
                break
            _save(path, state)
        state.update(status='partial' if state['failed'] else 'completed',label='自动AI复核调用结束，有失败项待重试' if state['failed'] else '自动AI复核调用结束，请查看各项结论及待核事项')
    except Exception as exc:
        state.update(status='failed',label='自动复核启动或材料准备失败',error=type(exc).__name__+': '+str(exc)[:200])
    _save(path, state)
    return state


def start(doc, root, prepare=None, *, veto_only=False, pre_only=False):
    path = _path(doc, root)
    with _LOCK:
        if doc in _ACTIVE:
            return status(doc, root)
        queued = {'doc':doc,'pid':os.getpid(),'status':'queued','label':'自动AI复核排队中','scope':'pre' if pre_only else 'veto' if veto_only else 'all','pipeline_version':pipeline_version(),'total':0,'completed':0,'failed':0,'skipped':0,'items':[]}
        _ACTIVE.add(doc)
        try:
            _save(path, queued)
        except OSError:
            _ACTIVE.discard(doc)
            raise
    def worker():
        try:
            work(doc, root, prepare, veto_only=veto_only, pre_only=pre_only)
        except OSError:
            logging.exception("Unable to save automatic AI review for %s", doc)
            try:
                _save(path, {**queued, 'status':'failed', 'label':'AI复核记录无法保存，请检查文件权限后重试'})
            except OSError:
                logging.exception("Unable to save automatic AI review failure for %s", doc)
        finally:
            with _LOCK:
                _ACTIVE.discard(doc)
    try:
        _POOL.submit(worker)
    except RuntimeError:
        with _LOCK:
            _ACTIVE.discard(doc)
        _save(path, {'doc':doc,'status':'failed','label':'自动复核线程未能启动，请重试'})
        raise
    return queued
