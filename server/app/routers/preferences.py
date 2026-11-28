"""Preferences kept with the workspace, so they follow an account from one
browser to another: when the dynamic FDR warning was last dismissed."""

import json
import math

from fastapi import APIRouter, Depends, HTTPException

from .. import storage
from ..deps import get_session

router = APIRouter(prefix='/api/preferences', tags=['preferences'])

# The preferences there are, each a number (seconds since the epoch).
KEYS = ('fdr_warning_until',)


def _path(session):
    return session.root / 'preferences.json'


@router.get('')
def get_preferences(session: storage.Session = Depends(get_session)):
    saved = storage.read_json(_path(session), default={})
    return {key: saved[key] for key in KEYS if key in saved} if isinstance(saved, dict) else {}


@router.put('')
def put_preferences(payload: dict, session: storage.Session = Depends(get_session)):
    unknown = sorted(set(payload) - set(KEYS))
    if unknown:
        raise HTTPException(status_code=422, detail=f'unknown preferences: {", ".join(unknown)}')
    current = get_preferences(session)
    for key in KEYS:
        if key not in payload:
            continue
        value = payload[key]
        if value is None:
            current.pop(key, None)
            continue
        try:
            value = float(value)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=f'{key} must be a number') from exc
        if not math.isfinite(value):
            raise HTTPException(status_code=422, detail=f'{key} must be a number')
        current[key] = value
    session.root.mkdir(parents=True, exist_ok=True)
    storage.write_text_atomic(_path(session), json.dumps(current))
    return current
