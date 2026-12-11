"""盲区扫描：脚本没命中的正文块，交给第二个读者（DeepSeek）逐块看一遍。

产出：
  盲区扫描.json        每题的脚本覆盖、LLM 新增证据、无效引用
  盲区差异表.xlsx      人看的差异表（汇总 + 新增明细）

用法：
  python _tool/pdfblocks/blindscan.py [outdir] [--limit N] [--workers 4]
"""

import concurrent.futures as futures
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
import audit  # noqa: E402

OUT_ROOT = os.path.join(ROOT, "output", "_web")
API = "https://api.deepseek.com/chat/completions"

# 本轮先跑 9 个否决项 + 3 个打分项（与脚本结果对照）
PICK = ["V1", "V2", "V3", "V4", "V5", "V6", "V7", "V8", "V9", "S2", "S3", "S5"]


def api_key() -> str:
    p = os.path.expanduser("~/.dsh/.credentials.yaml")
    txt = open(p, encoding="utf-8").read()
    m = re.search(r"DEEPSEEK_API_KEY:\s*(\S+)", txt)
    if not m:
        raise SystemExit("未找到 DEEPSEEK_API_KEY")
    return m.group(1).strip()


def latest_dir() -> str:
    dirs = [d for d in os.listdir(OUT_ROOT) if os.path.isdir(os.path.join(OUT_ROOT, d))]
    dirs.sort(key=lambda d: os.path.getmtime(os.path.join(OUT_ROOT, d)))
    return dirs[-1]


def norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def call_llm(key: str, system: str, user: str, retries: int = 1) -> dict:
    body = json.dumps({
        "model": "deepseek-chat",
        "temperature": 0,
        "max_tokens": 1600,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }).encode("utf-8")
    last = None
    for _ in range(retries + 1):
        req = urllib.request.Request(API, data=body, headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + key,
        })
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                data = json.loads(r.read().decode("utf-8"))
            txt = data["choices"][0]["message"]["content"]
            usage = data.get("usage") or {}
            return {"ok": True, "text": txt, "usage": usage}
        except (urllib.error.URLError, KeyError, ValueError, TimeoutError) as e:
            last = str(e)
            time.sleep(2)
    return {"ok": False, "error": last}


def q_patterns(q):
    """一题的全部检索式：kws 是 {p,use} 字典，kw 是纯字符串（章/节标题）。"""
    out = []
    for k in q.get("kws") or []:
        if isinstance(k, dict) and k.get("p"):
            out.append(k["p"])
    for k in q.get("kw") or []:
        if isinstance(k, str) and k:
            out.append(re.escape(k))
    return out


def claimed_blocks(blocks) -> set:
    """被 24 题任一关键词命中的块。"""
    out = set()
    texts = [b for b in blocks if b.get("type") == "text"]
    rxs = []
    for q in audit.QS:
        for p in q_patterns(q):
            try:
                rxs.append(re.compile(p))
            except re.error:
                continue
    for b in texts:
        t = b.get("text") or ""
        if any(rx.search(t) for rx in rxs):
            out.add(b["block_id"])
    return out


def build_chunks(blocks, claimed, min_chars=30, size=2200):
    chunks, cur, cur_len = [], [], 0
    for b in blocks:
        if b.get("type") != "text":
            continue
        if b["block_id"] in claimed:
            continue
        t = (b.get("text") or "").strip()
        if len(t) < min_chars:
            continue
        if cur and cur_len + len(t) > size:
            chunks.append(cur)
            cur, cur_len = [], 0
        cur.append({"block": b["block_id"], "page": b["page_pdf"], "text": t,
                    "chapter": (b.get("chapter_path") or [""])[-1]})
        cur_len += len(t)
    if cur:
        chunks.append(cur)
    return chunks


SYSTEM = (
    "你是以工代赈项目可行性研究报告的评审专家。"
    "你的任务不是打分，而是判断给定的原文片段里，是否包含与下面某些审查项直接相关的信息。"
    "只依据片段内容判断，不得引用片段之外的知识。"
    "引用必须是片段中逐字出现的原文，不得改写、概括或拼接。"
    "只输出 JSON，不要解释。"
)


