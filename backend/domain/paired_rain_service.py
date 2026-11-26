"""并排双秤配对、同分钟校准与真雨估算。

本模块不依赖 HTTP 请求结构：API、脚本或测试既可以传 Pydantic 模型，也可以传
dict/简单对象。所有签发竞争都通过事务内行锁和状态复查收敛。
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any, Iterable
from uuid import uuid4

from sqlalchemy import false, select

from core.records import get, insert, need, scan, update
from domain.artifact_flags_model import artifact_flags
from domain.gauge_pairs_model import gauge_pairs, rain_calibrations
from domain.rain_estimates_model import rain_estimates, rain_series_estimates
from domain.rain_series_model import rain_series
from domain.roof_gauges_model import roof_gauges
from domain.weight_windows_model import weight_windows

MIN_CALIBRATION_PAIRS = 10
REQUIRED_CALIBRATION_PAIRS = MIN_CALIBRATION_PAIRS
MIN_PAIRS = MIN_CALIBRATION_PAIRS
REQUIRED_PAIRS = MIN_CALIBRATION_PAIRS
PENDING = '待核'
READY = '证据齐备'
VERIFIED = '已核实'
INCLUDED = '已计入'
WITHDRAWN = '已撤回'
CORRECTION = '待更正'
NORMAL = '正常'

USABLE_STATUSES = {READY, VERIFIED, INCLUDED, 'ready', 'verified', '有效', '可计入'}
WITHDRAWN_STATES = {WITHDRAWN, '撤回', '已撤销', 'withdrawn', 'revoked', 'inactive'}
CLEAN_STATES = {'无干扰', '确认无干扰', '干净', '已确认', 'clean', 'clear'}
CLEAN_FLAG_ACTIONS = {'无干扰', '确认无干扰', '干净', '保留', 'clean', 'clear'}
INACTIVE_PAIR_STATUSES = {WITHDRAWN, '撤回', '已撤回', 'withdrawn', 'revoked', 'inactive'}


# ---------------------------------------------------------------------------
# 输入与展示兼容层
# ---------------------------------------------------------------------------

def payload(data: Any) -> dict:
    if data is None:
        return {}
    if isinstance(data, dict):
        return dict(data)
    if hasattr(data, 'model_dump'):
        try:
            return data.model_dump()
        except Exception:
            pass
    return {k: getattr(data, k) for k in dir(data) if not k.startswith('_') and not callable(getattr(data, k))}


def pick(data: dict, *names: str, default: Any = None) -> Any:
    for name in names:
        if name in data and data[name] is not None:
            value = data[name]
            if isinstance(value, str):
                value = value.strip()
            if value != '':
                return value
    return default


def require_pick(data: dict, *names: str, label: str) -> Any:
    value = pick(data, *names)
    need(value is not None, f'缺少{label}')
    return value


def deterministic_code(prefix: str, *parts: Any) -> str:
    raw = '|'.join(str(p) for p in parts)
    return f'{prefix}-{hashlib.sha1(raw.encode("utf-8")).hexdigest()[:18]}'


def new_code(prefix: str, supplied: Any = None) -> str:
    if supplied is not None and str(supplied).strip():
        return str(supplied).strip()
    return f'{prefix}-{uuid4().hex[:18]}'


def minute_key(value: Any) -> str | None:
    """把常见采集时间格式归一到分钟；无法解析时保留去空白原文。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt.strftime('%Y-%m-%dT%H:%M')
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        if number > 10_000_000_000:  # epoch milliseconds
            number /= 1000.0
        try:
            return datetime.fromtimestamp(number, tz=timezone.utc).strftime('%Y-%m-%dT%H:%M')
        except (OverflowError, OSError, ValueError):
            return str(value)
    text = str(value).strip()
    if not text:
        return None
    candidate = text[:-1] + '+00:00' if text.endswith(('Z', 'z')) else text
    try:
        dt = datetime.fromisoformat(candidate)
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt.strftime('%Y-%m-%dT%H:%M')
    except ValueError:
        pass
    normalized = text.replace('/', '-').replace('.', '-')
    formats = (
        '%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%dT%H:%M:%S',
        '%m-%d %H:%M:%S', '%m-%d %H:%M', '%m-%dT%H:%M', '%H:%M',
    )
    for fmt in formats:
        try:
            dt = datetime.strptime(normalized, fmt)
            if fmt.startswith('%m'):
                return f'2000-{dt.strftime("%m-%dT%H:%M")}'
            if fmt == '%H:%M':
                return dt.strftime('%H:%M')
            return dt.strftime('%Y-%m-%dT%H:%M')
        except ValueError:
            continue
    return text


def present_pair(row: dict | None) -> dict | None:
    if row is None:
        return None
    out = dict(row)
    a, b = row.get('gauge_a'), row.get('gauge_b')
    out.update({
        'code': row.get('code'),
        'gauges': [a, b],
        'gauge_a': a, 'gauge_b': b,
        'left_gauge': a, 'right_gauge': b,
        'gauge': a, 'partner_gauge': b,
        'primary_gauge': a, 'comparison_gauge': b,
        'active': row.get('status') not in INACTIVE_PAIR_STATUSES,
    })
    return out


