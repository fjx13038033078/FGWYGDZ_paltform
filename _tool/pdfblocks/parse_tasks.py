"""Isolated PDF workers and owner-scoped status for the upload page."""
import json
import logging
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor


_POOL = ThreadPoolExecutor(max_workers=3, thread_name_prefix="pdf-parse")
_MERGE = threading.BoundedSemaphore(1)
_LOCK = threading.Lock()
_JOBS = {}
_WORKER = Path(__file__).with_name("parse_worker.py")
_CHUNK = 1024 * 1024


def receive_pdf(source, path, size):
    if size < 5 or source.read(5) != b"%PDF-":
        raise ValueError("请选择有效的 PDF 文件")
    with open(path, "wb") as output:
        output.write(b"%PDF-")
        remaining = size - 5
        while remaining:
            chunk = source.read(min(_CHUNK, remaining))
            if not chunk:
                raise ValueError("上传中断，请重新选择文件")
            output.write(chunk)
            remaining -= len(chunk)


def _command(*args, **kwargs):
    return subprocess.run([sys.executable, str(_WORKER), *map(str, args)],
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **kwargs)


def submit(owner, root, stage, source, job_id, name):
    progress = Path(root) / ".incoming" / (job_id + ".json")
    now = time.monotonic()
    with _LOCK:
        for old_id in list(_JOBS):
            if now - _JOBS[old_id].get("finished", now) > 24 * 3600:
                del _JOBS[old_id]
        job = dict(owner=owner, id=job_id, name=name, status="queued", phase="等待解析", percent=0, progress=progress)
        _JOBS[job_id] = job
    _POOL.submit(_run, job, root, stage, source)
    return get_job(owner, job_id)


def _read_status(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}

def schedule_semantic_review(doc, root):
    import auto_review
    try:
        auto_review.start(doc, root, veto_only=True)
    except Exception:
        logging.exception("Unable to schedule veto review for PDF %s", doc)
        return ["一票否决 AI"]
    return []


def review_progress(doc, root, schedule_failures=()):
    import auto_review

    veto_name = "一票否决 AI"
    labels, failures = [], []
    active = False
    percent = 98
    reviews = ((veto_name, auto_review.status, {"queued"}, {"running"}, {"completed"}),)
    for name, read, queued, running, complete in reviews:
        if name in schedule_failures:
            state = {}
        else:
            try:
                state = read(doc, root)
            except (OSError, ValueError):
                logging.exception("Unable to read %s status for PDF %s", name, doc)
                state = {}
        status = state.get("status")
        missing = (auto_review.unreported_veto_ids(doc, root, state)
                   if name == veto_name and status == "completed" else [])
        if status in queued | running:
            active = True
            detail = "排队中" if status in queued else "复核中"
            if name == veto_name and state.get("total"):
                detail += f" {len(state.get('items', []))}/{state['total']}"
        elif status in complete and not missing:
            detail = "无适用项" if status == "无需语义复核" else "已完成"
            percent = 99
        else:
            detail = "未完成"
            items = [item["label"] for item in state.get("items", []) if item.get("status") == "failed"]
            items = missing or items or state.get("missing_rules") or []
            if name in schedule_failures:
                detail = "未能启动"
            elif status in ("interrupted", "归并中断"):
                detail = "已中断"
            failures.append(f"{name}{detail}" + (f"（{'、'.join(items)}）" if items else ""))
        labels.append(name + detail)

    if active:
        return dict(status="reviewing", phase=" · ".join(labels), percent=percent)
    if failures:
        return dict(status="review_failed", phase="AI 复核未完成", percent=percent, error="；".join(failures))
    return dict(status="done", phase="解析及 AI 复核完成", percent=100)


def history_review(doc, root):
    with _LOCK:
        job = _JOBS.get(doc)
        if job and job["status"] in ("queued", "running"):
            return {"status": "reviewing"}
        failures = tuple(job.get("schedule_failures", ())) if job else ()
    return review_progress(doc, root, failures)


def has_upload_reviews(doc, root):
    folder = Path(root) / doc
    return (_read_status(folder / "auto_review.json").get("scope") in ("veto","pre")
            or _read_status(folder / "global_review_status.json").get("automatic") is True)


def retry_reviews(owner, doc, root, *, allow_saved=False):
    recovered = None
    if allow_saved and re.fullmatch(r"[0-9A-Za-z-]{4,40}", doc):
        folder = Path(root) / doc
        saved = _read_status(folder / "result.json")
        if ((saved.get("upload_requires_review") or has_upload_reviews(doc, root))
                and (folder / "blocks.json").is_file()
                and review_progress(doc, root)["status"] == "review_failed"):
            recovered = dict(owner=owner, id=doc, root=root,
                             name=(saved.get("meta") or {}).get("file_name") or doc,
                             status="review_failed", progress=Path(root) / ".incoming" / (doc + ".json"))
    with _LOCK:
        job = _JOBS.get(doc) or recovered
        if not job or job["owner"] != owner or job["status"] != "review_failed":
            return None
        _JOBS[doc] = job
        job.pop("error", None)
        job.pop("finished", None)
        job.update(status="running", phase="正在重新提交 AI 复核", percent=98)
    failures = schedule_semantic_review(doc, root)
    with _LOCK:
        job.update(status="reviewing", schedule_failures=failures)
    return get_job(owner, doc)


