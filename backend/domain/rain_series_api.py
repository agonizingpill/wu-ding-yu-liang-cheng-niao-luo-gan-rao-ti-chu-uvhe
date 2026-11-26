from fastapi import APIRouter, Depends

from core.auth import actor, allow
from core.audit import record
from core.db import transaction
from core.records import scan
from domain import rain_series_service as service
from domain.rain_series_model import rain_series
from domain.rain_series_schemas import PublishRain

router = APIRouter()

@router.get('/rain_series')
def list_rain_series(user=Depends(actor)):
    with transaction() as conn:
        rows = scan(conn, rain_series)
        for row in rows:
            pending = bool(row.get('needs_correction')) or row.get('correction_status') == '待更正'
            row['correction_pending'] = pending
            row['pending_correction'] = pending
            row['marked_for_correction'] = pending
            row['correction_state'] = row.get('correction_status')
            if pending:
                row['status'] = '待更正'
                row['state'] = '待更正'
        return rows


@router.post('/rain_series/publish-rain')
def publish_rain(data: PublishRain, user=Depends(actor)):
    allow(user, ('reviewer',))
    with transaction() as conn:
        output = service.publish_rain(conn, user, data)
        record(conn, user, 'rain_series.publish_rain')
        return output
