from core.records import get, insert, scan
from domain import paired_rain_service as paired
from domain.artifact_flags_model import artifact_flags
from domain.rain_series_model import rain_series
from domain.roof_gauges_model import roof_gauges
from domain.weight_windows_model import weight_windows


def publish_rain(conn, user=None, data=None):
    # 同时兼容 publish_rain(conn, payload) 与项目原有的三参服务调用。
    if data is None:
        data, user = user, None
    body = paired.payload(data)
    series_code = paired.require_pick(body, 'code', 'rain_code', 'series_code', 'rain_series_code',
                                      label='雨列编号')
    flag_code = paired.require_pick(body, 'flag', 'flag_code', 'artifact_flag', 'review_code',
                                    label='复核签条')

    review = get(conn, artifact_flags, flag_code, lock=True)
    source = get(conn, weight_windows, review['window_code'])

    raw_include = body.get('include_estimate', body.get('use_estimate', body.get('estimate', True)))
    if isinstance(raw_include, str):
        include_estimate = raw_include.strip().lower() not in ('false', '0', '否', '')
    else:
        include_estimate = raw_include is not False
    requested_estimate = paired.pick(body, 'estimate_code', 'rain_estimate_code', 'estimate_id')
    estimate_ref = body.get('estimate')
    if requested_estimate is None and isinstance(estimate_ref, str) and estimate_ref.strip():
        requested_estimate = estimate_ref.strip()

    estimate = None
    if include_estimate is False:
        estimate = None
    elif requested_estimate:
        estimate = paired.lock_and_require_usable(conn, requested_estimate)
        paired.need(estimate['window_code'] == source['code'], '估算单与复核签条不是同一雨窗')
    else:
        candidate = paired.get_estimate_by_window(conn, source['code'])
        if candidate is not None:
            # 从未形成过估算值的纯待核单可安全回退为整窗排除；一旦曾证据齐备或已被
            # 撤回打回，本次签发就必须走并发闸门，不能悄悄按旧口径出票。
            committed_estimate = candidate.get('estimated_mm') is not None or candidate.get('stale')
            if committed_estimate or candidate.get('status') in paired.USABLE_STATUSES:
                estimate = paired.lock_and_require_usable(conn, candidate['code'])

    gauge = get(conn, roof_gauges, source['gauge'], lock=True)
    rows = [x for x in scan(conn, weight_windows) if x['gauge'] == gauge['code']]
    # “脉冲排除”是鸟落整窗剔除；“已撤回”是证据/记录撤回。两者都不按原始值入列。
    valid = [x for x in rows if x['state'] != '脉冲排除' and not paired.window_withdrawn(x)]
    total = sum(x['rain_mm'] for x in valid)

    used_estimates = []
    if estimate is not None:
        paired.need(estimate['window_code'] == source['code'], '估算单与复核签条不是同一雨窗')
        estimated_mm = float(estimate.get('estimated_mm') or 0.0)
        if source['state'] == '脉冲排除':
            # 原始鸟落整窗已排除，估算真雨是追加回雨列的唯一该窗贡献。
            total += estimated_mm
        else:
            # 兼容“保留原始值但以估算值更正”的状态：替换而非重复累加。
            total += estimated_mm - float(source['rain_mm'])
        used_estimates.append(estimate['code'])

    total = round(max(0.0, total), 3)
    insert(conn, rain_series,
           code=series_code, flag=flag_code, gauge=gauge['code'],
           total=total, n_windows=len(valid),
           omitted=len(rows) - len(valid),
           estimate_code=estimate['code'] if estimate else None,
           correction_status=paired.NORMAL, status='有效', state='有效',
           needs_correction=False, correction_pending=False,
           pending_correction=False)
    if estimate:
        paired.attach_series(conn, estimate['code'], series_code, estimate.get('version'))

    result = get(conn, rain_series, series_code)
    result['used_estimates'] = used_estimates
    result['estimated_windows'] = len(used_estimates)
    result['recovered_windows'] = len(used_estimates)
    result['correction_pending'] = False
    return result
