import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response

from app.ai import actions, activity, approvals, budget, dictation, speech, tools
from app.ai.errors import ApprovalRefusedError, RecordingTooLongError
from app.ai.models import (
    MAX_BACKGROUND_DAILY_EUR,
    MAX_BUDGET_EUR,
    MAX_OUTPUT_TOKENS,
    MIN_BACKGROUND_DAILY_EUR,
    MIN_BUDGET_EUR,
    MIN_OUTPUT_TOKENS,
    PERSONALITY_MAX_LENGTH,
    PRONUNCIATION_MAX_LENGTH,
    AiSettings,
)
from app.ai.orchestrator import SessionOpener, check_request_rate, count_request
from app.ai.pricing import Catalog, ModelPrice
from app.ai.providers.registry import ProviderRegistry, get_provider_registry
from app.ai.schemas import (
    ActionOut,
    ActivityCheckOut,
    ActivityOut,
    AiSettingsOut,
    AiSettingsUpdate,
    ApprovalConfirm,
    ApprovalDecisionOut,
    ApprovalOut,
    ApprovalsWaiting,
    BudgetOut,
    FxOut,
    ModelOut,
    ModelVerificationOut,
    ProviderOut,
    SpeechIn,
    TranscriptionOut,
)
from app.ai.settings_service import (
    availability,
    default_model,
    get_ai_settings,
    update_ai_settings,
)
from app.api.deps import CurrentUser, DbDep, Limit, Offset, SettingsDep, get_catalog, polling_user
from app.core.config import Settings
from app.core.schemas import Page
from app.database.session import get_session_opener
from app.modules.audit import service as audit
from app.modules.users.models import User

router = APIRouter(prefix="/ai", tags=["ai"])

RegistryDep = Annotated[ProviderRegistry, Depends(get_provider_registry)]
CatalogDep = Annotated[Catalog, Depends(get_catalog)]


def _model_out(
    m: ModelPrice, provider_id: str, catalog: Catalog, registry: ProviderRegistry
) -> ModelOut:
    available, reason = availability(registry, catalog, provider_id, m)
    # An unverified model keeps its internal values, but none is published as usable.
    verified = catalog.is_verified(m)
    return ModelOut(
        id=m.id,
        label=m.label,
        available=available,
        unavailable_reason=reason,
        warnings=["live_access_unverified"] if m.verification.live_access != "verified" else [],
        verification=ModelVerificationOut(
            metadata=m.verification.metadata,
            live_access=m.verification.live_access,
            last_checked_on=m.verification.last_checked_on,
        ),
        input_per_mtok_usd=float(m.input_per_mtok) if verified else None,
        output_per_mtok_usd=float(m.output_per_mtok) if verified else None,
        context_window_tokens=m.context_window_tokens if verified else None,
        max_output_tokens=m.max_output_tokens if verified else None,
        reasoning_efforts=m.reasoning_efforts if verified else None,
        default_reasoning_effort=m.default_reasoning_effort if verified else None,
    )


