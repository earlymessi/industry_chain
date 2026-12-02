"""Dataset-bound business APIs and loopback-only simulation commands."""
from functools import partial
from ipaddress import ip_address
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pymongo.errors import PyMongoError
from starlette.concurrency import run_in_threadpool

from .errors import FoundationError
from .models import DatasetCreate, DatasetID, Identity, MaterialCreate, ResourceCreate, SiteCreate
from .repository import json_value
from .domain import RoutingCreate, BomCreate, OrderCreate, ChainCommand, SupplyUpdate, SolveCommand, PublishCommand, DeliveryConfigure, BaselineCommand, RunPrepare
from .repository import COLLECTIONS
from .domain import CatalogImport, ResourcePatch, BomUpdate


def local_actor(request: Request):
    # Authentication for a shared deployment is a later phase. Never accept a
    # caller-supplied operator or forwarded-IP header as proof of identity.
    try:
        local = request.client and ip_address(request.client.host).is_loopback
    except ValueError:
        local = False
    if not local:
        raise HTTPException(403, detail={"code": "LOCAL_PREPARATION_ONLY", "message": "底座准备接口当前仅允许本机操作"})
    return "local_operator"


def create_router(service):
    router = APIRouter(prefix="/api/data-foundation/v1", tags=["统一数据底座"])

    async def invoke(call):
        try:
            return await run_in_threadpool(call)
        except FoundationError as exc:
            raise HTTPException(exc.status, detail={"code": exc.code, "message": str(exc)}) from exc
        except PyMongoError as exc:
            raise HTTPException(503, detail={"code": "DATABASE_UNAVAILABLE", "message": "权威数据库暂不可用，未切换其他存储"}) from exc
        except ValueError as exc:
            raise HTTPException(422, detail={"code": "BUSINESS_CONSTRAINT", "message": str(exc)}) from exc
        except (OSError, KeyError) as exc:
            raise HTTPException(422, detail={"code": "SOURCE_INCOMPLETE", "message": "来源内容或附件不完整，请重新保存或补充后再计算"}) from exc

    @router.get("/health")
    async def health():
        return await invoke(service.health)

    @router.get("/changes")
    async def changes(dataset_id: DatasetID, after: int = Query(0, ge=0)):
        def load():
            rows = list(service.db.df_change_feed.find({"dataset_id": dataset_id, "sequence": {"$gt": after}}).sort("sequence", 1).limit(100))
            return {"items": json_value(rows), "cursor": rows[-1]["sequence"] if rows else after}
        return await invoke(load)

    @router.get("/datasets")
    async def datasets(limit: int = Query(50, ge=1, le=200)):
        def load():
            return {"items": json_value(list(service.db.df_datasets.find().sort("_id", 1).limit(limit)))}
        return await invoke(load)

    @router.post("/datasets", status_code=201)
    async def create_dataset(body: DatasetCreate, actor=Depends(local_actor)):
        return await invoke(partial(service.create_dataset, body, actor))

    @router.get("/master-data/{kind}")
    async def masters(kind: Literal["materials", "sites", "resources", "routings", "boms"], dataset_id: DatasetID,
                      after: Identity | None = None, limit: int = Query(50, ge=1, le=200)):
        return await invoke(partial(service.repository.list, kind, dataset_id, after=after, limit=limit))

    @router.post("/master-data/materials", status_code=201)
    async def material(body: MaterialCreate, actor=Depends(local_actor)):
        return await invoke(partial(service.create_master, "materials", body, actor))

    @router.post("/master-data/sites", status_code=201)
    async def site(body: SiteCreate, actor=Depends(local_actor)):
        return await invoke(partial(service.create_master, "sites", body, actor))

    @router.post("/master-data/resources", status_code=201)
    async def resource(body: ResourceCreate, actor=Depends(local_actor)):
        return await invoke(partial(service.create_master, "resources", body, actor))

    @router.post("/master-data/routings", status_code=201)
    async def routing(body: RoutingCreate, actor=Depends(local_actor)):
        return await invoke(partial(service.workflow.create_routing, body, actor))

    @router.post("/master-data/boms", status_code=201)
    async def bom(body: BomCreate, actor=Depends(local_actor)):
        return await invoke(partial(service.workflow.create_bom, body, actor))

    @router.put('/master-data/boms/{object_id}')
    async def update_bom(object_id: Identity, body: BomUpdate, actor=Depends(local_actor)):
        return await invoke(partial(service.workflow.create_bom, body, actor, object_id))

    @router.post("/catalog/import-current")
    async def import_catalog(body: CatalogImport, actor=Depends(local_actor)):
        from .catalog import import_catalog
        return await invoke(partial(import_catalog, service, body, actor, body.case_id))

    @router.patch("/master-data/resources/{object_id}")
    async def patch_resource(object_id: Identity, body: ResourcePatch, actor=Depends(local_actor)):
        def change():
            def mutation(session, now):
                resource = service.workflow.get("resources", body.dataset_id, object_id, session)
                if resource["revision"] != body.expected_revision:
                    raise FoundationError("REVISION_CONFLICT", "资源已修改，请重新读取", 409)
                values = body.model_dump(exclude={"request_id", "reason", "dataset_id", "expected_revision"}, exclude_none=True)
                if not values:
                    raise FoundationError("EMPTY_UPDATE", "没有需要修改的参数")
                from .repository import bson_value
                service.db.df_resources.update_one({"_id": object_id, "revision": body.expected_revision},
                    {"$set": bson_value({**values, "updated_at": now}), "$inc": {"revision": 1}}, session=session)
                return {"_id": object_id, "revision": body.expected_revision + 1}
            return service._execute(body, actor, "resource.updated", mutation)
        return await invoke(change)

    @router.get("/sources/production")
    async def production_sources(after: str | None = None, limit: int = Query(50, ge=1, le=200)):
        def load():
            from bson import ObjectId
            query = {'deleted_at':{'$exists':False}}
            if after:
                try:
                    query["_id"] = {"$gt": ObjectId(after)}
                except Exception as exc:
                    raise FoundationError("CURSOR", "生产来源游标无效") from exc
            rows = list(service.db.work_orders.find(query, {"plan_name": 1, "jobs": 1, "schedule_results": 1, "schedule_result": 1}).sort("_id", 1).limit(limit + 1))
            result = []
            for row in rows[:limit]:
                solvers = [k for k, v in (row.get("schedule_results") or {}).items() if v.get("gantt_data")]
                single = row.get("schedule_result") or {}
                if single.get("gantt_data"):
                    solvers.append(single.get("solver_id") or single.get("id") or "saved")
                result.append({"id": str(row["_id"]), "name": row.get("plan_name"), "solvers": list(dict.fromkeys(solvers)),
                               'machines': sorted({int(m) for job in row.get('jobs', []) for task in job.get('tasks', [])
                                   for m in [task.get('machine_id'), *(task.get('machine_options') or [])] if m is not None}),
                               "jobs": [{"index": i, "job_id": j.get("job_id"), "name": j.get("name"), "quantity": j.get("quantity")} for i, j in enumerate(row.get("jobs", []))]})
            return {"items": result, "next_cursor": str(rows[limit-1]["_id"]) if len(rows) > limit else None}
        return await invoke(load)

    @router.get("/sources/orders")
    async def order_sources(after: str | None = None, limit: int = Query(50, ge=1, le=200)):
        def load():
            from bson import ObjectId
            query = {}
            if after:
                try:
                    query["_id"] = {"$gt": ObjectId(after)}
                except Exception as exc:
                    raise FoundationError("CURSOR", "订单来源游标无效") from exc
            products = {str(p["product_id"]): p.get("product_name") for p in service.db.legacy_supply_productinf.find()}
            orders = {str(o["order_id"]): o for o in service.db.legacy_supply_orderinfo.find()}
            customers = {str(c["customer_id"]): c.get("customer_name") for c in service.db.legacy_supply_customerinfo.find()}
            rows = list(service.db.legacy_supply_order_items.find(query).sort("_id", 1).limit(limit + 1))
            return {"items": [{"id": str(row["_id"]), "order_id": str(row["order_id"]), "product_id": str(row["product_id"]),
                "name": products.get(str(row["product_id"])) or str(row["product_id"]), "quantity": str(row["quantity"]),
                "customer_name": customers.get(str(orders.get(str(row["order_id"]), {}).get("customer_id"))) or ""} for row in rows[:limit]],
                "next_cursor": str(rows[limit-1]["_id"]) if len(rows) > limit else None}
        return await invoke(load)

    @router.get("/sources/{module}")
    async def native_histories(module: Literal["assembly", "delivery"]):
        from metaforge.operations.history import records
        return await invoke(lambda: {"items": records(module)})

    @router.post("/orders", status_code=201)
    async def order(body: OrderCreate, actor=Depends(local_actor)):
        return await invoke(partial(service.workflow.create_order, body, actor))

    @router.get("/chains")
    async def chains(dataset_id: DatasetID, after: Identity | None = None, limit: int = Query(50, ge=1, le=200)):
        return await invoke(partial(service.repository.list, "chains", dataset_id, after=after, limit=limit))

    @router.get("/chains/{chain_id}")
    async def chain(chain_id: Identity, dataset_id: DatasetID):
        return await invoke(partial(service.workflow.detail, dataset_id, chain_id))

    async def chain_call(body, chain_id, actor, operation):
        if body.chain_id != chain_id:
            raise HTTPException(422, "路径与业务链ID不一致")
        return await invoke(partial(operation, body, actor))

    @router.post("/chains/{chain_id}/expand-demands")
    async def expand(chain_id: Identity, body: ChainCommand, actor=Depends(local_actor)):
        return await chain_call(body, chain_id, actor, service.workflow.expand)

    @router.post("/chains/{chain_id}/supplies")
    async def supply(chain_id: Identity, body: SupplyUpdate, actor=Depends(local_actor)):
        return await chain_call(body, chain_id, actor, service.workflow.update_supply)

    @router.post("/chains/{chain_id}/delivery-config")
    async def delivery(chain_id: Identity, body: DeliveryConfigure, actor=Depends(local_actor)):
        return await chain_call(body, chain_id, actor, service.workflow.configure_delivery)

    @router.post("/chains/{chain_id}/solve-requests")
    async def calculate(chain_id: Identity, body: SolveCommand, actor=Depends(local_actor)):
        return await chain_call(body, chain_id, actor, service.workflow.calculate)

    @router.post("/chains/{chain_id}/publish")
    async def publish(chain_id: Identity, body: PublishCommand, actor=Depends(local_actor)):
        return await chain_call(body, chain_id, actor, service.workflow.publish)

    @router.get("/plans")
    async def plans(dataset_id: DatasetID, after: Identity | None = None, limit: int = Query(50, ge=1, le=200)):
        def load():
            page = service.repository.list('plan_revisions', dataset_id, after=after, limit=limit)
            snapshots = {}
            for row in page['items']:
                snapshot = snapshots.setdefault(row['chain_id'], None)
                if snapshot is None:
                    snapshot = snapshots[row['chain_id']] = service.workflow.snapshot(dataset_id, row['chain_id'])
                service.workflow.revision_status(row, snapshot)
            return page
        return await invoke(load)

    @router.get("/plan-revisions/{revision_id}")
    async def revision(revision_id: Identity, dataset_id: DatasetID):
        def load():
            row = service.workflow.get("plan_revisions", dataset_id, revision_id)
            service.workflow.revision_status(row)
            from .artifacts import ArtifactStore
            import json
            plan = json.loads(ArtifactStore(service.artifact_root).verify(row["artifact"]["sha256"]).read_text(encoding="utf-8"))
            return {"record": json_value(row), "plan": plan}
        return await invoke(load)

    @router.post("/chains/{chain_id}/baseline-previews")
    async def baseline_preview(chain_id: Identity, dataset_id: DatasetID, actor=Depends(local_actor)):
        def load():
            service._check_writable(dataset_id)
            return service.workflow.baseline_preview(dataset_id, chain_id)
        return await invoke(load)

    @router.post("/chains/{chain_id}/baselines")
    async def baseline(chain_id: Identity, body: BaselineCommand, actor=Depends(local_actor)):
        return await chain_call(body, chain_id, actor, service.workflow.create_baseline)

    @router.post("/baselines/{baseline_id}/simulation-runs")
    async def prepare(baseline_id: Identity, body: RunPrepare, actor=Depends(local_actor)):
        if baseline_id != body.baseline_id:
            raise HTTPException(422, "基线ID不一致")
        from .execution import prepare_run
        return await invoke(partial(prepare_run, service, body, actor))

    @router.get("/inventory/availability")
    async def inventory(dataset_id: DatasetID, limit: int = Query(100, ge=1, le=200)):
        return await invoke(partial(service.repository.list, "inventory_lots", dataset_id, limit=limit))

    @router.get("/objects/{kind}")
    async def objects(kind: Literal["work_orders", "purchase_orders", "assembly_batches", "delivery_demands", "inventory_lots", "inventory_ledger", "import_issues"],
                      dataset_id: DatasetID, after: Identity | None = None, limit: int = Query(50, ge=1, le=200)):
        return await invoke(partial(service.repository.list, kind, dataset_id, after=after, limit=limit))

    @router.get("/commands/{request_id}")
    async def command(request_id: Identity, dataset_id: DatasetID):
        def load():
            doc = service.db.df_commands.find_one({"dataset_id": dataset_id, "request_id": request_id},
                                                  {"input_hash": 0, "_id": 0})
            if not doc:
                raise FoundationError("COMMAND_NOT_FOUND", "未找到该数据集中的命令", 404)
            return json_value(doc)
        return await invoke(load)

    return router

