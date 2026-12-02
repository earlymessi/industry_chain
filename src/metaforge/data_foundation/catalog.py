"""Import editable master data from an already validated native chain, not a new order."""
import asyncio
import copy
from datetime import datetime, timezone

from bson import ObjectId

from .errors import FoundationError
from .workflow import uid


def import_catalog(foundation, command, actor, case_id="chain-demo-normal"):
    previous = foundation.replay(command, actor, "catalog.imported")
    if previous is not None:
        return previous
    from metaforge.operations.baselines import make_config, dataset_root
    from metaforge.operations.distributed import load_production_sources
    from metaforge.operations.sources import production_plan, select_production_jobs, assembly_definitions
    from metaforge.operations.chain import build_chain
    from metaforge.operations.models import timestamp
    from metaforge.operations.chain_sources import supply_source, assembly_source, route_source
    if case_id not in {"chain-demo-normal", "chain-demo-supply", "chain-demo-transport"}:
        raise FoundationError("CATALOG_SOURCE", "请选择已保存并通过校验的test1/2/3主数据模板")
    start = datetime.now(timezone.utc).timestamp() + 900
    async def loader(raw, at):
        doc = foundation.db.work_orders.find_one({"_id": ObjectId(raw["plan_id"])})
        if not doc:
            raise FoundationError("CATALOG_SOURCE", "模板的原生产计划不存在，不能虚构工艺")
        offset = float(raw.get("source_zero_offset_hours") or 0)
        source = production_plan(doc, list(foundation.db.machines_layout.find()), list(foundation.db.materials_inventory.find()),
                                 at - offset * 3600, solver=raw["solver_id"], time_unit=raw["time_unit"])
        result = select_production_jobs(source, raw.get("job_indices"), offset)
        result["start_at"] = at
        return result
    async def load():
        result = await make_config(case_id, loader, start)
        config = result["config"]
        native = await load_production_sources(config, loader, start)
        config["confirmed"] = True
        directory = dataset_root(case_id)
        plan = build_chain(native, config, supply_source(directory), assembly_source(config["assembly_id"], None), route_source(config["route_id"], directory))
        return config, native, plan
    config, native, plan = asyncio.run(load())
    import json
    case_definition = json.loads((dataset_root(case_id) / 'definition.json').read_text(encoding='utf-8'))
    ds = command.dataset_id
    records = {"materials": [], "sites": [], "resources": [], "routings": [], "boms": []}
    material_map, site_map, resource_map = {}, {}, {}
    def site(key, kind):
        if key not in site_map:
            site_map[key] = uid("site")
            records["sites"].append({"_id": site_map[key], "code": key, "name": key, "kind": kind})
        return site_map[key]
    assembly_site = site(config["assembly_bom"]["assembly_site"], "assembly")
    for part in config["parts"]:
        site(part["factory_id"], "factory")
    for part in config["purchased"]:
        site(part["supplier_id"], "supplier")
    route = route_source(config["route_id"], dataset_root(case_id))
    customers = []
    used_customers = {str(int(float(s["cust_id"]))) for s in route["stops"] if s["node_type"] == "customer"}
    for customer in route["customers"]:
        cid = str(int(float(customer["cust_id"])))
        if cid in used_customers:
            key = "customer:" + cid
            sid = site(key, "customer")
            row = next(r for r in records["sites"] if r["_id"] == sid)
            row.update(name=customer.get("cust_name") or key, lon=float(customer["lon"]), lat=float(customer["lat"]))
            customers.append(sid)
    def material(code, name, spec, unit, kind):
        if code not in material_map:
            material_map[code] = uid("mat")
            records["materials"].append({"_id": material_map[code], "code": code, "name": name, "spec": spec, "uom": unit,
                                          "kind": kind, "discrete": unit in {"件", "个", "套", "台"}})
        return material_map[code]
    product_id = material(config["assembly_bom"]["product_id"], config["assembly_bom"]["spec"], config["assembly_bom"]["spec"], "台", "finished")
    for line in config["assembly_bom"]["lines"]:
        material(line["material_id"], next((p["name"] for p in config["purchased"] if p["material_id"] == line["material_id"]), line["spec"]), line["spec"], line["uom"], "part")
    resources = {r["id"]: r for r in plan["resources"]}
    slots = {s["task_id"]: s for s in plan["schedule"]}
    origin_by_vehicle = {}
    trips = config["inbound_shipments"]
    for trip in trips:
        origin_by_vehicle['logistics:vehicle:' + str(trip['vehicle_id'])] = site_map[trip["from_site"]]
    capability_map, resource_sites = {}, {}
    production_routings = {}
    for part in config["parts"]:
        tasks = [t for t in native["tasks"] if t["order_id"] == part["order_id"]]
        op_map = {t["id"]: "op_" + str(index) for index, t in enumerate(tasks)}
        ops = []
        for task in tasks:
            selected = slots[task["id"]]["resource_id"]
            resource_sites[selected] = site_map[part["factory_id"]]
            capability_map.setdefault(selected, set()).add(op_map[task["id"]])
            alt = next(a for a in task["alternatives"] if a["resource_id"] == selected)
            resource_map.setdefault(selected, uid("res"))
            ops.append({"id": op_map[task["id"]], "name": task["name"], "predecessors": [op_map[p] for p in task.get("predecessors", [])],
                "resources": [resource_map[selected]], "seconds": alt.get("unit_seconds", alt.get("duration_seconds")),
                "setup_seconds": alt.get("setup_seconds", 0), "duration_mode": task["duration_mode"]})
        key = uid("rt")
        production_routings[part["order_id"]] = key
        records["routings"].append({"_id": key, "code": "production:" + part["business_material_id"], "name": part["name"],
            "material_id": material_map[part["business_material_id"]], "site_id": site_map[part["factory_id"]], "stage": "production", "operations": ops})
    assembly_ops = []
    for pid, definition in assembly_definitions().items():
        candidates = [t for t in plan["tasks"] if t["kind"] == "assembly" and t.get("source_ref", {}).get("process_id") == pid]
        if not candidates:
            raise FoundationError("CATALOG_ASSEMBLY", "来源缺少当前完整组装工艺")
        task = candidates[0]
        ids = []
        for alt in task["alternatives"]:
            raw = alt["resource_id"]
            resource_map.setdefault(raw, uid("res"))
            resource_sites[raw] = assembly_site
            capability_map.setdefault(raw, set()).add("asm_" + str(pid))
            ids.append(resource_map[raw])
        assembly_ops.append({"id": "asm_" + str(pid), "name": definition.name, "native_process_id": pid,
            "predecessors": ["asm_" + str(p) for p in definition.predecessors], "resources": ids,
            "seconds": definition.standard_time * 60, "setup_seconds": 0, "duration_mode": "per_unit"})
    asm_routing = uid("rt")
    records["routings"].append({"_id": asm_routing, "code": "assembly:" + config["assembly_bom"]["product_id"], "name": "原9工序组装工艺",
        "material_id": product_id, "site_id": assembly_site, "stage": "assembly", "operations": assembly_ops})
    vehicle_out = 'logistics:vehicle:' + str(route["route"]["vehicle_id"])
    origin_by_vehicle[vehicle_out] = assembly_site
    for raw in origin_by_vehicle:
        resource_map.setdefault(raw, uid("res"))
    for raw, target in resource_map.items():
        r = resources[raw]
        records["resources"].append({"_id": target, "code": raw, "name": r["name"],
            "kind": {"production": "machine", "assembly": "station"}.get(r["kind"], r["kind"]),
            "physical_identity": raw, "site_id": origin_by_vehicle.get(raw, resource_sites.get(raw)),
            "capabilities": sorted(capability_map.get(raw, [])), "capacity": str(r.get("capacity", 1)),
            "capacity_uom": r.get("capacity_uom", "件"),
            "working_windows": [[datetime.fromtimestamp(a, timezone.utc), datetime.fromtimestamp(b, timezone.utc)] for a, b in r["working_windows"]]})
    lines = []
    for line in config["assembly_bom"]["lines"]:
        part = next((p for p in config["parts"] if p["bom_line_id"] == line["id"]), None)
        purchased = next((p for p in config["purchased"] if p["bom_line_id"] == line["id"]), None)
        if part:
            source_id, source_site, kind = part["order_id"], part["factory_id"], "make"
        else:
            source_id = next(s["source_id"] for s in trips if s["material_id"] == line["material_id"])
            source_site, kind = purchased["supplier_id"], "buy"
        trip = next(t for t in trips if t["source_id"] == source_id)
        vehicle = 'logistics:vehicle:' + str(trip["vehicle_id"])
        if kind == 'make':
            release_offset = case_definition.get('factory_b_release_hours', 0) * 3600 if source_site == 'CASE-FACTORY-B' else 0
            ready = max(min(t['release_at'] for t in native['tasks'] if t['order_id'] == source_id), start + release_offset)
        else:
            purchase = next((p for p in config['procurement_orders'] if p['material_id'] == line['material_id'] and p['supplier_id'] == source_site), None)
            if purchase is None:
                raise FoundationError('CATALOG_PURCHASE', '来源采购单无法对应BOM，不生成虚假备货日期')
            from metaforge.operations.models import timestamp
            ready = timestamp(purchase['ready_at'])
        template = {"vehicle_id": resource_map[vehicle], "ready_offset_seconds": max(0, ready - start),
            "ship_offset_seconds": max(0, timestamp(trip['ship_at']) - start),
            "travel_seconds": trip["travel_minutes"] * 60, "loading_seconds": trip["loading_minutes"] * 60,
            "unloading_seconds": trip["unloading_minutes"] * 60, "load_units_per_uom": str(trip["load_units"] / trip["quantity"])}
        lines.append({"id": line["id"], "material_id": material_map[line["material_id"]], "per_unit": str(line["per_unit"]), "uom": line["uom"],
            "consume_operation_id": "asm_" + str(line["process_id"]), "sources": [{"kind": kind, "site_id": site_map[source_site], "per_unit": str(line["per_unit"]),
                "routing_id": production_routings.get(source_id), "transport_template": template}]})
    bom_id = uid("bom")
    records["boms"].append({"_id": bom_id, "code": config["assembly_bom"]["product_id"], "name": config["assembly_bom"]["spec"],
        "product_id": product_id, "assembly_site_id": assembly_site, "assembly_routing_id": asm_routing, "lines": lines})
    delivery_roads = {}
    previous, previous_node = None, assembly_site
    for stop in sorted(route["stops"], key=lambda s: int(s["stop_order"])):
        node = site_map["customer:" + str(int(float(stop["cust_id"])))] if stop["node_type"] == "customer" else assembly_site
        if previous is not None:
            delivery_roads[previous_node + "|" + node] = (float(stop["arrive_min"]) - float(previous["finish_min"])) * 60
        previous, previous_node = stop, node
    def mutation(session, now):
        foundation.workflow.get("datasets", ds, ds, session)
        for kind, rows in records.items():
            for row in rows:
                foundation.workflow.insert(kind, {**row, "source_ref": {"case_id": case_id, "kind": "explicit_simulation_master_template"}}, ds, now, actor, session, kind)
        summary = {"_id": bom_id, "bom_id": bom_id, "product_id": product_id, "assembly_site_id": assembly_site,
            "customer_site_ids": customers, "delivery_vehicle_ids": [resource_map[vehicle_out]],
            "counts": {k: len(v) for k, v in records.items()}, "source_case_id": case_id, "delivery_roads": delivery_roads}
        foundation.db.df_datasets.update_one({"_id": ds}, {"$set": {"catalog_defaults": summary}}, session=session)
        return summary
    return foundation._execute(command, actor, "catalog.imported", mutation)