def _out(
    settings: AiSettings, config: Settings, catalog: Catalog, registry: ProviderRegistry
) -> AiSettingsOut:
    name, speech = catalog.transcription or ("", None)
    can_listen = speech is not None and speech.verification.metadata == "verified"
    return AiSettingsOut(
        provider=settings.provider,
        model=settings.model,
        reasoning_effort=settings.reasoning_effort,
        max_output_tokens=settings.max_output_tokens,
        monthly_budget_eur=float(settings.monthly_budget_eur),
        hard_limit_enabled=settings.hard_limit_enabled,
        background_provider=settings.background_provider,
        background_model=settings.background_model,
        writer_provider=settings.writer_provider,
        writer_model=settings.writer_model,
        auto_draft=settings.auto_draft,
        talk_provider=settings.talk_provider,
        talk_model=settings.talk_model,
        background_daily_eur=float(settings.background_daily_eur),
        dictation_enabled=settings.dictation_enabled,
        dictation_available=can_listen and registry.is_configured(name),
        dictation_per_minute_usd=float(speech.per_minute) if speech and can_listen else None,
        personality=settings.personality,
        pronunciation=settings.pronunciation,
        warning_thresholds=config.ai_warning_threshold_list,
        request_timeout_seconds=config.ai_request_timeout_seconds,
        providers=[
            ProviderOut(
                id=provider_id,
                label=entry.label,
                configured=registry.is_configured(provider_id),
                available=registry.is_configured(provider_id)
                and bool(catalog.verified_models(provider_id)),
                default_model=default_model(config, catalog, provider_id),
                models=[_model_out(m, provider_id, catalog, registry) for m in entry.models],
            )
            for provider_id, entry in catalog.providers.items()
        ],
        pricing_version=catalog.version,
        usd_to_eur=float(catalog.usd_to_eur),
        fx=FxOut(
            source=catalog.fx.source,
            reference=catalog.fx.reference,
            as_of=catalog.fx.as_of,
            estimated=catalog.fx.estimated,
            stale=catalog.fx.stale,
            margin=float(catalog.fx.margin),
            max_age_days=catalog.fx.max_age_days,
        ),
        limits={
            "min_budget_eur": float(MIN_BUDGET_EUR),
            "max_budget_eur": float(MAX_BUDGET_EUR),
            "min_output_tokens": MIN_OUTPUT_TOKENS,
            "max_output_tokens": MAX_OUTPUT_TOKENS,
            "min_background_daily_eur": float(MIN_BACKGROUND_DAILY_EUR),
            "max_background_daily_eur": float(MAX_BACKGROUND_DAILY_EUR),
            "max_dictation_seconds": dictation.MAX_SECONDS,
            "max_personality_length": PERSONALITY_MAX_LENGTH,
            "max_pronunciation_length": PRONUNCIATION_MAX_LENGTH,
        },
    )


@router.get("/settings", response_model=AiSettingsOut)
def read_settings(
    user: CurrentUser, db: DbDep, config: SettingsDep, catalog: CatalogDep, registry: RegistryDep
) -> AiSettingsOut:
    settings = get_ai_settings(db, user, config, catalog)
    db.commit()  # the row may have been created lazily
    return _out(settings, config, catalog, registry)


@router.patch("/settings", response_model=AiSettingsOut)
def change_settings(
    body: AiSettingsUpdate,
    user: CurrentUser,
    db: DbDep,
    config: SettingsDep,
    catalog: CatalogDep,
    registry: RegistryDep,
) -> AiSettingsOut:
    settings = update_ai_settings(
        db,
        user,
        body.model_dump(exclude_unset=True),
        config=config,
        catalog=catalog,
        registry=registry,
    )
    db.commit()
    return _out(settings, config, catalog, registry)


@router.post("/transcriptions", response_model=TranscriptionOut)
async def transcribe(
    request: Request,
    user: CurrentUser,
    config: SettingsDep,
    catalog: CatalogDep,
    registry: RegistryDep,
    open_session: Annotated[SessionOpener, Depends(get_session_opener)],
) -> TranscriptionOut:
    """Turn a recording into text. Nothing is sent to the assistant.

    The body is the samples and nothing else: one channel, 16,000 a second, 16 bits each,
    the low byte first.
    """
    user_id = user.id
    check_request_rate(user_id)
    count_request(user_id)
    samples = bytearray()
    async for chunk in request.stream():
        samples += chunk
        if len(samples) > dictation.MAX_BYTES:
            raise RecordingTooLongError(dictation.MAX_SECONDS)
    heard = await dictation.transcribe(
        user_id,
        bytes(samples),
        open_session=open_session,
        config=config,
        registry=registry,
        catalog=catalog,
    )
    return TranscriptionOut(text=heard.text, language=heard.language)


@router.post("/speech", response_class=Response)
def read_aloud(
    body: SpeechIn,
    user: CurrentUser,
    db: DbDep,
    config: SettingsDep,
    catalog: CatalogDep,
    voice: Annotated[speech.Voice, Depends(speech.get_voice)],
) -> Response:
    """A sentence of an answer as sound, a WAV file. It is made on this server."""
    settings = get_ai_settings(db, user, config, catalog)
    sounds = speech.parse_pronunciation(settings.pronunciation)
    db.commit()  # it may take seconds, and needs no connection meanwhile
    sound = speech.read_aloud(voice, body.text, body.language, sounds)
    return Response(sound, media_type="audio/wav")


