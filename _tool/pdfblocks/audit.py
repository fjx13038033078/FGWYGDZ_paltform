# -*- coding: utf-8 -*-
"""脚本审查层：把 2027 评审框架的 24 个问题拆成可执行的检索/算术判据。

设计原则（与 kytool.judge 一致）：
- 只做确定性的事：查标题、查关键词、查表头、抽数字、算不等式；
- 抽不到数据就 unknown，不猜；需要读懂语义的标 need_ai；
- 每个结论都带证据（页码 + 原文句），供界面跳转原文。
"""
from __future__ import annotations

import json
import os
import re
import time

import rule_config

CN = "一二三四五六七八九十"


# ------------------------------------------------------------------ 基础

def load_blocks(rid: str, out_root: str) -> dict:
    p = os.path.join(out_root, rid, "blocks.json")
    with open(p, encoding="utf-8") as f:
        data = json.load(f)
    import scan_review
    if isinstance(data,dict) and data.get('blocks'):
        data['blocks']=scan_review.augment(data['blocks'],os.path.join(out_root,rid))
        data['blocks']=[{**b,'text':str(b.get('text') or ''),'chapter_path':b.get('chapter_path') or []} for b in data['blocks']]
    # 目录页的文字是条目清单，不是正文：审查前先剔掉，免得证据落在目录上
    rp = os.path.join(out_root, rid, "result.json")
    if os.path.isfile(rp):
        try:
            with open(rp, encoding="utf-8") as f:
                toc = set(json.load(f).get("toc_pages") or [])
            if toc and isinstance(data, dict) and data.get("blocks"):
                data["blocks"] = [b for b in data["blocks"] if b.get("page_pdf") not in toc]
        except (ValueError, OSError):
            pass
    if isinstance(data,dict) and data.get('blocks'):
        import table_scope
        data['blocks']=table_scope.from_folder(data['blocks'],os.path.join(out_root,rid))
    return data


def _texts(blocks):
    return [b for b in blocks if b.get("type") == "text" and (b.get("text") or "").strip()]


def _tables(blocks):
    return [b for b in blocks if b.get("type") == "table"]


def _sentence(text: str, m: re.Match, span: int = 60) -> str:
    a = max(0, m.start() - span)
    b = min(len(text), m.end() + span)
    s = text[a:b].replace("\n", " ")
    return s.strip()


def search(blocks, pattern: str, limit: int = 3, flags=0):
    """在正文块里检索正则，返回命中句 + 页码/章节。"""
    out = []
    rx = re.compile(pattern, flags)
    for b in _texts(blocks):
        t = b.get("text") or ""
        for m in rx.finditer(t):
            out.append({
                "page": b.get("page_pdf"),
                "chapter": (b.get("chapter_path") or [""])[-1],
                "quote": _sentence(t, m),
                "match": m.group(0)[:40],
            })
            if len(out) >= limit:
                return out
    return out


def count_hits(blocks, pattern: str, flags=0) -> dict:
    rx = re.compile(pattern, flags)
    n, pages = 0, []
    for b in _texts(blocks):
        t = b.get("text") or ""
        k = len(rx.findall(t))
        if k:
            n += k
            p = b.get("page_pdf")
            if p not in pages:
                pages.append(p)
    return {"hits": n, "pages": sorted(pages)}


def _amount(blocks, patterns):
    """按优先级找第一个金额（万元），返回 (值, 证据)。"""
    for pat in patterns:
        for b in _texts(blocks):
            t = b.get("text") or ""
            m = re.search(pat, t)
            if not m:
                continue
            try:
                v = float(m.group(1))
            except (ValueError, IndexError):
                continue
            return v, {"page": b.get("page_pdf"), "block_id": b.get("block_id"),
                       "chapter": (b.get("chapter_path") or [""])[-1],
                       "quote": _sentence(t, m)}
    return None, None


def _rank_title(t: str) -> int:
    if re.match(r"^第[一二三四五六七八九十百]+章", t):
        return 1
    if re.match(r"^第[一二三四五六七八九十百]+节", t):
        return 2
    if re.match(r"^（[一二三四五六七八九十]+）", t) or re.match(r"^\([一二三四五六七八九十]+\)", t):
        return 3
    if re.match(r"^\d{1,2}\s*[.、．]", t):
        return 4
    return 5


