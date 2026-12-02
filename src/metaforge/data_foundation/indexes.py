"""Explicit, idempotent DDL; never silently build indexes on application startup."""
from pymongo import ASCENDING, IndexModel


def unique(*fields, name):
    return IndexModel([(key, ASCENDING) for key in fields], unique=True, name=name)


INDEXES = {
    "assembly_schedule_runs": [IndexModel([("created_at", -1)], name="assembly_saved_at"),
                               IndexModel([("name", 1)], name="assembly_plan_name")],
    "df_datasets": [unique("dataset_id", name="dataset_identity")],
    "df_materials": [unique("dataset_id", "code", name="material_code")],
    "df_sites": [unique("dataset_id", "code", name="site_code")],
    "df_resources": [unique("dataset_id", "code", name="resource_code"),
                     unique("dataset_id", "physical_identity", name="physical_resource")],
    "df_commands": [unique("dataset_id", "request_id", name="command_idempotency")],
    "df_outbox": [unique("event_id", name="event_identity"),
                  IndexModel([("status", 1), ("next_attempt_at", 1)], name="pending_events")],
    "df_audit_logs": [IndexModel([("dataset_id", 1), ("created_at", -1)], name="audit_dataset")],
    "df_legacy_mappings": [unique("source_system", "source_database", "source_collection",
                                   "legacy_id", "sub_key", name="legacy_identity")],
}
for collection in ("df_routings", "df_boms", "df_orders"):
    INDEXES[collection] = [unique("dataset_id", "code", name="business_code")]
for collection in ("df_work_orders", "df_purchase_orders", "df_assembly_batches", "df_delivery_demands", "df_shipments", "df_flow_links"):
    INDEXES[collection] = [IndexModel([("dataset_id", 1), ("chain_id", 1)], name="chain_objects")]
INDEXES.update({
    "df_order_lines": [IndexModel([("dataset_id", 1), ("legacy_item_id", 1)], name="legacy_order_line_once", unique=True,
                                  partialFilterExpression={"legacy_item_id": {"$type": "string"}})],
    "df_plan_revisions": [unique("dataset_id", "plan_id", "revision_no", name="plan_version")],
    "df_plan_tasks": [unique("dataset_id", "revision_id", "task_id", name="version_task")],
    "df_execution_events": [unique("dataset_id", "source", "source_event_id", name="execution_event")],
    "df_inventory_lots": [unique("dataset_id", "material_id", "location_id", "lot_code", name="inventory_identity")],
    "df_inventory_ledger": [unique("dataset_id", "event_id", "line_no", name="ledger_event")],
    "df_reservations": [unique("dataset_id", "run_id", "allocation_id", name="run_allocation")],
    "df_consumed_events": [unique("consumer", "event_id", name="consumer_event")],
    "df_change_feed": [unique("sequence", name="feed_sequence"), IndexModel([("dataset_id", 1), ("sequence", 1)], name="dataset_feed")],
    "df_migration_batches": [unique("batch_id", name="migration_batch")],
    "df_baseline_previews": [IndexModel("expires_at", expireAfterSeconds=0, name="preview_expiry")],
})


def ensure_indexes(db):
    return {name: db[name].create_indexes(indexes) for name, indexes in INDEXES.items()}


def indexes_ready(db):
    for name, expected in INDEXES.items():
        actual = db[name].index_information()
        for definition in expected:
            desired = definition.document
            found = actual.get(desired["name"], {})
            if list(found.get("key", [])) != list(desired["key"].items()):
                return False
            if bool(found.get("unique")) != bool(desired.get("unique")):
                return False
    return True

