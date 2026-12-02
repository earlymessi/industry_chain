from __future__ import annotations
import asyncio
from uuid import uuid4
from fastapi import APIRouter, HTTPException, Body
from metaforge.services import order_flow


def install(app):
    router=APIRouter(prefix='/api/order-flow',tags=['共用订单计划'])
    @router.get('/product-boms/{product_id}')
    async def product_bom(product_id:str):
        def read():
            from .product_bom import definition
            f=order_flow.service()
            if not f.db.legacy_supply_productinf.find_one({'product_id':product_id}):raise ValueError('产品不存在')
            return definition(f,product_id,require_active=False)
        try:return await asyncio.to_thread(read)
        except ValueError as exc:raise HTTPException(422,str(exc)) from exc

    @router.put('/product-boms/{product_id}')
    async def save_product_bom(product_id:str,body:dict=Body(...)):
        def save():
            from .product_bom import save as persist
            return persist(order_flow.service(),product_id,body,body.get('revision'),active=True)
        try:return await asyncio.to_thread(save)
        except ValueError as exc:raise HTTPException(422,str(exc)) from exc

    @router.delete('/product-boms/{product_id}')
    async def disable_product_bom(product_id:str,body:dict=Body(...)):
        def disable():
            from .product_bom import save,definition
            f=order_flow.service()
            return save(f,product_id,definition(f,product_id,False),body.get('revision'),active=False)
        try:return await asyncio.to_thread(disable)
        except ValueError as exc:raise HTTPException(422,str(exc)) from exc
    @router.get('')
    async def current():
        result=await asyncio.to_thread(order_flow.current)
        if not result:return {'enabled':False}
        return {'enabled':True,**result}
    @router.get('/programs')
    async def programs():
        def read():
            f=order_flow.service()
            return {'programs':[{'id':p['_id'],'name':p.get('history_name') or p['name'],
                                 'units':p.get('total_units',0),'mode':p.get('workflow_mode','automatic')}
                    for p in f.db.order_flow_programs.find({'status':'ready','deleted_at':{'$exists':False}}).sort('created_at',-1).limit(100)]}
        return await asyncio.to_thread(read)

    @router.get('/master-plans')
    async def master_plans():
        from .order_master_plan import catalog
        return await asyncio.to_thread(catalog,order_flow.service())

    @router.get('/master-plans/{program_id}')
    async def master_plan(program_id:str):
        from .order_master_plan import overview
        try:return await asyncio.to_thread(overview,order_flow.service(),program_id)
        except ValueError as exc:raise HTTPException(422,str(exc)) from exc

    @router.post('/associate')
    async def associate(body:dict=Body(...)):
        def select():
            from metaforge.services.order_stages import manual, associate_production
            with order_flow.LOCK:
                f=order_flow.service()
                program=f.db.order_flow_programs.find_one({'_id':str(body.get('program_id','')),'status':'ready'})
                if not program:raise ValueError('请选择已保存的订单总体计划')
                if body.get('stage')=='production' and manual(program):associate_production(f,program)
                patch={'program_id':program['_id'],'bound_history_name':program.get('history_name') or program['name']}
                history=program.get('history_id') or program.get('selection',{}).get('history_id')
                patch['bound_history_id']=history
                f.db.order_flow_settings.update_one({'_id':'active'},{'$set':patch},upsert=True)
                return {'enabled':True,**order_flow.current(f)}
        try:return await asyncio.to_thread(select)
        except ValueError as exc:raise HTTPException(422,str(exc)) from exc

    @router.get('/requirements')
    async def requirements():
        def read():
            from metaforge.services.order_stages import requirements
            f=order_flow.service();program=f.db.order_flow_programs.find_one({'_id':(order_flow.current(f) or {}).get('_id')})
            if not program:raise ValueError('请先关联订单计划')
            return {'program_id':program['_id'],'revision':program['revision'],**requirements(f,program)}
        try:return await asyncio.to_thread(read)
        except ValueError as exc:raise HTTPException(422,str(exc)) from exc

    @router.get('/assembly-materials')
    async def assembly_materials():
        def read():
            from .assembly_materials import composition
            f=order_flow.service();current=order_flow.current(f)
            program=f.db.order_flow_programs.find_one({'_id':(current or {}).get('_id')})
            return composition(f,program) if program else {'parts':[]}
        return await asyncio.to_thread(read)

    @router.put('/assembly-materials')
    async def save_assembly_materials(body:dict=Body(...)):
        def save():
            from .assembly_materials import save_composition
            with order_flow.LOCK:
                f=order_flow.service();p=f.db.order_flow_programs.find_one({'_id':(order_flow.current(f) or {}).get('_id')})
                if not p or p['_id']!=body.get('program_id') or p['revision']!=body.get('revision'):raise ValueError('订单或上游已变化，请重新加载来料')
                return save_composition(f,p,body.get('parts'))
        try:return await asyncio.to_thread(save)
        except ValueError as exc:raise HTTPException(422,str(exc)) from exc

    @router.post('/stages/assembly/configure-and-schedule')
    async def assembly_schedule(body:dict=Body(...)):
        def run():
            from metaforge.services.order_stages import manual, schedule_assembly, configure_assembly
            with order_flow.LOCK:
                f=order_flow.service();program=f.db.order_flow_programs.find_one({'_id':(order_flow.current(f) or {}).get('_id')})
                if not program or not manual(program):raise ValueError('请关联新版订单需求计划；旧历史方案保留原结果')
                if body.get('program_id')!=program['_id'] or body.get('revision')!=program['revision']:
                    raise ValueError('订单或上游方案已变化，请重新加载组装参数')
                return (configure_assembly if body.get('configure_only') else schedule_assembly)(f,program,body.get('operations',[]))
        try:return await asyncio.to_thread(run)
        except ValueError as exc:raise HTTPException(422,str(exc)) from exc
    @router.get('/stages/{module}')
    async def stage(module:str):
        program=await asyncio.to_thread(order_flow.current)
        if not program or program.get('status')!='ready':return {'record':None}
        if module not in {'assembly','delivery'}:raise HTTPException(422,'未知环节')
        if not program.get(module+'_record_id'):return {'record':None,'stage_status':program.get('stages',{}).get(module,{}).get('status','pending')}
        from metaforge.operations.history import read_record, assembly_result
        record=await asyncio.to_thread(read_record,module,program[module+'_record_id'])
        if module=='assembly':
            from metaforge.operations.chain_sources import process_catalog
            record.update(processes=process_catalog(),assembly=assembly_result(record['id']),definition=record['payload'].get('definition'),supply=record['payload'].get('supply'))
        return {'record':record}
    @router.post('/stages/{module}/schedule')
    async def schedule(module:str):
        if module not in {'production','assembly','delivery'}:raise HTTPException(422,'未知环节')
        try:return await asyncio.to_thread(order_flow.recalculate,module)
        except ValueError as exc:raise HTTPException(422,str(exc)) from exc
    @router.post('/bind')
    async def bind(body:dict=Body(default={})):
        history_id=str((body or {}).get('history_id') or '').strip()
        if not history_id:
            raise HTTPException(422,'请选择要绑定的订单计划')
        try:
            return await asyncio.to_thread(order_flow.bind_history, history_id)
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from exc

    @router.post('/unbind')
    async def unbind():
        try:
            return await asyncio.to_thread(order_flow.unbind_history)
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from exc

    @router.post('/execution')
    async def execution(body:dict=Body(default={})):
        state,_=await app.state.operations.store.read()
        if state and not body.get('replace'):
            if body.get('program_id') and state['plan'].get('shared_program_id')!=body['program_id']:
                raise HTTPException(409,'当前正在运行另一份计划，请明确加载新计划')
            return {'status':'done','run_id':state['run_id']}
        try:
            prepared=await asyncio.to_thread(order_flow.prepare_current,program_id=body['program_id'],expected_revision=body.get('program_revision')) if body.get('program_id') else await asyncio.to_thread(order_flow.prepare_current)
        except ValueError as exc:raise HTTPException(422,str(exc)) from exc
        cid=uuid4().hex
        payload={'source':'foundation','prepared_id':prepared['prepared_id'],'confirm_new_run':bool(state),'previous_run_id':state['run_id'] if state else None}
        await app.state.operations.submit('activate',payload,cid)
        result=await app.state.operations.await_command(cid)
        if result and result['status']=='failed':raise HTTPException(result.get('code',422),result['error'])
        return {'command_id':cid,'status':result['status'] if result else 'queued'}
    app.include_router(router)
    @app.delete('/api/data-center/{module}/{key}')
    async def delete_history(module:str,key:str):
        def remove():
            from .history_management import delete
            with order_flow.LOCK:return delete(order_flow.service(),module,key)
        try:return await asyncio.to_thread(remove)
        except ValueError as exc:raise HTTPException(422,str(exc)) from exc
