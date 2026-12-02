"""Business contracts shared by the modules and the chain workbench."""
from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .models import Command, Contract, DatasetID, Identity, Quantity, aware_utc


class DatasetCommand(Command):
    dataset_id: DatasetID


class CatalogImport(DatasetCommand):
    case_id: Literal["chain-demo-normal", "chain-demo-supply", "chain-demo-transport"] = "chain-demo-normal"


class ResourcePatch(DatasetCommand):
    expected_revision: int = Field(ge=1)
    capacity: Quantity | None = None
    capabilities: list[Identity] | None = None
    working_windows: list[tuple[datetime, datetime]] | None = None

    @field_validator("working_windows")
    @classmethod
    def windows(cls, value):
        if value is None:
            return value
        result = [(aware_utc(a), aware_utc(b)) for a, b in value]
        if not result or any(a >= b for a, b in result):
            raise ValueError("资源日历不能为空且开始早于结束")
        return result


class Operation(Contract):
    id: Identity
    name: str = Field(min_length=1, max_length=100)
    predecessors: list[Identity] = Field(default_factory=list)
    resources: list[Identity] = Field(min_length=1, max_length=100)
    seconds: float = Field(gt=0, le=28 * 86400)
    setup_seconds: float = Field(default=0, ge=0)
    duration_mode: Literal["per_unit", "batch"] = "per_unit"
    native_process_id: int | None = Field(default=None, ge=0)


class RoutingCreate(Command):
    dataset_id: DatasetID
    code: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=100)
    material_id: Identity
    site_id: Identity
    stage: Literal["production", "assembly"]
    operations: list[Operation] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def graph(self):
        ids = [op.id for op in self.operations]
        if len(ids) != len(set(ids)):
            raise ValueError("工序ID必须唯一")
        pending = {op.id: set(op.predecessors) for op in self.operations}
        if any(not deps.issubset(ids) for deps in pending.values()):
            raise ValueError("前置工序不存在")
        while pending:
            ready = {key for key, deps in pending.items() if not deps}
            if not ready:
                raise ValueError("工艺存在前置环")
            pending = {key: deps - ready for key, deps in pending.items() if key not in ready}
        return self


class TransportTemplate(Contract):
    vehicle_id: Identity
    ready_offset_seconds: float = Field(default=0, ge=0, le=28 * 86400)
    travel_seconds: float = Field(gt=0)
    loading_seconds: float = Field(gt=0)
    unloading_seconds: float = Field(gt=0)
    load_units_per_uom: Quantity = 1
    ship_offset_seconds: float | None = Field(default=None, ge=0, le=28 * 86400)


class BomSource(Contract):
    kind: Literal["make", "buy"]
    site_id: Identity
    per_unit: Quantity
    routing_id: Identity | None = None
    transport_template: TransportTemplate | None = None


class BomLine(Contract):
    id: Identity
    material_id: Identity
    per_unit: Quantity
    uom: str = Field(min_length=1)
    consume_operation_id: Identity
    sources: list[BomSource] = Field(min_length=1)


class BomCreate(Command):
    dataset_id: DatasetID
    code: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=100)
    product_id: Identity
    assembly_site_id: Identity
    assembly_routing_id: Identity
    lines: list[BomLine] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def allocations(self):
        if len({line.id for line in self.lines}) != len(self.lines):
            raise ValueError("BOM行ID必须唯一")
        for line in self.lines:
            if sum(s.per_unit for s in line.sources) != line.per_unit:
                raise ValueError("自制与外购的每台分配合计必须等于BOM用量")
            if any(s.kind == "make" and not s.routing_id for s in line.sources):
                raise ValueError("自制来源必须指定生产工艺")
        return self


class BomUpdate(BomCreate):
    expected_revision: int = Field(ge=1)


class OrderLine(Contract):
    product_id: Identity
    quantity: Quantity
    uom: str = Field(min_length=1)
    bom_id: Identity
    destination_site_id: Identity
    due_at: datetime | None = None
    window_start: datetime
    window_end: datetime
    window_hard: bool = True
    service_seconds: float = Field(default=300, ge=0)
    legacy_item_id: Identity | None = None
    legacy_mapping_confirmed: bool = False
    _utc = field_validator("due_at", "window_start", "window_end")(lambda v: aware_utc(v) if v is not None else None)

    @model_validator(mode="after")
    def window(self):
        if self.window_end <= self.window_start:
            raise ValueError("客户窗口结束必须晚于开始")
        return self


class OrderCreate(Command):
    dataset_id: DatasetID
    code: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=100)
    start_at: datetime
    days: int = Field(default=7, ge=1, le=28)
    lines: list[OrderLine] = Field(min_length=1, max_length=100)
    _utc = field_validator("start_at")(aware_utc)


class ChainCommand(Command):
    dataset_id: DatasetID
    chain_id: Identity
    expected_revision: int = Field(ge=1)


class SupplyUpdate(ChainCommand):
    supply_id: Identity
    ready_at: datetime
    vehicle_id: Identity
    travel_seconds: float = Field(gt=0)
    loading_seconds: float = Field(default=300, gt=0)
    unloading_seconds: float = Field(default=300, gt=0)
    load_units: Quantity | None = None
    ship_at: datetime | None = None
    _utc = field_validator("ready_at")(aware_utc)
    _ship_utc = field_validator("ship_at")(lambda v: aware_utc(v) if v is not None else None)


class SolveCommand(ChainCommand):
    module: Literal["production", "assembly", "delivery"]
    algorithm: Literal["ts", "spt", "edd", "original", "qmix", "saved_delivery", "saved_production"] = "ts"
    history_id: Identity | None = None
    episode: int = Field(default=1, ge=1)
    delivery_day: int = Field(default=1, ge=1, le=28)
    solver_params: dict = Field(default_factory=dict)
    source_mapping: dict[str, Identity] = Field(default_factory=dict, max_length=1000)
    mapping_confirmed: bool = False
    time_unit: Literal["hours", "minutes", "seconds"] = "hours"
    delivery_origin_at: datetime | None = None
    _utc = field_validator("delivery_origin_at")(lambda v: aware_utc(v) if v is not None else None)


class PublishCommand(ChainCommand):
    revision_id: Identity


class DeliveryConfigure(ChainCommand):
    vehicle_ids: list[Identity] = Field(min_length=1, max_length=100)
    warehouse_site_id: Identity
    loading_seconds: float = Field(default=600, gt=0)
    travel_seconds: dict[str, float] = Field(min_length=1, max_length=10000)
    dispatch_not_before: datetime | None = None
    return_not_after: datetime | None = None

    @field_validator('dispatch_not_before', 'return_not_after')
    @classmethod
    def budget_time(cls, value):
        return aware_utc(value) if value is not None else None

    @model_validator(mode='after')
    def budget_order(self):
        if self.dispatch_not_before and self.return_not_after and self.dispatch_not_before >= self.return_not_after:
            raise ValueError('配送时段开始必须早于结束')
        return self

    @field_validator("travel_seconds")
    @classmethod
    def travel(cls, value):
        import math
        if any(not math.isfinite(v) or v <= 0 for v in value.values()):
            raise ValueError("路段耗时必须为明确的正秒数")
        return value


class BaselineCommand(ChainCommand):
    preview_id: Identity


class RunPrepare(Command):
    dataset_id: DatasetID
    baseline_id: Identity
    start_at: datetime
    _utc = field_validator("start_at")(aware_utc)