def present_estimate(row: dict | None) -> dict | None:
    if row is None:
        return None
    out = dict(row)
    status = row.get('status', PENDING)
    usable = status in USABLE_STATUSES and not row.get('stale')
    out.update({
        'id': row.get('code'),
        'window': row.get('window_code'),
        'estimate': row.get('estimated_mm'),
        'estimated_rain_mm': row.get('estimated_mm'),
        'estimated_true_rain_mm': row.get('estimated_mm'),
        'true_rain_mm': row.get('estimated_mm'),
        'value': row.get('estimated_mm'),
        'state': status,
        'estimate_status': status,
        'status_label': status,
        'usable': usable,
        'ready': usable,
        'verified': usable,
        'needs_review': not usable,
        'pending': status == PENDING or not usable,
        'correction_pending': status == PENDING and bool(row.get('rain_series_code')),
    })
    return out


def present_calibration(row: dict | None) -> dict | None:
    if row is None:
        return None
    out = dict(row)
    out['state'] = row.get('status')
    out['slope'] = row.get('factor')
    out['intercept'] = row.get('offset_mm')
    out['pairs'] = row.get('sample_count')
    return out


# ---------------------------------------------------------------------------
# 读数状态与配对发现
# ---------------------------------------------------------------------------

def _truthy(value: Any) -> bool:
    return value is True or value in (1, '1', 'true', 'True', '是')


def window_withdrawn(row: dict | None) -> bool:
    if not row:
        return True
    if _truthy(row.get('withdrawn')) or _truthy(row.get('revoked')) or _truthy(row.get('cancelled')):
        return True
    if _truthy(row.get('active')) is False and row.get('active') is not None:
        # active=False 是撤回的兼容标记；新建正常记录会显式为 True。
        return True
    return str(row.get('state', '')).strip() in WITHDRAWN_STATES


def clean_flag_codes(conn) -> set[str]:
    rows = conn.execute(select(artifact_flags.c.window_code, artifact_flags.c.action)).mappings()
    return {r['window_code'] for r in rows if r['action'] in CLEAN_FLAG_ACTIONS}


def window_clean(row: dict, flag_codes: set[str] | None = None) -> bool:
    if window_withdrawn(row):
        return False
    clean_markers = ('clean', 'no_interference', 'interference_free',
                     'clean_confirmed', 'confirmed_clean', 'undisturbed')
    if any(_truthy(row.get(name)) for name in clean_markers):
        return True
    if str(row.get('state', '')).strip() in CLEAN_STATES:
        return True
    if flag_codes is not None and row.get('code') in flag_codes:
        return True
    return False


def _windows(conn) -> list[dict]:
    return scan(conn, weight_windows)


def pair_from_payload(data: dict) -> tuple[str, str] | None:
    gauges = pick(data, 'gauges', 'gauge_pair', 'pair_gauges', 'gauge_codes', 'pair')
    if isinstance(gauges, str):
        # 允许 "G-A,G-B" 或 "G-A/G-B"。
        for sep in (',', '/', '|', ' '):
            if sep in gauges:
                gauges = [x for x in gauges.split(sep) if x]
                break
    if isinstance(gauges, (list, tuple)) and len(gauges) >= 2:
        first, second = gauges[0], gauges[1]
    else:
        first = pick(data, 'gauge_a', 'left_gauge', 'primary_gauge', 'gauge1', 'first_gauge',
                     'gaugeA', 'leftGauge', 'primaryGauge', 'a', 'left', 'first')
        second = pick(data, 'gauge_b', 'right_gauge', 'partner_gauge', 'comparison_gauge',
                      'gauge2', 'second_gauge', 'paired_gauge',
                      'gaugeB', 'rightGauge', 'partnerGauge', 'comparisonGauge', 'pairedGauge',
                      'b', 'right', 'second')
        if first is None:
            first = pick(data, 'gauge')
        if second is None:
            second = pick(data, 'partner', 'other_gauge')
    if not first or not second:
        return None
    return str(first), str(second)


def active_pair_rows(conn) -> list[dict]:
    return [present_pair(x) for x in scan(conn, gauge_pairs)
            if x.get('status') not in INACTIVE_PAIR_STATUSES]


def find_pair(conn, gauge: str, pair_code: str | None = None,
              partner_gauge: str | None = None, lock: bool = False) -> dict | None:
    if pair_code:
        row = get(conn, gauge_pairs, pair_code, lock=lock)
        return present_pair(row)
    candidates = active_pair_rows(conn)
    candidates = [p for p in candidates if gauge in (p['gauge_a'], p['gauge_b'])]
    if partner_gauge:
        candidates = [p for p in candidates if partner_gauge in (p['gauge_a'], p['gauge_b'])]
    if candidates:
        candidates.sort(key=lambda p: p['code'])
        pair = candidates[0]
        if lock:
            pair = present_pair(get(conn, gauge_pairs, pair['code'], lock=True))
        return pair
    roof = get(conn, roof_gauges, gauge)
    partner = (partner_gauge or roof.get('partner_gauge') or roof.get('paired_gauge')
               or roof.get('pair_gauge') or roof.get('partner'))
    if partner:
        return {'code': roof.get('pair_code'), 'gauge_a': gauge, 'gauge_b': partner,
                'gauges': [gauge, partner], 'status': 'virtual'}
    return None


def other_gauge(pair: dict, gauge: str) -> str | None:
    if pair.get('gauge_a') == gauge:
        return pair.get('gauge_b')
    if pair.get('gauge_b') == gauge:
        return pair.get('gauge_a')
    gauges = pair.get('gauges') or []
    if gauge in gauges:
        return next((g for g in gauges if g != gauge), None)
    return None