def _run(job, root, stage, source):
    with _LOCK:
        job.update(status="running", phase="正在打开 PDF", percent=3)
    try:
        run = _command("parse", root, stage, source, job["id"], job["name"], job["progress"])
        stored = _read_status(job["progress"])
        if run.returncode:
            raise RuntimeError(stored.get("error") or "解析进程异常退出，请重试")
        schedule_failures = schedule_semantic_review(job["id"], root)
        with _LOCK:
            job.update(status="reviewing", phase="正在读取 AI 复核进度", percent=98,
                       root=root, schedule_failures=schedule_failures)
    except Exception as exc:
        with _LOCK:
            job.update(status="failed", phase="解析失败", error=str(exc))
        # stage is created by the upload handler exclusively for this worker.
        shutil.rmtree(stage, ignore_errors=True)
    finally:
        with _LOCK:
            if job["status"] == "failed":
                job["finished"] = time.monotonic()
        job["progress"].unlink(missing_ok=True)


def get_job(owner, job_id):
    with _LOCK:
        job = _JOBS.get(job_id)
        if not job or job["owner"] != owner:
            return None
        snapshot = dict(job)
    if snapshot["status"] == "reviewing":
        update = review_progress(job_id, snapshot["root"], snapshot["schedule_failures"])
        with _LOCK:
            if job["status"] == "reviewing":
                job.update(update)
                if job["status"] != "reviewing":
                    job["finished"] = time.monotonic()
            snapshot = dict(job)
    public = {k: v for k, v in snapshot.items()
              if k not in ("owner", "progress", "finished", "root", "schedule_failures")}
    if snapshot["status"] == "running":
        status = _read_status(snapshot["progress"])
        public.update({k: status[k] for k in ("phase", "percent", "page", "pages") if k in status})
    return public


def recent_jobs(owner):
    with _LOCK:
        ids = [key for key, job in _JOBS.items() if job["owner"] == owner]
        active = [key for key in ids if _JOBS[key]["status"] in ("queued", "running", "reviewing")]
        finished = [key for key in ids if key not in active][-12:]
    return [job for key in finished + active if (job := get_job(owner, key))]


def merge_request(handler, root, max_bytes):
    """Read a four-byte length, UTF-8 file manifest, and the PDFs in order."""
    sending = False
    try:
        length = int(handler.headers.get("Content-Length") or 0)
        if not 4 < length <= max_bytes + 32772:
            raise ValueError("合并前的 PDF 总大小须在 200 MB 以内")
        header_size = int.from_bytes(handler.rfile.read(4), "big")
        if not 0 < header_size <= min(32768, length - 4):
            raise ValueError("合并文件列表无效")
        sizes = json.loads(handler.rfile.read(header_size))
        if (not isinstance(sizes, list) or not 2 <= len(sizes) <= 50
                or any(type(size) is not int or size < 5 for size in sizes)
                or sum(sizes) != length - 4 - header_size or sum(sizes) > max_bytes):
            raise ValueError("请选择 2–50 份 PDF，总大小须在 200 MB 以内")
        parent = Path(root) / ".incoming"
        parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="merge-", dir=parent) as temporary:
            folder = Path(temporary)
            sources = [folder / f"{n}.pdf" for n in range(len(sizes))]
            for path, size in zip(sources, sizes):
                receive_pdf(handler.rfile, path, size)
            merged = folder / "merged.pdf"
            with _MERGE:
                run = _command("merge", merged, *sources, capture_output=True, text=True, encoding="utf-8",
                               env={**os.environ, "PYTHONIOENCODING": "utf-8"})
            if run.returncode:
                raise ValueError(run.stderr.strip() or "PDF 合并失败")
            if merged.stat().st_size > max_bytes:
                raise ValueError("合并后的 PDF 超过 200 MB 解析上限")
            with merged.open("rb") as source:
                handler.send_response(200)
                handler.send_header("Content-Type", "application/pdf")
                handler.send_header("Content-Length", str(merged.stat().st_size))
                handler.end_headers()
                sending = True
                shutil.copyfileobj(source, handler.wfile, _CHUNK)
    except (ValueError, OSError) as exc:
        handler.close_connection = True
        if not sending:
            handler._send_json({"ok":False,"error":str(exc)},400)
