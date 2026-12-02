"""Strict identity, units, quantities and time contracts at the business boundary."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, DecimalException
from typing import Annotated, Literal

from bson import Decimal128
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator


def quantity(value):
    if isinstance(value, (float, bool)):
        raise ValueError("业务数量请使用十进制字符串或整数，不接受浮点数")
    try:
        number = value if isinstance(value, Decimal) else Decimal(value)
        if not number.is_finite() or number <= 0:
            raise ValueError("数量必须为正的有限数值")
        Decimal128(number)  # Reject values that cannot round-trip through MongoDB.
    except (DecimalException, TypeError, OverflowError) as exc:
        raise ValueError("数量不能准确保存为Decimal128") from exc
    return number


def aware_utc(value):
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("时间必须包含时区")
    return value.astimezone(timezone.utc)


Quantity = Annotated[Decimal, BeforeValidator(quantity)]
Identity = Annotated[str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")]
DatasetID = Annotated[str, Field(pattern=r"^(live|sim_[a-zA-Z0-9_-]+|legacy_import_[a-zA-Z0-9_-]+)$", max_length=160)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class Command(Contract):
    request_id: Identity
    reason: str = Field(min_length=1, max_length=500)


class DatasetCreate(Command):
    dataset_id: DatasetID
    mode: Literal["simulation", "legacy_import"]
    name: str = Field(min_length=1, max_length=120)

    @model_validator(mode="after")
    def mode_matches_namespace(self):
        prefix = "sim_" if self.mode == "simulation" else "legacy_import_"
        if not self.dataset_id.startswith(prefix):
            raise ValueError("数据集类型与命名空间不一致；本阶段不创建live执行数据")
        return self


class MaterialCreate(Command):
    dataset_id: DatasetID
    code: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["raw", "part", "finished"]
    spec: str = Field(min_length=1, max_length=200)
    uom: str = Field(min_length=1, max_length=30)
    discrete: bool


class SiteCreate(Command):
    dataset_id: DatasetID
    code: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["factory", "assembly", "warehouse", "supplier", "customer"]
    lon: float | None = Field(default=None, ge=-180, le=180)
    lat: float | None = Field(default=None, ge=-90, le=90)


class ResourceCreate(Command):
    dataset_id: DatasetID
    code: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["machine", "station", "vehicle", "person"]
    site_id: Identity
    physical_identity: Identity
    capabilities: list[Identity] = Field(default_factory=list, max_length=100)
    capacity: Quantity = Decimal("1")
    capacity_uom: str = Field(default="件", min_length=1, max_length=30)
    working_windows: list[tuple[datetime, datetime]] = Field(default_factory=list, max_length=200)

    @field_validator("working_windows")
    @classmethod
    def windows(cls, rows):
        rows = [(aware_utc(a), aware_utc(b)) for a, b in rows]
        if any(a >= b for a, b in rows):
            raise ValueError("资源日历开始必须早于结束")
        return rows


class DemandQuantity(Contract):
    material_id: Identity
    quantity: Quantity
    uom: str = Field(min_length=1, max_length=30)


class TimeMapping(Contract):
    source_unit: Literal["hours", "minutes", "seconds"]
    origin_at: datetime
    zero_offset: float = Field(default=0, ge=0)

    _utc = field_validator("origin_at")(aware_utc)

    @field_validator("origin_at", mode="before")
    @classmethod
    def explicit_time_format(cls, value):
        if not isinstance(value, (str, datetime)):
            raise ValueError("绝对时间请使用带时区的ISO日期")
        return value

    def absolute_seconds(self, offset: float) -> float:
        if isinstance(offset, bool):
            raise ValueError("偏移必须为数值")
        import math
        offset = float(offset)
        if not math.isfinite(offset):
            raise ValueError("偏移必须为有限数值")
        scale = {"hours": 3600, "minutes": 60, "seconds": 1}[self.source_unit]
        return self.origin_at.timestamp() + (offset - self.zero_offset) * scale