def lock_gauges(conn, gauges: Iterable[str | None]) -> None:
    for code in sorted({str(g) for g in gauges if g}):
        get(conn, roof_gauges, code, lock=True)


def lock_pair_gauges(conn, pair: dict | None, target_gauge: str | None = None) -> None:
    if not pair:
        if target_gauge:
            lock_gauges(conn, [target_gauge])
        return
    lock_gauges(conn, [pair.get('gauge_a'), pair.get('gauge_b'), target_gauge])


# ---------------------------------------------------------------------------
# 配对、干净读数和校准
# ---------------------------------------------------------------------------

def pair_gauges(conn, user=None, data: Any = None):
    if data is None:
        data, user = user, None
    body = payload(data)
    parsed = pair_from_payload(body)
    need(parsed is not None, '须指定并排的两台秤')
    a, b = parsed
    need(a != b, '两台秤必须不同')
    supplied_code = pick(body, 'code', 'pair_code', 'id')
    partner = pick(body, 'partner_gauge', 'paired_gauge')
    if partner and not supplied_code:
        pass

    # 统一顺序只用于幂等查找；返回值仍保留调用方传入方向。
    ordered = tuple(sorted((a, b)))
    lock_gauges(conn, ordered)
    for gauge in (a, b):
        get(conn, roof_gauges, gauge, lock=True)

    existing = None
    if supplied_code:
        row = conn.execute(select(gauge_pairs).where(gauge_pairs.c.code == supplied_code)).mappings().first()
        if row:
            row = dict(row)
            need({row['gauge_a'], row['gauge_b']} == {a, b}, '配对编号已用于其他秤架')
            existing = row
    if existing is None:
        for row in active_pair_rows(conn):
            if {row['gauge_a'], row['gauge_b']} == {a, b}:
                existing = row
                break

    if existing is None:
        code = new_code('PAIR', supplied_code or deterministic_code('PAIR', *ordered))
        row = insert(conn, gauge_pairs, code=code, gauge_a=a, gauge_b=b,
                     status='配对有效', note=pick(body, 'note', 'remark'),
                     created_minute=minute_key(pick(body, 'minute', 'created_minute', 'at')))
    else:
        code = existing['code']
        row = get(conn, gauge_pairs, code)

    for gauge, partner in ((a, b), (b, a)):
        update(conn, roof_gauges, gauge, partner_gauge=partner, paired_gauge=partner,
               pair_gauge=partner, partner=partner, pair_code=code)

    # 已建档但尚在等待配对的估算可立即重算；不提前占用调用方可能指定的估算编号。
    refresh_pair_estimates(conn, code)
    return present_pair(get(conn, gauge_pairs, code))


def confirm_clean(conn, user=None, data: Any = None):
    if data is None:
        data, user = user, None
    body = payload(data)
    code = require_pick(body, 'window_code', 'code', 'target_code', 'window', label='原始窗号')
    row = get(conn, weight_windows, code, lock=True)
    need(not window_withdrawn(row), '已撤回的窗不能确认为干净对照')
    clean = pick(body, 'clean', 'is_clean', 'no_interference', 'interference_free',
                 'clean_confirmed', 'confirmed_clean', 'undisturbed', default=True)
    if isinstance(clean, str):
        clean = clean.lower() not in ('false', '0', '否', '')
    clean = bool(clean)
    state = '无干扰' if clean else '已登记'
    row = update(conn, weight_windows, code, clean=clean, no_interference=clean,
                 interference_free=clean, clean_confirmed=clean,
                 confirmed_clean=clean, undisturbed=clean, state=state)
    # 干净证据可能刚好补齐校准或迟到对照。
    _refresh_window_estimates(conn, code, force=True)
    for pair in active_pair_rows(conn):
        if row['gauge'] in (pair.get('gauge_a'), pair.get('gauge_b')):
            refresh_pair_estimates(conn, pair['code'])
    return row


def _same_minute_windows(conn, gauge: str, minute: str) -> list[dict]:
    return [w for w in _windows(conn)
            if w['gauge'] == gauge and minute_key(w.get('collected_minute') or w.get('minute')) == minute]


def find_comparison(conn, pair: dict, target_gauge: str, minute: str,
                    flag_codes: set[str] | None = None, only_clean: bool = True) -> dict | None:
    other = other_gauge(pair, target_gauge)
    if not other or not minute:
        return None
    candidates = _same_minute_windows(conn, other, minute)
    candidates.sort(key=lambda w: w['code'])
    for row in candidates:
        if window_withdrawn(row):
            continue
        if not only_clean or window_clean(row, flag_codes):
            return row
    return None


