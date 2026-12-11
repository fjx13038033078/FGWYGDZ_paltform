# -*- coding: utf-8 -*-
"""AI 复核层：按题取原文、调 DeepSeek、校验逐字引用、落 audit_ai.json。

用法：
    python audit_ai.py <rid>            # 24 题全跑
    python audit_ai.py <rid> V3 V4      # 只跑指定题
"""
import json
import hashlib
import http.client
import os
import re
import sys
import time
import threading
import urllib.error
import urllib.parse
import urllib.request
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import audit  # noqa: E402
import blindscan  # noqa: E402
import rule_config  # noqa: E402

API_URL = "https://api.deepseek.com/chat/completions"  # 兼容旧配置；实际调用读取 ai_settings()
MODEL = "deepseek-chat"
EVIDENCE_PROTOCOL = 5
def _local_ai_limit():
    # 每台电脑同时发出的 AI 请求数。两次请求会轮流落到不同的密钥上。
    try:
        limit=int(os.environ.get('VETO_AI_LOCAL_CONCURRENCY','2'))
    except ValueError:
        limit=2
    return min(8,max(1,limit))

_AI_REQUEST_GATE=threading.BoundedSemaphore(_local_ai_limit())
_TRANSIENT_HTTP_CODES={408, 429, 500, 502, 503, 504}
TAIHANG_TEST_URL = "http://59.49.29.14:18000/api/v1/chat/completions"
QWEN_LOCAL_URL = "http://172.18.1.5:8800/v1/chat/completions"
ALIYUN_API_URL = 'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions'
ALIYUN_TOKEN_URL = 'https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions'
MAX_CHARS = {"V3": 14000, "S3": 14000,'V6':24000,'V7':24000}
DEFAULT_MAX_CHARS = 9000

SCHEMA = {
    "verdict": "pass | fail | partial | insufficient",
    "confidence": 0.0,
    "reason": "具体说明原文事实、与本项要求的差距及可执行整改，不得仅报关键词命中数",
    "evidence": [{"block_id": "p0016-t003", "page": 16, "quote": "逐字原文"}],
    "conflicts": [{"field": "总投资", "values": [{"v": "967.91", "page": 16}], "severity": "高"}],
    "missing": ["缺什么"],
}

SYSTEM = """你是以工代赈项目的评审专家，正在审查一份可行性研究报告。
规则：
1. 只依据【原文片段】作答，不得引用片段之外的知识，不得推测未写的内容。
2. 每个结论必须带至少一条 evidence，quote 必须从原文逐字摘录，不得改写。
3. 原文不足以判断时，verdict 填 insufficient，并在 missing 里写清缺什么，不要勉强给 pass/fail。
4. 只输出 JSON，不要输出解释性文字或 Markdown 代码块。"""
SYSTEM += '\n5. reason必须说明具体字段、数值、位置及差距；missing写明应补内容与建议表名或章节。未提取到数据要求提供清晰可核验的文字层或表格，同时区分解析未覆盖与确认缺项，不能直接定违规。禁止用“要素齐备”“需人工核验”代替具体整改说明。'


def ai_settings():
    cfg = rule_config.load().get("ai", {})
    return {
        "provider": os.environ.get("AUDIT_AI_PROVIDER", cfg.get("provider", "DeepSeek")),
        "api_url": os.environ.get("AUDIT_AI_API_URL", cfg.get("api_url", API_URL)),
        "model": os.environ.get("AUDIT_AI_MODEL", cfg.get("model", MODEL)),
    }

