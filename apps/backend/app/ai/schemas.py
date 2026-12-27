import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.ai.models import (
    MAX_BACKGROUND_DAILY_EUR,
    MAX_BUDGET_EUR,
    MAX_OUTPUT_TOKENS,
    MIN_BACKGROUND_DAILY_EUR,
    MIN_BUDGET_EUR,
    MIN_OUTPUT_TOKENS,
    PERSONALITY_MAX_LENGTH,
    PRONUNCIATION_MAX_LENGTH,
)
from app.ai.speech import MAX_LENGTH as SPEECH_MAX_LENGTH
from app.ai.speech import parse_pronunciation
from app.core.schemas import UtcDatetime, reject_null


class ModelVerificationOut(BaseModel):
    # Documentary verification against the provider's official documentation.
    metadata: Literal["verified", "unverified"]
    # Whether a real call with the owner's key has succeeded. Never implied by `metadata`.
    live_access: Literal["verified", "unverified"]
    last_checked_on: date | None


class ModelOut(BaseModel):
    """A catalog model as the user may see it.

    Prices and capabilities are published only for a model with verified metadata; for an
    unverified one they are null (not zero, and not omitted: the keys are required).
    """

    id: str
    label: str
    # V10: verified metadata AND an API key for the provider.
    available: bool
    unavailable_reason: Literal["metadata_unverified", "provider_not_configured"] | None
    warnings: list[Literal["live_access_unverified"]]
    verification: ModelVerificationOut
    input_per_mtok_usd: float | None
    output_per_mtok_usd: float | None
    context_window_tokens: int | None
    max_output_tokens: int | None
    reasoning_efforts: list[str] | None
    default_reasoning_effort: str | None


class ProviderOut(BaseModel):
    id: str
    label: str
    # True when the server has an API key for it. The key itself is never returned.
    configured: bool
    # True when it has an API key AND at least one model with verified metadata.
    available: bool
    # The configured model if it is in the catalog and verified; otherwise null.
    default_model: str | None
    models: list[ModelOut]


class FxOut(BaseModel):
    """Where the effective USD->EUR rate (`AiSettingsOut.usd_to_eur`) comes from.

    The rate itself is published once, as `usd_to_eur`; this only explains it.
    """

    source: Literal["environment", "catalog", "parity_fallback"]
    reference: str
    # Date of the selected source's rate, not of today.
    as_of: date | None
    # True when the rate is undated, stale or the parity fallback: costs use at least parity.
    estimated: bool
    stale: bool
    margin: float
    max_age_days: int


class AiSettingsOut(BaseModel):
    provider: str
    model: str
    # Of the chat; null is the model's own default.
    reasoning_effort: str | None
    max_output_tokens: int
    monthly_budget_eur: float
    hard_limit_enabled: bool
    # The model that works without the owner present; both null when it is off.
    background_provider: str | None
    background_model: str | None
    # The one that writes the drafts and looks again at unsure email; both null: the same one.
    writer_provider: str | None
    writer_model: str | None
    auto_draft: bool
    talk_provider: str | None
    talk_model: str | None
    background_daily_eur: float
    # The microphone of the chat (ADR 0018), and whether the server can turn it into text.
    dictation_enabled: bool
    dictation_available: bool
    dictation_per_minute_usd: float | None
    personality: str
    pronunciation: str
    warning_thresholds: list[int]
    request_timeout_seconds: int
    providers: list[ProviderOut]
    pricing_version: str
    # The one effective rate used for every cost, reservation and budget check.
    usd_to_eur: float
    fx: FxOut
    limits: dict[str, float]


class AiSettingsUpdate(BaseModel):
    """Partial update. Changing `provider` without `model` selects that provider's default."""

    model_config = ConfigDict(extra="forbid")
    provider: str | None = Field(default=None, min_length=1, max_length=32)
    model: str | None = Field(default=None, min_length=1, max_length=100)
    # One the model offers; null returns to its default.
    reasoning_effort: str | None = Field(default=None, min_length=1, max_length=16)
    monthly_budget_eur: Decimal | None = Field(
        default=None, ge=MIN_BUDGET_EUR, le=MAX_BUDGET_EUR, decimal_places=2
    )
    hard_limit_enabled: bool | None = None
    max_output_tokens: int | None = Field(default=None, ge=MIN_OUTPUT_TOKENS, le=MAX_OUTPUT_TOKENS)
    # Sent together: both null turn it off.
    background_provider: str | None = Field(default=None, min_length=1, max_length=32)
    background_model: str | None = Field(default=None, min_length=1, max_length=100)
    # Sent together: both null mean the background model.
    writer_provider: str | None = Field(default=None, min_length=1, max_length=32)
    writer_model: str | None = Field(default=None, min_length=1, max_length=100)
    talk_provider: str | None = Field(default=None, min_length=1, max_length=32)
    talk_model: str | None = Field(default=None, min_length=1, max_length=100)
    background_daily_eur: Decimal | None = Field(
        default=None, ge=MIN_BACKGROUND_DAILY_EUR, le=MAX_BACKGROUND_DAILY_EUR, decimal_places=2
    )

    auto_draft: bool | None = None
    dictation_enabled: bool | None = None
    # Empty removes it.
    personality: Annotated[str, StringConstraints(strip_whitespace=True)] | None = Field(
        default=None, max_length=PERSONALITY_MAX_LENGTH
    )
    pronunciation: Annotated[str, StringConstraints(strip_whitespace=True)] | None = Field(
        default=None, max_length=PRONUNCIATION_MAX_LENGTH
    )

    _required = field_validator(
        "provider",
        "model",
        "monthly_budget_eur",
        "hard_limit_enabled",
        "max_output_tokens",
        "background_daily_eur",
        "auto_draft",
        "dictation_enabled",
        "personality",
        "pronunciation",
    )(reject_null)

    @field_validator("pronunciation")
    @classmethod
    def _readable(cls, value: str) -> str:
        parse_pronunciation(value)
        return value

    @model_validator(mode="after")
    def _pairs_together(self) -> "AiSettingsUpdate":
        for role in ("background", "writer", "talk"):
            provider, model = f"{role}_provider", f"{role}_model"
            sent = self.model_fields_set & {provider, model}
            if len(sent) == 1 or (getattr(self, provider) is None) != (
                getattr(self, model) is None
            ):
                raise ValueError(f"{provider} and {model} go together.")
        return self


