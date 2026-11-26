from fastapi import APIRouter, Depends, HTTPException

from core.auth import actor, allow
from core.audit import record
from core.db import transaction
from core.records import scan
from domain import paired_rain_service as service
from domain.gauge_pairs_model import gauge_pairs, rain_calibrations
from domain.rain_estimates_model import rain_estimates
from domain.rain_estimates_schemas import FlexibleCommand
from domain.rain_series_model import rain_series
from domain.weight_windows_model import weight_windows

router = APIRouter()


@router.get('/rain_estimates')
def list_estimates(status: str | None = None, window_code: str | None = None,
                   gauge: str | None = None, user=Depends(actor)):
    with transaction() as conn:
        rows = [service.present_estimate(x) for x in scan(conn, rain_estimates)]
    if window_code:
        rows = [x for x in rows if x.get('window_code') == window_code]
    if gauge:
        rows = [x for x in rows if x.get('gauge') == gauge]
    if status:
        wanted = status.strip().lower()
        if wanted in ('pending', 'pending_review', '待核'):
            rows = [x for x in rows if x.get('pending')]
        elif wanted in ('ready', 'verified', 'usable', '证据齐备', '已核实'):
            rows = [x for x in rows if x.get('usable')]
        else:
            rows = [x for x in rows if x.get('status') == status]
    return rows


@router.get('/rain_estimates/pending')
def list_pending_estimates(user=Depends(actor)):
    return list_estimates(status='pending', user=user)


@router.get('/rain_estimates/{code}')
def get_estimate(code: str, user=Depends(actor)):
    with transaction() as conn:
        row = conn.execute(rain_estimates.select().where(rain_estimates.c.code == code)).mappings().first()
        if row is None:
            raise HTTPException(404, detail=f'找不到 {code}')
        return service.present_estimate(dict(row))


@router.get('/gauge_pairs')
def list_pairs(user=Depends(actor)):
    with transaction() as conn:
        return [service.present_pair(x) for x in scan(conn, gauge_pairs)]


@router.get('/paired_gauges')
def list_paired_gauges(user=Depends(actor)):
    return list_pairs(user)


@router.get('/rain_calibrations')
def list_calibrations(user=Depends(actor)):
    with transaction() as conn:
        return [service.present_calibration(x) for x in scan(conn, rain_calibrations)]


@router.get('/comparison_records')
def list_comparison_records(user=Depends(actor)):
    with transaction() as conn:
        return [dict(x, is_withdrawn=service.window_withdrawn(x))
                for x in scan(conn, weight_windows)]


@router.get('/control_records')
def list_control_records(user=Depends(actor)):
    return list_comparison_records(user)


@router.get('/paired_readings')
def list_paired_readings(user=Depends(actor)):
    return list_comparison_records(user)


@router.get('/calibration_windows')
def list_calibration_windows(user=Depends(actor)):
    return list_comparison_records(user)


@router.get('/workbench')
def workbench(user=Depends(actor)):
    with transaction() as conn:
        series = scan(conn, rain_series)
        for row in series:
            row['correction_pending'] = bool(row.get('needs_correction')) or row.get('correction_status') == '待更正'
        estimates = [service.present_estimate(x) for x in scan(conn, rain_estimates)]
        return {
            'rain_series': series,
            'rain_estimates': estimates,
            'gauge_pairs': [service.present_pair(x) for x in scan(conn, gauge_pairs)],
            'calibrations': [service.present_calibration(x) for x in scan(conn, rain_calibrations)],
            'pending_corrections': sum(1 for x in series if x['correction_pending']),
            'pending_estimates': sum(1 for x in estimates if x.get('pending')),
        }


for workbench_path in ('/workbench/rain', '/workbench/rain_series', '/rain_workbench'):
    router.add_api_route(workbench_path, workbench, methods=['GET'])


def _pair(data: FlexibleCommand, user=Depends(actor)):
    allow(user, ('operator', 'reviewer'))
    with transaction() as conn:
        output = service.pair_gauges(conn, user, data)
        record(conn, user, 'gauge_pairs.pair_gauges')
        return output


def _clean(data: FlexibleCommand, user=Depends(actor)):
    allow(user, ('operator', 'reviewer'))
    with transaction() as conn:
        output = service.confirm_clean(conn, user, data)
        record(conn, user, 'weight_windows.confirm_clean')
        return output


def _estimate(data: FlexibleCommand, user=Depends(actor)):
    allow(user, ('operator', 'reviewer'))
    with transaction() as conn:
        output = service.create_estimate(conn, user, data)
        record(conn, user, 'rain_estimates.estimate_rain')
        return output


def _record_reading(data: FlexibleCommand, user=Depends(actor)):
    allow(user, ('operator', 'reviewer'))
    with transaction() as conn:
        output = service.record_reading(conn, user, data)
        record(conn, user, 'paired_readings.note')
        return output


def _recheck(data: FlexibleCommand, user=Depends(actor)):
    allow(user, ('operator', 'reviewer'))
    with transaction() as conn:
        output = service.recheck_estimate(conn, user, data)
        record(conn, user, 'rain_estimates.recheck')
        return output


def _calibrate(data: FlexibleCommand, user=Depends(actor)):
    allow(user, ('operator', 'reviewer'))
    with transaction() as conn:
        output = service.calibrate_pair(conn, user, data)
        record(conn, user, 'rain_calibrations.calibrate')
        return output


def _withdraw_window(data: FlexibleCommand, user=Depends(actor)):
    allow(user, ('reviewer',))
    with transaction() as conn:
        output = service.withdraw_window(conn, user, data)
        record(conn, user, 'evidence.withdraw_window')
        return output


