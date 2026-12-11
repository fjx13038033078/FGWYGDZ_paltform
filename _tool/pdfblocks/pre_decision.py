"""提前批的采纳策略和最小化留痕。原始模型数值、可验证建议和人工终分互不覆盖。"""
import hashlib
import json
import math
import re
from functools import lru_cache
from pathlib import Path


PROTOCOL = 7
STATUSES = {'pass', 'fail', 'partial', 'manual', 'insufficient', 'external', 'unknown'}


def stamp(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode()).hexdigest()


@lru_cache(maxsize=256)
def _file_digest(path, stat_key):
    h = hashlib.sha256()
    with open(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def inputs(folder):
    """原件及实际解析输入；命中缓存仅省去重复算文件哈希，不以时间戳代替版本。"""
    files = {}
    for name in ('source.pdf', 'blocks.json', 'result.json', 'scan_review.json', 'table_recovery.json', 'approval_ocr.json'):
        p = Path(folder) / name
        if p.is_file():
            s = p.stat()
            if name=='approval_ocr.json':
                try:
                    value=json.loads(p.read_text(encoding='utf-8'))
                    fields=('page','text','header_ocr','stamp_candidate','readable_date')
                    files[name]=stamp({'version':value.get('version'),'source_fingerprint':value.get('source_fingerprint'),
                        'pages':sorted([{k:row.get(k) for k in fields} for row in value.get('pages',[])],key=lambda row:row.get('page') or 0)})
                except (OSError,ValueError,TypeError):
                    files[name]=_file_digest(str(p),(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns))
            else:
                files[name] = _file_digest(str(p), (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns))
    return files.get('source.pdf'), stamp(files)


def basis(item, rule, implementation, original):
    keys = ('id', 'status', 'score', 'points', 'score_pending', 'reason', 'evidence', 'detail', 'sub_results',
            'business_checks', 'calculation_evidence', 'scan_evidence_stamp', 'risk_tier', 'format_findings', 'need_human')
    evidence = {k:item.get(k) for k in keys}
    if item.get('id') == 'V7':
        # 逐行展示的复算记录不改变既有 V7 分项判定依据。
        evidence['calculation_evidence'] = None
    return stamp([rule, implementation, original, evidence])


def matches(entry, rule_stamp, basis_stamp, input_stamp, item, settings):
    return bool(isinstance(entry, dict) and entry.get('protocol') == PROTOCOL
                and entry.get('rule_fingerprint') == rule_stamp and entry.get('basis_stamp') == basis_stamp
                and entry.get('input_stamp') == input_stamp and entry.get('scan_evidence_stamp') == item.get('scan_evidence_stamp')
                and entry.get('requested_model') == settings.get('model') and entry.get('provider') == settings.get('provider'))


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def snapshot(item):
    is_score = (item.get('cat') or item.get('category')) == '打分'
    return {'status':item.get('status'), 'score':item.get('score') if is_score and not item.get('score_pending') else None,
            'pending':bool(is_score and (item.get('score_pending') or item.get('score') is None))}


def adoption(item, ai, allow, parts):
    """写入模型回执及读取缓存时走同一门；只允许完整、有依据的分数调整。"""
    def hold(reason):
        return {'state':'withheld', 'reason':reason}
    if ai.get('review_issue'):
        return hold(ai['review_issue'])
    if (item.get('cat') or item.get('category')) != '打分':
        return hold('否决项的 AI 意见只供核对原件，不能代替程序取证或人工否决。')
    if item.get('score_pending') or item.get('status') == 'external' or ai.get('ocr_pending'):
        return hold('存在待核子项、扫描要件或外部依据；不改程序分。')
    if ai.get('manual_review_required') or ai.get('advisory_only'):
        return hold('本次复核仅提供独立建议，不改程序分。')
    if not allow:
        return hold('当前规则未启用 AI 子项分采纳。')
    cap = item.get('points')
    score = ai.get('suggested_score')
    expected = {p['id']:p['points'] for p in parts if p.get('enabled', True) and not p.get('advisory_only')}
    rows = ai.get('sub_scores') or []
    if (ai.get('protocol') != PROTOCOL or not expected or not number(cap) or not number(score)
            or not 0 <= score <= cap or not ai.get('evidence_refs') or ai.get('invalid_quotes')
            or len(rows) != len(expected) or any(not isinstance(r,dict) for r in rows)
            or {r.get('id') for r in rows} != set(expected)):
        return hold('未取得完整、有效的逐子项评分，不采纳整项分。')
    for r in rows:
        if (r.get('validation_status') != 'supported' or not r.get('evidence') or not number(r.get('earned'))
                or r.get('max') != expected[r['id']] or not 0 <= r['earned'] <= r['max']):
            return hold('有子项缺少适格原文或分数无效，不采纳整项分。')
    caps = sum(expected.values())
    if caps <= 0 or abs(round(sum(r['earned'] for r in rows) * cap / caps, 2) - score) > 1e-6:
        return hold('子项合计与整项建议分不一致。')
    status = 'pass' if score == cap else 'fail' if score == 0 else 'partial'
    if ai.get('verdict') != status or ai.get('status') != status:
        return hold('建议结论与逐项分数不一致。')
    return {'state':'adopted', 'reason':'每个启用子项的证据和分数均通过校验，按规则采纳；未经人工终审。'}


def safe_prose(value, limit=450):
    """包含名册、证件、联系方式或密钥的自由文本不进入新的 AI 记录。"""
    if not isinstance(value, str):
        return ''
    import survey_ai_scope
    if (survey_ai_scope._IDENTIFIER.search(re.sub(r'\s+', '', value)) or
            re.search(r'姓\s*名|证件号|身份证号|联系方式|家庭住址|(?:申请人|联系人|领款人|户主)\s*[:：]|(?i:Bearer\s+|(?:sk-|gw-)[\w-]{10})', value)):
        return '涉及个人字段的文字未保留，请在本机核对原页。'
    return value.strip()[:limit]


def receipt(entry):
    # 历史只留结构化数值、指纹和采纳情况，不复制旧响应原文/名册。
    if entry.get('protocol') != PROTOCOL:
        return {'legacy':True, 'attempt_id':None, 'adoption':{'state':'unknown','reason':'旧版无可核对的逐次采纳快照。'}}
    return {k:entry.get(k) for k in ('attempt_id','at','model','rule_fingerprint','basis_stamp','input_stamp',
            'source_sha256','packet_stamp','program','raw_suggestion','reported_parts','suggested_score','adoption')}


def trail(item, ai=None, previous=None):
    return {'program':snapshot(item), 'model':receipt(ai) if ai else None,
            'adoption':ai.get('adoption') if ai else {'state':'not_run','reason':'本轮没有适用于当前规则及材料的 AI 意见。'},
            'history':list(previous or []), 'human':None}