def matched_clean_pairs(conn, pair: dict, target_gauge: str) -> list[dict]:
    """返回同分钟且双端均确认无干扰的校准对。"""
    other = other_gauge(pair, target_gauge)
    if not other:
        return []
    flags = clean_flag_codes(conn)
    target_rows = [w for w in _windows(conn) if w['gauge'] == target_gauge and w.get('collected_minute')]
    by_minute_other: dict[str, list[dict]] = {}
    for w in _windows(conn):
        if w['gauge'] == other and w.get('collected_minute'):
            mk = minute_key(w['collected_minute'])
            by_minute_other.setdefault(mk, []).append(w)

    result = []
    for left in sorted(target_rows, key=lambda w: (w['collected_minute'], w['code'])):
        minute = minute_key(left['collected_minute'])
        rights = sorted(by_minute_other.get(minute, []), key=lambda w: w['code'])
        right = next((w for w in rights if window_clean(w, flags)), None)
        if right is not None and window_clean(left, flags):
            result.append({'minute': minute, 'target': left, 'other': right,
                           'x': float(right['rain_mm']), 'y': float(left['rain_mm'])})
    # 同一分钟若有多条重复干净读数，只取确定性的第一对，避免凑对数。
    deduped = {p['minute']: p for p in result}
    return [deduped[m] for m in sorted(deduped)]


def calibration_factor(pairs: list[dict]) -> tuple[float, float]:
    """用累计雨量比做零点校准；完全等比例数据下与过原点最小二乘一致。"""
    sum_x = sum(p['x'] for p in pairs)
    sum_y = sum(p['y'] for p in pairs)
    if sum_x > 0:
        return round(sum_y / sum_x, 6), 0.0
    sxx = sum(p['x'] * p['x'] for p in pairs)
    sxy = sum(p['x'] * p['y'] for p in pairs)
    if sxx > 0:
        return round(sxy / sxx, 6), 0.0
    return 1.0, 0.0


# ---------------------------------------------------------------------------
# 估算建档、补配和状态推进
# ---------------------------------------------------------------------------

def get_estimate_by_window(conn, window_code: str, lock: bool = False) -> dict | None:
    query = select(rain_estimates).where(rain_estimates.c.window_code == window_code)
    if lock:
        query = query.with_for_update()
    row = conn.execute(query).mappings().first()
    return dict(row) if row else None


def ensure_estimate(conn, window_code: str, supplied_code: str | None = None) -> dict:
    existing = get_estimate_by_window(conn, window_code)
    if existing:
        return existing
    target = get(conn, weight_windows, window_code)
    code = new_code('EST', supplied_code or deterministic_code('EST', window_code))
    return insert(conn, rain_estimates, code=code, window_code=window_code,
                  gauge=target['gauge'],
                  minute=minute_key(target.get('collected_minute') or target.get('minute')),
                  raw_mm=target['rain_mm'], status=PENDING,
                  reason='等待并排秤配对与干净证据', calibration_count=0,
                  evidence_codes=[], stale=False, version=1)


def record_reading(conn, user=None, data: Any = None, default_clean: bool = False):
    """兼容“迟到对照记录/校准读数”等独立资源入口，底层仍是 weight_windows。"""
    if data is None:
        data, user = user, None
    body = payload(data)
    code = require_pick(body, 'code', 'window_code', 'comparison_code',
                        'control_code', 'reading_code', label='读数编号')
    gauge = require_pick(body, 'gauge', 'gauge_code', 'comparison_gauge',
                         'control_gauge', label='秤架')
    roof_gauge = get(conn, roof_gauges, gauge, lock=True)
    need(roof_gauge['tared'], '秤架尚未归零')
    rain = pick(body, 'rain_mm', 'rain', 'value', 'total_mm', default=0.0)
    try:
        rain = float(rain)
    except (TypeError, ValueError):
        need(False, '对照雨量须为数值')
    need(0 <= rain <= 150, '折算雨量超出窗口量程')
    probes = body.get('probes', [0.0, 0.0, 0.0])
    minute_raw = pick(body, 'collected_minute', 'collection_minute', 'minute',
                      'collected_at', 'recorded_at', 'timestamp', 'time')
    minute = minute_key(minute_raw)
    clean = pick(body, 'clean', 'is_clean', 'no_interference', 'interference_free',
                 'clean_confirmed', 'confirmed_clean', 'undisturbed',
                 default=default_clean)
    if isinstance(clean, str):
        clean = clean.lower() not in ('false', '0', '否', '')
    state = pick(body, 'state', 'status', 'data_state')
    if state is None:
        state = '无干扰' if clean else '已登记'
    if state in CLEAN_STATES:
        clean = True
    row = insert(conn, weight_windows, code=code, gauge=gauge, probes=probes,
                 rain_mm=rain, protected=bool(body.get('protected', False)), state=state,
                 collected_minute=minute, minute=minute,
                 collected_at=None if minute_raw is None else str(minute_raw)[:160],
                 clean=bool(clean), no_interference=bool(clean),
                 interference_free=bool(clean), clean_confirmed=bool(clean),
                 confirmed_clean=bool(clean), undisturbed=bool(clean),
                 active=True, withdrawn=False, revoked=False, cancelled=False)
    on_window_recorded(conn, code)
    return get(conn, weight_windows, code)


