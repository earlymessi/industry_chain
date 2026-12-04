"""Performance log UI API, with bounded browser measurements."""
from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from .performance import LABELS, record, recent

router = APIRouter(prefix='/api/performance', tags=['performance'])


class BrowserMeasurement(BaseModel):
    action: Literal['kitting.query', 'analysis.render', 'assistant.qa']
    duration_sec: float = Field(ge=0, le=3600, allow_inf_nan=False)
    status: Literal['ok', 'error'] = 'ok'
    rows: int | None = Field(default=None, ge=0, le=1000000)
    matched: int | None = Field(default=None, ge=0, le=1000000)
    tab: Literal['overview', 'gantt', 'convergence', 'delivery', 'bottleneck'] | None = None


@router.get('/recent')
def list_recent(limit: int = Query(100, ge=1, le=300), action: str | None = None,
                run_id: str | None = Query(None, max_length=80)):
    return {'items': recent(limit, action=action, run_id=run_id), 'actions': LABELS}


@router.post('/browser')
def browser_measurement(body: BrowserMeasurement):
    row = record(body.action, body.duration_sec, scope='browser', status=body.status,
                 metadata=body.model_dump(exclude={'action', 'duration_sec', 'status'}, exclude_none=True))
    return {'recorded': row is not None}
