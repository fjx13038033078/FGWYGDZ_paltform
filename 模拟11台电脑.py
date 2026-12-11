# -*- coding: utf-8 -*-
"""在一台电脑上模拟 11 台电脑同时启动本系统，并上传指定文件夹里的 PDF。

11 个系统只监听本机不同端口，互相不通信。每台用不同的机器标识决定从第几把密钥开始，
同时最多 2 个 AI 请求。结果写在本机 output/_web。按 Ctrl+C 会关掉这 11 个系统。
"""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import launch

ROOT = Path(__file__).resolve().parent
PDF_DIR = Path(r"C:\Users\范佳兴\Desktop\发改委\测试")
COMPUTER_COUNT = 11
BASE_PORT = 18785
LOG_DIR = ROOT / "output" / "_sim11"
DONE = {"done", "failed", "review_failed"}


def machine_id(number):
    return "sim-pc-%02d" % number


def start_offset(number):
    previous = os.environ.get("VETO_MACHINE_ID")
    os.environ["VETO_MACHINE_ID"] = machine_id(number)
    try:
        return launch.machine_offset() + 1
    finally:
        if previous is None:
            os.environ.pop("VETO_MACHINE_ID", None)
        else:
            os.environ["VETO_MACHINE_ID"] = previous


def pdfs_in(folder):
    if not folder.is_dir():
        return []
    return sorted(path for path in folder.iterdir() if path.is_file() and path.suffix.lower() == ".pdf")


def assign(files):
    groups = [[] for _ in range(COMPUTER_COUNT)]
    for index, path in enumerate(files):
        groups[index % COMPUTER_COUNT].append(path)
    return groups


def start_servers():
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    processes = []
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    for number in range(1, COMPUTER_COUNT + 1):
        env = os.environ.copy()
        env["VETO_MACHINE_ID"] = machine_id(number)
        env["PDFBLOCKS_AUTH_ENABLED"] = "0"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        log_path = LOG_DIR / ("电脑%02d.log" % number)
        log_file = open(log_path, "w", encoding="utf-8")
        process = subprocess.Popen(
            [sys.executable, "-u", "launch.py", "--host", "127.0.0.1", "--port", str(BASE_PORT + number - 1)],
            cwd=ROOT, env=env, stdout=log_file, stderr=subprocess.STDOUT, creationflags=flags,
        )
        processes.append((number, process, log_file, log_path))
    return processes


def stop_servers(processes):
    for _number, process, log_file, _path in processes:
        if process.poll() is None:
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        log_file.close()


def wait_ready(processes, seconds=180):
    pending = {number: process for number, process, _log, _path in processes}
    deadline = time.time() + seconds
    ready = set()
    while pending and time.time() < deadline:
        for number, process in list(pending.items()):
            if process.poll() is not None:
                print("电脑 %d 没有启动成功，请查看 %s" % (number, LOG_DIR / ("电脑%02d.log" % number)))
                del pending[number]
                continue
            url = "http://127.0.0.1:%d/api/health" % (BASE_PORT + number - 1)
            try:
                with urllib.request.urlopen(url, timeout=2) as response:
                    if response.status == 200:
                        ready.add(number)
                        del pending[number]
            except (OSError, urllib.error.URLError):
                pass
        if pending:
            time.sleep(1)
    for number in sorted(pending):
        print("电脑 %d 等待超过 %d 秒，仍未打开。" % (number, seconds))
    return ready


def upload(number, path):
    port = BASE_PORT + number - 1
    url = "http://127.0.0.1:%d/api/parse?async=1&name=%s" % (port, urllib.parse.quote(path.name))
    request = urllib.request.Request(url, data=path.read_bytes(), method="POST")
    try:
        with urllib.request.urlopen(request, timeout=600) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace")[:300]
        return {"ok": False, "error": "上传失败 HTTP %s %s" % (error.code, detail)}
    except urllib.error.URLError as error:
        return {"ok": False, "error": "上传失败：%s" % error.reason}
    if not body.get("ok") or not body.get("id"):
        return {"ok": False, "error": body.get("error") or "上传没有返回项目编号"}
    return {"ok": True, "id": body["id"]}