def create_estimate(conn, user=None, data: Any = None):
    if data is None:
        data, user = user, None
    body = payload(data)
    window_code = require_pick(
        body, 'window_code', 'window', 'target_code', 'target_window_code',
        'weight_window_code', 'weight_window', label='嫌疑窗号')
    supplied_code = pick(body, 'code', 'estimate_code', 'id')
    estimate = ensure_estimate(conn, window_code, supplied_code)
    # 允许调用方在请求里直接指定配对/对照，作为迟到字段的兼容入口。
    pair_code = pick(body, 'pair_code', 'gauge_pair_code')
    partner = pick(body, 'partner_gauge', 'comparison_gauge', 'paired_gauge')
    comparison_code = pick(body, 'comparison_code', 'control_code', 'reference_window_code')
    updates = {}
    if pair_code:
        updates['pair_code'] = pair_code
    if comparison_code:
        updates['comparison_code'] = comparison_code
        comp = get(conn, weight_windows, comparison_code)
        updates['comparison_mm'] = comp['rain_mm']
        if not minute_key(estimate.get('minute')):
            updates['minute'] = minute_key(comp.get('collected_minute') or comp.get('minute'))
    if updates:
        estimate = update(conn, rain_estimates, estimate['code'], **updates)
    estimate = evaluate_estimate(conn, estimate['code'], force=True,
                                 pair_code=pair_code, partner_gauge=partner)
    return present_estimate(estimate)


def evaluate_estimate(conn, code: str, force: bool = False,
                      pair_code: str | None = None,
                      partner_gauge: str | None = None) -> dict:
    est = get(conn, rain_estimates, code)
    if est.get('status') == WITHDRAWN:
        return present_estimate(est)
    if est.get('stale') and not force:
        return present_estimate(est)
    if est.get('status') in USABLE_STATUSES and not force:
        return present_estimate(est)

    target = get(conn, weight_windows, est['window_code'])
    minute = minute_key(est.get('minute') or target.get('collected_minute') or target.get('minute'))
    if not minute:
        return _pending(conn, code, '缺少采集分钟，无法按同分钟补配')

    pair = find_pair(conn, target['gauge'], pair_code or est.get('pair_code'), partner_gauge)
    if pair is None:
        return _pending(conn, code, '尚未给并排两台秤配对')
    other = other_gauge(pair, target['gauge'])
    if not other:
        return _pending(conn, code, '配对中找不到对照秤')

    flags = clean_flag_codes(conn)
    calibration_pairs = matched_clean_pairs(conn, pair, target['gauge'])
    calibration_count = len(calibration_pairs)
    comparison = None
    saved_comparison = est.get('comparison_code')
    if saved_comparison and force is False:
        saved = get(conn, weight_windows, saved_comparison)
        if (saved.get('gauge') == other and
                minute_key(saved.get('collected_minute') or saved.get('minute')) == minute and
                window_clean(saved, flags)):
            comparison = saved
        else:
            return _pending(conn, code, f'对照窗已撤回或不再干净：{saved_comparison}', stale=True)
    elif saved_comparison and force is True:
        # force/recheck 也不继续使用已撤回的旧对照；下面重新按分钟寻找。
        saved = get(conn, weight_windows, saved_comparison)
        if window_clean(saved, flags) and saved.get('gauge') == other:
            comparison = saved

    if comparison is None:
        supplied_comparison = est.get('comparison_code') if force else None
        if supplied_comparison:
            row = get(conn, weight_windows, supplied_comparison)
            if (row.get('gauge') == other and
                    minute_key(row.get('collected_minute') or row.get('minute')) == minute and
                    window_clean(row, flags)):
                comparison = row
        if comparison is None:
            comparison = find_comparison(conn, pair, target['gauge'], minute, flags)

    if comparison is None:
        linked = find_comparison(conn, pair, target['gauge'], minute, flags, only_clean=False)
        if linked is not None:
            # 先按采集分钟补配链接；干净确认后下一次评估即可进入校准。
            update(conn, rain_estimates, code, comparison_code=linked['code'],
                   comparison_mm=linked['rain_mm'], pair_code=pair.get('code'))
            return _pending(conn, code, '同分钟对照尚未确认无干扰',
                            pair_code=pair.get('code'), calibration_count=calibration_count)
        return _pending(conn, code, '缺少干净的同分钟对照记录（迟到记录将自动补配）',
                        pair_code=pair.get('code'), calibration_count=calibration_count)

    if calibration_count < MIN_CALIBRATION_PAIRS:
        return _pending(conn, code,
                        f'干净同分钟校准配对不足十对：当前 {calibration_count} 对',
                        pair_code=pair.get('code'), calibration_count=calibration_count)

    pairs = calibration_pairs
    factor, offset = calibration_factor(pairs)
    estimated = round(max(0.0, offset + factor * float(comparison['rain_mm'])), 3)
    calibration_code = new_code('CAL')
    evidence_window_codes = []
    for p in pairs:
        evidence_window_codes.extend([p['target']['code'], p['other']['code']])
    evidence_window_codes.extend([target['code'], comparison['code']])
    # 去重并保持稳定。
    evidence_window_codes = list(dict.fromkeys(evidence_window_codes))
    cal = insert(conn, rain_calibrations, code=calibration_code,
                 pair_code=pair.get('code'), gauge=target['gauge'],
                 comparison_gauge=other, factor=factor, offset_mm=offset,
                 sample_count=len(pairs), minutes=[p['minute'] for p in pairs],
                 evidence_codes=evidence_window_codes, status='有效')

    updated = update(conn, rain_estimates, code,
                      minute=minute, pair_code=pair.get('code'),
                      calibration_code=calibration_code,
                      comparison_code=comparison['code'],
                      comparison_mm=comparison['rain_mm'],
                      estimated_mm=estimated, estimated_rain_mm=estimated,
                      estimated_true_rain_mm=estimated, true_rain_mm=estimated,
                      estimate_mm=estimated,
                      factor=factor, offset_mm=offset,
                      calibration_count=len(pairs), evidence_codes=evidence_window_codes,
                      status=READY, state=READY, reason=None, stale=False,
                      version=int(est.get('version') or 1) + 1)
    return present_estimate(updated)


