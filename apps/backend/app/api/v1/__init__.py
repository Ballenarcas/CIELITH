from fastapi import APIRouter, Depends

from app.api.deps import verify_origin
from app.api.v1 import (
    ai,
    auth,
    briefing,
    conversations,
    health,
    mail,
    memories,
    notifications,
    push,
    reminders,
    search,
    settings,
    tasks,
)

# Every state-changing request under /api/v1 has its Origin checked.
api_router = APIRouter(dependencies=[Depends(verify_origin)])
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(tasks.router)
api_router.include_router(memories.router)
api_router.include_router(search.router)
api_router.include_router(conversations.router)
api_router.include_router(ai.router)
api_router.include_router(settings.router)
api_router.include_router(notifications.router)
api_router.include_router(push.router)
api_router.include_router(briefing.router)
api_router.include_router(reminders.router)
api_router.include_router(mail.router)
