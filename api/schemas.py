"""Pydantic request/response schemas for the API."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, Field
from pydantic_core import PydanticCustomError

from shared.object_ids import OBJECT_ID_NEEDED, object_id


# --- auth ---------------------------------------------------------------
class LoginIn(BaseModel):
    username: str
    password: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    username: str
    role: str


class UserOut(BaseModel):
    username: str
    role: str
    # Display preference for the whole solution, not a per-user setting.
    time_zone: str = "UTC"
    # Entra's display name. None for the password admin and for tokens issued
    # before display names were carried, so the UI falls back to the username.
    display_name: str | None = None
    # The signed-in person's UPN. Reported separately from ``username`` because
    # a demo-bound local admin has a directory identity that is not its account
    # name — showing the account name under the display name says nothing about
    # who is on screen.
    upn: str | None = None
    # Whether this user may see organisation-wide data. Drives whether the SPA
    # offers the org view or shows it locked.
    can_view_org: bool = True
    # Whether this user may see the executive pages: totals and trends with no
    # names or task content. True for the organisation view too.
    can_view_exec: bool = False
    # Whether this user may read other people's prompt and response text.
    # Needs the organisation view as well as the prompt-reader group.
    can_read_prompts: bool = False
    # Whether there is an Entra identity to filter a personal view down to.
    # False for the password admin, who therefore lands on the org view.
    has_personal_view: bool = False


class AuthConfigOut(BaseModel):
    entra_enabled: bool
    redirect_uri: str
    # Build stamp, repeated here because this endpoint is reachable before
    # sign-in. Knowing which build is live is most useful exactly when you
    # cannot get in to look at the About page.
    build_date: str | None = None
    build_time: str | None = None


# --- admin config -------------------------------------------------------
def _group_object_id(value: str | None) -> str | None:
    """Blank stays blank (it clears the setting); anything else must be an ID."""
    if value is None or not value.strip():
        return value
    cleaned = object_id(value)
    if cleaned is None:
        raise PydanticCustomError("group_object_id", OBJECT_ID_NEEDED)
    return cleaned


# Validated here rather than in the route, so a refusal names every field at
# fault and happens before anything is changed.
GroupObjectId = Annotated[str | None, AfterValidator(_group_object_id)]


class AppConfigIn(BaseModel):
    tenant_id: str | None = None
    client_id: str | None = None
    # Write-only: only applied when a non-empty value is supplied.
    client_secret: str | None = None
    copilot_sku_ids: list[str] | None = None
    # Entra object IDs, never names. Blank clears the setting.
    report_access_group_id: GroupObjectId = None
    org_view_group_id: GroupObjectId = None
    exec_view_group_id: GroupObjectId = None
    prompt_reader_group_id: GroupObjectId = None
    admin_group_id: GroupObjectId = None
    backfill_days: int | None = Field(default=None, ge=1, le=3650)
    # How many of the collected days to analyse. 0 clears it, which means
    # "analyse everything collected"; the API clamps it to the collection
    # lookback, because analysing days that were never collected is not a thing
    # a person can ask for.
    analysis_backfill_days: int | None = Field(default=None, ge=0, le=3650)
    # Friendly recurring-collection cadence: run every N hours (1..24; 24 = daily).
    schedule_interval_hours: int | None = Field(default=None, ge=1, le=24)
    # --- Azure OpenAI (analysis engine) ---
    aoai_endpoint: str | None = None
    aoai_deployment: str | None = None
    # Write-only: only applied when a non-empty value is supplied.
    aoai_key: str | None = None
    # One call per task, or a second governance-only call. Merged costs about
    # half as much for the same answer (worker.analysis.ANALYSIS_MODES).
    analysis_mode: str | None = Field(default=None, pattern="^(merged|split)$")
    # What gets analysed: everything collected, or a sample from each person
    # (worker.analysis.ANALYSIS_SCOPES). Collection counts everything either way.
    analysis_scope: str | None = Field(default=None, pattern="^(everything|sample)$")
    # Sample mode: conversations per person per week, newest first. The ceiling
    # is arbitrary but finite — a "sample" of 500 a week is not a sample, and a
    # number with no limit invites a typo that costs real money.
    analysis_sample_per_week: int | None = Field(default=None, ge=1, le=200)
    # --- How the organisation works (schedule and wastage analysis) ---
    time_zone: str | None = None
    # Hours past midnight in half-hour steps — 8.5 is 08:30. Float, because an
    # organisation that starts at half eight cannot say so in whole hours. The
    # route snaps whatever arrives to the nearest half hour, so a value from
    # somewhere other than the dropdowns is still one of the steps the product
    # can show back.
    work_start_hour: float | None = Field(default=None, ge=0, le=23.5)
    work_end_hour: float | None = Field(default=None, ge=0.5, le=24)
    work_days: list[int] | None = None
    waiting_threshold_minutes: int | None = Field(default=None, ge=1, le=240)
    exclusion_phrases: list[str] | None = None
    opportunity_min_people: int | None = Field(default=None, ge=2, le=50)
    exec_use_case_min_people: int | None = Field(default=None, ge=2, le=50)
    # The smallest group we'll report on. Floor of 3, deliberately higher than
    # the floor above: below three people a group's average plus the viewer's
    # own figure identifies a colleague. 50 is the ceiling, because folding
    # more than that leaves the executive pages saying nothing.
    min_group_size: int | None = Field(default=None, ge=3, le=50)
    # --- cost and credits ---
    azure_subscription_ids: list[str] | None = None
    cost_resource_groups: list[str] | None = None
    cost_meter_keywords: list[str] | None = None
    cost_window_days: int | None = Field(default=None, ge=1, le=90)
    # 0 clears the price, so it's implied from Azure again.
    credit_price: float | None = Field(default=None, ge=0, le=100)
    cost_currency: str | None = Field(default=None, max_length=8)


class OpportunityDecisionIn(BaseModel):
    decision: str = Field(pattern="^(open|considering|planned|dismissed)$")
    note: str | None = Field(default=None, max_length=1000)


class UseCaseMergeIn(BaseModel):
    into: str = Field(min_length=1, max_length=80)


class CoachingFeedbackIn(BaseModel):
    """"Was this tip useful?" — the answer and nothing else.

    Deliberately no free-text field: a comment box on a personal coaching page
    invites people to type things about themselves and their colleagues that
    this product then has to hold and redact. Two buttons answer the question
    that was asked.
    """

    useful: bool


class AppConfigOut(BaseModel):
    tenant_id: str | None = None
    client_id: str | None = None
    has_client_secret: bool = False
    copilot_sku_ids: list[str] = []
    report_access_group_id: str | None = None
    org_view_group_id: str | None = None
    exec_view_group_id: str | None = None
    prompt_reader_group_id: str | None = None
    admin_group_id: str | None = None
    backfill_days: int = 30
    # None means "analyse everything that was collected".
    analysis_backfill_days: int | None = None
    schedule_interval_hours: int = 24
    # --- Azure OpenAI (analysis engine) ---
    aoai_endpoint: str | None = None
    aoai_deployment: str | None = None
    has_aoai_key: bool = False
    aoai_configured: bool = False
    analysis_mode: str = "merged"
    analysis_scope: str = "everything"
    analysis_sample_per_week: int = 10
    time_zone: str = "UTC"
    # Half-hour steps, as above: 8.5 is 08:30.
    work_start_hour: float = 8
    work_end_hour: float = 18
    work_days: list[int] = [0, 1, 2, 3, 4]
    waiting_threshold_minutes: int = 10
    exclusion_phrases: list[str] = []
    opportunity_min_people: int = 3
    exec_use_case_min_people: int = 5
    min_group_size: int = 5
    azure_subscription_ids: list[str] = []
    cost_resource_groups: list[str] = []
    cost_meter_keywords: list[str] = ["copilot"]
    cost_window_days: int = 10
    credit_price: float | None = None
    cost_currency: str | None = None
    configured: bool = False
    updated_at: datetime | None = None
    updated_by: str | None = None


class CopilotSkuOut(BaseModel):
    """A tenant subscription, and whether it grants Copilot."""

    sku_id: str
    name: str
    grants_copilot: bool
    seats: int = 0
    assigned: int = 0


class DirectoryUserOut(BaseModel):
    """One row of the tenant users listing."""

    user_id: str
    user_principal_name: str | None = None
    display_name: str | None = None
    job_title: str | None = None
    department: str | None = None
    company_name: str | None = None
    office_location: str | None = None
    country: str | None = None
    manager_name: str | None = None
    user_type: str | None = None
    has_copilot_license: bool = False
    # Every Copilot app, not Cowork alone. ``tasks`` is the Cowork subset of
    # ``conversations``, kept so this page and the task pages can be read
    # against each other instead of appearing to disagree.
    conversations: int = 0
    prompts: int = 0
    apps_used: int = 0
    last_used_at: datetime | None = None
    tasks: int = 0
    last_task_at: datetime | None = None
    content_available_prompts: int = 0
    activity_recorded: bool = False
    activity_status: str | None = None


class TestConnectionOut(BaseModel):
    ok: bool
    token_acquired: bool = False
    subscribed_skus: bool = False
    directory_read: bool = False
    audit_read: bool = False
    audit_detail: str | None = None
    copilot_licensed_users: int | None = None
    # Every subscription found, counted ones first. Drives the Settings panel
    # that shows which SKUs grant Copilot.
    copilot_skus: list[CopilotSkuOut] = []
    detail: str | None = None


class PermissionOut(BaseModel):
    """One Microsoft Graph permission, checked by using it.

    ``name`` is Microsoft's own spelling — four of the five carry a hyphen — and
    is what the Administration page prints, so it is never prettified. ``state``
    is ``granted`` | ``missing`` | ``unknown``; ``detail`` is plain English and
    is set whenever the state needs explaining, which includes the granted reads
    that came back with no data.
    """

    name: str
    purpose: str
    state: str
    detail: str | None = None


class PermissionCheckOut(BaseModel):
    """All five permissions, always, in the order the page lists them — even when
    nothing could be checked, because a row missing from this list is a
    permission an administrator is never told about. ``detail`` explains a check
    that could not run at all; ``ok`` is true only when all five are granted."""

    ok: bool
    detail: str | None = None
    permissions: list[PermissionOut] = []


class TestAoaiOut(BaseModel):
    ok: bool
    detail: str | None = None


class GroupTestRow(BaseModel):
    """One access group, checked against the directory.

    ``detail`` is plain English and set only for a problem state: a blank group
    needs no explanation, and a raw error code is never the whole message.
    """

    role: str  # report_access | exec_view | org_view | prompt_reader | admin
    group_id: str | None
    state: str  # found | blank | not_found | no_permission | error
    member_count: int | None = None
    detail: str | None = None


class TestGroupsOut(BaseModel):
    """Five rows, one per role, in the order the "Who can see what" card shows
    them — even when every group is blank, because each row is rendered against
    its own input and a missing one reads as a bug."""

    rows: list[GroupTestRow]


class IngestRunOut(BaseModel):
    status: str
    detail: str


# --- status -------------------------------------------------------------
class JobRunOut(BaseModel):
    id: int
    job_name: str
    status: str
    started_at: datetime | None = None
    finished_at: datetime | None = None
    stats: dict[str, Any] | None = None


class RefreshScheduleOut(BaseModel):
    configured: bool
    next_refresh_at: datetime | None = None


class StatusOut(BaseModel):
    configured: bool
    last_run: JobRunOut | None = None
    conversations: int = 0
    prompts: int = 0
    messages: int = 0
    conversations_enriched: int = 0
    audit_records: int = 0
    tasks_analysed: int = 0
    licensed_users: int = 0
    entra_users: int = 0


# --- customer branding ---------------------------------------------------
class BrandingOut(BaseModel):
    """Public branding payload (docs/specs/customer-branding.md).

    Reachable before sign-in, like /auth/config, so the sign-in screen can
    brand itself. Carries no uploaded bytes: the logo is fetched from its own
    URL, which keeps this payload small and lets the image be cached and
    revalidated on its own terms.
    """

    org_display_name: str | None = None
    brand_primary_hex: str | None = None
    # Eleven "#rrggbb" stops each, keyed by stop number AS A STRING. JSON
    # object keys are strings, and the TypeScript side indexes them as strings;
    # a numeric key type-checks there and then misses at runtime. Empty when no
    # colour is set, which is the signal to leave the CSS defaults alone.
    ramp_light: dict[str, str] = {}
    ramp_dark: dict[str, str] = {}
    # True when the dark accent was brightened to reach WCAG AA. Surfaced so
    # the admin is told we changed their colour rather than discovering it.
    dark_accent_lifted: bool = False
    dark_accent_contrast: float | None = None
    # White heading text sits on the sign-in gradient. When its lightest stop
    # would fail AA the panel renders one stop deeper instead.
    gradient_needs_deepening: bool = False
    # Write-only-asset idiom, mirroring has_client_secret above: the bytes
    # never come back in JSON, only whether a logo is there and where it is.
    has_logo_light: bool = False
    has_logo_dark: bool = False
    logo_light_url: str | None = None
    logo_dark_url: str | None = None
    logo_light_needs_plate: bool = False


class BrandingIn(BaseModel):
    org_display_name: str | None = Field(default=None, max_length=80)
    brand_primary_hex: str | None = None


class BrandingAdminOut(BrandingOut):
    """Adds what only an admin needs to see."""

    logo_light_bytes: int | None = None
    logo_dark_bytes: int | None = None
    updated_at: datetime | None = None
    updated_by: str | None = None


class RampPreviewIn(BaseModel):
    brand_primary_hex: str


class RampPreviewOut(BaseModel):
    """A derivation with nothing written — powers the live Settings preview."""

    ramp_light: dict[str, str]
    ramp_dark: dict[str, str]
    light_accent_contrast: float
    dark_accent_contrast: float
    dark_accent_lifted: bool
    gradient_needs_deepening: bool