@router.get("/usage", response_model=BudgetOut)
def read_usage(user: CurrentUser, db: DbDep, config: SettingsDep, catalog: CatalogDep) -> BudgetOut:
    settings = get_ai_settings(db, user, config, catalog)
    db.commit()
    return budget.summarize(
        db, user, settings, config.ai_warning_threshold_list, fx_estimated=catalog.fx.estimated
    )


@router.get("/actions", response_model=Page[ActionOut])
def list_actions(
    conversation_id: Annotated[uuid.UUID, Query()],
    user: CurrentUser,
    db: DbDep,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page[ActionOut]:
    """What the assistant changed in one conversation, oldest first."""
    items, total = actions.list_actions(db, user, conversation_id, limit=limit, offset=offset)
    return Page(items=[actions.to_out(a) for a in items], total=total, limit=limit, offset=offset)


@router.post("/actions/{action_id}/undo", response_model=ActionOut)
def undo_action(action_id: uuid.UUID, user: CurrentUser, db: DbDep) -> ActionOut:
    action = actions.undo_action(db, user, action_id)
    out = actions.to_out(action)
    db.commit()
    return out


@router.get("/approvals", response_model=Page[ApprovalOut])
def list_approvals(
    conversation_id: Annotated[uuid.UUID, Query()],
    user: CurrentUser,
    db: DbDep,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page[ApprovalOut]:
    """What the assistant asked to do in one conversation, decided or not, oldest first."""
    items, total = approvals.list_approvals(db, user, conversation_id, limit=limit, offset=offset)
    out = [tools.approval_out(db, user, a) for a in items]
    return Page(items=out, total=total, limit=limit, offset=offset)


@router.get("/approvals/waiting", response_model=ApprovalsWaiting)
def list_waiting(user: Annotated[User, Depends(polling_user)], db: DbDep) -> ApprovalsWaiting:
    """Only which ones wait for the owner, to tell them once. It is not activity."""
    return ApprovalsWaiting(ids=approvals.waiting(db, user))


@router.get("/activity", response_model=Page[ActivityOut])
def list_activity(
    user: CurrentUser, db: DbDep, limit: Limit = 50, offset: Offset = 0
) -> Page[ActivityOut]:
    """What the assistant did or asked to do and what the owner decided, newest first."""
    items, total = activity.list_activity(db, user, limit=limit, offset=offset)
    return Page(items=items, total=total, limit=limit, offset=offset)


@router.get("/activity/check", response_model=ActivityCheckOut)
def check_activity(user: CurrentUser, db: DbDep) -> ActivityCheckOut:
    """Whether the whole audit log still matches its hashes."""
    # shortcut: reads every entry each time, keep the last checked one when the log is large.
    _, broken, _ = audit.verify(db)
    return ActivityCheckOut(intact=broken is None)


@router.post("/approvals/{approval_id}/approve", response_model=ApprovalDecisionOut)
def approve(
    approval_id: uuid.UUID, body: ApprovalConfirm, user: CurrentUser, db: DbDep
) -> ApprovalDecisionOut:
    """Run the change, if the hash is that of the arguments the owner saw."""
    try:
        approval, action, error = tools.approve(db, user, approval_id, body.args_hash)
    except ApprovalRefusedError:
        db.commit()  # keeps the log entry of the refusal
        raise
    out = ApprovalDecisionOut(
        approval=approvals.to_out(approval),
        action=actions.to_out(action) if action is not None else None,
        error=error,
    )
    db.commit()
    return out


@router.post("/approvals/{approval_id}/deny", response_model=ApprovalDecisionOut)
def deny(approval_id: uuid.UUID, user: CurrentUser, db: DbDep) -> ApprovalDecisionOut:
    try:
        approval = approvals.deny(db, user, approval_id)
    except ApprovalRefusedError:
        db.commit()
        raise
    out = ApprovalDecisionOut(approval=approvals.to_out(approval))
    db.commit()
    return out