def _chapters(blocks, kws):
    """标题里含关键词的章/节，按「章 > 节 > （一）> 1.」排序，优先返回章级。"""
    cands, seen = [], set()
    for b in _texts(blocks):
        cp = b.get("chapter_path") or []
        title = (b.get("text") or "").strip()
        pool = [x for x in cp if x]
        if 3 <= len(title) <= 34 and not re.search(r"[，。；：]", title):
            pool.append(title)
        for c in pool:
            if c in seen:
                continue
            if any(k in c for k in kws):
                seen.add(c)
                cands.append({"title": c, "page": b.get("page_pdf"), "rank": _rank_title(c)})
    cands.sort(key=lambda x: x["rank"])
    return cands


# ------------------------------------------------------------------ 判据

def _kw_step(title: str, kw_spec, blocks):
    """跑一遍关键词表，产出台账 + 步骤文字。"""
    rows, hit_groups = [], 0
    for k in kw_spec:
        c = count_hits(blocks, k["p"])
        rows.append({"pat": k["p"], "kind": k.get("kind", "kw"),
                     "use": k["use"], "hits": c["hits"], "pages": c["pages"][:8]})
        if c["hits"]:
            hit_groups += 1
    step = f"{title}：{hit_groups}/{len(kw_spec)} 组关键词命中"
    return rows, hit_groups, step


def _evidence_from(blocks, kw_spec, limit=4):
    ev = []
    for k in kw_spec:
        ev += search(blocks, k["p"], limit=1)
        if len(ev) >= limit:
            break
    return ev[:limit]


def check_chapter(blocks, spec):
    found = _chapters(blocks, spec["kw"])
    ev = []
    for f in found[:2]:
        ev += search(blocks, re.escape(f["title"]), limit=1)
    if found:
        return "pass", f"命中专章/专节：{found[0]['title']}（p{found[0]['page']}）", ev
    return "fail", f"未找到含 {'、'.join(spec['kw'])} 的章或节标题", []


def check_table(blocks, spec):
    hits = []
    for t in _tables(blocks):
        tb = t.get("table") or {}
        head = "\t".join(str(x or "") for x in (tb.get("header") or []))
        body = "\n".join("\t".join(str(c or "") for c in r) for r in (tb.get("cells") or []))
        if any(k in head + body for k in spec["kw"]):
            hits.append({"page": t.get("page_pdf"),
                         "chapter": (t.get("chapter_path") or [""])[-1],
                         "quote": (head or body)[:120]})
    if hits:
        return "pass", f"找到含「{'、'.join(spec['kw'])}」的表格（p{hits[0]['page']}）", hits[:2]
    return "fail", f"未找到含「{'、'.join(spec['kw'])}」的表头或表格内容", []


def check_kwset(blocks, spec):
    """多组关键词齐备度：全中 pass / 部分 partial / 全无 fail。"""
    rows, hit_groups, step = _kw_step(spec["title"], spec["kws"], blocks)
    ev = _evidence_from(blocks, spec["kws"])
    total = len(spec["kws"])
    if hit_groups == total:
        return "pass", f"{hit_groups}/{total} 组要素齐备", ev, rows, step
    if hit_groups:
        return "partial", f"只命中 {hit_groups}/{total} 组要素", ev, rows, step
    return "fail", f"{total} 组要素均未命中", [], rows, step


def check_s8(blocks, spec):
    """概算表里必须真的有一列「劳务报酬」，不能只搜到词。"""
    hit = None
    for t in _tables(blocks):
        tb = t.get("table") or {}
        head = " ".join(str(x or "") for x in (tb.get("header") or []))
        body = " ".join(str(c or "") for r in (tb.get("cells") or []) for c in r)
        if "劳务报酬" in head and re.search(r"概算|估算|工程费用|合计", head + body):
            hit = {"page": t.get("page_pdf"),
                   "chapter": (t.get("chapter_path") or [""])[-1],
                   "quote": head[:140]}
            break
    rows, _, step = _kw_step(spec["title"], spec["kws"], blocks)
    if hit:
        return "pass", f"概算表（p{hit['page']}）含「劳务报酬」列：{hit['quote'][:70]}", [hit], rows, step
    # 退而求其次：正文里同时出现概算与劳务报酬
    st, d, ev, rows2, step2 = check_kwset(blocks, spec)
    return ("partial" if st == "pass" else st), "未在概算表头找到「劳务报酬」列；" + d, ev, rows2 or rows, step2 or step


