"""从项目正文及概况表提取主要工程类别和各自原文。"""
import re

import veto_evidence as ve
from v3_sources import current_text


_LABEL = (
    r"建设规模及主要建设内容|建设规模及内容|建设规模与内容|"
    r"(?:主要)?建设内容及规模|(?:本项目|项目|工程|本工程)?(?:主要)?(?:建设内容|建设规模)|本项目实施内容"
)
_OVERVIEW = re.compile(
    r"(?:^|[\n。；：:])\s*(?:[\d一二三四五六七八九十.、（）()]+\s*)?"
    r"(?:" + _LABEL + r")(?:\s*[：:]\s*|\s*\n\s*|\s*(?:主要)?(?:包括|如下|为|是)\s*)"
    r"\s*(?:[：:]\s*)?(?=([\s\S]{1,650}))"
)
_STOP = re.compile(
    r"(?:。\s*)?(?:以上工程|项目施工难度|施工难度|项目用地|项目建成后|"
    r"项目总投资|资金来源|建设工期|建设性质|项目业主|组织实施方式|"
    r"符合(?:资金|.*?管理办法)|参考(?:标准|项目)|预计可带动|监督举报电话)"
)
_IGNORE = re.compile(r"\.{4,}|未采用|不采用|不涉及|不建设|未实施|备选方案|可选择|示例|拟申报的重点建设领域")
_WORKS = (
    ("生产道路", r"(?:乡村)?生产道路"),
    ("道路改造与硬化", r"(?<!生产)道路(?:硬化|改造|改建)|田间(?:道路|路)|村(?:内|庄)道路|水泥混凝土道路|道路工程|村道|路面硬化|新建道路"),
    ("排水沟", r"排水沟|排灌沟渠|截排水沟|排水渠"),
    ("边坡支护", r"边坡支护|边坡防护|护坡(?:工程)?"),
    ("污水管线", r"污水(?:管线|管道|管网|工程|治理|收集|管(?:修复|改造))|排污(?:管网|管道|工程)"),
    ("雨水管网", r"雨水(?:管网|管线|管道)"),
    ("给水工程", r"给水(?:管网|管道|工程)?|供水(?:管线|管道|管网|工程)"),
    ("土地整理", r"土地整理|土地平整|土地覆土|土地翻耕|耕地整理|农田平整"),
    ("护地坝", r"护地[坝堤]|砌筑护坝|护坝砌筑"),
    ("挡土墙", r"挡土墙|挡墙(?:工程)?"),
    ("河道治理", r"河道(?:清淤|治理|整治)|河床清淤|清淤疏浚|疏浚河道"),
    ("河堤修复", r"河堤(?:修复|加固)|(?:修复|加固)河堤"),
    ("涵洞", r"涵洞|管涵|圆管涵"),
    ("桥梁", r"桥梁|便桥|小桥"),
    ("场地硬化", r"(?:场地|公共场地|广场)硬化"),
    ("灌溉设施", r"灌溉(?:工程|设施|渠道|管网|管道)|衬砌渠道|灌渠"),
    ("配电线路", r"配电线路|电力线路|低压线路"),
    ("泵站或水井", r"泵站|提灌站|电灌站|机井"),
    ("蓄水设施", r"蓄水池|蓄水设施|蓄水工程"),
    ("温室大棚", r"玻璃温室|日光温室|温室大棚"),
)
_WORK_PATTERNS = tuple((name, re.compile(pattern)) for name, pattern in _WORKS)
_ITEM = re.compile(
    r"^(?:拟|计划)?(?:新建|改建|重建|修建|修复|维修|拆除|改造|治理|整治|铺设|敷设|安装|砌筑|加固|清淤|硬化)"
    r"([\u4e00-\u9fff]{2,16}(?:工程|设施|管道|线路|水池|房|渠|站|井|池|坝|路))"
    r"(?=\d|共|约|长度|面积|等|$|[，、。；（(])"
)


def names(text):
    names = {}
    for clause in re.split(r"[，,；;、。]|及(?=[\u4e00-\u9fff])", text):
        value = re.sub(r"\s+", "", clause)
        if _IGNORE.search(value):
            continue
        found = [(label, pattern.search(value)) for label, pattern in _WORK_PATTERNS]
        if any(match for _, match in found):
            for label, match in sorted(((label, m) for label, m in found if m), key=lambda item: item[1].start()):
                names.setdefault(label, None)
        elif match := _ITEM.match(value):
            names.setdefault(match[1], None)
    return list(names)


def extract(blocks):
    found = {}

    def record(block, quote, value, rank, row=None):
        value = _STOP.split(value, maxsplit=1)[0]
        if _IGNORE.search(value[:45]) or not value.strip():
            return
        matched = names(value)
        if not matched:
            return
        ref = ve.ref(block, quote.strip())
        if row is not None:
            ref["row"] = row
        # 工程量概述和同项目批复优先作为原文导航；同类只保留一条最佳出处。
        rank += 2 * bool(re.search(r"\d(?:\.\d+)?\s*(?:米|公里|亩|公顷|㎡|hm2|m\b|座|处)", value, re.I))
        rank -= bool(block.get("ocr_provenance"))
        for name in matched:
            old = found.get(name)
            if old is None or rank > old["rank"]:
                found[name] = {"name": name, "evidence": ref, "rank": rank}

    for index, block in enumerate(blocks):
        if ve.policy(block) or block.get("role") in ("drawing", "header_footer", "review_candidate") or block.get("review_candidate"):
            continue
        if block.get("evidence_status") == "ocr_pending":
            continue
        if block.get("type") == "table":
            for row_number, row in enumerate((block.get("table") or {}).get("cells") or [], 1):
                for label, value in zip(row, row[1:]):
                    if re.fullmatch(_LABEL, re.sub(r"[\s：:]", "", str(label or ""))):
                        record(block, str(value or ""), str(value or ""), 5, row_number)
            continue
        if not ve.document_text(block):
            continue
        raw = current_text(ve.text(block))
        if not raw:
            continue
        for match in _OVERVIEW.finditer(raw):
            if _IGNORE.search(match[1][:35]):
                continue
            value = match[1]
            # PDF 常在同页把批复条目拆成多个文字块。
            following = blocks[index + 1] if index + 1 < len(blocks) else {}
            if ("。" not in value and following.get("page_pdf") == block.get("page_pdf")
                    and ve.document_text(following)):
                value += "\n" + ve.text(following)[:650]
            value = value.split("。", 1)[0]
            label = match[0]
            rank = 6 if "规模" in label else 5 if "主要建设内容" in label else 3
            quote = match[1].split("。", 1)[0]
            record(block, quote, quote, rank)
            if value != quote:
                continuation = value[len(match[1]):].strip()
                record(following, continuation, continuation, rank)
        for sentence in re.split(r"[。；\n]", raw):
            value = re.sub(r"\s+", "", sentence)
            if re.match(r"(?:本项目|本工程)(?:沿线|此次)?(?:拟|计划)?(?:新建|改建|修复|修建|铺设|敷设|改造)", value):
                record(block, sentence, re.sub(r"^(?:本项目|本工程)(?:沿线|此次)?", "", value), 1)
    high = [v for v in found.values() if v["rank"] >= 5]
    chosen = high or list(found.values())
    return [{"name": v["name"], "evidence": v["evidence"]} for v in chosen]
