"""Remove data-center entries while preserving already pinned execution snapshots."""
import json
import re
from datetime import datetime, timezone
from bson import ObjectId


def delete(f, module, key, *, reason='user_delete', _seen=None):
    from metaforge.operations import history
    if module not in {'supply','production','assembly','delivery'} or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',str(key)):
        raise ValueError('无效的数据中心或记录标识')
    seen=_seen if _seen is not None else set()
    if key in seen:return {'status':'success','id':key,'module':module}
    seen.add(key)
    now=datetime.now(timezone.utc)
    patch={'deleted_at':now,'deletion_reason':reason}
    collection={'supply':'supply_schedule_runs','production':'work_orders','assembly':'assembly_schedule_runs'}.get(module)
    if collection:
        if module=='production':
            if not ObjectId.is_valid(key):raise ValueError('无效的生产计划标识')
            identity=ObjectId(key)
        else:identity=key
        row=f.db[collection].find_one({'_id':identity})
        if not row:raise ValueError('记录不存在')
        f.db[collection].update_one({'_id':identity},{'$set':patch})
    else:
        with history._LOCK:
            path=history.record_dir(module,key)/'record.json'
            try:row=json.loads(path.read_text(encoding='utf-8'))
            except (OSError,ValueError):raise ValueError('记录不存在') from None
            metadata=dict(row)
            metadata.update(deleted_at=now.isoformat(),deletion_reason=reason)
            pending=path.with_suffix('.deleting')
            pending.write_text(json.dumps(metadata,ensure_ascii=False,indent=2),encoding='utf-8')
            pending.replace(path)
        native=row.get('native_history_id')
        if native and native!=key and (history.record_dir(module,native)/'record.json').exists():delete(f,module,native,reason=reason,_seen=seen)
        for other in history.records(module):
            if other.get('native_history_id')==key:delete(f,module,other['id'],reason=reason,_seen=seen)
    if module=='supply':
        active=(f.db.order_flow_settings.find_one({'_id':'active'}) or {}).get('program_id')
        f.db.order_flow_programs.update_many({'_id':{'$ne':active},'$or':[{'history_id':key},{'selection.history_id':key}]},{'$set':patch})
    return {'status':'success','id':key,'module':module}
