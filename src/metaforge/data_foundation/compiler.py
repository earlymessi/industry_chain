"""Compile canonical business objects into the existing execution/validator contract."""
import copy
import math

from .errors import FoundationError
from .workflow import dec


def epoch(value):
    return value.timestamp()


def base_plan(snapshot):
    chain = snapshot["chain"]
    return {"id": chain["_id"], "name": chain["name"], "source": "data_foundation", "scope": "chain",
        "mode": "simulation", "dataset_id": chain["dataset_id"], "chain_id": chain["_id"],
        "start_at": epoch(chain["start_at"]), "orders": [], "resources": [], "tasks": [], "stock": [],
        "supplies": [], "travel_seconds": {}, "routes": [], "route_groups": [], "schedule": [], "source_manifest": []}


def resource_rows(plan, snapshot):
    names = {m['_id']: m['name'] for m in snapshot['materials']}
    for task in plan['tasks']:
        for line in task.get('inputs', []) + task.get('outputs', []):
            line['name'] = names.get(line['material_id'], line['material_id'])
    ids = {a["resource_id"] for task in plan["tasks"] for a in task["alternatives"]}
    resources = {r["_id"]: r for r in snapshot["resources"]}
    plan["resources"] = []
    for key in sorted(ids):
        resource = resources[key]
        if not resource["working_windows"]:
            raise FoundationError("CALENDAR_MISSING", resource["name"] + "缺少日历")
        plan["resources"].append({"id": key, "name": resource["name"],
            "kind": {"machine": "production", "station": "assembly"}.get(resource["kind"], resource["kind"]),
            "capacity": float(dec(resource["capacity"])), "capacity_uom": resource["capacity_uom"],
            "location": resource["site_id"], "physical_identity": resource["physical_identity"],
            "working_windows": [[epoch(a), epoch(b)] for a, b in resource["working_windows"]]})
    for task in plan["tasks"]:
        operation = task.get("source_ref", {}).get("operation_id")
        if operation:
            for alternative in task["alternatives"]:
                resource = resources[alternative["resource_id"]]
                if operation not in resource["capabilities"]:
                    raise FoundationError("RESOURCE_CAPABILITY", resource["name"] + "已不具备该工序能力，请维护工艺或恢复能力")


def routing_tasks(plan, source, routing, quantity, order_id, kind, release, unit_id=None):
    task_ids = {op["id"]: f'{source["_id"]}:{unit_id + ":" if unit_id else ""}{op["id"]}' for op in routing["operations"]}
    predecessors = {p for op in routing["operations"] for p in op["predecessors"]}
    terminal = next(op["id"] for op in routing["operations"] if op["id"] not in predecessors)
    tasks = []
    for op in routing["operations"]:
        field = "unit_seconds" if op["duration_mode"] == "per_unit" else "duration_seconds"
        task = {"id": task_ids[op["id"]], "name": source.get("name", source["_id"]) + " · " + op["name"],
            "kind": kind, "order_id": order_id, "quantity": float(quantity), "release_at": release,
            "duration_mode": op["duration_mode"], "resumable": False,
            "alternatives": [{"resource_id": r, field: op["seconds"], "setup_seconds": op["setup_seconds"]} for r in op["resources"]],
            "predecessors": [task_ids[p] for p in op["predecessors"]], "inputs": [], "outputs": [],
            "source_ref": {"module": kind, "business_id": source["_id"], "operation_id": op["id"], "unit_id": unit_id}}
        tasks.append(task)
    plan["tasks"].extend(tasks)
    return tasks, task_ids[terminal]


def production(snapshot):
    plan = base_plan(snapshot)
    plan['stock']=copy.deepcopy(snapshot.get('production_stock') or [])
    for order in snapshot["work_orders"]:
        release = max(plan["start_at"], epoch(order["transport"]["ready_at"])) if order.get("transport") else plan["start_at"]
        tasks, terminal = routing_tasks(plan, order, order["routing_snapshot"], dec(order["quantity"]), order["_id"], "production", release)
        for raw in order['routing_snapshot'].get('raw_materials',[]):
            tasks[0]['inputs'].append(dict(material_id=raw['material_id'],location=order['site_id'],quantity=float(dec(raw['per_unit'])*dec(order['quantity']))))
        next(t for t in tasks if t["id"] == terminal)["outputs"] = [{"material_id": order["material_id"],
            "location": order["site_id"], "quantity": float(dec(order["quantity"]))}]
        plan["orders"].append({"id": order["_id"], "name": order["name"], "quantity": float(dec(order["quantity"])),
            "priority": 10, "due_at": None, "fulfillment_stage": "production", "completion_task_ids": [terminal]})
    if not plan["tasks"]:
        # A buy-only chain is legitimate, but it has no production solver to run.
        raise FoundationError("NO_PRODUCTION", "本链无自制工单，不需要生产计算")
    resource_rows(plan, snapshot)
    return plan


