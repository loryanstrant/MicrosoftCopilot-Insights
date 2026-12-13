"""Customer records, never inferred from activity, credits or model output."""
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import re
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictBool, StringConstraints, model_validator


Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100,
                                        pattern=r"^[^@\x00-\x1f<>]+$")]
Value = Annotated[Decimal, Field(max_digits=14, decimal_places=4, allow_inf_nan=False)]
Money = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2, allow_inf_nan=False)]
Currency = Literal["AUD", "CAD", "CHF", "EUR", "GBP", "INR", "NZD", "SGD", "USD", "ZAR"]


def calendar_date(value):
    if type(value) is date or (isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)):
        return value
    raise ValueError("Use a calendar date in YYYY-MM-DD format.")


Day = Annotated[date, BeforeValidator(calendar_date)]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Intervention(Record):
    on: Day
    action: Label
    owner: Label


class Cash(Record):
    currency: Currency
    benefit: Money
    actual_cost: Money
    benefit_source: Label
    cost_source: Label
    benefit_verified: StrictBool
    cost_verified: StrictBool


def check_source(source: str) -> None:
    if re.search(r"telemetry|copilot|prompt|credits?|usage|adoption|(?:time|hours?|minutes?) saved|"
                 r"estimate|modelled|modeled|forecast|scenario|projected|^n/?a$|^unknown$|^none$|^tbd$",
                 source, re.I) or not any(c.isalnum() for c in source):
        raise ValueError("Use independent business records, not usage, estimates or placeholders.")


class Measurement(Record):
    start: Day
    end: Day
    value: Value
    source_type: Literal["operations", "finance", "survey", "audit"]
    source: Label
    validation: Literal["pending", "validated", "rejected"]
    validated_on: Day | None = None
    validation_reference: Label | None = None
    cash: Cash | None = None

    @model_validator(mode="after")
    def check(self):
        today = datetime.now(timezone.utc).date()
        if not self.start <= self.end <= today:
            raise ValueError("Use a completed period ending no later than today (UTC).")
        check_source(self.source)
        if self.validation == "pending":
            if self.validated_on or self.validation_reference:
                raise ValueError("Pending evidence cannot carry a validation decision.")
        elif not (self.validation_reference and self.validated_on
                  and self.end <= self.validated_on <= today):
            raise ValueError("Supply a review reference and date from period end to today.")
        if self.validation_reference:
            check_source(self.validation_reference)
        if self.cash:
            check_source(self.cash.benefit_source)
            check_source(self.cash.cost_source)
        return self


class Target(Record):
    metric: Label
    unit: Label
    scope: Label
    goal: Value
    direction: Literal["higher", "lower"]
    due: Day
    active: StrictBool
    interventions: list[Intervention] = Field(default_factory=list, max_length=100)
    baseline: Measurement | None = None
    follow_ups: list[Measurement] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def check(self):
        check_source(self.metric)
        self.interventions.sort(key=lambda item: item.on)
        self.follow_ups.sort(key=lambda item: item.start)
        if not self.baseline:
            if self.follow_ups:
                raise ValueError("Record a baseline before follow-ups.")
            return self
        if self.baseline.cash or self.baseline.end >= self.due:
            raise ValueError("Baseline must precede the due date and cannot claim a return.")
        if self.interventions and self.interventions[0].on <= self.baseline.end:
            raise ValueError("Interventions must start after the baseline.")
        previous = self.baseline.end
        for item in self.follow_ups:
            if item.start <= previous:
                raise ValueError("Periods must follow the baseline without overlapping.")
            previous = item.end
        return self


def period_report(item: Measurement, target: Target, *, baseline: bool = False) -> dict:
    result = item.model_dump(mode="json", include={"start", "end", "value", "source_type",
                                                   "validation", "validated_on"})
    if baseline:
        return result
    base = target.baseline
    assert base is not None
    validated = base.validation == item.validation == "validated"
    delta = item.value - base.value
    sign = 1 if target.direction == "higher" else -1
    result.update(
        change=str(delta) if validated else None,
        movement=("Improved" if delta * sign > 0 else "Worsened" if delta else "Unchanged")
        if validated else "Unverified",
        met=(item.value - target.goal) * sign >= 0 if validated else None,
        roi_pct=None,
    )
    cash = item.cash
    if not target.active:
        reason = "Inactive target"
    elif not validated:
        reason = "Baseline and follow-up must both be validated"
    elif not cash:
        reason = "No cash evidence"
    elif not (cash.benefit_verified and cash.cost_verified):
        reason = "Cash benefit or actual cost not substantiated"
    elif not cash.actual_cost:
        reason = "Actual cost must be positive"
    else:
        net = cash.benefit - cash.actual_cost
        roi = (net * 100 / cash.actual_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        result.update(roi_pct=str(roi), currency=cash.currency)
        reason = "Substantiated"
    result["roi_status"] = reason
    return result


def report(target: Target) -> dict:
    result = target.model_dump(mode="json", exclude={"baseline", "follow_ups", "interventions"})
    base = target.baseline
    latest = target.follow_ups[-1] if target.follow_ups else None
    if not target.active:
        status = "Inactive"
    elif not base:
        status = "No baseline"
    elif base.validation != "validated":
        status = f"Baseline {base.validation}"
    elif not latest:
        status = "Awaiting follow-up"
    elif latest.validation != "validated":
        status = f"Follow-up {latest.validation}"
    else:
        status = "Validated"
    result.update(
        evidence_status=status,
        baseline=period_report(base, target, baseline=True) if base else None,
        follow_ups=[period_report(item, target) for item in target.follow_ups],
        interventions=[item.model_dump(mode="json", exclude={"owner"}) for item in target.interventions],
    )
    return result