def make_prompt(qs, chunk) -> str:
    lines = []
    for q in qs:
        logic = q.get("logic") or ""
        if isinstance(logic, (list, tuple)):
            logic = "；".join(str(x) for x in logic)
        logic = re.sub(r"\s+", " ", logic)
        lines.append(f"- {q['qid']}【{q['group']}】{q['title']}：{logic[:110]}")
    body = "\n".join(
        f"[B:{c['block']} p:{c['page']}] {c['text']}" for c in chunk)
    return (
        "审查项（只判断这些）：\n" + "\n".join(lines) +
        "\n\n原文片段（每段以 [B:块号 p:页码] 开头）：\n" + body +
        "\n\n对每个审查项：若片段中有直接相关的内容，逐字摘录 1–2 句（每句 ≤100 字，必须出自片段）；"
        "没有就留空数组。不要为了凑数而摘录无关内容。\n"
        '输出格式：{"items":[{"qid":"V1","quotes":[{"block":"块号","quote":"逐字原文"}]}]}'
    )


def run(outdir: str, limit: int, workers: int):
    key = api_key()
    data = audit.load_blocks(os.path.basename(outdir), OUT_ROOT)
    blocks = data["blocks"]
    qs = [audit.BY_ID[q] for q in PICK]
    claimed = claimed_blocks(blocks)
    chunks = build_chunks(blocks, claimed)
    if limit:
        chunks = chunks[:limit]
    print(json.dumps({"blocks": len(blocks), "claimed": len(claimed),
                      "residual_chunks": len(chunks)}, ensure_ascii=False))

    def work(ch):
        r = call_llm(key, SYSTEM, make_prompt(qs, ch))
        return ch, r

    results = []
    with futures.ThreadPoolExecutor(max_workers=workers) as ex:
        for ch, r in ex.map(work, chunks):
            results.append((ch, r))
            print("chunk p%s-%s %s" % (ch[0]["page"], ch[-1]["page"], "ok" if r["ok"] else r.get("error")))

    new = {q["qid"]: [] for q in qs}
    invalid = 0
    tokens = 0
    for ch, r in results:
        if not r["ok"]:
            continue
        tokens += (r["usage"].get("prompt_tokens") or 0) + (r["usage"].get("completion_tokens") or 0)
        txt = r["text"]
        try:
            obj = json.loads(txt[txt.find("{"):txt.rfind("}") + 1])
        except ValueError:
            continue
        chunk_norm = norm("".join(c["text"] for c in ch))
        for item in obj.get("items") or []:
            qid = item.get("qid")
            if qid not in new:
                continue
            for qq in item.get("quotes") or []:
                quote = (qq.get("quote") or "").strip()
                if len(quote) < 8:
                    continue
                if norm(quote) not in chunk_norm:
                    invalid += 1
                    continue
                blk = next((c for c in ch if norm(quote) in norm(c["text"])), None)
                if not blk:
                    invalid += 1
                    continue
                rec = {"block": blk["block"], "page": blk["page"], "quote": quote,
                       "chapter": blk["chapter"]}
                if rec not in new[qid]:
                    new[qid].append(rec)

    payload = {"dir": outdir, "picked": PICK, "tokens": tokens,
               "invalid_quotes": invalid,
               "claimed_blocks": len(claimed),
               "residual_chunks": len(chunks),
               "items": [
                   {"qid": q["qid"], "title": q["title"], "group": q["group"],
                    "script_blocks": sum(1 for b in blocks
                                         if b.get("type") == "text"
                                         and any(_safe(p).search(b.get("text") or "")
                                                 for p in q_patterns(q))),
                    "new": new[q["qid"]]}
                   for q in qs
               ]}
    jp = os.path.join(ROOT, "盲区扫描.json")
    with open(jp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print(json.dumps({"json": jp, "tokens": tokens, "invalid": invalid,
                      "new_total": sum(len(v) for v in new.values())},
                     ensure_ascii=False))
    return payload


_RX_CACHE = {}


def _safe(p):
    if p not in _RX_CACHE:
        try:
            _RX_CACHE[p] = re.compile(p)
        except re.error:
            _RX_CACHE[p] = re.compile(r"(?!)")
    return _RX_CACHE[p]


def _ok(p):
    try:
        re.compile(p)
        return True
    except re.error:
        return False


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    limit = 0
    workers = 4
    for a in sys.argv[1:]:
        if a.startswith("--limit="):
            limit = int(a.split("=")[1])
        if a.startswith("--workers="):
            workers = int(a.split("=")[1])
    outdir = args[0] if args else os.path.join(OUT_ROOT, latest_dir())
    run(outdir, limit, workers)


if __name__ == "__main__":
    main()