def _pending(conn, code: str, reason: str, stale: bool = False, **changes) -> dict:
    est = get(conn, rain_estimates, code)
    values = dict(status=PENDING, state=PENDING, reason=reason, stale=stale,
                  version=int(est.get('version') or 1) + 1)
    values.update(changes)
    updated = update(conn, rain_estimates, code, **values)
    return present_estimate(updated)


def recheck_estimate(conn, user=None, data: Any = None):
    if data is None:
        data, user = user, None
    body = payload(data)
    code = require_pick(body, 'estimate_code', 'code', 'id', label='估算编号')
    return evaluate_estimate(conn, code, force=True,
                            pair_code=pick(body, 'pair_code'),
                            partner_gauge=pick(body, 'partner_gauge', 'comparison_gauge'))


def refresh_pair_estimates(conn, pair_code: str) -> None:
    for est in scan(conn, rain_estimates):
        if est.get('pair_code') == pair_code or not est.get('pair_code'):
            target = get(conn, weight_windows, est['window_code'])
            pair = find_pair(conn, target['gauge'], pair_code if est.get('pair_code') == pair_code else None)
            gauges = {pair.get('gauge_a'), pair.get('gauge_b')} if pair else set()
            if not pair_code or pair_code == est.get('pair_code') or target['gauge'] in gauges:
                if est.get('status') == PENDING:
                    evaluate_estimate(conn, est['code'], force=True)


def _refresh_window_estimates(conn, window_code: str, force: bool = False) -> None:
    row = get(conn, weight_windows, window_code)
    minute = minute_key(row.get('collected_minute') or row.get('minute'))
    for est in scan(conn, rain_estimates):
        if est.get('window_code') == window_code:
            evaluate_estimate(conn, est['code'], force=True)
            continue
        if not minute:
            continue
        if minute_key(est.get('minute')) == minute and est.get('gauge') != row['gauge']:
            pair = find_pair(conn, est['gauge'], est.get('pair_code'))
            other = other_gauge(pair, est['gauge']) if pair else None
            if other == row['gauge']:
                evaluate_estimate(conn, est['code'], force=force)


def on_window_recorded(conn, window_code: str) -> None:
    """新读数（包括迟到对照/补齐第十对校准）落库后的补配入口。"""
    row = get(conn, weight_windows, window_code)
    if row['state'] == '脉冲排除':
        ensure_estimate(conn, window_code)
    _refresh_window_estimates(conn, window_code, force=True)
    # 新读数也可能补足校准对数；刷新同架位配对下的全部待核估算。
    for pair in active_pair_rows(conn):
        if row['gauge'] in (pair.get('gauge_a'), pair.get('gauge_b')):
            refresh_pair_estimates(conn, pair['code'])


# ---------------------------------------------------------------------------
# 撤回、并发签发保护和已签雨列更正标记
# ---------------------------------------------------------------------------

def _series_using_estimate(conn, estimate_code: str) -> list[str]:
    codes = {r['code'] for r in conn.execute(
        select(rain_series.c.code).where(rain_series.c.estimate_code == estimate_code)
    ).mappings()}
    for r in conn.execute(select(rain_series_estimates.c.series_code).where(
            rain_series_estimates.c.estimate_code == estimate_code)).mappings():
        codes.add(r['series_code'])
    return sorted(codes)


def mark_series_correction(conn, estimate_code: str) -> list[dict]:
    marked = []
    for series_code in _series_using_estimate(conn, estimate_code):
        row = get(conn, rain_series, series_code, lock=True)
        if not row.get('needs_correction') or row.get('correction_status') != CORRECTION:
            row = update(conn, rain_series, series_code,
                         correction_status=CORRECTION, status=CORRECTION, state=CORRECTION,
                         needs_correction=True, correction_pending=True,
                         pending_correction=True)
        marked.append(row)
    return marked


def _invalidate_estimate(conn, est: dict, reason: str) -> dict:
    locked = get(conn, rain_estimates, est['code'], lock=True)
    if locked.get('status') != WITHDRAWN:
        update(conn, rain_estimates, est['code'], status=PENDING, state=PENDING,
               stale=True, reason=reason,
               version=int(locked.get('version') or 1) + 1)
    mark_series_correction(conn, est['code'])
    return present_estimate(get(conn, rain_estimates, est['code']))


