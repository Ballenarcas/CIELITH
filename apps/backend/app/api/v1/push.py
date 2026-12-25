from fastapi import APIRouter, Response

from app.api.deps import AuthDep, CurrentUser, DbDep
from app.modules.push import service
from app.modules.push.schemas import PushDeviceIn, PushStatus

router = APIRouter(prefix="/push", tags=["push"])


@router.get("", response_model=PushStatus)
def push_status(_: CurrentUser) -> PushStatus:
    return PushStatus(public_key=service.public_key())


@router.put("/device", status_code=204)
def turn_on(body: PushDeviceIn, auth: AuthDep, db: DbDep) -> Response:
    """Send notifications to the browser of this session."""
    service.register(db, auth.user, auth.session.id, body)
    db.commit()
    return Response(status_code=204)


@router.delete("/device", status_code=204)
def turn_off(auth: AuthDep, db: DbDep) -> Response:
    service.forget(db, auth.session.id)
    db.commit()
    return Response(status_code=204)