def check_v1(blocks, spec):
    central, ev1 = _amount(blocks, [r"申请(?:中央|上级)[^。；，]{0,8}?资金[^。；]{0,6}?([\d.]+)\s*万元",
                                    r"中央预算内投资[^。；]{0,6}?([\d.]+)\s*万元"])
    pay, ev2 = _amount(blocks, [r"劳务报酬(?:共计|总额|规模|为)[^。；]{0,6}?([\d.]+)\s*万元",
                                r"发放劳务报酬[^。；]{0,6}?([\d.]+)\s*万元"])
    rows, _, step = _kw_step(spec["title"], spec["kws"], blocks)
    if central is None or pay is None:
        return ("unknown", "缺少数值：中央资金或劳务报酬金额未抽到",
                [x for x in (ev1, ev2) if x], rows, step)
    fund_min = rule_config.threshold("central_fund_min_wan", 200)
    fund_max = rule_config.threshold("central_fund_max_wan", 800)
    ratio_min = rule_config.threshold("wage_ratio_min_percent", 40)
    ok_range = fund_min <= central <= fund_max
    if central <= 0:
        return "fail", "中央资金须大于 0 万元，无法计算劳务报酬比例", [ev1, ev2], rows, step
    ratio = pay / central * 100
    ok_ratio = ratio >= ratio_min
    detail = (f"中央资金 {central:g} 万元（{'在' if ok_range else '不在'} {fund_min:g}–{fund_max:g} 区间）；"
              f"劳务报酬 {pay:g} 万元，占比 {ratio:.1f}%（{'≥' if ok_ratio else '<'} {ratio_min:g}%）。"
              "此处核对金额区间及劳务报酬比例，财评材料与建安费比例见提前批评审 V1。")
    st = "pass" if (ok_range and ok_ratio) else "fail"
    return st, detail, [x for x in (ev1, ev2) if x], rows, step


def check_v7(blocks, spec):
    # 历史脚本V7对应标准V8：共用取数词典和严格大于判据。
    import preaudit
    result=preaudit._eval_v8(blocks)
    rows,_,step=_kw_step(spec['title'],spec['kws'],blocks)
    status=result['status'] if result['status'] in ('pass','fail') else 'unknown'
    return status,result['reason'],result.get('evidence',[]),rows,step


def check_v4(blocks, spec):
    pop, ev1 = _amount(blocks, [r"常住人口[^。；]{0,10}?(\d+)\s*人"])
    drive, ev2 = _amount(blocks, [r"(?:吸纳|带动)(?:当地群众|务工人数|就业)[^。；]{0,6}?(\d+)\s*人"])
    rows, _, step = _kw_step(spec["title"], spec["kws"], blocks)
    ev = [e for e in (ev1, ev2) if e]
    if pop is None or drive is None:
        return "unknown", "缺少常住人口或带动就业人数", ev, rows, step
    ok = pop > drive
    return ("pass" if ok else "fail"), \
        f"常住人口 {pop:g} 人 {'>' if ok else '≤'} 带动就业 {drive:g} 人", ev, rows, step


# ------------------------------------------------------------------ 24 问

def _q(qid, cat, group, title, logic, kind="kwset", need_ai=False, kws=None, kw=None, note=""):
    return {"qid": qid, "cat": cat, "group": group, "title": title, "logic": logic,
            "kind": kind, "need_ai": need_ai, "kws": kws or [], "kw": kw or [], "note": note}


def _kw(p, use, kind="正则"):
    return {"p": p, "use": use, "kind": kind}


NEG = [
    _kw(r"楼堂馆所|办公用房|生产用房|主体厂房", "楼堂馆所/生产用房"),
    _kw(r"大中型机械|机械设备|交通工具|车辆|路灯|垃圾桶", "设备/交通工具/批量资产"),
    _kw(r"花草|苗木|树木|绿化|观赏", "绿化/观赏类"),
    _kw(r"种畜|仔禽|饲料|化肥|种子", "生产性物资"),
    _kw(r"技能培训|管护岗位补贴", "培训/管护补贴"),
    _kw(r"围墙|大门|院坝|顶棚|立面改造|庭院", "入户类非集体设施"),
    _kw(r"泵站|提灌站|电灌站|堤坝|水库", "泵站/堤坝"),
    _kw(r"风雨亭|雕塑|彩绘|廊桥|篱笆|亮化", "景观类设施"),
]

