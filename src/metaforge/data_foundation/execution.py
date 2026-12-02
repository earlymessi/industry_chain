"""Clone immutable baselines and project the fenced operations owner into the ledger."""
import copy
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid5, NAMESPACE_URL

from .errors import FoundationError
from .repository import bson_value, json_value
from .workflow import uid, digest


def prepare_run(foundation, cmd, actor, *, replay_historical=False):
    previous = foundation.replay(cmd, actor, "simulation.prepared")
    if previous is not None:
        return previous
    w = foundation.workflow
    baseline = w.get("baselines", cmd.dataset_id, cmd.baseline_id)
    if baseline.get('validation',{}).get('details_artifact'):
        from .artifacts import ArtifactStore,validation_details
        validation_details(ArtifactStore(foundation.artifact_root),baseline['validation'])
    if not replay_historical:
        current = w.snapshot(cmd.dataset_id, baseline['chain_id'])
        if current['source_hash'] != baseline['source_hash'] or any(
                w.native_source_changed(w.get('plan_revisions', cmd.dataset_id, key).get('native_source'))
                for key in baseline['published'].values()):
            raise FoundationError('BASELINE_STALE', '基线来源已变化，请重新校验并保存后启用', 409)
    plan = w.revision_plan(cmd.dataset_id, baseline["published"]["delivery"])
    if cmd.start_at.timestamp() < datetime.now(timezone.utc).timestamp() + 5:
        raise FoundationError("RUN_START", "新一轮起点应晚于当前时间至少5秒")
    run_dataset = "sim_" + uid("run")
    mapping = {}
    def collect(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {"source_ref", "source_manifest", "physical_identity", "shared_program_id"}:
                    continue
                if key in {"id", "_id"} and isinstance(item, str):
                    mapping.setdefault(item, "obj_" + uuid5(NAMESPACE_URL, run_dataset + ":" + item).hex)
                collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)
    snapshot = baseline["snapshot"]
    names = {m['_id']:m['name'] for m in snapshot['materials']}
    for task in plan['tasks']:
        for line in task.get('inputs', []) + task.get('outputs', []):
            line.setdefault('name', names.get(line['material_id'], line['material_id']))
    collect(plan)
    collect(snapshot)
    mapping[cmd.dataset_id] = run_dataset
    def clone(value, key=None):
        if key in {"source_ref", "source_manifest", "physical_identity", "shared_program_id"}:
            return copy.deepcopy(value)
        if isinstance(value, dict):
            return {(mapping.get(k, k) if "|" not in k else "|".join(mapping.get(x, x) for x in k.split("|"))): clone(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [clone(v) for v in value]
        if isinstance(value, str):
            return mapping.get(value, value)
        return copy.deepcopy(value)
    from metaforge.operations.cases import rebase_case
    cloned_plan = rebase_case(clone(plan), cmd.start_at.timestamp())
    shift = cmd.start_at.timestamp() - plan['start_at']
    cloned_plan.update(dataset_id=run_dataset, baseline_id=cmd.baseline_id,
        foundation_origin_dataset=cmd.dataset_id, source="data_foundation", execution_owner="operations")
    def mutation(session, now):
        if not replay_historical:
            latest = w.snapshot(cmd.dataset_id, baseline['chain_id'], session)
            if latest['source_hash'] != baseline['source_hash'] or any(
                    w.native_source_changed(w.get('plan_revisions', cmd.dataset_id, key, session).get('native_source'), session)
                    for key in baseline['published'].values()):
                raise FoundationError('BASELINE_STALE', '准备过程中来源已变化，请重新校验', 409)
        dataset = {"_id": run_dataset, "dataset_id": run_dataset, "mode": "simulation", "name": baseline["name"],
            "status": "active", "revision": 1, "origin_ref": {"dataset_id": cmd.dataset_id, "baseline_id": cmd.baseline_id},
            "execution_owner": "operations", "created_at": now}
        foundation.db.df_datasets.insert_one(dataset, session=session)
        for kind in ("materials", "sites", "resources"):
            docs = []
            for row in snapshot[kind]:
                new = clone(row)
                if kind == 'resources':
                    from datetime import timedelta
                    new['working_windows'] = [[a + timedelta(seconds=shift), b + timedelta(seconds=shift)]
                                              for a, b in row.get('working_windows', [])]
                new.update(dataset_id=run_dataset, origin_ref={"dataset_id": cmd.dataset_id, "object_id": row["_id"], "revision": row["revision"]})
                docs.append(new)
            if docs:
                foundation.db["df_" + kind].insert_many(bson_value(docs), session=session)
        for link in snapshot["flow_links"]:
            foundation.db.df_reservations.insert_one(bson_value({"_id": uid("reservation"), "dataset_id": run_dataset,
                "run_id": run_dataset, "allocation_id": link["_id"], "material_id": mapping.get(link["material_id"], link["material_id"]),
                "quantity": link["quantity"], "status": "planned", "origin_ref": link["_id"]}), session=session)
        key = uid("prepared")
        foundation.db.df_prepared_runs.insert_one({"_id": key, "dataset_id": run_dataset, "origin_dataset_id": cmd.dataset_id,
            "baseline_id": cmd.baseline_id, "plan": cloned_plan, "plan_hash": digest(cloned_plan), "created_at": now,
            "start_at": cmd.start_at, "source_mapping": mapping}, session=session)
        return {"_id": key, "prepared_id": key, "dataset_id": run_dataset, "baseline_id": cmd.baseline_id,
                "start_at": cmd.start_at, "task_count": len(cloned_plan["tasks"])}
    return foundation._execute(cmd, actor, "simulation.prepared", mutation)


def prepared_plan(foundation, prepared_id, command_id=None):
    record = foundation.db.df_prepared_runs.find_one({"_id": prepared_id})
    if not record or record["plan_hash"] != digest(record["plan"]):
        raise FoundationError("PREPARED_RUN", "模拟准备结果不存在或内容已变化")
    dataset = foundation.db.df_datasets.find_one({'_id':record['dataset_id']})
    if command_id is not None:
        if not foundation.health()['isolated_writes_available']:
            raise FoundationError('FOUNDATION_NOT_READY', '统一底座未就绪，不能启用新轮次', 503)
        if dataset and dataset.get('run_id'):
            raise FoundationError('PREPARED_ALREADY_USED', '这份模拟准备已执行，请重新从基线创建新一轮', 409)
        claimed = foundation.db.df_prepared_runs.update_one({'_id':prepared_id, '$or':[{'claimed_by':{'$exists':False}}, {'claimed_by':command_id}]},
            {'$set':{'claimed_by':command_id}})
        if not claimed.matched_count:
            raise FoundationError('PREPARED_ALREADY_USED', '这份模拟准备已被其他执行命令使用', 409)
    return record["plan"]


def project_snapshot(foundation, state, head):
    """Replayable projection from a committed fenced snapshot, never a second clock."""
    plan = state["plan"]
    if plan.get("source") != "data_foundation":
        return
    dataset, run_id = plan["dataset_id"], state["run_id"]
    now = datetime.now(timezone.utc)
    source_id = f'{run_id}:{state["version"]}'
    db = foundation.db
    def transaction(session):
        active = db.operations_heads.find_one({"_id": "active", "state_id": head["state_id"], "version": head["version"]}, session=session)
        if not active:
            return  # A newer owner has advanced; it will project its snapshot.
        dataset_doc = db.df_datasets.find_one({"dataset_id": dataset, "execution_owner": "operations"}, session=session)
        if not dataset_doc or dataset_doc.get("run_id", run_id) != run_id:
            raise FoundationError("EXECUTION_OWNER", "该数据集已属于其他执行轮次", 409)
        previous = db.df_execution_projections.find_one({"_id": dataset}, session=session) or {}
        if previous.get("state_version", -1) >= state["version"]:
            return
        db.df_datasets.update_one({"_id": dataset}, {"$set": {"run_id": run_id}}, session=session)
        event_id = "execution_" + source_id
        db.df_execution_events.insert_one({"_id": event_id, "dataset_id": dataset, "source": "operations",
            "source_event_id": source_id, "run_id": run_id, "state_version": state["version"],
            "occurred_at": datetime.fromtimestamp(state["last_tick_at"], timezone.utc), "received_at": now,
            "status": state["status"]}, session=session)
        old_inventory = previous.get("inventory", {})
        inventory = state["inventory"]
        changes = []
        def movement(lines, sign, reason, object_id, resource_id=None):
            for line in lines:
                location = resource_id if line["location"] == "@resource" else line["location"]
                changes.append({"location_id": location, "material_id": line["material_id"],
                    "quantity_delta": Decimal(str(line["quantity"])) * sign, "reason": reason, "object_id": object_id})
        if not previous:
            movement(plan.get("stock", []), 1, "initial_snapshot", plan["id"])
        old_received = set(previous.get("received_supplies", []))
        for supply in plan["supplies"]:
            if supply["id"] in state["received_supplies"] and supply["id"] not in old_received:
                movement([supply], 1, "supply_received", supply["id"])
        old_facts = previous.get("task_facts", {})
        for task in plan["tasks"]:
            fact, old_fact = state["tasks"][task["id"]], old_facts.get(task["id"], {})
            if fact["inputs_consumed"] and not old_fact.get("inputs_consumed"):
                movement(task.get("inputs", []), -1, "task_consumed", task["id"], fact["resource_id"])
            if fact["status"] == "completed" and old_fact.get("status") != "completed":
                movement(task.get("outputs", []), 1, "task_output", task["id"], fact["resource_id"])
        expected = {key: Decimal(str(value)) for key, value in old_inventory.items()}
        for change in changes:
            key = change["location_id"] + "|" + change["material_id"]
            expected[key] = expected.get(key, Decimal(0)) + change["quantity_delta"]
        for key in set(expected) | set(inventory):
            difference = Decimal(str(inventory.get(key, 0))) - expected.get(key, Decimal(0))
            if abs(difference) > Decimal("0.000001"):
                event = state.get("last_event") or {}
                if event.get("type") != "inventory_count":
                    raise FoundationError("LEDGER_MISMATCH", "执行事实与库存变化无法对账，拒绝投影")
                location, mid = key.split("|", 1)
                changes.append({"location_id": location, "material_id": mid, "quantity_delta": difference,
                                "reason": "inventory_count", "object_id": event.get("id")})
        material_units = {row["_id"]: row["uom"] for row in db.df_materials.find({"dataset_id": dataset}, {"uom": 1}, session=session)}
        for index, change in enumerate(changes):
            if change["material_id"] not in material_units:
                raise FoundationError("LEDGER_MATERIAL", "执行物料未进入当前数据集主数据")
            db.df_inventory_ledger.insert_one(bson_value({"_id": uid("ledger"), "dataset_id": dataset,
                "run_id": run_id, "event_id": event_id, "line_no": index, "uom": material_units[change["material_id"]], **change,
                "state_version_from": previous.get("state_version"), "state_version_to": state["version"], "created_at": now}), session=session)
        for index, key in enumerate(sorted(set(old_inventory) | set(inventory))):
            value = Decimal(str(inventory.get(key, 0)))
            old = Decimal(str(old_inventory.get(key, 0)))
            if value < Decimal("-0.000001"):
                raise FoundationError("NEGATIVE_INVENTORY", "执行快照出现负库存，拒绝投影")
            location, material_id = key.split("|", 1)
            db.df_inventory_lots.update_one({"dataset_id": dataset, "material_id": material_id, "location_id": location, "lot_code": run_id},
                {"$setOnInsert": {"_id": "lot_" + uuid5(NAMESPACE_URL, dataset + ":" + key).hex}, "$set": bson_value({"on_hand": max(value, Decimal(0)), "available": max(value, Decimal(0)), "reserved": Decimal(0),
                    "quality_status": "simulation_accepted", "revision": state["version"], "updated_at": now})}, upsert=True, session=session)
        task_facts = {key: {field: value.get(field) for field in ("status", "actual_start_at", "actual_end_at", "inputs_consumed", "resource_id")}
                      for key, value in state["tasks"].items()}
        db.df_execution_projections.replace_one({"_id": dataset}, {"_id": dataset, "dataset_id": dataset, "run_id": run_id,
            "state_version": state["version"], "inventory": inventory, "task_facts": task_facts,
            "received_supplies": state["received_supplies"], "as_of": now}, upsert=True, session=session)
        if state["status"] == "idle":
            db.df_reservations.update_many({"dataset_id": dataset, "status": "planned"}, {"$set": {"status": "fulfilled"}}, session=session)
    from pymongo.read_concern import ReadConcern
    from pymongo.write_concern import WriteConcern
    with foundation.client.start_session() as session:
        session.with_transaction(transaction, read_concern=ReadConcern("snapshot"), write_concern=WriteConcern("majority"))

