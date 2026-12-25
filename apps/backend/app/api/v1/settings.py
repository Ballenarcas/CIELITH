from fastapi import APIRouter

from app.api.deps import CurrentUser, DbDep
from app.modules.briefing import service as briefing
from app.modules.users.schemas import UserSettingsOut, UserSettingsUpdate
from app.modules.users.service import update_settings

router = APIRouter(prefix="/settings", tags=["settings"])


@router.patch("", response_model=UserSettingsOut)
def change_settings(body: UserSettingsUpdate, user: CurrentUser, db: DbDep) -> UserSettingsOut:
    """The current values come with `GET /auth/me`."""
    settings = update_settings(db, user, body.model_dump(exclude_unset=True))
    if body.model_fields_set & {"briefing_at", "timezone"}:
        briefing.schedule(db, user)
    db.commit()
    return UserSettingsOut.model_validate(settings)