def assembly(snapshot, published_production):
    plan = copy.deepcopy(published_production) if published_production else base_plan(snapshot)
    chain = snapshot["chain"]
    supply_dependencies = {}
    inbound_groups = {}
    resources = {r["_id"]: r for r in snapshot["resources"]}
    for supply in snapshot["work_orders"] + snapshot["purchase_orders"]:
        transport = supply.get("transport")
        if not transport:
            raise FoundationError("SUPPLY_TRANSPORT", supply["name"] + "必须先确认备货与入厂运输")
        mid, qty, origin, destination = supply["material_id"], float(dec(supply["quantity"])), supply["site_id"], supply["destination_site_id"]
        predecessors = []
        if supply["_id"].startswith("wo_"):
            order = next((o for o in plan["orders"] if o["id"] == supply["_id"]), None)
            if not order:
                raise FoundationError("PRODUCTION_MISSING", "自制工单未被已发布生产结果覆盖")
            predecessors = order["completion_task_ids"][:]
        else:
            plan["supplies"].append({"id": supply["_id"] + ":ready", "name": supply["name"] + "备货",
                "material_id": mid, "quantity": qty, "location": origin, "available_at": epoch(transport["ready_at"]),
                "source_ref": {"purchase_order_id": supply["_id"]}})
        departure = max(epoch(transport['ready_at']), epoch(transport['ship_at']) if transport.get('ship_at') else 0)
        group_key = (transport["vehicle_id"], origin, destination, departure, transport["travel_seconds"], transport["loading_seconds"], transport["unloading_seconds"])
        tid = inbound_groups.get(group_key, supply["_id"] + ":inbound")
        load = float(dec(transport.get("load_units") or supply["quantity"]))
        load_uom = resources[transport["vehicle_id"]]["capacity_uom"]
        if group_key in inbound_groups:
            existing = next(t for t in plan["tasks"] if t["id"] == tid)
            existing["quantity"] += load
            existing["load_units"] += load
            existing["inputs"].append({"material_id": mid, "location": origin, "quantity": qty})
            existing["outputs"].append({"material_id": mid, "location": destination, "quantity": qty})
            existing["predecessors"] += predecessors
            supply_dependencies.setdefault((supply["batch_id"], supply["bom_line_id"]), []).append(tid)
            continue
        inbound_groups[group_key] = tid
        seconds = transport["travel_seconds"] + transport["loading_seconds"] + transport["unloading_seconds"]
        plan["tasks"].append({"id": tid, "name": supply["name"] + "入厂运输", "kind": "transport", "quantity": load,
            "duration_mode": "batch", "release_at": max(plan["start_at"], departure),
            "alternatives": [{"resource_id": transport["vehicle_id"], "duration_seconds": seconds}],
            "predecessors": predecessors, "from_node": origin, "to_node": destination,
            "load_units": load, "load_uom": load_uom, "inputs": [{"material_id": mid, "location": origin, "quantity": qty}],
            "outputs": [{"material_id": mid, "location": destination, "quantity": qty}],
            "source_ref": {"module": "supply", "business_id": supply["_id"]}})
        supply_dependencies.setdefault((supply["batch_id"], supply["bom_line_id"]), []).append(tid)
    for batch in snapshot["assembly_batches"]:
        terminals = []
        for unit in batch["unit_ids"]:
            tasks, terminal = routing_tasks(plan, batch, batch["routing_snapshot"], 1, batch["_id"], "assembly", plan["start_at"], unit)
            terminals.append(terminal)
            for line in batch["bom_snapshot"]["lines"]:
                task = next(t for t in tasks if t["source_ref"]["operation_id"] == line["consume_operation_id"])
                task["inputs"].append({"material_id": line["material_id"], "quantity": float(dec(line["per_unit"])), "location": batch["site_id"]})
                task["predecessors"] += supply_dependencies[(batch["_id"], line["id"])]
            next(t for t in tasks if t["id"] == terminal)["outputs"] = [{"material_id": batch["product_id"], "quantity": 1, "location": batch["site_id"]}]
        plan["orders"].append({"id": batch["_id"], "name": "组装批次 " + batch["_id"], "quantity": float(dec(batch["quantity"])),
            "due_at": None, "priority": 10, "fulfillment_stage": "production", "completion_task_ids": terminals})
    resource_rows(plan, snapshot)
    return plan