QS = [
    _q("V1", "一票否决", "形式审查", "规模与比例",
        ["锚定“申请中央/上级资金”金额", "汇总“劳务报酬共计/总额”金额",
         "按规则配置判中央资金额度与劳务报酬比例"],
       kind="v1", kws=[_kw(r"申请(?:中央|上级)[^。；]{0,8}?资金", "定位中央资金"),
                       _kw(r"中央预算内投资", "中央资金口径"),
                       _kw(r"劳务报酬(?:共计|总额|规模|为)", "定位劳务报酬总额")]),
    _q("V2", "一票否决", "形式审查", "申报资料深度",
       ["统计图纸页与“概算/概算书”章节", "检索“初步设计批复”", "深度是否达标由 AI 判断"],
       kind="v2", need_ai=True, kws=[_kw(r"初步设计|设计图纸|图纸目录", "初设深度标志"),
                                     _kw(r"概算(?:书|册)|投资概算", "概算册"),
                                     _kw(r"批复", "初设批复")]),
    _q("V3", "一票否决", "形式审查", "文本及数据一致性",
       ["抽取 6 类关键数据的全部出现位置", "同项数值不同者列为不一致候选", "长文本（建设内容/组织模式）由 AI 比对"],
       kind="v3", need_ai=True, kws=[_kw(r"吸纳(?:务工|就业)人数|带动(?:当地群众|就业)[^。；]{0,6}人", "吸纳人数"),
                                     _kw(r"劳务报酬(?:共计|总额|规模)", "劳务报酬规模"),
                                     _kw(r"项目总投资", "总投资"),
                                     _kw(r"申请(?:中央|上级)[^。；]{0,8}?资金", "中央投资"),
                                     _kw(r"建设内容及规模|建设规模", "建设内容规模"),
                                     _kw(r"村民自建|劳务合作社|股份经济合作社", "组织模式")]),
    _q("V4", "一票否决", "政策符合性", "政策导向",
       ["比较常住人口与带动就业人数", "检索重点群体、受灾等表述", "“是否聚焦/是否分散”由 AI 判断"],
       kind="v4", need_ai=True, kws=[_kw(r"常住人口", "常住人口"),
                                     _kw(r"(?:吸纳|带动)[^。；]{0,10}?人", "带动人数"),
                                     _kw(r"重点群体|脱贫人口|监测对象|易地搬迁", "重点群体"),
                                     _kw(r"受灾|灾后|救灾", "受灾情况")]),
    _q("V5", "一票否决", "政策符合性", "资金投向",
       ["按负面清单 8 类逐类检索", "命中句检查否定语境（不得/禁止/不属于）", "未否定的命中列为否决风险"],
       kind="v5", need_ai=True, kws=NEG),
    _q("V6", "一票否决", "政策符合性", "造价合理性",
       ["定位概算/估算表与单价、工程量", "单价×工程量与合价勾稽", "偏离行业定额的判断由 AI 完成"],
       kind="v6", need_ai=True, kws=[_kw(r"综合单价|单价", "单价"),
                                     _kw(r"定额", "行业定额"),
                                     _kw(r"工程量", "工程量"),
                                     _kw(r"概算|估算", "概算表")]),
    _q("V7", "一票否决", "政策符合性", "前期费用控制",
       ["抽总投资、中央资金、其他费、预备费、建安费", "判（总投资−中央）≥（其他费+预备费）", "判建安费≥中央资金"],
       kind="v7", kws=[_kw(r"项目总投资", "总投资"),
                       _kw(r"申请(?:中央|上级)[^。；]{0,8}?资金", "中央资金"),
                       _kw(r"工程建设其他费|其他费", "其他费"),
                       _kw(r"预备费", "预备费"),
                       _kw(r"建安工程费|工程费用", "建安费")]),
    _q("V8", "一票否决", "政策符合性", "受益主体",
       ["检索村民自建/理事会/合作社", "检索招标、政府采购等矛盾表述", "承接方式是否实质自建由 AI 复核"],
       kind="v8", need_ai=True, kws=[_kw(r"村民自建", "自建方式"),
                                     _kw(r"项目理事会|理事会", "理事会"),
                                     _kw(r"劳务合作社|股份经济合作社", "合作社"),
                                     _kw(r"公开招标|招标|政府采购", "矛盾表述")]),
    _q("V9", "一票否决", "政策符合性", "劳务报酬比例测算",
       ["检索公益岗/产业运营是否计入劳务报酬", "按 7/6 要素核对完整性", "测算过程是否成立由 AI 判断"],
       kind="v9", need_ai=True, kws=[_kw(r"公益性岗位", "公益岗"),
                                     _kw(r"岗位工种|用工规模|工资标准|劳动力来源|资金渠道|承诺函", "公益岗 7 要素"),
                                     _kw(r"折股量化|分红|运营主体", "产业运营要素")]),

    # ------------------------------------------------ 打分 15
    _q("S1", "打分", "群众务工组织方案", "“群众务工组织”专章",
       ["章节标题检索（兼容“务工组织/群众务工”）"], kind="chapter", kw=["群众务工组织", "务工组织"]),
    _q("S2", "打分", "群众务工组织方案", "“自建实施方案”专章/节",
       ["标题检索", "检索组织架构、流程图、班组设置", "内容完整性由 AI 判断"],
       kind="s2", need_ai=True, kws=[_kw(r"自建实施方案|实施方案", "方案专章"),
                                     _kw(r"组织架构|结构图|流程图|班组", "架构/班组")]),
    _q("S3", "打分", "群众务工组织方案", "承接方式与劳务组织模式论证",
       ["按 8 个要素检索：模式/主体/领导小组/责任人/宣传摸底/民主审议/报名/合同/考勤/监督",
        "要素齐备度脚本给，论证质量由 AI 判断"],
       kind="s3", need_ai=True, kws=[_kw(r"领导小组|责任人", "领导小组"),
                                     _kw(r"宣传|摸底", "宣传摸底"),
                                     _kw(r"民主审议|村民代表", "民主审议"),
                                     _kw(r"报名|务工合同|考勤|监督", "流程要素")]),
    _q("S4", "打分", "群众务工组织方案", "劳动力摸底分析",
       ["检索摸底调查表与部门盖章数据", "口径与扎实性由 AI 判断"],
       kind="s4", need_ai=True, kws=[_kw(r"劳动力摸底|摸底调查表|劳动力调查", "摸底表"),
                                     _kw(r"农业农村局|人社局|统计局|盖章", "部门数据")]),
    _q("S5", "打分", "群众务工组织方案", "务工带动与增收效果",
       ["吸纳人数与摸底数据互印证", "检索重点群体分项与人均增收", "分析深度由 AI 判断"],
       kind="s5", need_ai=True, kws=[_kw(r"吸纳|带动[^。；]{0,8}人", "带动人数"),
                                     _kw(r"人均增收|增收", "增收"),
                                     _kw(r"脱贫人口|监测对象|易地搬迁|重点群体", "重点群体")]),
    _q("S6", "打分", "劳务报酬测算方案", "“用工需求和劳务报酬测算”专章",
       ["章节标题检索（兼容“用工需求/劳务报酬测算”）"], kind="chapter",
       kw=["用工需求", "劳务报酬测算"]),
    _q("S7", "打分", "劳务报酬测算方案", "区分劳务/机械工程量",
       ["表头检索人工费/机械费", "正文检索劳务工程量/机械工程量"],
       kind="s7", kws=[_kw(r"劳务工程量", "劳务工程量"),
                       _kw(r"机械工程量", "机械工程量"),
                       _kw(r"人工费", "人工费"),
                       _kw(r"机械费|机械台班|机械工", "机械费")]),
    _q("S8", "打分", "劳务报酬测算方案", "概算表单列劳务报酬",
       ["定位概算/估算表", "表头检索“劳务报酬”列"],
       kind="s8", kws=[_kw(r"概算表|投资估算|概算", "概算表"),
                       _kw(r"劳务报酬", "劳务报酬列")]),
    _q("S9", "打分", "劳务报酬测算方案", "发放标准与额度逐项落实",
       ["抽总工日、人均务工天数、吸纳人数", "勾稽：人数≈总工日÷人均天数", "三表口径一致性由 AI 判断"],
       kind="s9", need_ai=True, kws=[_kw(r"总用工|用工总量|工日", "总工日"),
                                     _kw(r"人均[^。；]{0,4}?(\d+)\s*天", "人均务工天数"),
                                     _kw(r"发放标准|日工资|单价", "发放标准")]),
    _q("S10", "打分", "劳务报酬发放方案", "“劳务报酬发放”专章",
       ["章节标题检索"], kind="chapter", kw=["劳务报酬发放"]),
    _q("S11", "打分", "劳务报酬发放方案", "发放五要素",
       ["检索发放主体、方式、周期、小程序"],
       kind="s11", kws=[_kw(r"财政局|财政所", "发放主体"),
                        _kw(r"一卡通|银行转账|银行卡", "发放方式"),
                        _kw(r"按月|每月", "发放周期"),
                        _kw(r"小程序", "务工小程序")]),
    _q("S12", "打分", "劳务报酬发放方案", "发放监督管理",
       ["检索公示、台账、监督、核查", "正则抽公示期天数"],
       kind="s12", kws=[_kw(r"公示|公开栏", "公示"),
                        _kw(r"台账", "台账"),
                        _kw(r"监督|核查", "监督"),
                        _kw(r"拖欠|克扣|弄虚作假", "禁止性要求")]),
    _q("S13", "打分", "前期要件", "可研/初设批复",
       ["检索批复文件与 6 项要点", "批复与报告一致性由 AI 判断"],
       kind="s13", need_ai=True, kws=[_kw(r"批复", "批复"),
                                      _kw(r"不招投标|简化发包|村民自建|赈济模式", "批复要点"),
                                      _kw(r"吸纳[^。；]{0,8}人|劳务报酬[^。；]{0,8}万元", "批复数据")]),
    _q("S14", "打分", "前期要件", "用地/环评/水保林地/配套承诺",
       ["检索用地预审、永久基本农田、环评、承诺函", "文件有效性由 AI 判断"],
       kind="s14", need_ai=True, kws=[_kw(r"用地预审|规划选址|永久基本农田|生态保护红线", "用地"),
                                      _kw(r"环评|环境影响登记表", "环评"),
                                      _kw(r"水土保持|林地", "水保/林地"),
                                      _kw(r"承诺函|配套资金", "配套承诺")]),
    _q("S15", "打分", "前期要件", "简化审批与配套承诺",
       ["检索简易审批、合并办理、承诺函、债务说明", "适用性由 AI 判断"],
       kind="s15", need_ai=True, kws=[_kw(r"简易审批|合并办理|简化", "简化审批"),
                                      _kw(r"承诺函", "承诺函"),
                                      _kw(r"债务", "不新增债务")]),
]