def audit_fingerprint(q):
    import legacy_veto
    return hashlib.sha256(json.dumps({'question':q,'rules':rule_config.load(),'protocol':EVIDENCE_PROTOCOL,'veto_implementation':legacy_veto.VERSION},ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:16]


def is_workflow(settings):
    return settings["api_url"] != QWEN_LOCAL_URL and (
        "工作流" in settings["provider"] or "workflow" in settings["provider"].lower()
        or settings["api_url"] == TAIHANG_TEST_URL)


def normalize_verdict(value):
    if not isinstance(value, str):
        return None
    value = value.strip().lower()
    return {"通过": "pass", "不通过": "fail", "部分通过": "partial", "部分": "partial",
            "需人工复核": "manual", "待人工复核": "manual", "证据不足": "insufficient",
            "数据不足": "insufficient", "无法判断": "insufficient",
            "无法判定": "insufficient"}.get(value, value)


class AIAuthenticationError(RuntimeError):
    """The provider credential is missing or was rejected."""


def _key(settings=None):
    settings = settings or ai_settings()
    url = settings["api_url"]
    if url in (ALIYUN_API_URL,ALIYUN_TOKEN_URL):
        plan=url==ALIYUN_TOKEN_URL
        key=os.environ.get('ALIYUN_TOKEN_PLAN_API_KEY','').strip() if plan else os.environ.get('DASHSCOPE_API_KEY','').strip()
        filename='aliyun_token_plan_key.txt' if url==ALIYUN_TOKEN_URL else 'aliyun_api_key.txt'
        if not key:
            try:
                with open(os.path.join(os.path.dirname(__file__),'private',filename),encoding='utf-8') as fh:key=fh.read().strip()
            except OSError:pass
        key=key or os.environ.get('ALIYUN_API_KEY','').strip()
        if not key:raise AIAuthenticationError('阿里云 API 密钥未配置，请在本机配置与接口套餐对应的密钥。')
        return key
    if url == QWEN_LOCAL_URL:
        key = os.environ.get("QWEN_API_KEY", "").strip()
        if not key:
            try:
                with open(os.path.join(os.path.dirname(__file__), "rules", "qwen_api_key.txt"), encoding="utf-8") as fh:
                    key = fh.read().strip()
            except OSError:
                pass
        if key:
            return key
        raise RuntimeError("内网Qwen密钥未配置，请填写 rules/qwen_api_key.txt 或 QWEN_API_KEY")
    elif is_workflow(settings):
        approved_url = os.environ.get("TAIHANG_API_URL", TAIHANG_TEST_URL)
        if url != approved_url:
            raise RuntimeError("太行接口地址与本机批准的地址不一致")
        env_names = ["TAIHANG_API_KEY"]
    elif url == API_URL:
        env_names = ["DEEPSEEK_API_KEY"]
    else:
        if not url.startswith("https://") or url != os.environ.get("AUDIT_AI_API_URL"):
            raise RuntimeError("自定义 AI 接口需在本机配置 HTTPS 地址")
        env_names = ["AUDIT_AI_API_KEY"]
    for name in env_names:
        k = os.environ.get(name, "").strip()
        if k:
            return k
    for path in (
        os.path.join(os.path.expanduser("~"), ".dsh", ".credentials.yaml"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "rules", "api_key.txt"),
    ):
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
                for name in env_names:
                    m = re.search(rf"^[ \t]*{re.escape(name)}:[ \t]*([^\s#]+)", text, re.M)
                    if m:
                        return m.group(1).strip()
        except OSError:
            continue
    raise RuntimeError("找不到 AI API Key（环境变量或 rules/api_key.txt）")


_POOL_LOCK=threading.Lock()
_POOL_ITEMS=None
_POOL_CURSOR=0

def _pool_items():
    """启动程序写入的三把密钥。没有这份名单时按原来的单密钥方式调用。"""
    global _POOL_ITEMS,_POOL_CURSOR
    if _POOL_ITEMS is not None:
        return _POOL_ITEMS
    with _POOL_LOCK:
        if _POOL_ITEMS is not None:
            return _POOL_ITEMS
        items=[]
        raw=os.environ.get('VETO_AI_POOL','').strip()
        if raw:
            try:
                data=json.loads(raw)
            except ValueError:
                data=[]
            for item in data if isinstance(data,list) else []:
                if not isinstance(item,dict):
                    continue
                url=str(item.get('url','')).strip()
                key=str(item.get('key','')).strip()
                if url and key:
                    items.append((url,key))
        _POOL_ITEMS=items
        try:
            _POOL_CURSOR=int(os.environ.get('VETO_AI_POOL_OFFSET','0') or '0')
        except ValueError:
            _POOL_CURSOR=0
        return _POOL_ITEMS

def _next_credential(settings):
    """每次请求换下一把密钥。本机的起点由启动程序按机器标识错开。"""
    global _POOL_CURSOR
    items=_pool_items()
    if not items:
        return settings['api_url'],_key(settings)
    with _POOL_LOCK:
        url,key=items[_POOL_CURSOR % len(items)]
        _POOL_CURSOR += 1
        return url,key

def key_configured():
    try:
        return bool(_key())
    except (RuntimeError, OSError):
        return False


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _aliyun_style(url):
    host=urllib.parse.urlsplit(url).hostname or ''
    return url in (ALIYUN_API_URL,ALIYUN_TOKEN_URL) or host.endswith(('.aliyuncs.com','.qianwenaiapi.com'))

def request_ai(settings, body, timeout=120):
    chosen_url=settings['api_url']
    for attempt in range(4):
        delay=min(30,3*(2**attempt))
        try:
            with _AI_REQUEST_GATE:
                api_url,api_key=_next_credential(settings)
                chosen_url=api_url
                payload=body
                if _aliyun_style(api_url):
                    payload=dict(body);payload.setdefault('enable_thinking',False)
                elif api_url==QWEN_LOCAL_URL and settings['model']=='Qwen3.8-27B':
                    payload=dict(body)
                    payload.setdefault('chat_template_kwargs',{'enable_thinking':False})
                req = urllib.request.Request(
                    api_url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Authorization": "Bearer " + api_key},
                    method="POST",
                )
                handlers = [_NoRedirect()]
                if api_url == QWEN_LOCAL_URL:
                    handlers.append(urllib.request.ProxyHandler({}))
                with urllib.request.build_opener(*handlers).open(req, timeout=timeout) as response:
                    return read_openai_response(response)
        except urllib.error.HTTPError as error:
            if error.code==401:
                error.close()
                # 三把密钥轮流用。一把被拒绝时，后面的尝试会换下一把。
                if len(_pool_items())>1 and attempt<3:
                    continue
                hint=('请在本机更新阿里云百炼 Token Plan 专用密钥。' if _aliyun_style(chosen_url)
                      else '请在本机核对该模型接口的 API 密钥。')
                raise AIAuthenticationError('AI 服务拒绝鉴权（HTTP 401）。'+hint) from None
            if error.code not in _TRANSIENT_HTTP_CODES or attempt==3:raise
            retry=error.headers.get('Retry-After','') if error.headers else ''
            if str(retry).isdigit():
                delay=min(30,max(2,int(retry)))
            error.close()
        except urllib.error.URLError as error:
            if attempt==3 or not isinstance(error.reason,(TimeoutError,ConnectionError)):
                raise
        except (TimeoutError,ConnectionError,http.client.IncompleteRead):
            if attempt==3:raise
        time.sleep(delay)


def workflow_body(settings, payload, message):
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(serialized.encode("utf-16-le")) // 2 > 30000:
        raise RuntimeError("单项复核材料超过工作流输入上限，请缩小取证范围")
    return {
        "model": settings["model"], "stream": True,
        "messages": [{"role": "user", "content": message}],
        "contextVariables": {"review_payload": serialized},
    }


def read_openai_response(response):
    """兼容标准 JSON 与太行平台强制返回的 text/event-stream。"""
    raw = response.read().decode("utf-8", "replace")
    if not raw.lstrip().startswith(("data:", "id:", "event:")):
        return json.loads(raw)
    content, model, usage, last = [], None, {}, None
    for line in raw.splitlines():
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            event = json.loads(payload)
        except ValueError:
            continue
        last = event
        model = event.get("model") or model
        usage = event.get("usage") or usage
        for choice in event.get("choices") or []:
            delta = choice.get("delta") or {}
            message = choice.get("message") or {}
            piece = delta.get("content")
            if piece is None:
                piece = message.get("content")
            if isinstance(piece, str):
                content.append(piece)
    if not content:
        raise RuntimeError("工作流未返回复核正文，请检查发布版本与节点输出")
    return {
        "id": (last or {}).get("id"),
        "object": "chat.completion",
        "model": model,
        "usage": usage,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": "".join(content)}}],
    }


def _norm(s):
    return re.sub(r"\s+", "", s or "")


def pick_blocks(blocks, q, priority_ids=()):
    """本题相关块：命中块 + 同章相邻块（补上下文），按页序。"""
    pats = [p if hasattr(p, "search") else re.compile(p) for p in blindscan.q_patterns(q)]
    priority_ids = set(priority_ids)
    hits = [i for i, b in enumerate(blocks) if b.get("type") == "text" and any(p.search(b.get("text") or "") for p in pats)]
    want = {i for i, b in enumerate(blocks) if b.get("block_id") in priority_ids and b.get("type") == "text"}
    for i in hits:
        want.add(i)
        for j in (i - 1, i + 1):
            if 0 <= j < len(blocks) and blocks[j].get("type") == "text":
                want.add(j)
    picked = [blocks[i] for i in sorted(want, key=lambda i: (blocks[i]["block_id"] not in priority_ids, i))]
    limit = MAX_CHARS.get(q["qid"], DEFAULT_MAX_CHARS)
    out, used, truncated = [], 0, 0
    for b in picked:
        text = (b.get("text") or "").strip()
        if not text:
            continue
        piece = f"[{b['block_id']}|p{b['page_pdf']}|{(b.get('chapter_path') or [''])[-1]}]\n{text}\n"
        if used + len(piece) > limit:
            truncated += 1
            continue
        out.append(piece)
        used += len(piece)
    return "".join(out), len(picked), len(out), used, truncated


def ask(q, context, repair=False, script=None):
    rubric = "；".join(q.get("logic") or []) or q.get("title", "")
    user = (
        f"【审查项】{q['qid']} {q['group']} / {q['title']}\n"
        f"【判定标准】{rubric}\n"
        f"【原文片段】\n{context}\n"
        f"【输出】按此 JSON 结构作答：\n{json.dumps(SCHEMA, ensure_ascii=False)}"
    )
    instruction = ("对通过、不通过或部分通过，请在 evidence 数组返回同一原文块的 block_id、"
                   "物理页 page 和逐字 quote。缺材料时在 missing 说明要补什么。")
    instruction+='本轮输入是取证片段，不是全文；未送审的页或表不能称为整份材料完全缺失。block_id只填标签第一个竖线前的块号。'
    import remediation
    standard=remediation.SCRIPT_TO_STANDARD.get(q['qid'])
    if standard:
        cfg=rule_config.rule(standard)
        if standard not in ('S3','S4','S6','S7','S8'):
            cfg={'title':q['title'],'description':rubric,'logic':rubric}
        instruction+='本项正式规则为：'+json.dumps({k:cfg.get(k) for k in ('title','description','extract_fields','triggers','logic','basis')},ensure_ascii=False)+'。当前配置阈值：'+json.dumps(rule_config.load().get('thresholds'),ensure_ascii=False)+'。只审本项，禁止引用其他审查项比例或“通常/一般”政策常识制造缺陷。'
    if script and script.get('known_tables'):
        instruction+='本项目程序已定位的表格清单如下，不能声称这些表在全文不存在；未取得其完整内容时只标本轮未覆盖：'+json.dumps(script['known_tables'],ensure_ascii=False)
    if q["qid"] == "V1":
        instruction += "本次是脚本审查，仅核对中央资金区间及劳务报酬比例。"
    if repair:
        instruction += "上次没有可校验引用，请按原文字块重核并纠正引用。每条quote只复制同一块内连续的一小段原文；不得拼接不同单元格或不同位置，不添加省略号、推算结果或改写词。表格原行的竖线分隔符也应原样保留。"
    user += "\n" + instruction
    settings = ai_settings()
    body = {
        "model": settings["model"],
        "temperature": 0,
        "max_tokens": 2400,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
    }
    if is_workflow(settings):
        body = workflow_body(settings, {
            "rule_id": q["qid"], "title": q["title"], "rule_logic": rubric,
            "script_result": {"status": script.get("status"), "reason": script.get("detail")}
            if script else None,
            "review_task": instruction, "evidence": context, "output_schema": SCHEMA,
        }, instruction)
    for attempt in range(2):
        try:
            return request_ai(settings, body, timeout=90), user
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt == 1:
                raise
            time.sleep(2)


def normalize_block_ref(value):
    # 部分模型复制整段 [块号|物理页|章节]；只归一编号，页码和逐字引用仍独立严格核验。
    return str(value or '').strip().strip('[]').split('|',1)[0].removeprefix('B')

def source_blocks(blocks):
    result=[]
    for block in blocks:
        if block.get('type')=='table':
            cells=(block.get('table') or {}).get('cells') or []
            text='\n'.join(' | '.join(str(c or '') for c in row) for row in cells)
            if text:result.append({**block,'type':'text','text':text})
        else:result.append(block)
    return result

def _citation_forms(raw):
    """Fold display punctuation while keeping a route back to the original substring."""
    normalized=[];positions=[]
    for i,ch in enumerate(raw):
        if ch.isspace():continue
        value=unicodedata.normalize('NFKC',ch).translate(str.maketrans('“”‘’−','""\'\'-'))
        normalized.extend(value);positions.extend([i]*len(value))
    return re.sub(r'(?<=\d)[·・](?=\d)','.',''.join(normalized)),positions


def parse_and_check(raw, context, *, recover_unique_quote=False):
    try:
        obj = json.loads(raw)
    except ValueError:
        m = re.search(r"\{.*\}", raw, re.S)
        obj = json.loads(m.group(0)) if m else {}
    if not isinstance(obj, dict):
        raise ValueError("AI 复核响应不是 JSON 对象")
    markers = list(re.finditer(r"^\[B?(p[^\s|\]]+)\|p(\d+)\|[^\]\n]*\]", context, re.M))
    sources = {m[1]: (int(m[2]), context[m.end():markers[i+1].start() if i+1 < len(markers) else None])
               for i, m in enumerate(markers)}
    forms={}
    reported = obj.get("evidence")
    good, bad = [], int(reported is not None and not isinstance(reported, list))
    for ev in reported if isinstance(reported, list) else []:
        if not isinstance(ev, dict):
            bad += 1
            continue
        quote = str(ev.get("quote") or "").strip()
        block_id = normalize_block_ref(ev.get('block_id'))
        original_ref=(block_id,str(ev.get('page')))
        page, text = sources.get(block_id, (None, ""))
        excerpt=_norm(quote)
        corrected_quote=quote
        if not(page is not None and str(page)==str(ev.get('page')) and excerpt and excerpt in _norm(text)):
            fragment,_=_citation_forms(quote) if recover_unique_quote else ('',[])
            if len(fragment)<8:
                bad+=1
                continue
            def locate(key):
                if key not in forms:forms[key]=_citation_forms(sources[key][1])
                normalized,positions=forms[key]
                start=normalized.find(fragment)
                return (positions[start],positions[start+len(fragment)-1]+1) if start>=0 else None
            known=locate(block_id) if page is not None and str(page)==original_ref[1] else None
            if known is not None:
                corrected_quote=text[known[0]:known[1]]
            else:
                matches=[(key,num,original,span) for key,(num,original) in sources.items()
                         if len(fragment)>=12 and (span:=locate(key)) is not None]
                if len(matches)!=1:
                    bad+=1
                    continue
                block_id,page,original,span=matches[0]
                corrected_quote=original[span[0]:span[1]]
        if excerpt:
            entry={'block_id':block_id,'page':page,'quote':corrected_quote}
            if (block_id,str(page))!=original_ref or corrected_quote!=quote:
                entry['recovered_from']={'block_id':original_ref[0],'page':original_ref[1],'quote':quote}
            if entry not in good:good.append(entry)
        else:
            bad += 1
    obj["evidence"] = good
    if bad or not good:
        try:
            obj["confidence"] = min(float(obj.get("confidence") or 0), 0.5)
        except (TypeError, ValueError):
            obj["confidence"] = None
    obj["invalid_quotes"] = bad
    return obj


def run_one(blocks, q, outdir):
    import table_review
    standard_id = table_review.SCRIPT_TO_STANDARD.get(q['qid'])
    if standard_id:
        if not rule_config.rule(standard_id).get('ai_enabled', True):
            return {'qid':q['qid'],'status':'insufficient','reason':'本专项规则关闭了AI复核','evidence':[]}
        result=table_review.ensure_review_ai(os.path.basename(os.path.abspath(outdir)),os.path.dirname(os.path.abspath(outdir)),{'type':'review_item','id':standard_id})
        if result.get('failed'):raise RuntimeError(str(result['failed'])+'个AI批次未完成，请重试失败批次')
        adapted=table_review.legacy_ai_result(result,q['qid'])
        adapted['evidence_protocol']=EVIDENCE_PROTOCOL
        adapted['table_config_fingerprint']=result['config_fingerprint']
        return adapted
    script = audit.run_one(blocks, q)
    evidence_ids = [e["block_id"] for e in script.get("evidence", []) if e.get("block_id")]
    prepared=source_blocks(blocks)
    if q['qid'] in ('V1','V3','V6','V7','S13'):
        shared=table_review.analyze_cached(blocks)
        relevant=[t for t in shared['tables'] if t['standard_id'] in ('T1','T2','T3','T4','T6')]
        evidence_ids=[t['id'] for t in relevant]+evidence_ids
        script['known_tables']=[{'id':t['id'],'page':t['page'],'title':t['title'],'type':t['standard_id']} for t in relevant]
    context, picked, used, chars, trunc = pick_blocks(prepared, q, evidence_ids)
    if not context:
        return {"qid": q["qid"], "status": "insufficient", "reason": "本题无可用原文", "evidence": []}
    t0 = time.time()
    data, prompt = ask(q, context, script=script)
    usage = data.get("usage") or {}
    obj = parse_and_check(data["choices"][0]["message"]["content"], context)
    verdict = normalize_verdict(obj.get("verdict") or obj.get("ai_result"))
    if verdict in ("pass", "fail", "partial") and (not obj["evidence"] or obj["invalid_quotes"]):
        try:
            retry, _ = ask(q, context, repair=True, script=script)
            repaired = parse_and_check(retry["choices"][0]["message"]["content"], context)
            if repaired["evidence"] and not repaired["invalid_quotes"]:
                obj, data = repaired, retry
                verdict = normalize_verdict(obj.get("verdict") or obj.get("ai_result"))
                usage = data.get("usage") or {}
        except (RuntimeError, ValueError, KeyError, urllib.error.URLError, TimeoutError):
            pass
    review_issue = ""
    needs_human = obj.get("manual_review_required") is True or obj.get("conflict_with_script") is True
    policy_issue=bool(re.search(r'(?:通常|一般).{0,35}\d+(?:\.\d+)?[%％]',str(obj.get('reason',''))))
    model_reason=obj.get('reason','')
    if policy_issue:
        needs_human=True
        obj['reason']='模型意见包含未在本项正式规则中确认的“一般或通常”政策比例，已转人工复核，不作为整改或扣分依据；请按本项规则和程序取证结果核验。'
    invalid = not obj["evidence"] or obj["invalid_quotes"] or obj.get("evidence_valid") is False
    if needs_human:
        review_issue = "模型提示与脚本冲突或需人工核验"
    elif verdict in ("pass", "fail", "partial") and invalid:
        review_issue = "模型已给出意见，但未提供可校验的原文块、页码及逐字引用"
    elif verdict not in ("pass", "fail", "partial"):
        review_issue = "模型无法根据已提供的材料确定结论"
    raw_verdict = verdict
    review_state = ("manual" if needs_human else "citation_pending"
                    if raw_verdict in ("pass", "fail", "partial") and invalid else "")
    if needs_human or verdict not in ("pass", "fail", "partial") or invalid:
        verdict = "insufficient"
    return {
        "qid": q["qid"],
        "evidence_protocol": EVIDENCE_PROTOCOL,
        "rule_fingerprint":audit_fingerprint(q),
        "status": verdict,
        "verdict": raw_verdict,
        "review_issue": review_issue,
        "review_state": review_state,
        "confidence": obj.get("confidence"),
        "reason": obj.get("reason", ""),
        'policy_issue':policy_issue,'model_original_reason':model_reason if policy_issue else None,
        "evidence": obj.get("evidence", []),
        "conflicts": obj.get("conflicts", []),
        "missing": obj.get("missing", []),
        "invalid_quotes": obj.get("invalid_quotes", 0),
        "blocks_picked": picked,
        "blocks_sent": used,
        "chars": chars,
        "truncated": trunc,
        "prompt_chars": len(prompt),
        "tokens": usage.get("total_tokens"),
        "ms": int((time.time() - t0) * 1000),
        "provider": ai_settings()["provider"],
        "requested_model": ai_settings()["model"],
        "model": data.get("model") or ai_settings()["model"],
    }


def run(rid, qids=None, out_root="output/_web"):
    data = audit.load_blocks(rid, out_root)
    blocks = data["blocks"]
    outdir = os.path.join(out_root, rid)
    cache_path = os.path.join(outdir, "audit_ai.json")
    cache = {}
    if os.path.exists(cache_path):
        try:
            with open(cache_path, encoding="utf-8") as f:
                cache = json.load(f)
        except ValueError:
            cache = {}
    results = cache.get("items") or {}
    for q in audit.QS:
        if qids and q["qid"] not in qids:
            continue
        if q["qid"] in results and not qids:
            continue
        results[q["qid"]] = run_one(blocks, q, outdir)
        print("done", q["qid"], results[q["qid"]]["status"], results[q["qid"]].get("tokens"), flush=True)
    payload = {"doc": rid, "model": ai_settings()["model"], "items": results}
    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    return payload


if __name__ == "__main__":
    rid = sys.argv[1] if len(sys.argv) > 1 else "20261112-113659-fc3910"
    qids = sys.argv[2:] or None
    out = run(rid, qids)
    print(json.dumps({k: v["status"] for k, v in out["items"].items()}, ensure_ascii=False))
