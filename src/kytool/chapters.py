# -*- coding: utf-8 -*-
"""章节层：目录解析 + 标题识别 + 章节树 + 每个块的章节全称回填。

为什么不用 PDF 书签：可研 PDF 大多没有 outline，只能从目录页和正文标题推。
两条路并行，互为校验：目录页给出权威的"标题→页码"，正文标题给出精确 bbox。
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from .schema import Block
from .pdfdoc import PageInfo


_CN_NUM = "一二三四五六七八九十百零〇两"

_CHAPTER_RE = re.compile(rf"^第\s*([{_CN_NUM}\d]{{1,6}})\s*章\s*[、.:：]?\s*(.*)$")
# 节号必须带小数点（1.2 / 1.2.3），避免把"1、xxx"这类列表项当成标题
_SECTION_RE = re.compile(r"^(\d{1,2})\.(\d{1,2})(?:\.(\d{1,2}))?(?:\.(\d{1,2}))?\s*[、.．:：]?\s*(\S.*)$")
# 中文序号式节标题："（一）项目概况" / "一、项目概况"
_CN_ITEM_RE = re.compile(
    r"^(?:[（(]\s*([一二三四五六七八九十]{1,3})\s*[)）]|([一二三四五六七八九十]{1,3})\s*[、.．])\s*(\S.*)$"
)
_TOC_LINE = re.compile(r"^(?P<title>.+?)[\s.·…\-—_]{2,}(?P<page>\d{1,4})\s*$")
_TOC_LINE2 = re.compile(r"^(?P<title>(?:第[{n}]{{1,6}}章|\d{{1,2}}(?:\.\d{{1,2}}){{0,3}})\s*\S.*?)\s+(?P<page>\d{{1,4}})\s*$".format(n=_CN_NUM))
_HEADING_KEYWORDS = ("目录", "目次")
# 真正的目录页：整行只有"目录/目次"，而不是正文里以"目录，"开头的句子
_TOC_MARK = re.compile(r"^(?:目\s*录|目\s*次|contents)$", re.I)


@dataclass
class Heading:
    level: int
    title: str
    page_pdf: int
    page_doc: int | None
    source: str            # toc / heading
    block_id: str = ""
    y: float = 0.0
    children: list["Heading"] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "level": self.level, "title": self.title,
            "page_pdf": self.page_pdf, "page_doc": self.page_doc,
            "source": self.source, "block_id": self.block_id,
            "children": [c.to_dict() for c in self.children],
        }


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def _cn2int(s: str) -> int | None:
    """中文章号转整数：十三 → 13，十 → 10，一 → 1。"""
    s = (s or "").strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    d = {"零": 0, "〇": 0, "一": 1, "二": 2, "三": 3, "四": 4,
         "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    if "十" in s:
        a, _, b = s.partition("十")
        hi = d.get(a, 1) if a else 1
        lo = d.get(b, 0) if b else 0
        return hi * 10 + lo
    if len(s) == 1:
        return d.get(s)
    return None


def _title_level(title: str) -> int:
    """从标题文本推断层级：第六章=1，6.1=2，6.1.1=3。"""
    t = _norm(title)
    if _CHAPTER_RE.match(t):
        return 1
    m = _SECTION_RE.match(t)
    if m:
        return sum(1 for g in m.groups()[:4] if g)
    if _CN_ITEM_RE.match(t):
        return 2
    return 1


def _toc_page_indices(pages: list[PageInfo], limit: int = 20) -> list[int]:
    """定位目录页：前 20 页中出现"目录/目次"字样的页。"""
    hits = []
    for p in pages[:limit]:
        if not p.has_text:
            continue
        # 目录通常与前文页码不连续，且页面文字较少
        hits.append(p.page_pdf)
    return hits


def detect_toc(doc, pages: list[PageInfo], max_pages: int = 50) -> list[dict]:
    """扫描前若干页，抽取"标题 …… 页码"形式的目录条目。"""
    items: list[dict] = []
    for p in pages[:max_pages]:
        if not p.has_text:
            continue
        page = doc[p.page_pdf - 1]
        text = page.get_text("text")
        if not any(k in _norm(text) for k in _HEADING_KEYWORDS):
            continue
        for raw in text.splitlines():
            line = raw.strip()
            if len(line) < 4:
                continue
            m = _TOC_LINE.match(line) or _TOC_LINE2.match(line)
            if not m:
                continue
            title = m.group("title").strip(" .·…-—_")
            try:
                pg = int(m.group("page"))
            except ValueError:
                continue
            if len(title) < 2 or pg <= 0:
                continue
            items.append({
                "level": _title_level(title),
                "title": title,
                "page_doc": pg,
                "page_pdf": None,
                "source": "toc",
            })
    # 目录可能跨页重复识别同一标题，去重保序
    seen = set()
    out = []
    for it in items:
        key = (_norm(it["title"]), it["page_doc"])
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out


def _repeated_lines(pages: list[PageInfo], blocks: list[Block]) -> set[str]:
    """在 ≥5 页重复出现的短文本视为页眉/页脚，不当作标题。"""
    cnt = Counter()
    for b in blocks:
        if b.type == "text" and len(b.text) <= 40 and "\n" not in b.text:
            cnt[_norm(b.text)] += 1
    return {t for t, c in cnt.items() if c >= 5 and t}


def find_toc_pages(doc, pages: list[PageInfo], max_pages: int = 50) -> set[int]:
    """找出目录页（物理页号）：含"目录/目次"的页 + 紧随其后、条目密集的页。

    这些页上的标题行只是目录条目，不能当正文标题，否则会插到第一章之前。
    """
    hit = []
    for p in pages[:max_pages]:
        if not p.has_text:
            continue
        # 只认独立成行的"目录/目次"：正文里的"目录，分年度明确…"不是目录页
        raw = doc[p.page_pdf - 1].get_text("text")
        if any(_TOC_MARK.match(x.strip()) for x in raw.splitlines() if x.strip()):
            hit.append(p.page_pdf)
    if not hit:
        return set()
    out = set(hit)
    # 目录常连续 1-3 页：后面只要"点线 + 页码"的条目仍然密集就算目录页。
    # 注意不能要求行短——带省略号点线的目录行往往很长。
    last = max(hit)
    for p in pages[last:last + 4]:
        raw = doc[p.page_pdf - 1].get_text("text")
        lines = [x.strip() for x in raw.splitlines() if x.strip()]
        hits = sum(1 for x in lines if _TOC_LINE.match(x) or _TOC_LINE2.match(x))
        if hits >= 3:
            out.add(p.page_pdf)
        else:
            break
    return out


def detect_headings(blocks: list[Block], toc_titles: set[str],
                    exclude_pages: set[int] | None = None) -> list[Heading]:
    """从正文块里识别标题。

    判定：文本短、单行/双行、匹配章号或编号前缀，且字号/加粗高于正文。
    """
    sizes = []
    for b in blocks:
        for f in b.flags:
            if f.startswith("size="):
                try:
                    sizes.append(float(f[5:]))
                except ValueError:
                    pass
    body_size = Counter(sizes).most_common(1)[0][0] if sizes else 10.5
    repeated = _repeated_lines([], blocks)

    out: list[Heading] = []
    cur_chap = 0
    skip = exclude_pages or set()
    for b in blocks:
        if b.type != "text":
            continue
        if b.page_pdf in skip:
            continue
        t = b.text.strip()
        if not t or "\n" in t or len(t) > 45:
            continue
        key = _norm(t)
        if key in repeated:
            continue
        is_chap = bool(_CHAPTER_RE.match(key))
        is_sec = bool(_SECTION_RE.match(key))
        is_item = bool(_CN_ITEM_RE.match(key))
        known = any(k and (key == k or key.startswith(k)) for k in toc_titles)
        # 有章号/节号即认定为标题：不少可研 PDF 的节标题与正文字号一致、
        # 也不加粗，靠字号判断会漏掉大量节。
        if not (is_chap or is_sec or is_item or known):
            continue
        # "（一）xxx""一、xxx"这类编号既可能是节标题，也可能是正文列表项。
        # 目录里出现过的直接认；没出现的，只认带括号的那种（"（一）主要建设内容及规模"），
        # 裸编号"七、"多半是合同条款/正文列表，不放行。
        if is_item and not (is_chap or is_sec) and not known:
            if not t[:1] in "（(":
                continue
            if t.endswith("。") or "：" in t or ":" in t:
                continue
        # 节号首位必须等于当前章号，否则是"42.4%""1.8 米"这类正文数字，
        # 不是标题；含百分号的短行同样排除。
        if is_sec and not known:
            if "%" in t:
                continue
            x = int(_SECTION_RE.match(key).group(1))
            if cur_chap and x != cur_chap:
                continue
        if is_chap:
            n = _cn2int(_CHAPTER_RE.match(key).group(1))
            if n:
                cur_chap = n
        out.append(Heading(
            level=_title_level(t), title=t,
            page_pdf=b.page_pdf, page_doc=b.page_doc,
            source="heading", block_id=b.block_id, y=b.bbox[1],
        ))
    return out


def build_tree(items: list[Heading]) -> list[Heading]:
    """按 level 压成树。"""
    roots: list[Heading] = []
    stack: list[Heading] = []
    for h in items:
        while stack and stack[-1].level >= h.level:
            stack.pop()
        if stack:
            stack[-1].children.append(h)
        else:
            roots.append(h)
        stack.append(h)
    return roots


def assign_to_blocks(blocks: list[Block], headings: list[Heading]) -> None:
    """按阅读顺序给每个块填 chapter_path（就地修改）。

    标题块本身归属章节：章标题 → 该章；节标题 → 该节（含自身）。
    """
    order = sorted(headings, key=lambda h: (h.page_pdf, h.y))
    # 建立块顺序键
    for b in blocks:
        b.flags = [f for f in b.flags if not f.startswith("chap=")]

    idx = 0
    stack: list[Heading] = []
    for b in sorted(blocks, key=lambda x: (x.page_pdf, x.bbox[1], x.bbox[0])):
        while idx < len(order):
            h = order[idx]
            if (h.page_pdf, h.y) > (b.page_pdf, b.bbox[1]):
                break
            while stack and stack[-1].level >= h.level:
                stack.pop()
            stack.append(h)
            idx += 1
        path = [h.title for h in stack if h.level <= 3]
        b.chapter_path = path
        if stack:
            b.chapter_no = stack[0].title
            b.flags.append(f"chap={stack[0].title}")


def merge_toc_and_heading(toc: list[dict], headings: list[Heading]) -> list[Heading]:
    """目录给页码（权威），正文给 bbox（精确）。目录项优先。"""
    if not toc:
        return headings
    by_title = {}
    for h in headings:
        by_title.setdefault(_norm(h.title), h)
    merged: list[Heading] = []
    used = set()
    for it in toc:
        key = _norm(it["title"])
        h = by_title.get(key)
        if h is not None:
            h.level = it["level"]
            h.source = "toc+heading"
            merged.append(h)
            used.add(key)
        else:
            merged.append(Heading(
                level=it["level"], title=it["title"],
                page_pdf=0, page_doc=it["page_doc"], source="toc",
            ))
    # 补上目录里没有、但正文明显是标题的
    for h in headings:
        if _norm(h.title) not in used and h.level <= 2:
            merged.append(h)
    merged.sort(key=lambda h: (h.page_pdf, h.y))
    return merged
