"""Browser Manager: read-only worker health, fetch settings, domain cooldowns and the
user's recent source outcomes. Nothing here changes how pages are fetched."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import AppSettings, CurrentUser, DbSession
from app.schemas.browser import BrowserStatusOut
from app.schemas.common import ErrorResponse
from app.services import browser_status_service
from app.services.browser_status_service import HealthReader

router = APIRouter(tags=["browser"], responses={401: {"model": ErrorResponse}})


def get_health_reader() -> HealthReader:
    """Dependency so tests can replace Redis."""
    return browser_status_service.read_health_key


@router.get("/browser/status", response_model=BrowserStatusOut, summary="Browser and fetch status")
def browser_status(
    user: CurrentUser,
    db: DbSession,
    settings: AppSettings,
    reader: Annotated[HealthReader, Depends(get_health_reader)],
    window_hours: Annotated[int, Query(ge=1, le=168)] = 24,
) -> BrowserStatusOut:
    return browser_status_service.get_status(db, settings, user.id, window_hours, reader)