def _split_delivery_demands(demands, resources, vehicle_ids):
    """单笔超过最大车容量时拆成多趟，避免 DELIVERY_CAPACITY。"""
    caps = [dec(resources[vid]["capacity"]) for vid in vehicle_ids if vid in resources]
    if not caps:
        return list(demands)
    max_cap = max(caps)
    if max_cap <= 0:
        return list(demands)
    out = []
    for demand in demands:
        qty = dec(demand["quantity"])
        factor = dec(demand.get('load_units_per_uom', 1))
        if factor <= 0:
            raise FoundationError('DELIVERY_CAPACITY', '产品载荷换算必须为正数')
        chunk_capacity = (max_cap / factor).__floor__()
        if chunk_capacity <= 0:
            raise FoundationError('DELIVERY_CAPACITY', '单件产品占用超过车辆容量')
        if qty <= chunk_capacity:
            out.append(demand)
            continue
        left, part = qty, 0
        while left > 0:
            chunk = min(left, dec(chunk_capacity))
            piece = copy.deepcopy(demand)
            piece["_id"] = f"{demand['_id']}:part{part}"
            piece["quantity"] = chunk
            out.append(piece)
            left -= chunk
            part += 1
    return out


def delivery(snapshot, published_assembly):
    plan = copy.deepcopy(published_assembly)
    config = snapshot["chain"]["delivery_config"]
    if not config:
        raise FoundationError("DELIVERY_CONFIG", "请先确认配送车辆、出库地点及路段耗时")
    resources = {r["_id"]: r for r in snapshot["resources"]}
    demands = _split_delivery_demands(
        sorted(snapshot["delivery_demands"], key=lambda d: (d["window_end"], d["_id"])),
        resources,
        list(config.get("vehicle_ids") or []),
    )
    # Deterministic earliest-window route construction. It is explicitly named
    # as such, not represented as a new CCDR-PSO/QMIX evaluation.
    remaining = demands[:]
    group_index = 0
    while remaining:
        progress = False
        for vehicle_id in config["vehicle_ids"]:
            vehicle = resources[vehicle_id]
            unit = vehicle["capacity_uom"]
            capacity = dec(vehicle["capacity"])
            chosen, qty = [], dec(0)
            for demand in remaining:
                load = dec(demand["quantity"]) * dec(demand.get('load_units_per_uom', 1))
                load_uom = demand.get('load_uom', demand['uom'])
                if load_uom == unit and qty + load <= capacity:
                    chosen.append(demand)
                    qty += load
            if not chosen:
                continue
            ordered, waiting, node = [], chosen[:], config["warehouse_site_id"]
            while waiting:
                available = [d for d in waiting if d["destination_site_id"] == node or
                    f'{node}|{d["destination_site_id"]}' in config['travel_seconds']]
                if not available:
                    raise FoundationError("DELIVERY_ROAD", "已知路段无法串联本批客户，请补充实际路段耗时")
                next_demand = min(available, key=lambda d: (d['window_end'], config['travel_seconds'].get(f'{node}|{d["destination_site_id"]}', 0), d['_id']))
                ordered.append(next_demand); waiting.remove(next_demand); node = next_demand["destination_site_id"]
            if node != config["warehouse_site_id"] and f'{node}|{config["warehouse_site_id"]}' not in config["travel_seconds"]:
                raise FoundationError("DELIVERY_RETURN", "缺少客户返回出库仓的实际路段耗时")
            chosen = ordered
            progress = True
            group_index += 1
            route_id = f'{snapshot["chain"]["_id"]}:route:{group_index}'
            load, ret = route_id + ":load", route_id + ":return"
            depot = config["warehouse_site_id"]
            inputs = []
            predecessors = []
            deliveries = []
            for demand in chosen:
                mid, n = demand["material_id"], float(dec(demand["quantity"]))
                inputs.append({"material_id": mid, "quantity": n, "location": depot})
                batch_order = next(o for o in plan["orders"] if o["id"] == demand["batch_id"])
                predecessors += batch_order["completion_task_ids"]
                tid = demand["_id"] + ":delivery"
                deliveries.append(tid)
                oid = demand["order_line_id"]
                customer_name = next(s["name"] for s in snapshot["sites"] if s["_id"] == demand["destination_site_id"])
                existing = next((o for o in plan['orders'] if o['id'] == oid), None)
                if existing is None:
                    plan["orders"].append({"id": oid, "name": snapshot["chain"]["name"] + " · " + customer_name, "quantity": n, "priority": 10,
                        "due_at": epoch(demand["due_at"]) if demand.get("due_at") else None})
                else:
                    existing['quantity'] += n
                plan["tasks"].append({"id": tid, "name": "交付 · " + customer_name, "kind": "delivery", "order_id": oid,
                    "quantity": n, "load_units": n * float(dec(demand.get('load_units_per_uom', 1))), "duration_mode": "batch", "release_at": plan["start_at"],
                    "alternatives": [{"resource_id": vehicle_id, "duration_seconds": 0}], "predecessors": [],
                    "inputs": [{"material_id": mid, "quantity": n, "location": "@resource"}], "outputs": [],
                    "to_node": demand["destination_site_id"], "service_seconds": demand["service_seconds"],
                    "window_start": epoch(demand["window_start"]), "window_end": epoch(demand["window_end"]),
                    "window_policy": "service_start", "window_hard": demand["window_hard"],
                    "source_ref": {"module": "delivery", "business_id": demand["_id"], "batch_id": demand["batch_id"]}})
            plan["tasks"].append({"id": load, "name": "成品装车", "kind": "loading", "quantity": float(qty),
                "duration_mode": "batch", "release_at": plan["start_at"], "at_node": depot,
                "alternatives": [{"resource_id": vehicle_id, "duration_seconds": config["loading_seconds"]}],
                "predecessors": list(set(predecessors)), "inputs": inputs,
                "outputs": [{**row, "location": "@resource"} for row in inputs]})
            plan["tasks"].append({"id": ret, "name": "车辆返场", "kind": "return", "quantity": 1,
                "duration_mode": "batch", "release_at": plan["start_at"], "alternatives": [{"resource_id": vehicle_id, "duration_seconds": 0}],
                "predecessors": [], "inputs": [], "outputs": []})
            group = {"id": route_id, "loading_task": load, "return_task": ret, "delivery_tasks": deliveries,
                     "depot": depot, "end_depot": depot, "vehicle_options": [vehicle_id]}
            plan["route_groups"].append(group)
            if config.get('dispatch_not_before'):
                next(t for t in plan['tasks'] if t['id']==load)['release_at']=max(plan['start_at'],epoch(config['dispatch_not_before']))
            if config.get('return_not_after'):
                next(t for t in plan['tasks'] if t['id']==ret)['latest_end_at']=epoch(config['return_not_after'])
            plan["routes"].append({"id": route_id, "loading_task": load, "return_task": ret, "stops": deliveries,
                                   "depot": depot, "end_depot": depot, "vehicle_id": vehicle_id})
            remaining = [d for d in remaining if d not in chosen]
        if not progress:
            raise FoundationError("DELIVERY_CAPACITY", "存在无法整批装载或单位不匹配的配送需求，请确认拆批或车辆")
    plan["travel_seconds"] = copy.deepcopy(config["travel_seconds"])
    for demand in demands:
        site = demand['destination_site_id']
        plan['travel_seconds'][site + '|' + site] = 0
    resource_rows(plan, snapshot)
    return plan


