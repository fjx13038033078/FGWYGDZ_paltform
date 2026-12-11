# -*- coding: utf-8 -*-
"""PDF → 成型文字块：本地网页服务。

用法：
    python _tool\\pdfblocks\\server.py            # 只听 127.0.0.1
    python _tool\\pdfblocks\\server.py --open     # 启动后自动开浏览器

接口：
    GET  /                  界面
    POST /api/parse?name=x   body = PDF 原始字节
    GET  /api/latest        最近一次解析结果（调试/演示）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
import time
import traceback
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit, quote

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
# 原包携带的是 Windows 二进制依赖；Linux/Docker 必须使用 requirements 安装的包。
if os.name == "nt" and os.environ.get("PDFBLOCKS_USE_VENDOR", "1") != "0":
    sys.path.insert(0, os.path.join(ROOT, "_vendor"))
# 独立的官方兼容引擎优先于原包携带的二进制文件。
engine_dir = os.path.join(ROOT, "_pdfengine")
if os.name == "nt" and os.path.isdir(engine_dir):
    sys.path.insert(0, engine_dir)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, HERE)

import parse_tasks
import audit  # noqa: E402
import render  # noqa: E402
from kytool import pipeline  # noqa: E402

OUT_ROOT = os.path.join(ROOT, "output", "_web")
MAX_BYTES = 500 * 1024 * 1024
MAX_MERGE_BYTES = 200 * 1024 * 1024

class ExclusiveHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        if os.name == 'nt':
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()
_SAFE = re.compile(r"[\\/:*?\"<>|\r\n\t]")
_BLOCK_CACHE: dict[str, list] = {}
_BLOCK_CACHE_STAMPS = {}


_FIELD_SYNONYMS = {
    "建安费": ["工程费用", "建筑安装工程费", "建安工程费", "建安费"],
    "中央资金": ["中央预算内", "中央财政", "专项资金", "申请中央"],
    "劳务报酬": ["劳务报酬", "农民工劳务报酬", "人工费"],
    "总投资": ["总投资", "投资估算", "概算总投资"],
}


def _extract_locate_terms(query_text):
    """从引用片段或字段摘要中提取适合 PDF 精准定位的数值与业务字段词。"""
    s = re.sub(r"\s+", " ", str(query_text or "")).strip()
    if not s:
        return []
    terms = []
    # 1. 提取带小数的金额/比例/数值（最具区分度）
    for num in re.findall(r"\d+(?:\.\d+)?", s):
        if len(num) >= 2 and num not in terms:
            terms.append(num)
            if "." in num and num.endswith("0"):
                trimmed = num.rstrip("0").rstrip(".")
                if trimmed and trimmed not in terms:
                    terms.append(trimmed)
            # 如 137.30 可能是 137.299 四舍五入，保留前一位小数前缀供 PDF 搜索
            if "." in num and len(num.split(".")[1]) >= 2:
                prefix = num.split(".")[0] + "." + num.split(".")[1][0]
                if len(prefix) >= 4 and prefix not in terms:
                    terms.append(prefix)
    # 2. 去掉页码标记，拆分中文短语并补充同义字段名
    cleaned = re.sub(r"p\d+", "", s)
    for k, syns in _FIELD_SYNONYMS.items():
        if k in cleaned:
            for syn in syns:
                if syn not in terms:
                    terms.append(syn)
    for part in re.split(r"[：:，,。；;、|\n（）()\[\]【】\s]+", cleaned):
        part = part.strip()
        if 2 <= len(part) <= 24 and part not in terms:
            terms.append(part)
    compact = re.sub(r"\s+", "", cleaned)
    if 4 <= len(compact) <= 28 and compact not in terms:
        terms.insert(0, compact)
    return terms[:14]


def _locate_text_boxes(doc, page_no, query_text):
    """返回某物理页上匹配字段的归一化百分比坐标框 [{x,y,w,h,text}]。"""
    terms = _extract_locate_terms(query_text)
    if not terms:
        return []
    boxes = []
    page_size=None
    src = os.path.join(OUT_ROOT, doc, "source.pdf")
    if os.path.isfile(src):
        try:
            import fitz
            with fitz.open(src) as pdf:
                if 1 <= page_no <= len(pdf):
                    page = pdf[page_no - 1]
                    pw = float(page.rect.width) or 1.0
                    ph = float(page.rect.height) or 1.0
                    page_size=(pw,ph)
                    seen = set()
                    for term in terms:
                        rects = page.search_for(term)
                        for hit in rects[:8]:
                            # search_for uses unrotated PDF space; the JPEG uses display space.
                            r=(hit * page.rotation_matrix) & page.rect
                            if r.is_empty:continue
                            key = (round(r.x0 / 4), round(r.y0 / 4), round(r.x1 / 4), round(r.y1 / 4))
                            if key in seen:
                                continue
                            seen.add(key)
                            boxes.append({
                                "x": round(max(0.0, (r.x0 - 2) / pw * 100), 2),
                                "y": round(max(0.0, (r.y0 - 2) / ph * 100), 2),
                                "w": round((min(pw,r.x1+2)-max(0,r.x0-2)) / pw * 100, 2),
                                "h": round((min(ph,r.y1+2)-max(0,r.y0-2)) / ph * 100, 2),
                                "text": term,
                            })
                        if len(boxes) >= 14:
                            break
        except Exception:
            pass
    if not boxes:
        try:
            blks = _doc_blocks(doc)
            page_blks = [b for b in blks if int(b.get("page_pdf") or 0) == page_no and isinstance(b.get("bbox"), list) and len(b["bbox"]) == 4]
            if page_blks:
                # The parser normalizes rotated pages before emitting block bboxes.
                pw,ph=page_size or (max(595.0,max(float(b["bbox"][2]) for b in page_blks)),
                                    max(842.0,max(float(b["bbox"][3]) for b in page_blks)))
                for b in page_blks:
                    bt = re.sub(r"\s+", "", str(b.get("text") or ""))
                    if any(t in bt for t in terms[:8]):
                        x0, y0, x1, y1 = [float(v) for v in b["bbox"]]
                        x0,y0=max(0,x0),max(0,y0)
                        x1,y1=min(pw,x1),min(ph,y1)
                        if x1<=x0 or y1<=y0:continue
                        boxes.append({
                            "x": round(max(0.0, x0 / pw * 100), 2),
                            "y": round(max(0.0, y0 / ph * 100), 2),
                            "w": round((x1 - x0) / pw * 100, 2),
                            "h": round((y1 - y0) / ph * 100, 2),
                            "text": terms[0],
                        })
                        if len(boxes) >= 6:
                            break
        except Exception:
            pass
    return boxes


def _doc_blocks(doc: str):
    """按解析批次读 blocks.json，进程内缓存（24 个问题共用一份）。"""
    paths=[os.path.join(OUT_ROOT,doc,name) for name in ('blocks.json','result.json','scan_review.json','table_recovery.json')]
    stamp=tuple((os.stat(path).st_mtime_ns,os.stat(path).st_size) if os.path.isfile(path) else None for path in paths)
    if doc in _BLOCK_CACHE and _BLOCK_CACHE_STAMPS.get(doc)==stamp:
        return _BLOCK_CACHE[doc]
    data = audit.load_blocks(doc, OUT_ROOT)
    _BLOCK_CACHE[doc] = data["blocks"] if isinstance(data, dict) else data
    _BLOCK_CACHE_STAMPS[doc]=stamp
    return _BLOCK_CACHE[doc]



VETO_GET = {
    "/", "/index.html", "/login.html", "/accounts.html", "/rules.html",
    "/portal.css", "/portal.js", "/workbench-theme.css", "/review-desk.js",
    "/review-desk.css", "/review-shell.css", "/table-review-ui.js",
    "/api/auth/status", "/api/health", "/api/accounts", "/api/history",
    "/api/review-session", "/api/review-export", "/api/pre", "/api/pre/ai",
    "/api/pre/veto-export", "/api/auto-review", "/api/batch-summary",
    "/api/parse-progress", "/api/latest", "/api/source-pdf", "/api/locate", "/api/asset",
    "/api/rules", "/api/template", "/api/template/check", "/api/ocr/status",
    "/api/audit/meta", "/api/audit/one", "/api/audit/ai",
}
VETO_POST = {
    "/api/auth/login", "/api/auth/setup", "/api/auth/logout", "/api/accounts",
    "/api/parse", "/api/pdf-merge", "/api/parse-review-retry", "/api/veto-ai/start",
    "/api/review-session", "/api/pre/adjust", "/api/rules", "/api/rules/import-xlsx",
    "/api/rules/preview", "/api/rules/chat-edit", "/api/template",
}

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "PDFBlocks/1.0"

    # 静默默认访问日志
    def log_message(self, fmt, *args):
        pass

    # -------------------------------------------------------------- 输出
    def _send_bytes(self, data: bytes, ctype: str, code: int = 200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('X-Frame-Options','SAMEORIGIN')
        for name,value in getattr(self,'extra_headers',[]):self.send_header(name,value)
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _send_json(self, obj, code: int = 200):
        if code==200 and isinstance(obj,dict):
            route=urlsplit(self.path).path
            if route=='/api/pre' and isinstance(obj.get('items'),list):
                import remediation
                # 提前批保留原版原因、证据及核算过程，不再套用表格专项整改重写。
                pass
            elif route=='/api/audit/one' and isinstance(obj.get('result'),dict):
                import remediation
                remediation.enrich_item(obj['result'],'audit');obj['result']['detail']=obj['result']['reason']
        self._send_bytes(json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                         "application/json; charset=utf-8", code)

    # -------------------------------------------------------------- GET
    def _local_setup(self):
        return self.client_address[0] in ('127.0.0.1','::1') and urlsplit('http://'+self.headers.get('Host','')).hostname in ('localhost','127.0.0.1','::1') and not any(self.headers.get(k) for k in ('Forwarded','X-Forwarded-For','CF-Connecting-IP','X-Real-IP'))

    def _authorize(self,path):
        if os.environ.get('PDFBLOCKS_AUTH_ENABLED','1')!='1':
            self.user={'name':'本机审查','role':'admin'}
            return True
        import portal_auth
        self.user=portal_auth.session(self.headers.get('Cookie'))
        if not self.user:
            self.close_connection=True
            if path.startswith('/api/'):self._send_json({'ok':False,'error':'请先登录'},401)
            else:
                self.extra_headers=[('Location','/login.html')];self._send_bytes(b'', 'text/plain',302)
            return False
        protected=path.startswith(('/api/rules','/api/table-rules','/api/accounts')) or path in ('/rules.html','/table-rules.html') or (self.command=='POST' and path=='/api/template')
        if protected and self.user['role']!='admin':self.close_connection=True;self._send_json({'ok':False,'error':'仅管理员可维护规则和账号'},403);return False
        return True

    def do_GET(self):
        parts = urlsplit(self.path)
        path = parts.path
        if path not in VETO_GET:
            self._send_json({"ok":False,"error":"此子系统仅提供一票否决自查"},404)
            return
        for key in ("doc", "id"):
            supplied = (parse_qs(parts.query).get(key) or [""])[0]
            if supplied and not re.fullmatch(r"[0-9A-Za-z-]{4,40}", supplied):
                self._send_json({"ok":False,"error":"项目编号无效"},400)
                return
        import portal_auth
        if path in ('/login.html','/portal.css','/portal.js','/workbench-theme.css','/accounts.html'):
            if path=='/accounts.html' and not self._authorize('/api/accounts'):return
            filename=path.lstrip('/')
            with open(os.path.join(HERE,filename),'rb') as f:self._send_bytes(f.read(), 'text/css; charset=utf-8' if filename.endswith('.css') else 'application/javascript; charset=utf-8' if filename.endswith('.js') else 'text/html; charset=utf-8')
            return
        if path=='/api/auth/status':self._send_json({'ok':True,'enabled':os.environ.get('PDFBLOCKS_AUTH_ENABLED','1')=='1','initialized':portal_auth.initialized(),'user':portal_auth.session(self.headers.get('Cookie')),'local_setup':self._local_setup()});return
        if not self._authorize(path):return
        if path in ('/api/pre/ai','/api/audit/ai') and (parse_qs(parts.query).get('i') or [''])[0]!='':
            import auto_review
            doc=(parse_qs(parts.query).get('doc') or [''])[0]
            if doc and doc in auto_review._ACTIVE:
                self._send_json({'ok':False,'error':'本材料自动AI复核正在运行，进度见上方；结束后可重试失败项。'},409)
                return
        if path=='/api/auto-review':
            try:
                import auto_review
                doc=(parse_qs(parts.query).get('doc') or [''])[0]
                self._send_json({'ok':True,**auto_review.status(doc,OUT_ROOT)})
            except (ValueError,OSError) as exc:self._send_json({'ok':False,'error':str(exc)},400)
            return
        if path=='/api/pre/veto-export':
            try:
                import review_session,veto_report
                params=parse_qs(parts.query);doc=(params.get('doc') or [''])[0]
                data=review_session.classic_result(doc,OUT_ROOT)
                import auto_review
                try:
                    data['auto_veto_review']=auto_review.status(doc,OUT_ROOT)
                except (ValueError,OSError):
                    pass
                report=veto_report.render(data,'http://'+self.headers.get('Host','127.0.0.1:8771'))
                self.extra_headers=[('Content-Disposition',"attachment; filename*=UTF-8''"+quote('一票否决审查结论_'+doc+'.xlsx'))]
                self._send_bytes(report,veto_report.MIME);return
            except (ValueError,FileNotFoundError) as exc:self._send_json({'ok':False,'error':str(exc)},400);return
            except Exception as exc:
                traceback.print_exc();self._send_json({'ok':False,'error':'一票否决表格导出失败：'+str(exc)[:200]},500);return
        if path in ('/api/review-session','/api/review-export'):
            try:
                import review_session
                params=parse_qs(parts.query);doc=(params.get('doc') or [''])[0];mode=(params.get('mode') or ['pre'])[0]
                if mode not in ("pre", "audit", "tpl"):raise ValueError("审查类别无效")
                if path=="/api/review-export" and mode!="pre":raise ValueError("请在提前批评审导出 Word 或 Excel")
                session=review_session.get(doc,mode,OUT_ROOT)
                if path=='/api/review-session':self._send_json(session);return
                import review_exports
                data,mime,filename=review_exports.render(session,(params.get('format') or ['docx'])[0])
                self.extra_headers=[('Content-Disposition',"attachment; filename*=UTF-8''"+quote(filename))]
                self._send_bytes(data,mime);return
            except (ValueError,FileNotFoundError) as exc:self._send_json({'ok':False,'error':str(exc)},400);return
            except Exception as exc:
                traceback.print_exc();self._send_json({'ok':False,'error':'审查会话或导出失败：'+str(exc)[:200]},500);return
        if path=='/api/accounts':self._send_json({'ok':True,'users':portal_auth.users()});return
        if path == "/api/parse-progress":
            query=parse_qs(parts.query)
            job_id=(query.get('id') or [''])[0]
            if not job_id:
                self._send_json({"ok":True,"jobs":parse_tasks.recent_jobs(self.user['name'])})
                return
            job=parse_tasks.get_job(self.user['name'],job_id)
            self._send_json({"ok":bool(job),**(job or {"error":"未找到此解析任务"})},200 if job else 404)
            return
        if path in ("/", "/index.html"):
            p = os.path.join(HERE, "index.html")
            with open(p, "rb") as f:
                self._send_bytes(f.read(), "text/html; charset=utf-8")
        elif path == "/api/health":
            self._send_json({"ok": True, "service": "ndrc-grassroots-veto",
                             "rule_version": __import__("rule_config").load().get("rule_version")})
        elif path == "/rules.html":
            p = os.path.join(HERE, "rules_editor.html")
            with open(p, "rb") as f:
                self._send_bytes(f.read(), "text/html; charset=utf-8")
        elif path in ("/table-review.html", "/table-rules.html"):
            with open(os.path.join(HERE, path.lstrip("/")), "rb") as fh:
                self._send_bytes(fh.read(), "text/html; charset=utf-8")
        elif path in ('/table-review-ui.js','/review-desk.js','/review-desk.css','/review-shell.css'):
            with open(os.path.join(HERE,path[1:]),'rb') as fh:
                mime='text/css' if path.endswith('.css') else 'application/javascript'
                self._send_bytes(fh.read(),mime+'; charset=utf-8')
        elif path == "/api/table-rules":
            import table_rules
            self._send_json({"ok": True, "config": table_rules.load()})
        elif path == '/api/table-review/global':
            query=parse_qs(parts.query)
            doc=(query.get('doc') or [''])[0]
            if not re.fullmatch(r'[0-9A-Za-z-]{4,40}',doc):self._send_json({'ok':False,'error':'无效文档编号'},400);return
            import global_review
            state=global_review.status(doc,OUT_ROOT)
            if query.get('view')!=['status']:
                import table_review
                report=table_review.run(doc,OUT_ROOT)
                final=global_review.load(report,table_review.cached_ai_reviews(report,OUT_ROOT),OUT_ROOT)
                state.update(completed_rules=len((final or {}).get('rules',{})),result=final)
            self._send_json({'ok':True,**state})
        elif path == '/api/table-review/scan':
            doc=(parse_qs(parts.query).get('doc') or [''])[0]
            if not re.fullmatch(r'[0-9A-Za-z-]{4,40}',doc):self._send_json({'ok':False,'error':'无效文档编号'},400);return
            import scan_review,table_review
            result=scan_review.load(os.path.join(OUT_ROOT,doc))
            self._send_json({'ok':True,'doc':doc,**json.loads(table_review.safe_text(json.dumps(result,ensure_ascii=False)))})
        elif path == "/api/table-review":
            query=parse_qs(parts.query)
            doc = (query.get("doc") or [""])[0] or (_latest_result() or {}).get("id", "")
            try:
                if query.get('view')==['summary']:
                    import review_session
                    self._send_json({'ok':True,**review_session.table_score_summary(doc,OUT_ROOT)})
                    return
                import table_review
                data = table_review.run(doc, OUT_ROOT)
                data['ai_reviews'] = table_review.cached_ai_reviews(data, OUT_ROOT)
                for review in data['ai_reviews']:
                    target=review.get('target',{})
                    if target.get('type')=='review_item':
                        subject=next((s for s in data['specialized_items'] if s['id']==target.get('id')),None)
                        if subject:table_review.attach_subject_ai(subject,review)
                import global_review
                data['global_review']=global_review.load(data,data['ai_reviews'],OUT_ROOT)
                if data['global_review']:
                    for subject in data['specialized_items']:global_review.attach(subject,data['global_review'])
                full = next((r for r in data['ai_reviews'] if r.get('target',{}).get('type')=='all'), None)
                if full: data['ai'] = full
                self._send_json({"ok": True, **data})
            except (ValueError, OSError) as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
        elif path == "/api/locate":
            q = parse_qs(parts.query)
            doc = (q.get("doc") or [""])[0]
            try:
                page_no = int((q.get("page") or ["1"])[0])
            except ValueError:
                page_no = 1
            query_text = (q.get("q") or [""])[0].strip()
            block_id=(q.get('block') or [''])[0]
            if not re.fullmatch(r"[0-9A-Za-z-]{4,40}", doc):
                self._send_json({"ok": False, "error": "无效文档编号"}, 400)
                return
            try:
                if block_id:
                    import evidence_locator
                    raw_row=(q.get('row') or [''])[0]
                    row=int(raw_row) if raw_row else None
                    import approval_ocr
                    folder=os.path.join(OUT_ROOT,doc)
                    locate_blocks=_doc_blocks(doc)
                    if not any(b.get('page_pdf')==page_no and b.get('block_id')==block_id for b in locate_blocks):
                        if block_id in (f'p{page_no:04d}-preocr',f'p{page_no:04d}-ocrtext'):
                            import scan_review
                            scanned=next((p for p in scan_review.load(folder).get('pages',[])
                                          if p.get('page')==page_no and p.get('status')=='OCR已提取'),{})
                            if scanned.get('text'):
                                locate_blocks=locate_blocks+[dict(block_id=block_id,page_pdf=page_no,
                                    type='text',text=scanned['text'],ocr_provenance={'confirmed':bool(scanned.get('confirmed'))})]
                        else:
                            locate_blocks=locate_blocks+approval_ocr.blocks(folder)+approval_ocr.review_blocks(folder,locate_blocks)
                    located=evidence_locator.locate(os.path.join(folder,'source.pdf'),locate_blocks,page_no,query_text,block_id,row)
                    self._send_json({'ok':True,'doc':doc,'page':page_no,**located})
                    return
                if (q.get('ocr') or [''])[0]=='1' and query_text:
                    import ocr_locator
                    source=os.path.join(OUT_ROOT,doc,'source.pdf')
                    self._send_json({'ok':True,'doc':doc,'page':page_no,
                                     **ocr_locator.locate(source,page_no,query_text)})
                    return
                boxes = _locate_text_boxes(doc, page_no, query_text)
                self._send_json({"ok": True, "doc": doc, "page": page_no, "boxes": boxes})
            except Exception as exc:  # noqa: BLE001
                self._send_json({"ok": False, "error": str(exc)}, 500)
            return
        elif path == "/api/ocr/status":
            import ocr
            self._send_json({"ok": True, "ocr": ocr.backend_status()})
        elif path == "/api/batch-summary":
            try:
                import review_session
                base = OUT_ROOT
                rows = []
                unavailable = []
                names = sorted(os.listdir(base), reverse=True) if os.path.isdir(base) else []
                for n in names:
                    rp = os.path.join(base, n, "result.json")
                    bp = os.path.join(base, n, "blocks.json")
                    if not (os.path.isfile(rp) and os.path.isfile(bp)):
                        continue
                    if len(rows) + len(unavailable) >= 30:
                        break
                    try:
                        with open(rp, encoding="utf-8") as _fh:
                            meta = json.load(_fh)
                        pre = review_session.get(n, "pre", base)
                        by_id = {x["id"]: x for x in pre["items"]}
                        veto = pre["veto_conclusion"]
                        v_risk = [x["id"] for x in pre["items"] if x["category"] == "否决" and
                                  (x["status"] == "fail" or x["id"] in veto["high_risk_ids"])]
                        pages_info = meta.get("pages") or []
                        scan_cnt = sum(1 for pg in pages_info if isinstance(pg, dict) and pg.get("needs_ocr"))
                        rows.append({
                            "doc": n,
                            "name": (meta.get("meta") or {}).get("file_name") or n,
                            "pages": (meta.get("meta") or {}).get("page_count") or len(pages_info),
                            "scan_pages": scan_cnt,
                            "veto_fail": pre["summary"]["veto_fail"],
                            "veto_high_risk": pre["summary"].get("veto_high_risk", 0),
                            "veto_risk_ids": v_risk,
                            "confirmed_veto_ids": veto["confirmed_veto_ids"],
                            "veto_pending_ids": veto["pending_ids"],
                            "v1_summary": (by_id.get("V1") or {}).get("reason", "")[:90],
                            "v7_summary": (by_id.get("V7") or {}).get("reason", "")[:90],
                        })
                    except Exception:
                        unavailable.append(n)
                rows.sort(key=lambda r: (-len(r["confirmed_veto_ids"]), -r["veto_high_risk"],
                                         -len(r["veto_pending_ids"]), r["name"], r["doc"]))
                self._send_json({"ok": True, "count": len(rows), "items": rows, "unavailable_docs": unavailable})
            except Exception as exc:  # noqa: BLE001
                self._send_json({"ok": False, "error": f"多项目汇总失败：{exc}"}, 500)
        elif path == "/api/rules":
            try:
                import rule_config
                import audit_ai
                import ocr
                sample_docs = []
                if os.path.isdir(OUT_ROOT):
                    for n in sorted(os.listdir(OUT_ROOT), reverse=True)[:15]:
                        rp = os.path.join(OUT_ROOT, n, "result.json")
                        if os.path.isfile(rp) and os.path.isfile(os.path.join(OUT_ROOT, n, "blocks.json")):
                            try:
                                with open(rp, encoding="utf-8") as _fh:
                                    rj = json.load(_fh)
                                sample_docs.append({"id": n, "name": (rj.get("meta") or {}).get("file_name") or n,
                                                    "pages": (rj.get("meta") or {}).get("page_count") or 0})
                            except Exception:
                                continue
                self._send_json({
                    "ok": True,
                    "config": rule_config.load(),
                    "ai_status": {**audit_ai.ai_settings(), "key_configured": audit_ai.key_configured()},
                    "ocr_status": ocr.backend_status(),
                    "sample_docs": sample_docs,
                })
            except Exception as exc:  # noqa: BLE001
                self._send_json({"ok": False, "error": f"规则读取失败：{exc}"}, 500)
        elif path == "/api/latest":
            q0 = parse_qs(parts.query)
            want = (q0.get("id") or [""])[0]
            latest = _result_of(want) if want else _latest_result()
            if latest is None:
                self._send_json({"ok": False, "error": "还没有解析记录"}, 404)
            else:
                self._send_json(latest)
        elif path == "/api/source-pdf":
            doc = (parse_qs(parts.query).get("doc") or [""])[0]
            if not _ASSET_DOC.fullmatch(doc):
                self._send_json({"ok": False, "error": "批次编号无效"}, 400)
                return
            try:
                source = open(os.path.join(OUT_ROOT, doc, "source.pdf"), "rb")
            except FileNotFoundError:
                self._send_json({"ok": False, "error": "原始 PDF 未保留，请重新上传"}, 404)
                return
            with source:
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.send_header("Content-Length", str(os.fstat(source.fileno()).st_size))
                self.send_header("Content-Disposition", 'attachment; filename="source.pdf"')
                self.end_headers()
                shutil.copyfileobj(source, self.wfile)
        elif path == "/api/asset":
            q = parse_qs(parts.query)
            doc = (q.get("doc") or [""])[0]
            f = (q.get("f") or [""])[0]
            fp = _asset_path(doc, f) or _render_asset(doc, f)
            if not fp:
                self._send_json({"ok": False, "error": "not found"}, 404)
            else:
                with open(fp, "rb") as fh:
                    self._send_bytes(fh.read(), "image/jpeg")
        elif path == "/api/pre":
            q = parse_qs(parts.query)
            doc = (q.get("doc") or [""])[0]
            if not doc:
                latest = _latest_result()
                doc = (latest or {}).get("id", "")
            if not doc:
                self._send_json({"ok": False, "error": "还没有解析记录"}, 404)
                return
            try:
                import review_session
                data=review_session.classic_result(doc,OUT_ROOT)
            except FileNotFoundError:
                self._send_json({"ok": False, "error": "找不到该批次结果"}, 404)
                return
            except Exception as exc:  # noqa: BLE001
                traceback.print_exc()
                self._send_json({"ok": False, "error": f"评审失败：{exc}"}, 500)
                return
            self._send_json({"ok": True, **data})

        elif path == "/api/history":
            out = []
            base = OUT_ROOT
            try:
                names = os.listdir(base)
            except OSError:
                names = []
            completed = []
            for n in names:
                rp = os.path.join(base, n, "result.json")
                try:
                    completed.append((os.path.getmtime(rp), n, rp))
                except OSError:
                    pass
            for mtime, n, rp in sorted(completed, reverse=True):
                try:
                    with open(rp, encoding="utf-8") as fh:
                        r = json.load(fh)
                    requires_review = r.get("upload_requires_review") or parse_tasks.has_upload_reviews(n, base)
                    review = parse_tasks.history_review(n, base) if requires_review else {}
                    if review.get("status") == "reviewing":
                        continue
                    st = r.get("stats") or {}
                    out.append({
                        "id": n,
                        "name": (r.get("meta") or {}).get("file_name") or n,
                        "pages": (r.get("meta") or {}).get("page_count") or len(r.get("pages") or []),
                        "tables": st.get("tables") or 0,
                        "images": st.get("images") or 0,
                        "mtime": time.strftime("%m-%d %H:%M", time.localtime(mtime)),
                        "review_incomplete": review.get("status") == "review_failed",
                        "can_retry_review": review.get("status") == "review_failed" ,
                    })
                except Exception:
                    continue
            self._send_json({"ok": True, "items": out})
        elif path == "/api/tables":
            q = parse_qs(parts.query)
            doc = (q.get("doc") or [""])[0]
            if not doc:
                latest = _latest_result()
                doc = (latest or {}).get("id", "")
            fp = os.path.join(ROOT, "output", "_web", doc, "tables.json")
            if not doc or not os.path.exists(fp):
                self._send_json({"ok": False, "error": "还没有表格结构"}, 404)
                return
            try:
                with open(fp, encoding="utf-8") as fh:
                    tbs = json.load(fh)
                self._send_json({"ok": True, "doc": doc, "count": len(tbs), "tables": tbs})
            except Exception as exc:  # noqa: BLE001
                self._send_json({"ok": False, "error": str(exc)}, 500)
        elif path == "/api/pre/ai":
            q = parse_qs(parts.query)
            doc = (q.get("doc") or [""])[0]
            if not doc:
                latest = _latest_result()
                doc = (latest or {}).get("id", "")
            if not doc:
                self._send_json({"ok": False, "error": "还没有解析记录"}, 404)
                return
            try:
                import preaudit_ai
                i = int((q.get("i") or ["0"])[0])
                force = (q.get("force") or ["0"])[0] == "1"
                out = preaudit_ai.run_one(doc, i, force)
            except Exception as exc:  # noqa: BLE001
                traceback.print_exc()
                self._send_json({"ok": False, "error": f"AI 调用失败：{exc}"}, 502)
                return
            self._send_json(out)

        elif path in ("/api/audit/meta", "/api/audit/one", "/api/audit/ai"):
            q = parse_qs(parts.query)
            doc = (q.get("doc") or [""])[0]
            if not doc:
                latest = _latest_result()
                doc = (latest or {}).get("id", "")
            if not doc:
                self._send_json({"ok": False, "error": "还没有解析记录"}, 404)
                return
            try:
                blocks = _doc_blocks(doc)
            except FileNotFoundError:
                self._send_json({"ok": False, "error": "找不到该批次的 blocks.json"}, 404)
                return
            if path == "/api/audit/meta":
                self._send_json({"ok": True, "doc": doc, "questions": audit.meta()})
            elif path == "/api/audit/ai":
                try:
                    import audit_ai
                except ImportError:
                    self._send_json({"ok": False, "error": "AI 模块不可用"}, 500)
                    return
                cache_path = os.path.join(OUT_ROOT, doc, "audit_ai.json")
                cached = {}
                if os.path.exists(cache_path):
                    try:
                        with open(cache_path, encoding="utf-8") as fh:
                            cached = json.load(fh).get("items") or {}
                    except ValueError:
                        cached = {}
                settings = audit_ai.ai_settings()
                import table_review
                import table_rules
                import hashlib
                table_fingerprint = hashlib.sha256(json.dumps(table_rules.load(),ensure_ascii=False,sort_keys=True).encode()).hexdigest()
                cached = {qid: result for qid, result in cached.items()
                          if result.get("provider") == settings["provider"]
                          and result.get("requested_model") == settings["model"]
                          and result.get("evidence_protocol") == audit_ai.EVIDENCE_PROTOCOL
                          and (qid in table_review.SCRIPT_TO_STANDARD or result.get('rule_fingerprint')==audit_ai.audit_fingerprint(next((q for q in audit.QS if q['qid']==qid),{})))
                          and (qid not in table_review.SCRIPT_TO_STANDARD or
                               (result.get('table_config_fingerprint')==table_fingerprint and
                                result.get('table_rule_fingerprint')==table_review.ai_input_fingerprint(
                                    table_review.analyze_cached(blocks),target={'type':'review_item','id':table_review.SCRIPT_TO_STANDARD[qid]})))}
                inverse={v:k for k,v in table_review.SCRIPT_TO_STANDARD.items()}
                for review in table_review.cached_ai_reviews(table_review.run(doc,OUT_ROOT),OUT_ROOT):
                    target=review.get('target',{})
                    if target.get('type')=='review_item' and target.get('id') in inverse:
                        qid=inverse[target['id']];entry=table_review.legacy_ai_result(review,qid)
                        entry['evidence_protocol']=audit_ai.EVIDENCE_PROTOCOL;entry['table_config_fingerprint']=review['config_fingerprint'];cached[qid]=entry
                raw_i = (q.get("i") or [""])[0]
                if not raw_i:
                    self._send_json({"ok": True, "doc": doc, "items": cached})
                    return
                try:
                    i = int(raw_i)
                except ValueError:
                    i = 0
                qs = audit.QS
                if not 0 <= i < len(qs):
                    self._send_json({"ok": False, "error": "问题序号越界"}, 400)
                    return
                qid = qs[i]["qid"]
                if qid not in cached or (cached[qid].get('table_ai') or {}).get('failed') or (q.get("force") or [""])[0] == "1":
                    try:
                        res = audit_ai.run_one(blocks, qs[i], os.path.join(OUT_ROOT, doc))
                    except Exception as exc:  # noqa: BLE001
                        self._send_json({"ok": False, "error": f"AI 调用失败：{exc}"}, 502)
                        return
                    cached[qid] = res
                    try:
                        with open(cache_path, "w", encoding="utf-8") as fh:
                            json.dump({"doc": doc, "model": audit_ai.ai_settings()["model"], "items": cached}, fh, ensure_ascii=False, indent=1)
                    except OSError:
                        pass
                self._send_json({"ok": True, "doc": doc, "qid": qid, "result": cached[qid]})
            else:
                try:
                    i = int((q.get("i") or ["0"])[0])
                except ValueError:
                    i = 0
                qs = audit.QS
                if not 0 <= i < len(qs):
                    self._send_json({"ok": False, "error": "问题序号越界"}, 400)
                    return
                result=audit.run_one(blocks,qs[i])
                import table_review
                standard=table_review.SCRIPT_TO_STANDARD.get(qs[i]['qid'])
                if standard:
                    shared=table_review.run(doc,OUT_ROOT)
                    for review in table_review.cached_ai_reviews(shared,OUT_ROOT):
                        if review.get('target')=={'type':'review_item','id':standard}:table_review.attach_subject_ai(result['table_review'],review)
                    import global_review
                    global_result=global_review.load(shared,table_review.cached_ai_reviews(shared,OUT_ROOT),OUT_ROOT)
                    if global_result:global_review.attach(result['table_review'],global_result)
                    final=shared.get('final_reviews',{}).get(standard)
                    if final:result['human_final_review']=final
                self._send_json({"ok": True, "doc": doc, "total": len(qs),"result":result})
        elif path in ("/api/template", "/api/template/check"):
            q = parse_qs(parts.query)
            tpl_path = os.path.join(ROOT, "_tool", "pdfblocks", "rules", "templates", "shanxi_2024.json")
            if path == "/api/template":
                with open(tpl_path, encoding="utf-8") as fh:
                    tpl = json.load(fh)
                self._send_json({"ok": True, "template": tpl, "path": tpl_path})
                return
            doc = (q.get("doc") or [""])[0]
            if not doc:
                doc = (_latest_result() or {}).get("id", "")
            outdir = os.path.join(OUT_ROOT, doc)
            if not doc or not os.path.exists(os.path.join(outdir, "result.json")):
                self._send_json({"ok": False, "error": "还没有可检查的解析记录"}, 404)
                return
            try:
                import template_check
                out = template_check.check(outdir, tpl_path)
                import table_review
                shared = table_review.analyze_cached(_doc_blocks(doc))
                out['shared_table_sources'] = [{'id':t['id'],'title':t['title'],'standard_id':t['standard_id'],'page':t['page']} for t in shared['tables']]
                out['table_rule_version'] = shared['version']
            except Exception as exc:  # noqa: BLE001
                self._send_json({"ok": False, "error": f"模板检查失败：{exc}"}, 500)
                return
            self._send_json({"ok": True, **out})
        else:
            self._send_json({"ok": False, "error": "not found"}, 404)

    # -------------------------------------------------------------- POST
    def do_POST(self):
        parts = urlsplit(self.path)
        if parts.path not in VETO_POST:
            self.close_connection = True
            self._send_json({"ok":False,"error":"此子系统仅提供一票否决自查"},404)
            return
        import portal_auth
        origin=self.headers.get('Origin')
        if origin and urlsplit(origin).netloc!=self.headers.get('Host'):
            # Windows上带未读请求体立即关闭连接可能RST，导致客户端看不到403。
            timeout=self.connection.gettimeout()
            try:
                length=int(self.headers.get('Content-Length') or 0)
                if 0<length<=20000:self.connection.settimeout(2);self.rfile.read(length)
            except (ValueError,OSError):pass
            finally:self.connection.settimeout(timeout)
            self.close_connection=True;self._send_json({'ok':False,'error':'请求来源不匹配'},403);return
        if parts.path in ('/api/auth/login','/api/auth/setup','/api/auth/logout','/api/accounts'):
            try:
                length=int(self.headers.get('Content-Length') or 0)
                if not 0<length<=4096:raise ValueError('请求大小无效')
                body=json.loads(self.rfile.read(length))
                if parts.path=='/api/auth/setup':
                    if not self._local_setup():self._send_json({'ok':False,'error':'首次管理员仅允许在服务器本机设置'},403);return
                    portal_auth.create(body.get('name',''),body.get('password',''),'admin',first=True)
                elif parts.path=='/api/accounts':
                    if not self._authorize('/api/accounts'):return
                    portal_auth.create(body.get('name',''),body.get('password',''),body.get('role','reviewer'));self._send_json({'ok':True});return
                elif parts.path=='/api/auth/logout':
                    portal_auth.logout(self.headers.get('Cookie'));self.extra_headers=[('Set-Cookie','grassroots_veto_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0')];self._send_json({'ok':True});return
                token=portal_auth.login(body.get('name',''),body.get('password',''),self.client_address[0])
                secure='; Secure' if self.headers.get('X-Forwarded-Proto')=='https' else ''
                self.extra_headers=[('Set-Cookie','grassroots_veto_session='+token+'; Path=/; HttpOnly; SameSite=Lax; Max-Age=28800'+secure)]
                self._send_json({'ok':True});return
            except (ValueError,TypeError) as exc:self._send_json({'ok':False,'error':str(exc)},400);return
        if not self._authorize(parts.path):return
        if parts.path == "/api/veto-ai/start":
            try:
                import auto_review
                doc = (parse_qs(parts.query).get("doc") or [""])[0]
                self._send_json({"ok":True, **auto_review.start(doc, OUT_ROOT, veto_only=True)},202)
            except (ValueError, OSError) as exc:
                self._send_json({"ok":False,"error":str(exc)},400)
            return
        if parts.path=='/api/review-session':
            try:
                length=int(self.headers.get('Content-Length') or 0)
                if not 0<length<=20000:raise ValueError('核验信息大小无效')
                body=json.loads(self.rfile.read(length))
                import review_session
                result=review_session.update(body,OUT_ROOT,self.user['name'])
                self._send_json(result)
            except (ValueError,TypeError) as exc:self._send_json({'ok':False,'error':str(exc)},400)
            except Exception as exc:
                traceback.print_exc();self._send_json({'ok':False,'error':'核验保存失败：'+str(exc)[:200]},500)
            return
        if parts.path in ("/api/table-rules", "/api/table-rules/import-xlsx", "/api/table-review/ai", "/api/table-review/adjust", "/api/table-review/finalize",'/api/table-review/scan/start','/api/table-review/scan/confirm','/api/table-review/global/start','/api/table-review/recover'):
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if not 0 < length <= 20 * 1024 * 1024:
                    raise ValueError("请求大小不合法")
                raw = self.rfile.read(length)
                import table_rules
                if parts.path == "/api/table-rules/import-xlsx":
                    name = (parse_qs(parts.query).get("name") or ["表处理规则.xlsx"])[0]
                    data = table_rules.save(table_rules.import_excel(raw, os.path.basename(name)))
                    self._send_json({"ok": True, "config": data})
                else:
                    body = json.loads(raw.decode("utf-8"))
                    if parts.path in ('/api/table-review/global/start','/api/table-review/recover'):
                        doc=body.get('doc') or ''
                        if not re.fullmatch(r'[0-9A-Za-z-]{4,40}',doc):raise ValueError('无效文档编号')
                        if parts.path.endswith('/recover'):
                            import table_recovery
                            result=table_recovery.recover(os.path.join(OUT_ROOT,doc));_BLOCK_CACHE.pop(doc,None)
                            self._send_json({'ok':True,'table_count':result['table_count'],'pages':result['pages']})
                        else:
                            import global_review
                            self._send_json({'ok':True,**global_review.start(doc,OUT_ROOT)})
                    elif parts.path in ('/api/table-review/scan/start','/api/table-review/scan/confirm'):
                        import scan_review
                        doc=body.get('doc') or ''
                        if not re.fullmatch(r'[0-9A-Za-z-]{4,40}',doc):raise ValueError('无效文档编号')
                        folder=os.path.join(OUT_ROOT,doc)
                        if parts.path.endswith('/start'):result=scan_review.start(folder)
                        else:
                            result=scan_review.confirm(folder,int(body.get('page')),body.get('reason'))
                            _BLOCK_CACHE.pop(doc,None)
                        self._send_json({'ok':True,'status':result.get('status','已确认OCR'),'page':result.get('page')})
                    elif parts.path == '/api/table-review/finalize':
                        import table_review
                        result=table_review.finalize(body.get('doc'),OUT_ROOT,body.get('qid'),body.get('status'),body.get('score'),body.get('reason'),
                                                     reviewer=self.user['name'],expected_stamp=body.get('review_input_stamp'))
                        self._send_json({'ok':True,'review':result})
                    elif parts.path == "/api/table-rules":
                        self._send_json({"ok": True, "config": table_rules.save(body.get("config", body))})
                    elif parts.path == "/api/table-review/adjust":
                        import table_review
                        result = table_review.adjust(body.get("doc", ""), OUT_ROOT, body.get("finding_id"), body.get("status"), body.get("reason"))
                        self._send_json({"ok": True, "review": result})
                    else:
                        import table_review
                        self._send_json({"ok": True, **table_review.review_ai(body.get("doc", ""), OUT_ROOT, body.get("target"))})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
            return
        if parts.path == "/api/rules/chat-edit":
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0 or length > 2 * 1024 * 1024:
                    raise ValueError("请求体大小不合法")
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                import rule_chat
                res = rule_chat.chat_edit(
                    payload.get("message") or "",
                    payload.get("config"),
                    payload.get("history") or [],
                    keyword_target=payload.get("keyword_target"),
                )
                self._send_json(res)
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
            except Exception as exc:  # noqa: BLE001
                traceback.print_exc()
                self._send_json({"ok": False, "error": f"对话填表失败：{exc}"}, 500)
            return
        if parts.path == "/api/rules/preview":
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0 or length > 2 * 1024 * 1024:
                    raise ValueError("试跑请求大小不合法")
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                draft = payload.get("config")
                docs = payload.get("docs") or []
                if not isinstance(docs, list) or not docs:
                    latest = _latest_result()
                    docs = [latest["id"]] if latest and latest.get("id") else []
                docs = [d for d in docs[:5] if isinstance(d, str) and re.fullmatch(r"[0-9A-Za-z-]{4,40}", d)]
                if not docs:
                    raise ValueError("请先选择至少 1 份已解析的项目材料进行试跑")
                import preaudit
                import rule_config
                rule_config.validate(draft)
                comparisons = []
                for doc in docs:
                    if not os.path.isfile(os.path.join(OUT_ROOT, doc, "blocks.json")):
                        continue
                    before = preaudit.run(doc)
                    with rule_config.override(draft):
                        after = preaudit.run(doc)
                    b_map = {x["id"]: x for x in before["items"]}
                    a_map = {x["id"]: x for x in after["items"]}
                    diffs = []
                    for rid in list(dict.fromkeys(list(b_map.keys()) + list(a_map.keys()))):
                        bi, ai = b_map.get(rid), a_map.get(rid)
                        before_reason = (bi or {}).get("reason", "")
                        after_reason = (ai or {}).get("reason", "")
                        bst = bi["status"] if bi else "disabled"
                        ast = ai["status"] if ai else "disabled"
                        if before_reason != after_reason or bst != ast:
                            diffs.append({
                                "id": rid,
                                "title": (ai or bi or {}).get("title", rid),
                                "cat": (ai or bi or {}).get("cat", ""),
                                "before_status": bst,
                                "after_status": ast,
                                "after_reason": (ai or {}).get("reason", ""),
                                "sub_results": (ai or {}).get("sub_results", []),
                            })
                    comparisons.append({
                        "doc": doc,
                        "name": (after.get("meta") or {}).get("name") or doc,
                        "changed_count": len(diffs),
                        "diffs": diffs,
                    })
                self._send_json({"ok": True, "comparisons": comparisons})
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
            except Exception as exc:  # noqa: BLE001
                traceback.print_exc()
                self._send_json({"ok": False, "error": f"沙盒试跑失败：{exc}"}, 500)
            return
        if parts.path == "/api/rules":
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0 or length > 2 * 1024 * 1024:
                    raise ValueError("规则配置大小不合法")
                raw = self.rfile.read(length)
                payload = json.loads(raw.decode("utf-8"))
                config = payload.get("config") if isinstance(payload, dict) and "config" in payload else payload
                import rule_config
                saved = rule_config.save(config)
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
                return
            except Exception as exc:  # noqa: BLE001
                traceback.print_exc()
                self._send_json({"ok": False, "error": f"规则保存失败：{exc}"}, 500)
                return
            self._send_json({"ok": True, "config": saved})
            return
        if parts.path == "/api/rules/import-xlsx":
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0 or length > 20 * 1024 * 1024:
                    raise ValueError("Excel文件大小不合法（上限20MB）")
                raw = self.rfile.read(length)
                name = (parse_qs(parts.query).get("name") or ["uploaded.xlsx"])[0]
                if not name.lower().endswith(".xlsx"):
                    raise ValueError("仅支持 .xlsx 规则表")
                import rule_excel
                import rule_config
                config = rule_excel.import_workbook(raw, os.path.basename(name))
                saved = rule_config.save(config)
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
                return
            except Exception as exc:  # noqa: BLE001
                traceback.print_exc()
                self._send_json({"ok": False, "error": f"Excel导入失败：{exc}"}, 500)
                return
            self._send_json({"ok": True, "config": saved, "count": len(saved.get("rules") or {})})
            return
        if parts.path == "/api/template":
            try:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length > 0 else b""
                tpl = json.loads(raw.decode("utf-8"))
                if not isinstance(tpl.get("nodes"), list) or not tpl["nodes"]:
                    raise ValueError("nodes 不能为空")
                tpl.setdefault("meta", {})
                tpl["meta"]["version"] = int(tpl["meta"].get("version") or 0) + 1
                tpl["meta"]["updated"] = time.strftime("%Y-%m-%d %H:%M")
                path = os.path.join(ROOT, "_tool", "pdfblocks", "rules", "templates", "shanxi_2024.json")
                tmp = path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(tpl, fh, ensure_ascii=False, indent=1)
                os.replace(tmp, path)
                self._send_json({"ok": True, "version": tpl["meta"]["version"]})
            except Exception as exc:  # noqa: BLE001
                self._send_json({"ok": False, "error": f"模板保存失败：{exc}"}, 400)
            return
        if parts.path == "/api/pre/adjust":
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                import review_session
                review_session.update({**body,'item_id':body.get('qid'),'mode':'pre','action':'verify'},OUT_ROOT,self.user['name'])
                self._send_json({"ok": True})
            except Exception as exc:  # noqa: BLE001
                self._send_json({"ok": False, "error": f"保存失败：{exc}"}, 400)
            return
        if parts.path == "/api/pdf-merge":
            parse_tasks.merge_request(self, OUT_ROOT, MAX_MERGE_BYTES)
            return
        if parts.path == "/api/parse-review-retry":
            doc = (parse_qs(parts.query).get("id") or [""])[0]
            job = parse_tasks.retry_reviews(self.user["name"], doc, OUT_ROOT,
                                            allow_saved=True)
            self._send_json({"ok": bool(job), **(job or {"error": "没有可重试的上传复核任务"})},
                            202 if job else 409)
            return
        if parts.path != "/api/parse":
            self._send_json({"ok": False, "error": "not found"}, 404)
            return

        query = parse_qs(parts.query)
        name = (query.get("name") or [""])[0]
        name = _SAFE.sub("_", os.path.basename(name)).strip() or "document.pdf"
        if not name.lower().endswith(".pdf"):
            name += ".pdf"
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if not 0 < length <= MAX_BYTES:
            self.close_connection = True
            self._send_json({"ok":False,"error":"请选择一份 500 MB 以内的 PDF"},413 if length>MAX_BYTES else 400)
            return
        rid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        incoming=os.path.join(OUT_ROOT,'.incoming')
        stage=None
        try:
            os.makedirs(incoming,exist_ok=True)
            stage=tempfile.mkdtemp(dir=incoming,prefix=rid+'-')
            tmp=os.path.join(stage,rid+'.pdf')
            parse_tasks.receive_pdf(self.rfile,tmp,length)
        except (ValueError,OSError) as exc:
            if stage:shutil.rmtree(stage,ignore_errors=True)
            self.close_connection = True
            error = str(exc) if isinstance(exc,ValueError) else "上传文件未保存，请检查磁盘空间或连接"
            self._send_json({"ok":False,"error":error},400 if isinstance(exc,ValueError) else 500)
            return

        async_mode = query.get("async") == ["1"]
        if async_mode:
            job = parse_tasks.submit(self.user["name"], OUT_ROOT, stage, tmp, rid, name)
            self._send_json({"ok":True,**job},202)
            return
        try:
            payload = parse_project(tmp,stage,rid,name,OUT_ROOT,report_progress=lambda *_: None)
        except ParseFailure as exc:
            traceback.print_exc()
            shutil.rmtree(stage,ignore_errors=True)
            self._send_json({"ok":False,"error":str(exc)},500)
            return
        failures = parse_tasks.schedule_semantic_review(rid, OUT_ROOT)
        review = parse_tasks.review_progress(rid, OUT_ROOT, failures)
        while review["status"] == "reviewing":
            time.sleep(0.85)
            review = parse_tasks.review_progress(rid, OUT_ROOT, failures)
        self._send_json({**payload, **review, "ok": review["status"] == "done"},
                        200 if review["status"] == "done" else 502)


class ParseFailure(Exception):
    pass


def parse_project(tmp, stage, rid, name, out_root, report_progress=None):
    report = report_progress or (lambda *_: None)
    page_progress = (lambda phase, done, total: report(phase, (5 if phase == "扫描页结构" else 22) + int((17 if phase == "扫描页结构" else 58)*done/max(total,1)), done, total)) if report_progress else None
    t0 = time.time()
    try:
        res = pipeline.run(tmp, progress=page_progress) if page_progress else pipeline.run(tmp)
        res.meta["file_name"] = name[:-4]
        payload = render.build(res)
    except Exception as exc:
        raise ParseFailure(f"解析失败：{exc}") from exc

    elapsed = int((time.time() - t0) * 1000)
    report("整理章节与保存取证材料", 82)
    outdir = stage
    try:
        # 保留原 PDF：网页上「查看原页面」按需渲染，不必预先转 300 多张图
        os.replace(tmp, os.path.join(outdir, "source.pdf"))
        # 送审多本材料须持续保留原文证据，不再按最近3本自动删除PDF。
        pipeline.export(res, outdir)
        # 上传响应仅执行快速数字文本检查，扫描件 OCR 与图纸目录/卷册补全转入后台线程，避免阻塞上传。
        import scan_catalog
        payload["drawing_catalog"] = scan_catalog.fast_check(outdir)
        try:
            import volume
            payload["volumes"] = volume.build(os.path.join(outdir, "source.pdf"), payload, outdir, allow_ocr=False)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        with open(os.path.join(outdir, "blocks.md"), "w", encoding="utf-8") as f:
            f.write(render.to_markdown(payload))
        with open(os.path.join(outdir, "blocks.txt"), "w", encoding="utf-8") as f:
            f.write(render.to_text(payload))
        payload["id"] = rid
        payload["upload_requires_review"] = True
        payload["elapsed_ms"] = elapsed
        payload["asset_base"] = f"/api/asset?doc={rid}&f="
        for n in payload["nodes"]:
            if n.get("k") == "ph":
                n["img"] = f"pages/p{int(n['p']):04d}.jpg"
        with open(os.path.join(outdir, "result.json"), "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        outdir=os.path.join(out_root,rid)
        # V1-V10图片证据OCR属于解析阶段，独立于后续AI排队。
        report('正在识别审批原件与扫描页', 89)
        import approval_ocr
        payload['approval_ocr']=approval_ocr.prepare(stage)
        payload['volumes']=volume.build(os.path.join(stage,'source.pdf'),payload,stage,allow_ocr=True)
        payload['elapsed_ms']=int((time.time()-t0)*1000)
        with open(os.path.join(stage,'result.json'),'w',encoding='utf-8') as fh:
            json.dump(payload,fh,ensure_ascii=False)
        report('正在发布项目', 96)
        os.rename(stage,outdir)
    except Exception as exc:
        raise ParseFailure("解析结果未能完整保存，请检查磁盘空间或写入权限后重新上传") from exc
    needs_scan=payload.get("stats", {}).get("scans", 0)>0 or payload["drawing_catalog"].get("ocr_status")=="后台识别中"
    # 完成证据补全后，由上传任务的服务进程安排语义复核。
    if needs_scan:
        if report_progress:
            report('正在补全扫描证据与图纸目录', 98)
            _post_parse_background(outdir)
        else:
            threading.Thread(target=_post_parse_background,args=(outdir,),daemon=True).start()

    print(f"[ok] {name} | {payload['meta']['page_count']} 页 | "
          f"{payload['stats']['blocks']} 块 | {elapsed} ms")
    payload["ok"] = True
    return payload


def _post_parse_background(outdir: str) -> None:
    """上传返回后异步完成扫描件 OCR、图纸目录检索及卷册分类补全（去重复用 OCR）。"""
    try:
        import scan_catalog, volume
        cat = scan_catalog.run(outdir)
        result_path = os.path.join(outdir, "result.json")
        if not os.path.isfile(result_path):
            return
        with open(result_path, encoding="utf-8") as fh:
            res_payload = json.load(fh)
        vols = volume.build(os.path.join(outdir, "source.pdf"), res_payload, outdir, allow_ocr=True)
        res_payload["drawing_catalog"] = cat
        res_payload["volumes"] = vols
        tmp_path = result_path + f".{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            json.dump(res_payload, fh, ensure_ascii=False)
        os.replace(tmp_path, result_path)
    except Exception:  # noqa: BLE001
        traceback.print_exc()


def _rm(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


_ASSET_DOC = re.compile(r"^[0-9A-Za-z-]{4,40}$")
_ASSET_FILE = re.compile(r"^pages/p\d{1,5}\.jpg$")


def _asset_path(doc: str, name: str):
    """只允许读 output/_web/<rid>/pages/pNNNN.jpg，防目录穿越。"""
    if not _ASSET_DOC.match(doc or "") or not _ASSET_FILE.match(name or ""):
        return None
    p = os.path.join(OUT_ROOT, doc, *name.split("/"))
    return p if os.path.isfile(p) else None


def _render_asset(doc: str, name: str):
    """按需把 source.pdf 的某一页渲染成 JPEG，缓存到 pages/ 下。"""
    if not _ASSET_DOC.match(doc or "") or not _ASSET_FILE.match(name or ""):
        return None
    src = os.path.join(OUT_ROOT, doc, "source.pdf")
    if not os.path.isfile(src):
        return None
    m = re.search(r"p(\d{1,5})\.jpg$", name)
    if not m:
        return None
    page_no = int(m.group(1))

    out = os.path.join(OUT_ROOT, doc, *name.split("/"))
    os.makedirs(os.path.dirname(out), exist_ok=True)

    import fitz  # 延迟导入：只有点开原页时才用到

    d = fitz.open(src)
    try:
        if page_no < 1 or page_no > d.page_count:
            return None
        page = d[page_no - 1]
        zoom = min(2.0, 1100.0 / max(1.0, float(page.rect.width)))
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        data = pix.tobytes("jpeg", jpg_quality=70)
        tmp = out + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, out)
    finally:
        d.close()
    return out


def _prune_sources(keep: str, n: int = 3) -> None:
    """保留最近 n 份原 PDF（含当前），再旧的删掉；历史结果文字块仍在。"""
    if not os.path.isdir(OUT_ROOT):
        return
    dirs = [d for d in os.listdir(OUT_ROOT) if os.path.isdir(os.path.join(OUT_ROOT, d))]
    dirs.sort(key=lambda d: os.path.getmtime(os.path.join(OUT_ROOT, d)), reverse=True)
    protected = set(dirs[:max(1, n)]) | {keep}
    for d in dirs:
        if d in protected:
            continue
        p = os.path.join(OUT_ROOT, d, "source.pdf")
        if os.path.isfile(p):
            _rm(p)


def _result_of(rid):
    """按 rid 读取 payload（复用 latest 的结构）。"""
    fp = os.path.join(ROOT, "output", "_web", rid, "result.json")
    if not os.path.exists(fp):
        return None
    with open(fp, encoding="utf-8") as fh:
        data = json.load(fh)
    data["id"] = rid
    data["asset_base"] = "/api/asset?doc=" + rid + "&f="
    return data


def _latest_result():
    if not os.path.isdir(OUT_ROOT):
        return None
    cands = []
    for d in os.listdir(OUT_ROOT):
        p = os.path.join(OUT_ROOT, d, "result.json")
        if os.path.isfile(p):
            cands.append((os.path.getmtime(p), p))
    if not cands:
        return None
    with open(max(cands)[1], encoding="utf-8") as f:
        return json.load(f)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PDF → 成型文字块")
    ap.add_argument("--port", type=int, default=8785)
    ap.add_argument("--host", default=os.environ.get("PDFBLOCKS_HOST", "127.0.0.1"),
                    help="监听地址；Docker 中使用 0.0.0.0")
    ap.add_argument("--open", action="store_true", help="启动后打开浏览器")
    ap.add_argument("--resume-ai", action="append", default=[], metavar="DOC",
                    help="仅在明确指定时继续该材料的AI复核，按当前证据验证已有缓存")
    args = ap.parse_args(argv)

    httpd = None
    for port in (args.port,):
        try:
            httpd = ExclusiveHTTPServer((args.host, port), Handler)
            break
        except OSError:
            continue
    if httpd is None:
        print(f"端口 {args.port} 已占用或无法监听")
        return 1

    display_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    url = f"http://{display_host}:{httpd.server_address[1]}/"
    print("PDF 文字块工具已启动 →", url)
    print("按 Ctrl+C 停止")
    for doc in args.resume_ai:
        import approval_ocr,auto_review
        try:
            auto_review.start(doc,OUT_ROOT,veto_only=True,prepare=lambda doc=doc:approval_ocr.prepare(os.path.join(OUT_ROOT,doc)))
            print("[继续AI复核]",doc,flush=True)
        except Exception as exc:
            print("[继续AI复核失败]",doc,type(exc).__name__,flush=True)
    if args.open:
        threading.Timer(0.9, webbrowser.open, [url]).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