class TranscriptionOut(BaseModel):
    text: str
    language: str  # its code, such as "es"; empty if unknown


class SpeechIn(BaseModel):
    text: str = Field(min_length=1, max_length=SPEECH_MAX_LENGTH)
    language: str = Field(default="", max_length=8)


class ModelUsageOut(BaseModel):
    provider: str
    model: str
    requests: int
    input_tokens: int
    output_tokens: int
    cost_eur: float


class BudgetOut(BaseModel):
    """Estimated spending for the current calendar month (UTC)."""

    month: str
    currency: Literal["EUR"] = "EUR"
    budget_eur: float
    spent_eur: float
    # Part of `spent_eur` computed from estimated (not provider-reported) token counts.
    estimated_eur: float
    remaining_eur: float
    percent: float
    hard_limit_enabled: bool
    # New requests are refused while this is true.
    blocked: bool
    thresholds: list[int]
    reached: list[int]
    requests: int
    input_tokens: int
    output_tokens: int
    by_model: list[ModelUsageOut]
    # Whether the current effective rate (used for new costs, the cap check and
    # `remaining_eur`) is an estimate. Past records keep their own rate in their snapshot.
    fx_estimated: bool


class UsageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    usage_source: Literal["provider", "estimated"]
    cost: float
    currency: str
    duration_ms: int
    status: Literal["completed", "truncated", "interrupted", "error"]
    created_at: UtcDatetime


class ActionOut(BaseModel):
    """One change the assistant made. Snapshots are never part of it."""

    id: uuid.UUID
    conversation_id: uuid.UUID
    message_id: uuid.UUID | None
    entity: Literal["task", "memory", "reminder"]
    entity_id: uuid.UUID
    operation: Literal["create", "update", "delete"]
    # The title or name (a memory's text, cut to 80): after for create/update, before for delete.
    label: str
    # Changed field names for an update, empty otherwise.
    fields: list[str]
    created_at: UtcDatetime
    undone_at: UtcDatetime | None


class ApprovalOut(BaseModel):
    """A change that waits, or waited, for the owner. `args` is exactly what runs if approved."""

    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    conversation_id: uuid.UUID
    message_id: uuid.UUID | None
    action_id: uuid.UUID | None
    tool: str
    tier: Literal["L0", "L1", "L2"]
    # "owner", or what the turn had read or heard: calendar, email and voice, joined with "+".
    provenance: str
    label: str | None
    args: dict[str, Any]
    # What the item has now in each value that would change; null if it is not a change of one.
    before: dict[str, Any] | None = None
    args_hash: str
    status: Literal["pending", "approved", "denied", "expired", "failed"]
    created_at: UtcDatetime
    expires_at: UtcDatetime
    decided_at: UtcDatetime | None


class ApprovalsWaiting(BaseModel):
    ids: list[uuid.UUID]


class ActivityOut(BaseModel):
    """One entry of the audit log, with the name of the item if it is still known."""

    model_config = ConfigDict(from_attributes=True)
    seq: int
    actor: Literal["assistant", "owner"]
    action: str  # a tool name, or undo
    outcome: str
    provenance: str
    entity: str | None
    label: str | None = None
    created_at: UtcDatetime


class ActivityCheckOut(BaseModel):
    intact: bool


class ApprovalConfirm(BaseModel):
    """The hash of the arguments the owner saw."""

    model_config = ConfigDict(extra="forbid")
    args_hash: str = Field(min_length=64, max_length=64)


class ApprovalDecisionOut(BaseModel):
    approval: ApprovalOut
    # What it changed; null when it was denied or could not be done.
    action: ActionOut | None = None
    # Why it could not be done.
    error: str | None = None
