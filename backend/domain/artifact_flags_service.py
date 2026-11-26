from sqlalchemy import select

from core.queueing import submit, result
from core.records import get, insert, need, scan, update
from domain import paired_rain_service
from domain.roof_gauges_model import roof_gauges
from domain.weight_windows_model import weight_windows
from domain.artifact_flags_model import artifact_flags
from domain.rain_series_model import rain_series


def decompose(conn, user, data):
    row=get(conn,weight_windows,data.window_code)
    history=[x for x in scan(conn,weight_windows) if x['gauge']==row['gauge'] and
             x['code']!=row['code'] and x['state']=='已登记']
    need(len(history)>=30,'至少需要同秤架三十窗基线')
    return submit(user,{'target':row,'baseline':history})


def classify_pulse(conn, user, data):
    run=result(user,data.token)
    metrics=run['result']
    target=get(conn,weight_windows,run['input']['target']['code'],lock=True)
    need(target['state']=='已登记','观测窗此前已有处置')
    need(data.action in ('保留','排除','无干扰','确认无干扰'),'选择保留、排除或确认无干扰')
    if data.action=='排除':
        need(not target['protected'],'人工保留窗口禁止剔除')
        need(metrics['score']>metrics['cutoff'],'无足够残差证据剔除')
    row=insert(conn,artifact_flags,code=data.code,window_code=target['code'],score=metrics['score'],
        limit_value=metrics['cutoff'],action=data.action,token=data.token)
    if data.action=='排除':
        state='脉冲排除'
    elif data.action in ('无干扰','确认无干扰'):
        state='无干扰'
    else:
        state='人工保留'
    update(conn,weight_windows,target['code'],state=state,
           clean=data.action in ('无干扰','确认无干扰'),
           no_interference=data.action in ('无干扰','确认无干扰'),
           interference_free=data.action in ('无干扰','确认无干扰'),
           clean_confirmed=data.action in ('无干扰','确认无干扰'),
           confirmed_clean=data.action in ('无干扰','确认无干扰'),
           undisturbed=data.action in ('无干扰','确认无干扰'))
    # “保留/无干扰”可能正好补齐十对校准或迟到对照。
    paired_rain_service._refresh_window_estimates(conn,target['code'],force=True)
    estimate = paired_rain_service.get_estimate_by_window(conn, target['code'])
    if estimate:
        row['rain_estimate'] = paired_rain_service.present_estimate(estimate)
    return row