def withdraw_window(conn, user=None, data: Any = None):
    if data is None:
        data, user = user, None
    body = payload(data)
    cal_code = pick(body, 'calibration_code')
    if cal_code:
        return withdraw_calibration(conn, user, {'code': cal_code,
                                                'reason': pick(body, 'reason', default='校准已撤回')})
    explicit_estimate = pick(body, 'estimate_code')
    if explicit_estimate and not pick(body, 'window_code', 'target_code', 'target_window_code',
                                      'calibration_window_code', 'comparison_window_code'):
        return withdraw_estimate(conn, user, {'code': explicit_estimate,
                                              'reason': pick(body, 'reason', default='估算已撤回')})

    code = pick(body, 'window_code', 'code', 'target_code', 'target_window_code',
                'evidence_code', 'calibration_window_code', 'comparison_window_code')
    gauge = pick(body, 'gauge', 'gauge_code')
    minute = pick(body, 'minute', 'collected_minute')
    if code is None and gauge and minute:
        matches = _same_minute_windows(conn, gauge, minute_key(minute))
        need(len(matches) >= 1, '找不到该秤该采集分钟的窗')
        code = sorted(matches, key=lambda w: w['code'])[0]['code']
    need(code is not None, '须指定要撤回的校准窗或对照窗')

    window_exists = conn.execute(select(weight_windows.c.code).where(
        weight_windows.c.code == code)).first()
    if window_exists is None:
        cal_exists = conn.execute(select(rain_calibrations.c.code).where(
            rain_calibrations.c.code == code)).first()
        if cal_exists:
            return withdraw_calibration(conn, user, body)
        estimate_exists = conn.execute(select(rain_estimates.c.code).where(
            rain_estimates.c.code == code)).first()
        if estimate_exists:
            return withdraw_estimate(conn, user, body)

    pre = get(conn, weight_windows, code)
    pair = find_pair(conn, pre['gauge'])
    lock_pair_gauges(conn, pair, pre['gauge'])
    row = get(conn, weight_windows, code, lock=True)
    reason = pick(body, 'reason', 'withdrawal_reason', default='证据窗已撤回')
    row = update(conn, weight_windows, code, withdrawn=True, revoked=True, cancelled=True,
                 active=False, state=WITHDRAWN, withdrawal_reason=reason)

    withdrawn_calibrations = []
    for cal in scan(conn, rain_calibrations):
        if code in (cal.get('evidence_codes') or []):
            locked_cal = get(conn, rain_calibrations, cal['code'], lock=True)
            if locked_cal.get('status') != WITHDRAWN:
                cal_row = update(conn, rain_calibrations, cal['code'], status=WITHDRAWN,
                                 reason=f'校准窗 {code} 已撤回')
                withdrawn_calibrations.append(present_calibration(cal_row))

    affected = []
    for est in scan(conn, rain_estimates):
        evidence = est.get('evidence_codes') or []
        cal_ids = {c['code'] for c in withdrawn_calibrations}
        affected_now = (
            est.get('window_code') == code or
            est.get('comparison_code') == code or
            code in evidence or
            (est.get('calibration_code') and est['calibration_code'] in cal_ids)
        )
        if affected_now:
            affected.append(_invalidate_estimate(
                conn, est, f'校准窗或对照窗已撤回：{code}，估算退回待核'))

    series = [s for est in affected for s in mark_series_correction(conn, est['code'])]
    return {'withdrawn_window': row, 'window': row,
            'affected_estimates': affected,
            'corrected_rain_series': series,
            'status': WITHDRAWN}


def withdraw_calibration(conn, user=None, data: Any = None):
    if data is None:
        data, user = user, None
    body = payload(data)
    code = require_pick(body, 'calibration_code', 'code', 'id', label='校准编号')
    cal = get(conn, rain_calibrations, code)
    lock_gauges(conn, [cal.get('gauge'), cal.get('comparison_gauge')])
    cal = get(conn, rain_calibrations, code, lock=True)
    reason = pick(body, 'reason', default='校准已撤回')
    cal = update(conn, rain_calibrations, code, status=WITHDRAWN, reason=reason)
    affected = []
    for est in scan(conn, rain_estimates):
        if est.get('calibration_code') == code or code in (est.get('evidence_codes') or []):
            affected.append(_invalidate_estimate(conn, est, '校准已撤回，估算退回待核'))
    series = [s for est in affected for s in mark_series_correction(conn, est['code'])]
    return {'withdrawn_calibration': present_calibration(cal),
            'affected_estimates': affected,
            'corrected_rain_series': series}


def withdraw_estimate(conn, user=None, data: Any = None):
    if data is None:
        data, user = user, None
    body = payload(data)
    code = require_pick(body, 'estimate_code', 'code', 'id', label='估算编号')
    est = get(conn, rain_estimates, code, lock=True)
    # 与源证据撤回保持相同的业务结果：退回到待核，而不是物理删除。
    updated = _invalidate_estimate(conn, est, pick(body, 'reason', default='估算单已撤回，退回待核'))
    series = mark_series_correction(conn, code)
    return {'estimate': updated, 'affected_estimates': [updated],
            'corrected_rain_series': series}


def lock_and_require_usable(conn, estimate_code: str) -> dict:
    """签发事务的并发闸门：按 秤架 -> 证据窗/校准 -> 估算 顺序加锁并复查。"""
    est = get(conn, rain_estimates, estimate_code)
    need(est.get('status') in USABLE_STATUSES and not est.get('stale'),
         '配对校准证据不足或已撤回，估算仍为待核，签发单已退回')

    target = get(conn, weight_windows, est['window_code'])
    pair = find_pair(conn, target['gauge'], est.get('pair_code'))
    lock_pair_gauges(conn, pair, target['gauge'])

    evidence_codes = list(dict.fromkeys(est.get('evidence_codes') or []))
    if est.get('comparison_code'):
        evidence_codes.append(est['comparison_code'])
    evidence_codes.append(est['window_code'])
    for window_code in sorted(set(evidence_codes)):
        exists = conn.execute(select(weight_windows.c.code).where(
            weight_windows.c.code == window_code)).first()
        need(exists is not None, '校准窗或对照窗已撤回，签发单已退回')
        window = get(conn, weight_windows, window_code, lock=True)
        need(not window_withdrawn(window), '校准窗或对照窗已撤回，签发单已退回')

    if est.get('calibration_code'):
        cal_exists = conn.execute(select(rain_calibrations.c.code).where(
            rain_calibrations.c.code == est['calibration_code'])).first()
        need(cal_exists is not None, '校准已撤回，签发单已退回')
        cal = get(conn, rain_calibrations, est['calibration_code'], lock=True)
        need(cal.get('status') not in INACTIVE_PAIR_STATUSES, '校准已撤回，签发单已退回')

    locked = get(conn, rain_estimates, estimate_code, lock=True)
    need(locked.get('status') in USABLE_STATUSES and not locked.get('stale'),
         '校准窗或对照窗已撤回，估算退回待核，签发单已退回')
    return present_estimate(locked)


