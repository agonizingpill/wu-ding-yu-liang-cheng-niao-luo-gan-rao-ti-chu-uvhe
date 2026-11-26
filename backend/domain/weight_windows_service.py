from core.records import get, insert, need, update
from domain import paired_rain_service
from domain.roof_gauges_model import roof_gauges
from domain.weight_windows_model import weight_windows


def note_window(conn, user, data):
    gauge=get(conn,roof_gauges,data.gauge,lock=True)
    need(gauge['tared'],'秤架尚未归零')
    need(isinstance(data.probes,list) and len(data.probes)==3 and
         all(type(x) in (int,float) and -100<=x<=100 for x in data.probes),'须录入三路有限读数')
    need(0<=data.rain_mm<=150,'折算雨量超出窗口量程')

    body=data.model_dump()
    raw_minute=paired_rain_service.pick(
        body, 'collected_minute', 'collection_minute', 'minute', 'window_minute',
        'recorded_minute', 'sample_minute', 'observation_minute',
        'collectedMinute', 'collectionMinute', 'windowMinute', 'recordedMinute',
        'sampleMinute', 'observationMinute', 'collected_at',
        'recorded_at', 'observed_at', 'collection_time', 'timestamp', 'time',
        'datetime', 'collectedAt', 'recordedAt', 'observedAt')
    minute=paired_rain_service.minute_key(raw_minute)
    raw_at=paired_rain_service.pick(body, 'collected_at', 'recorded_at', 'observed_at',
                                    'collection_time', 'timestamp', 'time', 'datetime',
                                    'collectedAt', 'recordedAt', 'observedAt',
                                    default=raw_minute)
    clean=paired_rain_service.pick(
        body, 'clean', 'is_clean', 'no_interference', 'interference_free',
        'clean_confirmed', 'confirmed_clean', 'undisturbed', default=False)
    if isinstance(clean, str):
        clean=clean.strip().lower() not in ('false', '0', '否', '')
    clean=bool(clean)
    requested_state=paired_rain_service.pick(body, 'state', 'status')
    if requested_state in paired_rain_service.CLEAN_STATES:
        clean=True
    state=requested_state if requested_state in paired_rain_service.CLEAN_STATES else (
        '无干扰' if clean else '已登记')
    row=insert(conn,weight_windows,
        code=data.code,gauge=data.gauge,probes=data.probes,rain_mm=data.rain_mm,
        protected=False,state=state,collected_minute=minute,minute=minute,
        collected_at=None if raw_at is None else str(raw_at)[:160],
        clean=clean,no_interference=clean,interference_free=clean,
        clean_confirmed=clean,confirmed_clean=clean,undisturbed=clean,
        active=True,withdrawn=False,revoked=False,cancelled=False)
    # 迟到的对照窗在落库同一事务内按采集分钟补配。
    paired_rain_service.on_window_recorded(conn,data.code)
    return get(conn,weight_windows,data.code)


def protect_window(conn, user, data):
    row=get(conn,weight_windows,data.window_code,lock=True)
    need(row['state']=='已登记','已处理的雨窗需另开复查')
    return update(conn,weight_windows,data.window_code,protected=data.protected)
