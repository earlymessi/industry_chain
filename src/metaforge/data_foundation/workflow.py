"""Transactional business handovers; original optimizers run outside transactions."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
from uuid import uuid4

from bson import Decimal128

from .errors import FoundationError
from .artifacts import compact_validation
from .repository import bson_value, json_value


def uid(prefix):
    return prefix + "_" + uuid4().hex


def dec(value):
    return value.to_decimal() if isinstance(value, Decimal128) else Decimal(str(value))


def digest(value):
    return hashlib.sha256(json.dumps(json_value(value), sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str).encode()).hexdigest()


class Workflow:
    def __init__(self, foundation):
        self.f = foundation

    @property
    def db(self):
        return self.f.db

    def get(self, collection, dataset, key, session=None):
        row = self.db["df_" + collection].find_one({"_id": key, "dataset_id": dataset}, session=session)
        if not row:
            raise FoundationError("REFERENCE_NOT_FOUND", f"{collection}对象不存在或不属于当前数据集：{key}", 404)
        return row

    def quantity(self, dataset, material_id, value, uom, session):
        material = self.get("materials", dataset, material_id, session)
        qty = dec(value)
        if material["uom"] != uom or qty <= 0 or (material["discrete"] and qty != qty.to_integral_value()):
            raise FoundationError("MATERIAL_QUANTITY", "数量或单位不符合物料定义，不自动换算或拆分半件")
        return material

    def insert(self, collection, body, dataset, now, actor, session, prefix):
        doc = bson_value({**body, "_id": body.get("_id") or uid(prefix), "dataset_id": dataset,
            "schema_version": 1, "revision": 1, "created_at": now, "updated_at": now, "created_by": actor})
        self.db["df_" + collection].insert_one(doc, session=session)
        return doc

    def require_chain(self, cmd, session):
        chain = self.get("chains", cmd.dataset_id, cmd.chain_id, session)
        if chain["revision"] != cmd.expected_revision:
            raise FoundationError("REVISION_CONFLICT", f"业务链已更新，当前版本{chain['revision']}，请刷新", 409)
        return chain

    def touch(self, chain, session, now, **values):
        values["updated_at"] = now
        result = self.db.df_chains.update_one({"_id": chain["_id"], "revision": chain["revision"]},
            {"$set": bson_value(values), "$inc": {"revision": 1}}, session=session)
        if result.modified_count != 1:
            raise FoundationError("REVISION_CONFLICT", "业务链被并发修改，请重新读取", 409)
        return {"_id": chain["_id"], "chain_id": chain["_id"], "revision": chain["revision"] + 1, **values}

    def create_routing(self, cmd, actor):
        def mutation(session, now):
            self.get("datasets", cmd.dataset_id, cmd.dataset_id, session)
            self.get("materials", cmd.dataset_id, cmd.material_id, session)
            self.get("sites", cmd.dataset_id, cmd.site_id, session)
            successors = {p for op in cmd.operations for p in op.predecessors}
            if sum(op.id not in successors for op in cmd.operations) != 1:
                raise FoundationError("ROUTING_TERMINAL", "请定义唯一最终完工工序，使全部前置汇合后再产出")
            for op in cmd.operations:
                for resource_id in op.resources:
                    resource = self.get("resources", cmd.dataset_id, resource_id, session)
                    expected = "machine" if cmd.stage == "production" else "station"
                    if resource["site_id"] != cmd.site_id or resource["kind"] != expected:
                        raise FoundationError("RESOURCE_CAPABILITY", "工序资源类型或地点不匹配")
                    if op.id not in resource["capabilities"]:
                        raise FoundationError("RESOURCE_CAPABILITY", "资源未声明该工序能力")
                    if not resource.get("working_windows"):
                        raise FoundationError("RESOURCE_CALENDAR", "工序资源必须维护明确可用日历")
            return self.insert("routings", cmd.model_dump(exclude={"request_id", "reason"}), cmd.dataset_id, now, actor, session, "rt")
        return self.f._execute(cmd, actor, "routing.created", mutation)

    def create_bom(self, cmd, actor, object_id=None):
        def mutation(session, now):
            self.quantity(cmd.dataset_id, cmd.product_id, 1, self.get("materials", cmd.dataset_id, cmd.product_id, session)["uom"], session)
            routing = self.get("routings", cmd.dataset_id, cmd.assembly_routing_id, session)
            if routing["material_id"] != cmd.product_id or routing["site_id"] != cmd.assembly_site_id or routing["stage"] != "assembly":
                raise FoundationError("BOM_ROUTING", "成品、组装地点与工艺不一致")
            ops = {op["id"] for op in routing["operations"]}
            for line in cmd.lines:
                self.quantity(cmd.dataset_id, line.material_id, line.per_unit, line.uom, session)
                if line.consume_operation_id not in ops:
                    raise FoundationError("BOM_OPERATION", "BOM消耗工序不在组装工艺中")
                for source in line.sources:
                    self.quantity(cmd.dataset_id, line.material_id, source.per_unit, line.uom, session)
                    site = self.get("sites", cmd.dataset_id, source.site_id, session)
                    if source.kind == "make":
                        route = self.get("routings", cmd.dataset_id, source.routing_id, session)
                        if route["stage"] != "production" or route["material_id"] != line.material_id or route["site_id"] != source.site_id:
                            raise FoundationError("BOM_SOURCE", "自制来源物料、工厂与生产工艺不一致")
                    elif site["kind"] != "supplier":
                        raise FoundationError("BOM_SUPPLIER", "外购来源必须是供应商地点")
                    if source.transport_template:
                        vehicle = self.get("resources", cmd.dataset_id, source.transport_template.vehicle_id, session)
                        if vehicle["kind"] != "vehicle" or vehicle["site_id"] != source.site_id:
                            raise FoundationError("BOM_TRANSPORT", "运输模板车辆地点与来源不一致")
            body = cmd.model_dump(exclude={"request_id", "reason", "expected_revision"})
            if object_id:
                old = self.get('boms', cmd.dataset_id, object_id, session)
                if old['revision'] != cmd.expected_revision:
                    raise FoundationError('REVISION_CONFLICT', 'BOM已修改，请重新读取', 409)
                self.db.df_master_revisions.insert_one({**old, '_id': object_id + ':' + str(old['revision']), 'object_id': object_id}, session=session)
                self.db.df_boms.update_one({'_id': object_id, 'revision': old['revision']}, {'$set': bson_value({**body, 'updated_at': now}), '$inc': {'revision': 1}}, session=session)
                return {'_id': object_id, 'revision': old['revision'] + 1}
            return self.insert("boms", body, cmd.dataset_id, now, actor, session, "bom")
        return self.f._execute(cmd, actor, "bom.updated" if object_id else "bom.created", mutation)

    def create_order(self, cmd, actor):
        def mutation(session, now):
            self.get("datasets", cmd.dataset_id, cmd.dataset_id, session)
            chain_id, order_id = uid("ch"), uid("so")
            line_ids = []
            for line in cmd.lines:
                source_ref = None
                if line.legacy_item_id:
                    if not line.legacy_mapping_confirmed:
                        raise FoundationError("ORDER_MAPPING", "原订单产品与BOM/客户的关系需明确确认")
                    from bson import ObjectId
                    try:
                        legacy = self.db.legacy_supply_order_items.find_one({"_id": ObjectId(line.legacy_item_id)}, session=session)
                    except Exception as exc:
                        raise FoundationError("ORDER_SOURCE", "原订单明细标识无效") from exc
                    if not legacy or dec(legacy["quantity"]) != line.quantity:
                        raise FoundationError("ORDER_QUANTITY", "原订单明细不存在或需求数量不一致")
                    source_ref = {"module": "scheduletool", "order_id": str(legacy["order_id"]), "item_id": str(legacy["_id"]),
                                  "product_id": str(legacy["product_id"]), "source_hash": digest(legacy), "mapping": "user_confirmed"}
                material = self.quantity(cmd.dataset_id, line.product_id, line.quantity, line.uom, session)
                bom = self.get("boms", cmd.dataset_id, line.bom_id, session)
                if material["kind"] != "finished" or bom["product_id"] != line.product_id:
                    raise FoundationError("ORDER_PRODUCT", "订单成品与BOM不匹配")
                site = self.get("sites", cmd.dataset_id, line.destination_site_id, session)
                if site["kind"] != "customer":
                    raise FoundationError("ORDER_CUSTOMER", "收货地点必须为客户地点")
                doc = self.insert("order_lines", {**line.model_dump(), "order_id": order_id, "chain_id": chain_id,
                    "status": "confirmed", "source_ref": source_ref, 'bom_snapshot': bom,
                    'routing_snapshot': self.get('routings', cmd.dataset_id, bom['assembly_routing_id'], session)}, cmd.dataset_id, now, actor, session, "sol")
                line_ids.append(doc["_id"])
            self.insert("orders", {"_id": order_id, "code": cmd.code, "name": cmd.name,
                "chain_id": chain_id, "status": "confirmed", "line_ids": line_ids}, cmd.dataset_id, now, actor, session, "so")
            return self.insert("chains", {"_id": chain_id, "order_id": order_id, "name": cmd.name,
                "order_line_ids": line_ids, "start_at": cmd.start_at, "days": cmd.days, "status": "draft",
                "published": {}, "delivery_config": None}, cmd.dataset_id, now, actor, session, "ch")
        return self.f._execute(cmd, actor, "order.created", mutation)

    def expand(self, cmd, actor):
        def mutation(session, now):
            chain = self.require_chain(cmd, session)
            if chain["status"] != "draft":
                raise FoundationError("ALREADY_EXPANDED", "需求已下发；不可重复创建自制/采购需求", 409)
            dataset = cmd.dataset_id
            groups = {}
            for item_id in chain["order_line_ids"]:
                item = self.get("order_lines", dataset, item_id, session)
                groups.setdefault((item["bom_id"], item["product_id"], item["uom"]), []).append(item)
            for group_lines in groups.values():
                line = group_lines[0]
                line_id = line["_id"]
                bom = line.get('bom_snapshot') or self.get("boms", dataset, line["bom_id"], session)
                routing = line.get('routing_snapshot') or self.get("routings", dataset, bom["assembly_routing_id"], session)
                quantity = sum(dec(item["quantity"]) for item in group_lines)
                # 上限与组装页可编辑批量对齐；超大订单请在供应链侧拆批
                if quantity != quantity.to_integral_value() or quantity < 1 or quantity > 1000:
                    raise FoundationError("ASSEMBLY_BATCH", "当前组装批次须为1至1000台；请明确拆批")
                batch = self.insert("assembly_batches", {"chain_id": chain["_id"], "order_line_id": line_id, "order_line_ids": [item["_id"] for item in group_lines],
                    "product_id": line["product_id"], "quantity": quantity, "uom": line["uom"],
                    "site_id": bom["assembly_site_id"], "bom_snapshot": bom, "routing_snapshot": routing,
                    "unit_ids": [uid("unit") for _ in range(int(quantity))], "status": "planned"}, dataset, now, actor, session, "ab")
                for bom_line in bom["lines"]:
                    for source in bom_line["sources"]:
                        qty = quantity * dec(source["per_unit"])
                        material = self.quantity(dataset, bom_line["material_id"], qty, bom_line["uom"], session)
                        collection = "work_orders" if source["kind"] == "make" else "purchase_orders"
                        body = {"chain_id": chain["_id"], "batch_id": batch["_id"], "order_line_id": line_id,
                            "bom_line_id": bom_line["id"], "material_id": material["_id"], "name": material["name"],
                            "quantity": qty, "uom": bom_line["uom"], "site_id": source["site_id"],
                            "destination_site_id": bom["assembly_site_id"], "status": "planned", "transport": None}
                        if source["kind"] == "make":
                            body["routing_snapshot"] = self.get("routings", dataset, source["routing_id"], session)
                        template = source.get("transport_template")
                        if template:
                            body["transport"] = {k: copy.deepcopy(v) for k, v in template.items() if k not in {"ready_offset_seconds", "load_units_per_uom", 'ship_offset_seconds'}}
                            body["transport"]["ready_at"] = chain["start_at"] + timedelta(seconds=float(template.get("ready_offset_seconds", 0)))
                            if template.get('ship_offset_seconds') is not None:
                                body['transport']['ship_at'] = chain['start_at'] + timedelta(seconds=template['ship_offset_seconds'])
                            body["transport"]["load_units"] = qty * dec(template.get("load_units_per_uom", 1))
                        lot_size=body.get('routing_snapshot',{}).get('production_lot_size')
                        chunks=[qty]
                        if lot_size and material['discrete']:
                            # Bound the number of lots for very large per-product BOM quantities.
                            size=max(int(lot_size),int((qty/40).to_integral_value(rounding='ROUND_CEILING')))
                            chunks=[min(Decimal(size),qty-start) for start in range(0,int(qty),size)]
                        for index,chunk in enumerate(chunks):
                            lot=copy.deepcopy(body);lot['quantity']=chunk
                            if len(chunks)>1:
                                lot.update(name=body['name']+f' · 生产批{index+1}/{len(chunks)}',lot_index=index+1,lot_count=len(chunks))
                            if lot['transport']:lot['transport']['load_units']=chunk*dec(template.get('load_units_per_uom',1))
                            supply = self.insert(collection, lot, dataset, now, actor, session, "wo" if source["kind"] == "make" else "po")
                            self.insert("flow_links", {"chain_id": chain["_id"], "relation": "supply_to_assembly",
                                "from_type": collection, "from_id": supply["_id"], "to_type": "assembly_batches", "to_id": batch["_id"],
                                "bom_line_id": bom_line["id"], "material_id": material["_id"], "quantity": chunk, "uom": bom_line["uom"]}, dataset, now, actor, session, "fl")
                for line in group_lines:
                    line_id = line["_id"]
                    demand = self.insert("delivery_demands", {"chain_id": chain["_id"], "batch_id": batch["_id"], "order_line_id": line_id,
                        "material_id": line["product_id"], "quantity": dec(line["quantity"]), "uom": line["uom"],
                        "site_id": bom["assembly_site_id"], "destination_site_id": line["destination_site_id"],
                        "window_start": line["window_start"], "window_end": line["window_end"], "window_hard": line["window_hard"],
                        "due_at": line["due_at"], "service_seconds": line["service_seconds"], "status": "planned"}, dataset, now, actor, session, "dd")
                    for relation, from_type, from_id, to_type, to_id in [
                        ("assembly_to_delivery", "assembly_batches", batch["_id"], "delivery_demands", demand["_id"]),
                        ("delivery_to_order", "delivery_demands", demand["_id"], "order_lines", line_id)]:
                        self.insert("flow_links", {"chain_id": chain["_id"], "relation": relation, "from_type": from_type,
                            "from_id": from_id, "to_type": to_type, "to_id": to_id, "material_id": line["product_id"],
                            "quantity": dec(line["quantity"]), "uom": line["uom"]}, dataset, now, actor, session, "fl")
                    self.insert("flow_links", {"chain_id": chain["_id"], "relation": "order_to_assembly",
                        "from_type": "order_lines", "from_id": line_id, "to_type": "assembly_batches", "to_id": batch["_id"],
                        "material_id": line["product_id"], "quantity": dec(line["quantity"]), "uom": line["uom"]}, dataset, now, actor, session, "fl")
            return self.touch(chain, session, now, status="expanded")
        return self.f._execute(cmd, actor, "demands.expanded", mutation)

    def snapshot(self, dataset, chain_id, session=None):
        chain = self.get("chains", dataset, chain_id, session)
        result = {"chain": chain}
        for collection in ("work_orders", "purchase_orders", "assembly_batches", "delivery_demands", "flow_links"):
            result[collection] = list(self.db["df_" + collection].find({"dataset_id": dataset, "chain_id": chain_id}, session=session).sort("_id", 1))
        result["resources"] = list(self.db.df_resources.find({"dataset_id": dataset}, session=session).sort("_id", 1))
        result["materials"] = list(self.db.df_materials.find({"dataset_id": dataset}, session=session).sort("_id", 1))
        result["sites"] = list(self.db.df_sites.find({"dataset_id": dataset}, session=session).sort("_id", 1))
        if any(w['routing_snapshot'].get('raw_materials') for w in result['work_orders']):
            from metaforge.services.product_bom import production_stock
            result['production_stock']=production_stock(self.f,dataset,chain_id,session)
        result["source_hash"] = digest({k: v for k, v in result.items() if k != "chain"} | {
            "start_at": chain["start_at"], "days": chain["days"], "published": chain["published"], "delivery_config": chain["delivery_config"]})
        return result

    def stage_hash(self, snapshot, module):
        chain = snapshot["chain"]
        base = {"start_at": chain["start_at"], "days": chain["days"], "resources": snapshot["resources"], "materials": snapshot["materials"], "sites": snapshot["sites"]}
        if module == "production":
            if 'production_stock' in snapshot:base['production_stock']=snapshot['production_stock']
            base["work_orders"] = [{**{k: v for k, v in w.items() if k not in {"transport", "revision", "updated_at"}},
                "release_at": (w.get("transport") or {}).get("ready_at")} for w in snapshot["work_orders"]]
        else:
            base.update(work_orders=snapshot["work_orders"], purchase_orders=snapshot["purchase_orders"], assembly_batches=snapshot["assembly_batches"],
                        upstream={k: v for k, v in chain["published"].items() if k == "production" or (module == "delivery" and k == "assembly")})
        if module == "delivery":
            base.update(delivery_demands=snapshot["delivery_demands"], delivery_config=chain["delivery_config"])
        return digest(base)

    def update_supply(self, cmd, actor):
        def mutation(session, now):
            chain = self.require_chain(cmd, session)
            collection = "work_orders" if cmd.supply_id.startswith("wo_") else "purchase_orders"
            supply = self.get(collection, cmd.dataset_id, cmd.supply_id, session)
            if supply["chain_id"] != chain["_id"]:
                raise FoundationError("SUPPLY_CHAIN", "供给不属于当前业务链")
            vehicle = self.get("resources", cmd.dataset_id, cmd.vehicle_id, session)
            if vehicle["kind"] != "vehicle" or vehicle["site_id"] != supply["site_id"] or not vehicle.get("working_windows"):
                raise FoundationError("TRANSPORT_RESOURCE", "入厂车辆须位于发出地点且有明确日历")
            load = cmd.load_units if cmd.load_units is not None else dec(supply["quantity"])
            if dec(vehicle["capacity"]) < load or (cmd.load_units is None and vehicle["capacity_uom"] != supply["uom"]):
                raise FoundationError("TRANSPORT_CAPACITY", "供给超过车辆容量或载量单位不匹配；请明确拆批")
            transport = cmd.model_dump(exclude={"request_id", "reason", "dataset_id", "chain_id", "expected_revision", "supply_id"})
            transport["load_units"] = load
            self.db["df_" + collection].update_one({"_id": supply["_id"]}, {"$set": bson_value({"transport": transport, "updated_at": now}), "$inc": {"revision": 1}}, session=session)
            published = {k: v for k, v in chain["published"].items() if k == "production"}
            if collection == "work_orders":
                published = {}  # The release time is part of the production input.
            return self.touch(chain, session, now, published=published, latest_baseline_id=None)
        return self.f._execute(cmd, actor, "supply.updated", mutation)

    def configure_delivery(self, cmd, actor):
        def mutation(session, now):
            chain = self.require_chain(cmd, session)
            site = self.get("sites", cmd.dataset_id, cmd.warehouse_site_id, session)
            batches = list(self.db.df_assembly_batches.find({"dataset_id": cmd.dataset_id, "chain_id": chain["_id"]}, session=session))
            if not batches or any(b["site_id"] != site["_id"] for b in batches):
                raise FoundationError("WAREHOUSE_TRANSFER", "本轮配送从组装厂成品库出库；其他仓库须先建立实际转运关系")
            for vehicle_id in cmd.vehicle_ids:
                vehicle = self.get("resources", cmd.dataset_id, vehicle_id, session)
                if vehicle["kind"] != "vehicle" or vehicle["site_id"] != site["_id"] or not vehicle.get("working_windows"):
                    raise FoundationError("DELIVERY_VEHICLE", "配送车辆地点或日历不匹配")
            body = cmd.model_dump(exclude={"request_id", "reason", "dataset_id", "chain_id", "expected_revision"})
            published = {k: v for k, v in chain["published"].items() if k != "delivery"}
            return self.touch(chain, session, now, delivery_config=body, published=published, latest_baseline_id=None)
        return self.f._execute(cmd, actor, "delivery.configured", mutation)

    def detail(self, dataset, chain_id):
        snapshot = self.snapshot(dataset, chain_id)
        revisions = list(self.db.df_plan_revisions.find({"dataset_id": dataset, "chain_id": chain_id}, {"plan": 0}).sort("created_at", -1))
        for revision in revisions:
            self.revision_status(revision, snapshot)
        gaps = []
        if snapshot["chain"]["status"] == "draft":
            gaps.append({"code": "DEMANDS", "message": "订单待下发需求"})
        for supply in snapshot["work_orders"] + snapshot["purchase_orders"]:
            if not supply.get("transport"):
                gaps.append({"code": "SUPPLY_TRANSPORT", "object_id": supply["_id"], "message": supply["name"] + "待确认备货/释放及入厂运输"})
        for module in ("production", "assembly", "delivery"):
            if module not in snapshot["chain"]["published"]:
                gaps.append({"code": "PLAN_MISSING", "module": module, "message": {"production": "生产", "assembly": "组装", "delivery": "配送"}[module] + "计划尚未发布或来源已变更"})
            elif any(r['module']==module and r['active'] and r['stale'] for r in revisions):
                gaps.append({'code':'PLAN_STALE', 'module':module, 'message':{'production':'生产','assembly':'组装','delivery':'配送'}[module]+'来源或资源已变化，请重新确认并发布'})
        baseline_stale = False
        if snapshot['chain'].get('latest_baseline_id'):
            baseline = self.get('baselines', dataset, snapshot['chain']['latest_baseline_id'])
            baseline_stale = baseline['source_hash'] != snapshot['source_hash'] or any(r['active'] and r['stale'] for r in revisions)
        return json_value({**snapshot, "plan_revisions": revisions, "gaps": gaps, 'baseline_stale':baseline_stale})

    def revision_status(self, revision, snapshot=None):
        snapshot = snapshot or self.snapshot(revision['dataset_id'], revision['chain_id'])
        revision['stale'] = (revision.get('basis_hash') != self.stage_hash(snapshot, revision['module'])
                             or self.native_source_changed(revision.get('native_source')))
        revision['active'] = snapshot['chain']['published'].get(revision['module']) == revision['_id']
        return revision

    def native_source_changed(self, source, session=None):
        if not source:
            return False
        from bson import ObjectId
        doc = self.db.work_orders.find_one({'_id':ObjectId(source['plan_id'])}, session=session)
        return doc is None or digest(doc) != source['source_hash']

    def revision_plan(self, dataset, revision_id, session=None):
        row = self.get("plan_revisions", dataset, revision_id, session)
        if row["status"] != "published":
            raise FoundationError("PLAN_NOT_PUBLISHED", "来源版本尚未发布")
        from .artifacts import ArtifactStore
        path = ArtifactStore(self.f.artifact_root).verify(row["artifact"]["sha256"])
        plan = json.loads(path.read_text(encoding="utf-8"))
        if digest(plan) != row["output_hash"]:
            raise FoundationError("SOURCE_TAMPERED", "结果版本摘要不一致")
        return plan

    def calculate(self, cmd, actor):
        previous = self.f.replay(cmd, actor, "plan.calculated")
        if previous is not None:
            return previous
        from . import compiler
        from .artifacts import ArtifactStore
        from io import BytesIO
        self.f._check_writable(cmd.dataset_id)
        snapshot = self.snapshot(cmd.dataset_id, cmd.chain_id)
        if snapshot["chain"]["revision"] != cmd.expected_revision:
            raise FoundationError("REVISION_CONFLICT", "业务链已变化，请刷新", 409)
        if snapshot["chain"]["status"] == "draft":
            raise FoundationError("DEMANDS_MISSING", "请先确认下发订单需求")
        published = snapshot["chain"]["published"]
        for module, key in published.items():
            if ['production', 'assembly', 'delivery'].index(module) < ['production', 'assembly', 'delivery'].index(cmd.module):
                if self.revision_status(self.get('plan_revisions', cmd.dataset_id, key), snapshot)['stale']:
                    raise FoundationError('SOURCE_CHANGED', '上游来源或资源已变更，请先重新确认并发布', 409)
        frozen = []
        if cmd.module == "production":
            if cmd.algorithm not in {"ts", "spt", "edd", "original", "saved_production"}:
                raise FoundationError("ALGORITHM", "生产请选择TS或明确派工策略")
            raw = compiler.production(snapshot)
            policy = "original" if cmd.algorithm == "saved_production" else cmd.algorithm
            algorithm_name = {"ts": "TS序列内核+约束派工", "spt": "SPT约束派工", "edd": "EDD约束派工", "original": "原工序约束派工"}[policy]
            if cmd.algorithm == "saved_production":
                self.bind_production(cmd, snapshot, raw)
                frozen = raw["schedule"][:]
                algorithm_name = "原生产模块已保存结果+身份映射校验"
        elif cmd.module == "assembly":
            if snapshot["work_orders"] and not published.get("production"):
                raise FoundationError("UPSTREAM_MISSING", "请先发布本批生产结果")
            source = self.revision_plan(cmd.dataset_id, published["production"]) if snapshot["work_orders"] else None
            raw = compiler.assembly(snapshot, source)
            frozen = (source or {}).get("schedule", [])
            policy = "original"
            algorithm_name = "已确认工艺与齐套约束排程（非QMIX）"
            if cmd.algorithm == "qmix":
                self.bind_qmix(cmd, snapshot, raw)
                algorithm_name = "QMIX历史结果+全链独立校验"
            elif cmd.algorithm not in {"original", "spt", "ts", "edd"}:
                raise FoundationError("ALGORITHM", "请选择兼容QMIX结果或工艺约束排程")
        else:
            if not published.get("assembly"):
                raise FoundationError("UPSTREAM_MISSING", "请先发布组装结果")
            source = self.revision_plan(cmd.dataset_id, published["assembly"])
            raw = compiler.delivery(snapshot, source)
            frozen = source["schedule"]
            policy = "original"
            algorithm_name = "客户窗口优先与载量约束路线（非CCDR-PSO）"
            if cmd.algorithm == "saved_delivery":
                self.bind_delivery(cmd, snapshot, raw)
                algorithm_name = "CCDR-PSO+MO-ALNS历史路线+全链独立校验"
            elif cmd.algorithm not in {"original", "edd", "ts"}:
                raise FoundationError("ALGORITHM", "请选择窗口路线或已保存原物流结果")
        plan, report = compiler.solve(raw, snapshot, policy, frozen)
        if cmd.module == "assembly" and cmd.algorithm == "qmix":
            bound = raw.get("native_bound_slots", [])
            actual = {r["task_id"]: r for r in plan["schedule"]}
            if any(any(actual[r["task_id"]][k] != r[k] for k in ("start_at", "end_at", "resource_id")) for r in bound):
                raise FoundationError("QMIX_TIME_CONFLICT", "原QMIX任务与齐套/运输冲突，未静默修改原结果；请重算或选择工艺排程")
        plan.pop("native_bound_slots", None)
        raw_bytes = json.dumps(plan, ensure_ascii=False, allow_nan=False).encode()
        if len(raw_bytes) > 8 * 1024 * 1024:
            raise FoundationError("PLAN_TOO_LARGE", "执行计划超过本轮可验证规模")
        artifact = ArtifactStore(self.f.artifact_root).put(BytesIO(raw_bytes))
        stored_report = compact_validation(ArtifactStore(self.f.artifact_root),report)
        revision_id = uid("pr")
        def mutation(session, now):
            chain = self.require_chain(cmd, session)
            if self.snapshot(cmd.dataset_id, cmd.chain_id, session)["source_hash"] != snapshot["source_hash"]:
                raise FoundationError("SOURCE_CHANGED", "计算期间上游或资源变化，请重新计算", 409)
            if self.native_source_changed(plan.get('native_source'), session):
                raise FoundationError('SOURCE_CHANGED', '计算期间原生产保存结果已变化，请重新读取', 409)
            logical_id = chain["_id"] + ":" + cmd.module
            counter = self.db.df_plans.find_one_and_update({"_id": logical_id, "dataset_id": cmd.dataset_id},
                {"$inc": {"next_revision": 1}, "$setOnInsert": {"module": cmd.module, "chain_id": chain["_id"]}},
                upsert=True, return_document=True, session=session)
            revision = self.insert("plan_revisions", {"_id": revision_id, "chain_id": chain["_id"], "plan_id": logical_id,
                "revision_no": counter["next_revision"], "module": cmd.module, "status": "validated", "result_kind": "schedule",
                "algorithm": algorithm_name, "algorithm_id": cmd.algorithm, "source_hash": snapshot["source_hash"],
                "basis_hash": self.stage_hash(snapshot, cmd.module),
                "upstream_versions": copy.deepcopy(published), "output_hash": digest(plan), "artifact": artifact,
                "task_count": len(plan["tasks"]), "validation": stored_report, "source_mapping": cmd.source_mapping,
                "history_id": cmd.history_id}, cmd.dataset_id, now, actor, session, "pr")
            if plan.get('native_source'):
                self.db.df_plan_revisions.update_one({'_id':revision_id}, {'$set':{'native_source':plan['native_source']}}, session=session)
            rows = {r["task_id"]: r for r in plan["schedule"]}
            self.db.df_plan_tasks.insert_many([bson_value({"_id": uid("pt"), "dataset_id": cmd.dataset_id,
                "revision_id": revision_id, "task_id": task["id"], "task": task, "slot": rows[task["id"]]}) for task in plan["tasks"]], session=session)
            return {"_id": revision["_id"], "revision_id": revision["_id"], "chain_id": chain["_id"], "chain_revision": chain["revision"],
                    "task_count": revision["task_count"], "algorithm": algorithm_name, "validation_passed": True}
        return self.f._execute(cmd, actor, "plan.calculated", mutation)

    def publish(self, cmd, actor):
        def mutation(session, now):
            chain = self.require_chain(cmd, session)
            revision = self.get("plan_revisions", cmd.dataset_id, cmd.revision_id, session)
            if revision["chain_id"] != chain["_id"] or revision["status"] not in {"validated", "published"}:
                raise FoundationError("PLAN_SOURCE", "该结果不属于当前业务链或不可发布")
            current_snapshot = self.snapshot(cmd.dataset_id, chain["_id"], session)
            if (revision["basis_hash"] != self.stage_hash(current_snapshot, revision["module"])
                    or self.native_source_changed(revision.get('native_source'), session)):
                raise FoundationError("SOURCE_CHANGED", "计算后来源已变化，请重新计算", 409)
            module = revision["module"]
            order = ["production", "assembly", "delivery"]
            published = {k: v for k, v in chain["published"].items() if order.index(k) < order.index(module)}
            published[module] = revision["_id"]
            self.db.df_plan_revisions.update_one({"_id": revision["_id"]}, {"$set": {"status": "published", "published_at": now}}, session=session)
            self.db.df_plans.update_one({"_id": revision["plan_id"]}, {"$set": {"published_revision_id": revision["_id"]}}, session=session)
            return self.touch(chain, session, now, published=published, latest_baseline_id=None)
        return self.f._execute(cmd, actor, "plan.published", mutation)

    def baseline_preview(self, dataset, chain_id):
        from .compiler import solve
        from .artifacts import ArtifactStore
        snapshot = self.snapshot(dataset, chain_id)
        published = snapshot["chain"]["published"]
        if not published.get("delivery"):
            raise FoundationError("CHAIN_INCOMPLETE", "生产/供给、组装和配送必须完整衔接并发布")
        plan = self.revision_plan(dataset, published["delivery"])
        delivery_revision = self.get("plan_revisions", dataset, published["delivery"])
        expected_upstream = {k: v for k, v in published.items() if k != "delivery"}
        if delivery_revision["upstream_versions"] != expected_upstream:
            raise FoundationError("UPSTREAM_CHANGED", "配送结果引用的上游版本不一致")
        for module, key in published.items():
            revision = self.get("plan_revisions", dataset, key)
            if (revision["basis_hash"] != self.stage_hash(snapshot, module)
                    or self.native_source_changed(revision.get('native_source'))):
                raise FoundationError("SOURCE_CHANGED", module + "来源、工艺或资源已变化，请重新发布", 409)
        _, report = solve(plan, snapshot, "original", plan["schedule"])
        key = uid("preview")
        now = datetime.now(timezone.utc)
        self.db.df_baseline_previews.insert_one({"_id": key, "dataset_id": dataset, "chain_id": chain_id,
            "source_hash": snapshot["source_hash"], "published": published, "revision": snapshot["chain"]["revision"],
            "expires_at": now + timedelta(minutes=5), "validation": compact_validation(ArtifactStore(self.f.artifact_root),report)})
        return {"preview_id": key, "can_activate": True, "validation": report, "plan": plan,
                "chain_revision": snapshot["chain"]["revision"], "source_hash": snapshot["source_hash"]}

    def create_baseline(self, cmd, actor):
        def mutation(session, now):
            chain = self.require_chain(cmd, session)
            preview = self.get("baseline_previews", cmd.dataset_id, cmd.preview_id, session)
            if preview["chain_id"] != chain["_id"] or preview["expires_at"] <= now or preview["revision"] != chain["revision"]:
                raise FoundationError("PREVIEW_EXPIRED", "预览已过期或业务链已变化", 409)
            snapshot = self.snapshot(cmd.dataset_id, chain["_id"], session)
            if snapshot["source_hash"] != preview["source_hash"]:
                raise FoundationError("SOURCE_CHANGED", "预览后来源发生变化", 409)
            for key in preview['published'].values():
                revision = self.get('plan_revisions', cmd.dataset_id, key, session)
                if self.native_source_changed(revision.get('native_source'), session):
                    raise FoundationError('SOURCE_CHANGED', '预览后原生产保存结果已变化', 409)
            baseline = self.insert("baselines", {"chain_id": chain["_id"], "name": chain["name"],
                "published": preview["published"], "source_hash": preview["source_hash"], "validation": preview["validation"],
                "flow_links": snapshot["flow_links"], "snapshot": snapshot, "mode": "simulation"}, cmd.dataset_id, now, actor, session, "bl")
            self.touch(chain, session, now, latest_baseline_id=baseline["_id"])
            return {"_id": baseline["_id"], "baseline_id": baseline["_id"], "chain_id": chain["_id"], "revision": chain["revision"] + 1}
        return self.f._execute(cmd, actor, "baseline.created", mutation)

    def bind_qmix(self, cmd, snapshot, plan):
        from metaforge.operations.history import assembly_result
        from metaforge.operations.chain_sources import mapped_assembly_rows
        if not cmd.history_id or not cmd.mapping_confirmed:
            raise FoundationError("QMIX_SOURCE", "请选择已保存QMIX结果及轮次")
        result = assembly_result(cmd.history_id, cmd.episode)
        if result.get("mode") != "saved_qmix":
            raise FoundationError("QMIX_SOURCE", "所选来源不是QMIX评估结果")
        batches = snapshot["assembly_batches"]
        if len(batches) != 1 or len(batches[0]["unit_ids"]) != result["units"]:
            raise FoundationError("QMIX_BATCH", "QMIX结果批量与组装批次不一致")
        rows = mapped_assembly_rows(result["rows"], result["units"])
        batch = batches[0]
        operations = {op.get("native_process_id"): op for op in batch["routing_snapshot"]["operations"]}
        if set(operations) != {row["process"] for row in rows}:
            raise FoundationError("QMIX_PROCESS", "组装工艺缺少明确原工序ID对应关系")
        bound = []
        for row in rows:
            resource = cmd.source_mapping.get(str(row["workstation"]))
            op = operations[row["process"]]
            if resource not in op["resources"]:
                raise FoundationError("QMIX_RESOURCE", "QMIX原工位尚未明确对应本批可用工位")
            tid = f'{batch["_id"]}:{batch["unit_ids"][row["unit"]]}:{op["id"]}'
            task = next(t for t in plan["tasks"] if t["id"] == tid)
            alt = next(a for a in task["alternatives"] if a["resource_id"] == resource)
            duration = alt.get("unit_seconds", alt.get("duration_seconds")) + alt.get("setup_seconds", 0)
            if abs(duration - row["duration"] * 60) > 1e-5:
                raise FoundationError("QMIX_DURATION", "QMIX工时与本批工艺不一致，不能只替换标签")
            start = plan["start_at"] + row["offset"] * 60
            bound.append({"task_id": tid, "resource_id": resource, "start_at": start, "end_at": start + duration})
        plan["schedule"] += bound
        plan["native_bound_slots"] = bound

    def bind_production(self, cmd, snapshot, plan):
        from bson import ObjectId
        from metaforge.operations.sources import production_plan
        if not cmd.history_id or not cmd.mapping_confirmed:
            raise FoundationError("PRODUCTION_MAPPING", "请选择原生产计划，并确认工单产出与本批物料对应")
        try:
            doc = self.f.db.work_orders.find_one({"_id": ObjectId(cmd.history_id)})
        except Exception as exc:
            raise FoundationError("PRODUCTION_SOURCE", "生产来源标识无效") from exc
        if not doc:
            raise FoundationError("PRODUCTION_SOURCE", "生产来源不存在")
        # Explicit mapping is mandatory; names and list positions are never
        # used to decide which business work order a native job supplies.
        solver = cmd.solver_params.get("solver_id")
        native = production_plan(doc, list(self.db.machines_layout.find()), [], plan["start_at"], solver=solver, time_unit=cmd.time_unit)
        source_slots = {r["task_id"]: r for r in native["schedule"]}
        target_tasks = {t["id"]: t for t in plan["tasks"]}
        bound, covered = [], set()
        resource_codes = {r["code"]: r["_id"] for r in snapshot["resources"]}
        for source_order in native["orders"]:
            ji = source_order["source_ref"]["job_index"]
            target_id = cmd.source_mapping.get("job:" + str(ji))
            if not target_id:
                continue
            if target_id in covered:
                raise FoundationError("PRODUCTION_MAPPING", "两个来源工单不能重复映射同一自制需求")
            target = next((w for w in snapshot["work_orders"] if w["_id"] == target_id), None)
            if not target:
                raise FoundationError("PRODUCTION_MAPPING", "映射工单不属于当前业务链")
            declared = source_order.get("business_source", {})
            material = next(m for m in snapshot["materials"] if m["_id"] == target["material_id"])
            for field, expected in (("output_material_id", material["code"]), ("spec", material["spec"]), ("uom", material["uom"])):
                if declared.get(field) and declared[field] != expected:
                    raise FoundationError("PRODUCTION_MATERIAL", "来源物料身份与确认映射矛盾")
            if doc["jobs"][ji].get("quantity") is not None and dec(doc["jobs"][ji]["quantity"]) != dec(target["quantity"]):
                raise FoundationError("PRODUCTION_QUANTITY", "原工单批量与需求不同")
            source_tasks = sorted((t for t in native["tasks"] if t["order_id"] == source_order["id"]), key=lambda t: t["source_ref"]["operation_index"])
            operations = target["routing_snapshot"]["operations"]
            if len(source_tasks) != len(operations):
                raise FoundationError("PRODUCTION_PROCESS", "来源工序数量与本批工艺不同")
            for source_task, operation in zip(source_tasks, operations):
                tid = target_id + ":" + operation["id"]
                target_task = target_tasks[tid]
                source_slot = source_slots[source_task["id"]]
                raw_resource = source_slot["resource_id"]
                resource_id = cmd.source_mapping.get("resource:" + raw_resource.split(":")[-1]) or resource_codes.get(raw_resource)
                alternative = next((a for a in target_task["alternatives"] if a["resource_id"] == resource_id), None)
                if not alternative:
                    raise FoundationError("PRODUCTION_RESOURCE", "来源机器未映射到本工序实际可用设备")
                expected = alternative.get("setup_seconds", 0) + (alternative["unit_seconds"] * target_task["quantity"] if target_task["duration_mode"] == "per_unit" else alternative["duration_seconds"])
                if abs(source_slot["end_at"] - source_slot["start_at"] - expected) > 1e-5:
                    raise FoundationError("PRODUCTION_DURATION", "来源工时与本批工艺不一致，请先维护确认工艺，不缩放结果")
                bound.append({"task_id": tid, "resource_id": resource_id, "start_at": source_slot["start_at"], "end_at": source_slot["end_at"]})
            covered.add(target_id)
        if covered != {w["_id"] for w in snapshot["work_orders"]}:
            raise FoundationError("PRODUCTION_MAPPING", "原生产来源未完整覆盖本链自制需求")
        plan["schedule"] = bound
        plan["native_source"] = {"plan_id": cmd.history_id, "source_hash": digest(doc), "solver_id": solver}

    def bind_delivery(self, cmd, snapshot, plan):
        # Saved logistics import requires explicit per-customer identities and
        # is validated by the same conservation and execution validator.
        from metaforge.operations.history import read_record
        if not cmd.history_id or not cmd.mapping_confirmed or cmd.delivery_origin_at is None:
            raise FoundationError("DELIVERY_SOURCE", "请选择已保存物流结果")
        record = read_record("delivery", cmd.history_id)
        payload = record["payload"]
        route = payload.get("route")
        if route is None:
            from metaforge.operations.history import delivery_dataset
            from metaforge.operations.chain_sources import route_catalog, route_source
            directory = delivery_dataset(cmd.history_id)
            candidates = route_catalog(directory)
            selected = cmd.solver_params.get("route_id")
            if selected is None and len(candidates) == 1:
                selected = candidates[0]["id"]
            if not selected:
                raise FoundationError("DELIVERY_ROUTE", "该历史有多条路线，请明确选择本批复用的路线")
            route = route_source(selected, directory)
        if not route or not route.get("publication", {}).get("verified"):
            raise FoundationError("DELIVERY_SOURCE", "来源必须包含同次求解验证通过的完整路线快照")
        stops = [s for s in route["stops"] if s["node_type"] == "customer"]
        groups = plan["route_groups"]
        if len(groups) != 1 or len(stops) != len(groups[0]["delivery_tasks"]):
            raise FoundationError("DELIVERY_MAPPING", "当前所选历史路线与本批停靠需求数量不一致")
        tasks = {t["id"]: t for t in plan["tasks"]}
        ordered = []
        customer_map = {str(int(float(c["cust_id"]))): c for c in route["customers"]}
        resources = {r["_id"]: r for r in snapshot["resources"]}
        vehicle = resources[groups[0]["vehicle_options"][0]]
        native_capacity = route["publication"].get("effective_config", {}).get("VEHICLE_CAP")
        if native_capacity is None or abs(float(dec(vehicle["capacity"])) - float(native_capacity)) > 1e-7:
            raise FoundationError("DELIVERY_CAPACITY", "车辆容量与原物流求解配置不一致")
        for stop in sorted(stops, key=lambda s: int(s["stop_order"])):
            cid = str(int(float(stop["cust_id"])))
            demand_id = cmd.source_mapping.get(cid)
            tid = str(demand_id) + ":delivery"
            if tid not in groups[0]["delivery_tasks"] or float(customer_map[cid]["demand"]) != tasks[tid]["quantity"]:
                raise FoundationError("DELIVERY_MAPPING", "历史客户与配送明细身份或数量未可靠对应")
            demand = next(d for d in snapshot["delivery_demands"] if d["_id"] == demand_id)
            site = next(s for s in snapshot["sites"] if s["_id"] == demand["destination_site_id"])
            customer = customer_map[cid]
            if site.get("lon") is None or site.get("lat") is None or abs(float(site["lon"]) - float(customer["lon"])) > 1e-6 or abs(float(site["lat"]) - float(customer["lat"])) > 1e-6:
                raise FoundationError("DELIVERY_CUSTOMER", "所选客户地点坐标与原路线客户不一致，不按数量拼接")
            material = next(m for m in snapshot["materials"] if m["_id"] == demand["material_id"])
            for field, expected in (("product_id", material["code"]), ("spec", material["spec"]), ("uom", material["uom"])):
                if customer.get(field) and customer[field] != expected:
                    raise FoundationError("DELIVERY_PRODUCT", "原物流客户产品与本批成品不一致")
            origin = cmd.delivery_origin_at.timestamp()
            task = tasks[tid]
            task["window_start"] = max(task["window_start"], origin + float(customer["tw_start"]) * 60)
            task["window_end"] = min(task["window_end"], origin + float(customer["tw_end"]) * 60)
            if abs(task["service_seconds"] - float(customer["service"]) * 60) > 1e-7:
                raise FoundationError("DELIVERY_SERVICE", "订单服务工时与原物流求解不同，请核对参数后重算")
            ordered.append(tid)
        if len(set(ordered)) != len(ordered):
            raise FoundationError("DELIVERY_MAPPING", "历史客户重复关联配送需求")
        groups[0]["delivery_tasks"] = ordered
        plan["routes"][0]["stops"] = ordered
        dispatch = cmd.delivery_origin_at.timestamp() + float(route["route"]["start_time_min"]) * 60
        tasks[ordered[0]]["latest_start_at"] = dispatch
        tasks[ordered[0]]["release_at"] = dispatch
        tasks[groups[0]["loading_task"]]["latest_end_at"] = dispatch
        timeline = sorted(route["stops"], key=lambda s: int(s["stop_order"]))
        nodes = [groups[0]["depot"]] + [tasks[t]["to_node"] for t in ordered] + [groups[0]["end_depot"]]
        for index in range(1, len(timeline)):
            seconds = (float(timeline[index]["arrive_min"]) - float(timeline[index - 1]["finish_min"])) * 60
            if seconds <= 0:
                raise FoundationError("DELIVERY_ROAD", "历史路线缺少有效路段耗时")
            plan["travel_seconds"][nodes[index-1] + "|" + nodes[index]] = seconds