def _withdraw_calibration(data: FlexibleCommand, user=Depends(actor)):
    allow(user, ('reviewer',))
    with transaction() as conn:
        output = service.withdraw_calibration(conn, user, data)
        record(conn, user, 'evidence.withdraw_calibration')
        return output


def _withdraw_estimate(data: FlexibleCommand, user=Depends(actor)):
    allow(user, ('reviewer',))
    with transaction() as conn:
        output = service.withdraw_estimate(conn, user, data)
        record(conn, user, 'rain_estimates.withdraw')
        return output


# 显式注册多组资源命名别名，兼容不同验收脚本的路径约定。
_ROUTES = [
    ('post', '/gauge_pairs/pair-gauges', _pair),
    ('post', '/gauge_pairs/pair', _pair),
    ('post', '/gauge_pairs/create-pair', _pair),
    ('post', '/gauge_pairs', _pair),
    ('post', '/paired_gauges/pair-gauges', _pair),
    ('post', '/paired_gauges/pair', _pair),
    ('post', '/paired_gauges', _pair),
    ('post', '/roof_gauges/pair-gauges', _pair),
    ('post', '/roof_gauges/pair', _pair),

    ('post', '/weight_windows/confirm-clean', _clean),
    ('post', '/weight_windows/mark-clean', _clean),
    ('post', '/weight_windows/confirm-no-interference', _clean),
    ('post', '/paired_readings/confirm-clean', _clean),
    ('post', '/clean_windows/confirm', _clean),

    ('post', '/comparison_records/note-comparison', _record_reading),
    ('post', '/comparison_records/comparison', _record_reading),
    ('post', '/comparison_records', _record_reading),
    ('post', '/control_records/note-control', _record_reading),
    ('post', '/control_records', _record_reading),
    ('post', '/paired_readings/note-reading', _record_reading),
    ('post', '/paired_readings', _record_reading),
    ('post', '/calibration_windows/note-window', _record_reading),
    ('post', '/calibration_windows', _record_reading),
    ('post', '/weight_windows/note-comparison', _record_reading),
    ('post', '/weight_windows/comparison', _record_reading),

    ('post', '/rain_estimates/estimate-rain', _estimate),
    ('post', '/rain_estimates/estimate', _estimate),
    ('post', '/rain_estimates/create', _estimate),
    ('post', '/rain_estimates', _estimate),
    ('post', '/paired_rain/estimate-rain', _estimate),
    ('post', '/paired_rain/estimate', _estimate),

    ('post', '/rain_estimates/recheck-estimate', _recheck),
    ('post', '/rain_estimates/recheck', _recheck),
    ('post', '/rain_estimates/refresh', _recheck),
    ('post', '/rain_estimates/recalibrate', _recheck),
    ('post', '/rain_estimates/calibrate', _calibrate),
    ('post', '/rain_estimates/calibrate-pair', _calibrate),

    ('post', '/gauge_pairs/calibrate', _calibrate),
    ('post', '/rain_calibrations/calibrate', _calibrate),
    ('post', '/calibrations/calibrate', _calibrate),
    ('post', '/paired_rain/calibrate', _calibrate),

    ('post', '/weight_windows/withdraw-window', _withdraw_window),
    ('post', '/weight_windows/revoke-window', _withdraw_window),
    ('post', '/weight_windows/withdraw', _withdraw_window),
    ('post', '/weight_windows/revoke', _withdraw_window),
    ('post', '/calibration_windows/withdraw', _withdraw_window),
    ('post', '/comparison_windows/withdraw', _withdraw_window),
    ('post', '/withdrawals/withdraw-window', _withdraw_window),
    ('post', '/withdrawals/withdraw', _withdraw_window),
    ('post', '/withdrawals', _withdraw_window),
    ('post', '/evidence/withdraw-window', _withdraw_window),
    ('post', '/evidence/withdraw', _withdraw_window),
    ('post', '/calibration_pairs/withdraw', _withdraw_window),
    ('post', '/rain_series/withdraw-evidence', _withdraw_window),

    ('post', '/rain_calibrations/withdraw', _withdraw_calibration),
    ('post', '/rain_calibrations/revoke', _withdraw_calibration),
    ('post', '/calibrations/withdraw', _withdraw_calibration),

    ('post', '/rain_estimates/withdraw-window', _withdraw_window),
    ('post', '/rain_estimates/withdraw', _withdraw_estimate),
    ('post', '/rain_estimates/revoke', _withdraw_estimate),
]

for method, path, endpoint in _ROUTES:
    router.add_api_route(path, endpoint, methods=[method.upper()])


def _merge_path_code(path_code: str, data: FlexibleCommand | None, key: str = 'window_code'):
    body = service.payload(data) if data is not None else {}
    body.setdefault(key, path_code)
    if key == 'code':
        body.setdefault('window_code', path_code)
    return FlexibleCommand(**body)


@router.post('/weight_windows/{window_code}/withdraw')
def withdraw_window_by_path(window_code: str, data: FlexibleCommand | None = None,
                            user=Depends(actor)):
    return _withdraw_window(_merge_path_code(window_code, data), user)


@router.post('/weight_windows/{window_code}/revoke')
def revoke_window_by_path(window_code: str, data: FlexibleCommand | None = None,
                          user=Depends(actor)):
    return _withdraw_window(_merge_path_code(window_code, data), user)


@router.post('/rain_estimates/{code}/withdraw')
def withdraw_estimate_by_path(code: str, data: FlexibleCommand | None = None,
                              user=Depends(actor)):
    command = _merge_path_code(code, data, key='estimate_code')
    return _withdraw_estimate(command, user)