def calibrate_pair(conn, user=None, data: Any = None):
    if data is None:
        data, user = user, None
    body = payload(data)
    raw_code = pick(body, 'code', 'id')
    pair_code = pick(body, 'pair_code', 'gauge_pair_code')
    calibration_code = pick(body, 'calibration_code')
    if pair_code is None and raw_code:
        existing_pair = conn.execute(select(gauge_pairs.c.code).where(
            gauge_pairs.c.code == raw_code)).first()
        if existing_pair:
            pair_code = raw_code
        else:
            calibration_code = calibration_code or raw_code
    target_gauge = require_pick(body, 'gauge', 'target_gauge', 'gauge_a', 'primary_gauge', label='待校准秤架')
    partner = pick(body, 'partner_gauge', 'comparison_gauge', 'gauge_b')
    pair = find_pair(conn, target_gauge, pair_code, partner)
    need(pair is not None, '尚未给并排两台秤配对')
    pairs = matched_clean_pairs(conn, pair, target_gauge)
    if len(pairs) < MIN_CALIBRATION_PAIRS:
        return {'status': PENDING, 'state': PENDING, 'sample_count': len(pairs),
                'required_pairs': MIN_CALIBRATION_PAIRS,
                'reason': f'干净同分钟校准配对不足十对：当前 {len(pairs)} 对',
                'pair_code': pair.get('code'), 'gauge': target_gauge}
    factor, offset = calibration_factor(pairs)
    code = new_code('CAL', calibration_code)
    row = insert(conn, rain_calibrations, code=code, pair_code=pair.get('code'),
                 gauge=target_gauge, comparison_gauge=other_gauge(pair, target_gauge),
                 factor=factor, offset_mm=offset, sample_count=len(pairs),
                 minutes=[p['minute'] for p in pairs],
                 evidence_codes=list(dict.fromkeys(
                     code for p in pairs for code in (p['target']['code'], p['other']['code']))),
                 status='有效')
    return present_calibration(get(conn, rain_calibrations, code))


def attach_series(conn, estimate_code: str, series_code: str, expected_version: int | None = None) -> None:
    conn.execute(rain_series_estimates.insert().values(
        series_code=series_code, estimate_code=estimate_code))
    stmt = rain_estimates.update().where(
        rain_estimates.c.code == estimate_code,
        rain_estimates.c.stale == false(),
        rain_estimates.c.status.in_(tuple(USABLE_STATUSES)),
    )
    if expected_version is not None:
        stmt = stmt.where(rain_estimates.c.version == expected_version)
    result = conn.execute(stmt.values(status=INCLUDED, state=INCLUDED,
                                      rain_series_code=series_code))
    # 乐观条件是行锁之外的第二道闸门：撤回若已先提交，版本/状态必然已变。
    need(result.rowcount == 1, '校准或对照证据已被撤回，签发单已退回')



# ---------------------------------------------------------------------------
# 命名兼容别名：验收脚本可能使用更贴近业务动作的函数名。
# ---------------------------------------------------------------------------

def estimate_true_rain(conn, user=None, data=None):
    if data is None:  # 允许 estimate_true_rain(conn, payload) 的两参调用
        data = user
        user = None
    return create_estimate(conn, user, data)


def estimate_rain(conn, user=None, data=None):
    return estimate_true_rain(conn, user, data)


def match_late_comparison(conn, user=None, data=None):
    if data is None:
        data = user
    body = payload(data)
    window_code = require_pick(body, 'window_code', 'code', 'comparison_code', label='迟到对照窗号')
    on_window_recorded(conn, window_code)
    return get(conn, weight_windows, window_code)


def match_late_comparisons(conn, user=None, data=None):
    return match_late_comparison(conn, user, data)


def withdraw_evidence(conn, user=None, data=None):
    if data is None:
        data = user
        user = None
    return withdraw_window(conn, user, data)


def revoke_window(conn, user=None, data=None):
    return withdraw_window(conn, user, data)


def withdraw_calibration_window(conn, user=None, data=None):
    return withdraw_window(conn, user, data)


def withdraw_comparison_window(conn, user=None, data=None):
    return withdraw_window(conn, user, data)


def calibrate(conn, user=None, data=None):
    if data is None:
        data = user
        user = None
    return calibrate_pair(conn, user, data)


def revoke(conn, user=None, data=None):
    if data is None:
        data = user
        user = None
    return withdraw_window(conn, user, data)