def read_progress(number, job_id):
    url = "http://127.0.0.1:%d/api/parse-progress?id=%s" % (BASE_PORT + number - 1, urllib.parse.quote(job_id))
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))
    except (OSError, urllib.error.URLError, ValueError) as error:
        return {"ok": False, "error": str(error)}


def show(jobs):
    print("-" * 72)
    for job in jobs:
        print("电脑%-2d  %s  %s%%  %s" % (
            job["pc"], job["status"], job.get("percent") or 0, job["name"]))
        if job.get("phase"):
            print("       %s" % job["phase"])
        if job.get("error") and job["status"] in DONE:
            print("       %s" % job["error"])


def main():
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else PDF_DIR
    problem = launch.keys_problem(launch.load_keys())
    if problem:
        print("密钥还没放好，模拟没有开始。")
        print(problem)
        return 1
    files = pdfs_in(folder)
    if not files:
        print("这个文件夹里没有 PDF：%s" % folder)
        return 1
    groups = assign(files)
    print("将启动 %d 个系统，上传 %d 份 PDF。" % (COMPUTER_COUNT, len(files)))
    print("文件夹：%s" % folder)
    print("11 个系统互不通信。结果写在本机 output\\_web。按 Ctrl+C 全部停止。")
    for number, group in enumerate(groups, 1):
        names = "、".join(path.name for path in group) or "（没有分到文件）"
        print("电脑 %d  端口 %d  从第 %d 把密钥开始  %s" % (
            number, BASE_PORT + number - 1, start_offset(number), names))
    processes = []
    jobs = []
    try:
        processes = start_servers()
        print("正在等待 11 个系统打开，请稍候……")
        ready = wait_ready(processes)
        if len(ready) < COMPUTER_COUNT:
            print("有系统没打开，模拟停止。")
            return 1
        alive = {number: process for number, process, _log, _path in processes}

        def submit_one(number, path):
            print("电脑 %d 正在上传 %s" % (number, path.name))
            result = upload(number, path)
            job = {"pc": number, "name": path.name, "status": "上传中", "percent": 0, "phase": "", "error": ""}
            if result.get("ok"):
                job.update(status="已提交", id=result["id"])
            else:
                job.update(status="failed", error=result.get("error") or "上传失败")
            return job

        tasks = [(number, path) for number, group in enumerate(groups, 1) for path in group]
        with ThreadPoolExecutor(max_workers=COMPUTER_COUNT) as pool:
            jobs.extend(pool.map(lambda item: submit_one(*item), tasks))
        print("上传已提交，开始查看每台电脑的进度。复核大文件会比较久。")
        while any(job["status"] not in DONE for job in jobs):
            for job in jobs:
                if job["status"] in DONE or not job.get("id"):
                    continue
                process = alive.get(job["pc"])
                if process is not None and process.poll() is not None:
                    job.update(status="failed", error="这台模拟电脑的系统已退出，请查看对应日志")
                    continue
                progress = read_progress(job["pc"], job["id"])
                if progress.get("status"):
                    job["status"] = progress["status"]
                    job["phase"] = progress.get("phase") or ""
                    job["percent"] = progress.get("percent") or 0
                    job["error"] = progress.get("error") or ""
                elif progress.get("error"):
                    job["phase"] = progress["error"]
            show(jobs)
            if any(job["status"] not in DONE for job in jobs):
                time.sleep(15)
        print("11 台模拟电脑的上传都已经结束。")
        show(jobs)
        failed = [job for job in jobs if job["status"] != "done"]
        return 1 if failed else 0
    except KeyboardInterrupt:
        print("正在关闭 11 个系统……")
        return 1
    finally:
        stop_servers(processes)


if __name__ == "__main__":
    raise SystemExit(main())