BY_ID = {q["qid"]: q for q in QS}

# ---- 人工裁决落下来的补丁：别名 / 正则，不改代码 ----
OVERRIDES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rules", "overrides.json")


def _apply_overrides():
    try:
        with open(OVERRIDES_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return
    for q in QS:
        ov = data.get(q["qid"]) or {}
        if not ov:
            continue
        q["kws"] = q.get("kws") or []
        for a in ov.get("aliases") or []:
            q["kws"].append(_kw(re.escape(a), "人工补别名"))
        for p in ov.get("patterns") or []:
            q["kws"].append(_kw(p, "人工补正则"))


_apply_overrides()

# 五项表格增强之外，脚本及其AI问题均沿用原版定义。
import legacy_script
_legacy_questions={q['qid']:q for q in legacy_script.QS}
QS=[_legacy_questions[q['qid']] for q in QS if q['qid'].startswith('V')]


# ------------------------------------------------------------------ 运行

def _negated(sentence: str) -> bool:
    return bool(re.search(r"不得|禁止|严禁|不属于|不适用|不用于|不得用于|不纳入|不作为|不予|排除|负面清单", sentence))


def _negated_near(text: str, start: int, end: int) -> bool:
    """命中词前 110 字、后 30 字内出现否定词，才算政策引述而非实际投向。"""
    seg = text[max(0, start - 110):min(len(text), end + 30)]
    return bool(re.search(r"不得|禁止|严禁|不属于|不适用|不用于|不得用于|不纳入|不作为|不予|排除|负面清单|不应", seg))


def run_one(blocks, q) -> dict:
    t0 = time.time()
    import table_review
    if q['qid'] not in table_review.SCRIPT_TO_STANDARD:
        import legacy_script
        original=next(x for x in legacy_script.QS if x['qid']==q['qid'])
        return legacy_script.run_one(blocks,original)
    kind = q["kind"]
    rows, step = [], ""
    status, detail, ev = "unknown", "", []

    if kind == "chapter":
        status, detail, ev = check_chapter(blocks, {"kw": q["kw"]})
        rows, hit_groups, step = _kw_step(q["title"], [_kw(re.escape(k), "专章标题") for k in q["kw"]], blocks)

    elif kind in ("s7", "s11", "s12"):
        status, detail, ev, rows2, step = check_kwset(blocks, {**q, "kws": q["kws"]})
        rows = rows2
        if kind == "s7":
            st2, d2, ev2 = check_table(blocks, {"kw": ["劳务工程量"]})
            if status != "pass" and st2 == "pass":
                status, detail = "partial", detail + "；" + d2
                ev = ev + ev2

    elif kind == "v1":
        status, detail, ev, rows, step = check_v1(blocks, q)
    elif kind == "v7":
        status, detail, ev, rows, step = check_v7(blocks, q)
    elif kind == "v4":
        status, detail, ev, rows, step = check_v4(blocks, q)
    elif kind == "v5":
        rows, hit_groups, step = _kw_step(q["title"], q["kws"], blocks)
        risks = []
        for k in q["kws"]:
            rx = re.compile(k["p"])
            done = False
            for b in _texts(blocks):
                t = b.get("text") or ""
                for m in rx.finditer(t):
                    if _negated_near(t, m.start(), m.end()):
                        continue
                    risks.append({"use": k["use"], "page": b.get("page_pdf"),
                                  "chapter": (b.get("chapter_path") or [""])[-1],
                                  "quote": _sentence(t, m, 50)})
                    done = True
                    break
                if done:
                    break
        if risks:
            status = "ai"
            detail = (f"命中负面清单词 {len(risks)} 类（{'、'.join(r['use'] for r in risks[:5])}），"
                      "出现在非否定语境，需 AI 判断是否为采购/建设内容")
            ev = [{"page": r["page"], "chapter": r["chapter"], "quote": r["quote"]} for r in risks[:4]]
        else:
            status = "pass"
            detail = "负面清单命中均为否定/政策引述语境，未发现禁投建设内容"
    elif kind == "s8":
        status, detail, ev, rows, step = check_s8(blocks, q)
    else:
        # 通用：关键词齐备度 + 需要时交 AI
        status, detail, ev, rows, step = check_kwset(blocks, q)
        if q["need_ai"]:
            status = "ai"

    if not step:
        step = f"{q['title']}：检索完成"
    if not rows:
        rows = []
    out = {
        "qid": q["qid"], "cat": q["cat"], "group": q["group"], "title": q["title"],
        "logic": q["logic"], "need_ai": q["need_ai"],
        "status": status, "detail": detail,
        "steps": [step], "kw": rows, "evidence": ev,
        "ms": int((time.time() - t0) * 1000),
    }
    import table_review
    standard_id = table_review.SCRIPT_TO_STANDARD.get(q['qid'])
    if standard_id:
        subject = table_review.subject_for(blocks, standard_id)
        out['table_review'] = subject
        out['base_status'] = out['status']
        out['status'] = 'ai' if subject['table_ids'] else 'unknown'
        out['need_ai'] = True
        out['detail'] = subject['reason']
        out['steps'].append('共享表格规则 '+standard_id+'：'+str(subject['checks']['table_blocks'])+'个表块、'+str(subject['checks']['calculations'])+'条复算、'+str(subject['checks']['findings'])+'条待核线索')
        out['evidence'] += [{'block_id':s['table_id'],'page':s['page'],'quote':s['quote']} for s in subject['evidence'][:12]]
    return out


def run_all(blocks) -> list[dict]:
    return [run_one(blocks, q) for q in QS]


def meta() -> list[dict]:
    return [{"qid": q["qid"], "cat": q["cat"], "group": q["group"], "title": q["title"],
             "logic": q["logic"], "need_ai": q["need_ai"]} for q in QS]
