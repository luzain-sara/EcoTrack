"""Request bodies for the registry endpoints (the telemetry body is validated by validation.py)."""
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.smartbins.domain import normalise_bin_id


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BinFields(_Strict):
    label: str | None = Field(None, min_length=1, max_length=120)
    area: str | None = Field(None, max_length=120)
    address: str | None = Field(None, max_length=300)
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    capacity_kg: float | None = Field(None, gt=0, le=100000)          # usable waste capacity
    rated_kg: float | None = Field(None, gt=0, le=1000)               # load cell rating (5 or 10 for IND-001)
    tare_kg: float | None = Field(None, ge=0, le=1000)
    empty_distance_cm: float | None = Field(None, ge=2, le=400)
    full_distance_cm: float | None = Field(None, ge=2, le=400)
    warning_percent: int | None = Field(None, ge=1, le=100)
    critical_percent: int | None = Field(None, ge=1, le=100)
    clear_percent: int | None = Field(None, ge=1, le=100)
    report_interval_seconds: int | None = Field(None, ge=5, le=3600)
    offline_after_seconds: int | None = Field(None, ge=15, le=86400)
    # collection (dispatch) thresholds: a signal at/over `collect_*` starts a request; it must fall below `rearm_*` before another can start
    collect_fill_percent: int | None = Field(None, ge=2, le=100)
    collect_weight_percent: int | None = Field(None, ge=2, le=100)
    rearm_fill_percent: int | None = Field(None, ge=1, le=99)
    rearm_weight_percent: int | None = Field(None, ge=1, le=99)


class BinCreate(BinFields):
    bin_id: str
    label: str = Field(..., min_length=1, max_length=120)
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)

    @field_validator("bin_id")
    @classmethod
    def valid_id(cls, value):
        normalised = normalise_bin_id(value)
        if normalised is None:
            raise ValueError("bin_id must be 3-40 characters: letters, digits and hyphens")
        return normalised


class BinUpdate(BinFields):
    is_active: bool | None = None

    @model_validator(mode="after")
    def not_empty(self):
        if not self.model_fields_set:
            raise ValueError("Nothing to change")
        return self


class DeviceCreate(_Strict):
    label: str | None = Field(None, max_length=80)


class AlertResolve(_Strict):
    note: str | None = Field(None, max_length=500)


def check_consistent(merged: dict) -> str | None:
    """The cross-field rules (the database enforces the same ones). Returns the first problem, or None."""
    clear, warning, critical = merged["clear_percent"], merged["warning_percent"], merged["critical_percent"]
    if not (1 <= clear < warning < critical <= 100):
        return "Thresholds must satisfy clear_percent < warning_percent < critical_percent <= 100"
    empty, full = merged.get("empty_distance_cm"), merged.get("full_distance_cm")
    if empty is not None and full is not None and not float(empty) > float(full):
        return "empty_distance_cm must be greater than full_distance_cm"
    if merged["offline_after_seconds"] < merged["report_interval_seconds"]:
        return "offline_after_seconds must be at least report_interval_seconds"
    if merged.get("rated_kg") is not None and float(merged.get("tare_kg") or 0) >= float(merged["rated_kg"]):
        return "tare_kg must be below the load cell's rated_kg"
    for kind in ("fill", "weight"):
        collect, rearm = merged.get(f"collect_{kind}_percent", 90), merged.get(f"rearm_{kind}_percent", 70)
        if not (1 <= rearm < collect <= 100):
            return f"rearm_{kind}_percent must be below collect_{kind}_percent"
    return None