def solve(plan, snapshot, policy="original", frozen=()):
    from metaforge.operations.plans import normalize_plan
    from metaforge.operations.models import new_state
    from metaforge.operations.coordinator import schedule, production_rank
    from metaforge.operations.validator import validate
    plan = normalize_plan(plan)
    state = new_state(plan, plan["start_at"])
    rank = production_rank(state, plan['start_at'], policy)
    frozen=list(frozen)
    existing={s['task_id']:s for s in plan.get('schedule',[])}
    for old in frozen:
        row=existing.get(old['task_id'])
        # Epoch-second addition and hour/second conversion may differ by one
        # floating-point ULP. Never use relative tolerance on epoch timestamps:
        # that would incorrectly permit changes measured in whole seconds.
        if row is not None and (row['resource_id']!=old['resource_id'] or any(
            not math.isclose(row[k],old[k],rel_tol=0,abs_tol=1e-5) for k in ('start_at','end_at'))):
            raise FoundationError("UPSTREAM_FROZEN", "下游安排冲突，不能静默修改已发布上游结果；请先重排并发布上游")
    # Reserve published bookings and material movements BEFORE scheduling
    # descendants. Restoring timestamps afterwards can make transport consume
    # a lot one floating-point ULP before it actually completes.
    candidate = schedule(state, plan["start_at"], policy, rank=rank,fixed_slots=frozen)
    report = validate(state, candidate, plan["start_at"])
    if not report["passed"]:
        raise FoundationError("SCHEDULE_INVALID", "独立校验未通过：" + str(report["violations"][:3]))
    plan["schedule"], plan["routes"] = candidate["schedule"], candidate["routes"]
    plan["source_manifest"] = [{"module": "data_foundation", "id": snapshot["chain"]["_id"], "sha256": snapshot["source_hash"]}]
    return plan, report

