"""Build test1/2/3 through ordinary HTTP commands; never replaces the active run."""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import urllib.request
import urllib.parse
import urllib.error
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8008")
    parser.add_argument("--report", type=Path, default=ROOT / ".integration/unified-examples.json")
    args = parser.parse_args()
    def request(path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(args.base_url + path, data=data, headers={"Content-Type": "application/json"})
        try:
            return json.load(urllib.request.urlopen(req, timeout=180))
        except urllib.error.HTTPError as exc:
            raise RuntimeError(path + ": " + exc.read().decode()) from exc
    root = "/api/data-foundation/v1"
    if not request(root + "/health")["unified_ready"]:
        raise RuntimeError("统一底座尚未就绪")
    report = json.loads(args.report.read_text(encoding="utf-8")) if args.report.exists() else {"examples": {}}
    def save():
        args.report.parent.mkdir(parents=True, exist_ok=True)
        temp = args.report.with_suffix(".pending")
        temp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(args.report)
    for name, case, days in [("test1", "chain-demo-normal", 7), ("test2", "chain-demo-supply", 7), ("test3", "chain-demo-transport", 28)]:
        example = report["examples"].setdefault(name, {"dataset_id": "sim_" + name + "_" + uuid4().hex,
            "start_at": (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(), "case_id": case})
        save()
        dataset = example["dataset_id"]
        def get_chain():
            return request(root + "/chains/" + example["chain_id"] + "?dataset_id=" + dataset)
        def command(action):
            version = get_chain()["chain"]["revision"]
            return {"request_id": name + "_" + action + '_' + str(version), "reason": "通过正常业务接口建立完整示范", "dataset_id": dataset,
                "chain_id": example["chain_id"], "expected_revision": version}
        datasets = request(root + "/datasets?limit=200")["items"]
        if not any(d["dataset_id"] == dataset for d in datasets):
            request(root + "/datasets", {"request_id": name + "_dataset", "reason": "建立独立模拟数据", "dataset_id": dataset,
                "mode": "simulation", "name": name})
        if "catalog" not in example:
            example["catalog"] = request(root + "/catalog/import-current", {"request_id": name + "_catalog", "reason": "复用已核实原工艺主数据", "dataset_id": dataset, "case_id": case})
            save()
        catalog = example["catalog"]
        sites = request(root + "/master-data/sites?dataset_id=" + dataset + "&limit=200")["items"]
        routes = request("/api/operations-tools/plans/chain/sources?dataset=" + case)["routes"]
        source_route = request("/api/operations-tools/plans/chain/route?dataset=" + case + "&route_id=" + urllib.parse.quote(routes[0]["id"]))
        native_customers = {str(int(float(c["cust_id"]))): c for c in source_route["customers"]}
        if "chain_id" not in example:
            start = datetime.fromisoformat(example["start_at"])
            lines = []
            for site_id in catalog["customer_site_ids"]:
                site = next(s for s in sites if s["_id"] == site_id)
                cid = site["code"].split(":")[-1]
                customer = native_customers[cid]
                lines.append({"product_id": catalog["product_id"], "bom_id": catalog["bom_id"], "quantity": str(customer["demand"]), "uom": "台",
                    "destination_site_id": site_id, "window_start": start.isoformat(), "window_end": (start + timedelta(days=days) - timedelta(hours=1)).isoformat(),
                    "due_at": (start + timedelta(days=days) - timedelta(hours=1)).isoformat(), "service_seconds": float(customer["service"]) * 60})
            order = request(root + "/orders", {"request_id": name + "_order", "reason": "新订单经正常需求展开", "dataset_id": dataset,
                "code": name, "name": name, "start_at": example["start_at"], "days": days, "lines": lines})
            example["chain_id"] = order["_id"]; save()
        if get_chain()["chain"]["status"] == "draft":
            request(root + "/chains/" + example["chain_id"] + "/expand-demands", command("expand"))
        # Preserve both business releases and fixed dispatch offsets. Historical
        # machine start offsets are not proof of a factory release by themselves.
        if example.get('catalog_time_version', 0) < 2:
            definition = json.loads((ROOT / 'data/operations/baselines' / case / 'definition.json').read_text(encoding='utf-8'))
            origin = datetime.now(timezone.utc) + timedelta(minutes=15)
            cfg = request('/api/operations-tools/plans/chain/baseline', {'case_id': case, 'start_at': origin.isoformat()})['config']
            origin_seconds = datetime.fromisoformat(cfg['start_at'].replace('Z','+00:00')).timestamp() if isinstance(cfg['start_at'], str) else float(cfg['start_at'])
            bom = next(b for b in request(root + '/master-data/boms?dataset_id=' + dataset + '&limit=200')['items'] if b['_id'] == catalog['bom_id'])
            site_codes = {s['_id']:s['code'] for s in sites}
            for line in bom['lines']:
                native_line = next(l for l in cfg['assembly_bom']['lines'] if l['id'] == line['id'])
                part = next((p for p in cfg['parts'] if p['bom_line_id'] == line['id']), None)
                for source in line['sources']:
                    code = site_codes[source['site_id']]
                    if part:
                        native_trip = next(t for t in cfg['inbound_shipments'] if t['source_id'] == part['order_id'])
                        release = definition.get('factory_b_release_hours', 0) * 3600 if code == 'CASE-FACTORY-B' else 0
                    else:
                        native_trip = next(t for t in cfg['inbound_shipments'] if t['material_id'] == native_line['material_id'] and t['from_site'] == code)
                        po = next(p for p in cfg['procurement_orders'] if p['material_id'] == native_line['material_id'] and p['supplier_id'] == code)
                        ready = po['ready_at']
                        release = (datetime.fromisoformat(ready.replace('Z','+00:00')).timestamp() if isinstance(ready,str) else ready) - origin_seconds
                    ship = native_trip['ship_at']
                    source['transport_template']['ready_offset_seconds'] = release
                    source['transport_template']['ship_offset_seconds'] = (datetime.fromisoformat(ship.replace('Z','+00:00')).timestamp() if isinstance(ship,str) else ship) - origin_seconds
            if bom['revision'] == 1:
                body = {k:bom[k] for k in ['code','name','product_id','assembly_site_id','assembly_routing_id','lines']}
                body.update(request_id=name+'_upgrade_time_bom',reason='区分备货、工厂释放与发运时间',dataset_id=dataset,expected_revision=bom['revision'])
                req=urllib.request.Request(args.base_url+root+'/master-data/boms/'+bom['_id'],data=json.dumps(body).encode(),method='PUT',headers={'Content-Type':'application/json'})
                json.load(urllib.request.urlopen(req,timeout=180))
            for supply in get_chain()['work_orders'] + get_chain()['purchase_orders']:
                template = next(s['transport_template'] for l in bom['lines'] if l['id']==supply['bom_line_id'] for s in l['sources'] if s['site_id']==supply['site_id'])
                chain_start = datetime.fromisoformat(example['start_at'])
                ready_at = chain_start + timedelta(seconds=template['ready_offset_seconds'])
                ship_at = chain_start + timedelta(seconds=template['ship_offset_seconds'])
                old = supply.get('transport') or {}
                if old.get('ship_at') and abs(datetime.fromisoformat(old['ship_at']).timestamp()-ship_at.timestamp()) < .002 and abs(datetime.fromisoformat(old['ready_at']).timestamp()-ready_at.timestamp()) < .002:
                    continue
                request(root+'/chains/'+example['chain_id']+'/supplies',{**command('upgrade_time_'+supply['_id']), 'supply_id':supply['_id'],
                    'ready_at':ready_at.isoformat(),'ship_at':ship_at.isoformat(),'vehicle_id':template['vehicle_id'],
                    'travel_seconds':template['travel_seconds'],'loading_seconds':template['loading_seconds'],'unloading_seconds':template['unloading_seconds'],
                    'load_units':str(float(supply['quantity'])*float(template['load_units_per_uom']))})
            example['catalog_time_version'] = 2
            save()
        for module in ("production", "assembly", "delivery"):
            detail = get_chain()
            if module in detail["chain"]["published"]:
                continue
            if module == "delivery" and not detail["chain"].get("delivery_config"):
                request(root + "/chains/" + example["chain_id"] + "/delivery-config", {**command("delivery_config"),
                    "vehicle_ids": catalog["delivery_vehicle_ids"], "warehouse_site_id": catalog["assembly_site_id"],
                    "loading_seconds": 900, "travel_seconds": catalog["delivery_roads"]})
                detail = get_chain()
            validated = [r for r in detail["plan_revisions"] if r["module"] == module and r["status"] == "validated" and not r.get('stale')]
            if validated:
                revision_id = validated[0]["_id"]
            else:
                result = request(root + "/chains/" + example["chain_id"] + "/solve-requests", {**command("solve_" + module + '_' + str(len(detail['plan_revisions']))),
                    "module": module, "algorithm": "ts" if module == "production" else "original"})
                revision_id = result["revision_id"]
            request(root + "/chains/" + example["chain_id"] + "/publish", {**command("publish_" + module), "revision_id": revision_id})
        if not get_chain()["chain"].get("latest_baseline_id"):
            preview = request(root + "/chains/" + example["chain_id"] + "/baseline-previews?dataset_id=" + dataset, {})
            baseline = request(root + "/chains/" + example["chain_id"] + "/baselines", {**command("baseline"), "preview_id": preview["preview_id"]})
            example["baseline_id"] = baseline["baseline_id"]
            example["task_count"] = len(preview["plan"]["tasks"])
            example["span_days"] = (max(s["end_at"] for s in preview["plan"]["schedule"]) - preview["plan"]["start_at"]) / 86400
            save()
        print(name, "ready", example["chain_id"], flush=True)
    print("All examples were prepared without changing the active operations run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

