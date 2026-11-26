from fastapi import APIRouter, Depends

from core.auth import actor, allow
from core.audit import record
from core.db import transaction
from core.records import scan
from domain import paired_rain_service as paired
from domain import weight_windows_service as service
from domain.weight_windows_model import weight_windows
from domain.weight_windows_schemas import NoteWindow, ProtectWindow

router = APIRouter()


def present_window(row):
    minute = row.get('collected_minute') or row.get('minute')
    row.setdefault('minute', minute)
    row['collected_minute'] = minute
    for name in ('collection_minute', 'recorded_minute', 'sample_minute',
                 'observation_minute', 'window_minute'):
        row[name] = minute
    row['collection_time'] = row.get('collected_at') or minute
    row['is_withdrawn'] = paired.window_withdrawn(row)
    return row


@router.get('/weight_windows')
def list_weight_windows(user=Depends(actor)):
    with transaction() as conn:
        return [present_window(row) for row in scan(conn, weight_windows)]


@router.post('/weight_windows/note-window')
def note_window(data: NoteWindow, user=Depends(actor)):
    allow(user, ('operator', 'reviewer'))
    with transaction() as conn:
        output = service.note_window(conn, user, data)
        record(conn, user, 'weight_windows.note_window')
        return present_window(output)


@router.post('/weight_windows/protect-window')
def protect_window(data: ProtectWindow, user=Depends(actor)):
    allow(user, ('reviewer',))
    with transaction() as conn:
        output = service.protect_window(conn, user, data)
        record(conn, user, 'weight_windows.protect_window')
        return output
