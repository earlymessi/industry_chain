"""Portable business-data handoff: typed BSON, indexes, and verified attachments.

Live locks, commands, sessions and per-tick caches are deliberately not resumed.
The active operations scene is retained as an archived run instead.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from datetime import datetime,timezone
from uuid import uuid4
from zipfile import ZipFile,ZIP_DEFLATED

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'src'),str(ROOT)]
from bson import BSON,decode_file_iter,json_util
from dotenv import load_dotenv,dotenv_values
from pymongo.read_concern import ReadConcern
from metaforge.data_foundation.config import FoundationConfig,topology_capabilities

EXCLUDED={'operations_states','operations_heads','operations_commands','operations_adjustments','operations_previews',
          'orchestrator_sessions','hitl_pending','df_baseline_previews'}
INDEX_OPTIONS={'name','unique','sparse','expireAfterSeconds','partialFilterExpression','collation',
               'weights','default_language','language_override','wildcardProjection'}


def file_hash(path):
    hasher=hashlib.sha256()
    with Path(path).open('rb') as stream:
        while chunk:=stream.read(1024*1024):hasher.update(chunk)
    return hasher.hexdigest()


def _secrets():
    result=[]
    for path in (ROOT/'.env',ROOT/'rag/langchain-agent/.env'):
        for key,value in dotenv_values(path).items():
            if value and len(value)>=16 and any(k in key.upper() for k in ('API_KEY','PASSWORD','SECRET','TOKEN')):
                result.append(value.encode())
    return result


def export_bundle(client,database,output,artifact_root,*,secrets=()):
    db=client[database];output=Path(output);artifact_root=Path(artifact_root)
    if output.exists():raise ValueError('交付包已存在，请指定新文件，不覆盖原包')
    if not topology_capabilities(client.admin.command('hello'))['transactions_supported']:
        raise ValueError('导出需使用支持快照事务的MongoDB副本集')
    names=sorted(n for n in db.list_collection_names() if n not in EXCLUDED and not n.startswith('system.'))
    indexes={name:[dict(i) for i in db[name].list_indexes() if i['name']!='_id_'] for name in names}
    manifest=dict(schema=1,created_at=datetime.now(timezone.utc).isoformat(),source_database=database,
        collections=[],artifacts=[],excluded_collections=sorted(EXCLUDED),active_run_archived=False,
        runtime_policy='新机器不恢复旧租约或待执行命令；当前现场保存为运行历史，重新加载订单计划开始模拟。')
    output.parent.mkdir(parents=True,exist_ok=True)
    temporary=output.with_suffix('.tmp-'+uuid4().hex)
    try:
        with ZipFile(temporary,'w',compression=ZIP_DEFLATED,compresslevel=6,allowZip64=True) as archive:
            with client.start_session() as session:
                with session.start_transaction(read_concern=ReadConcern('snapshot')):
                    head=db.operations_heads.find_one({'_id':'active'},session=session)
                    active=db.operations_states.find_one({'_id':head['state_id']},session=session) if head and head.get('state_id') else None
                    active_state=active.get('state') if active else None
                    if active_state and 'operations_runs' not in names:
                        names.append('operations_runs');indexes['operations_runs']=[]
                    for name in names:
                        member='database/'+name+'.bson';hasher=hashlib.sha256();count=0;active_seen=False
                        with archive.open(member,'w',force_zip64=True) as stream:
                            def write(doc):
                                nonlocal count
                                data=BSON.encode(doc)
                                if any(key in data for key in secrets):raise ValueError('检测到凭据，停止导出集合：'+name)
                                stream.write(data);hasher.update(data);count+=1
                            for doc in db[name].find({},session=session).batch_size(100):
                                if name=='operations_runs' and active_state and doc['_id']==active_state['run_id']:active_seen=True
                                write(doc)
                            if name=='operations_runs' and active_state and not active_seen:
                                import copy
                                state=copy.deepcopy(active_state)
                                state.update(archived_at=datetime.now(timezone.utc).timestamp(),archive_reason='项目交付时的只读现场快照')
                                write({'_id':state['run_id'],'state':state})
                                manifest['active_run_archived']=True
                        manifest['collections'].append(dict(name=name,member=member,count=count,sha256=hasher.hexdigest(),indexes=indexes[name]))
            for path in sorted(artifact_root.glob('*/*')):
                if not path.is_file():continue
                sha=path.name
                if not re.fullmatch('[a-f0-9]{64}',sha) or file_hash(path)!=sha:
                    raise ValueError('受管附件摘要不一致：'+path.name)
                data=path.read_bytes()
                if any(key in data for key in secrets):raise ValueError('附件含凭据，停止导出：'+sha)
                member='artifacts/'+sha[:2]+'/'+sha
                archive.writestr(member,data)
                manifest['artifacts'].append(dict(member=member,sha256=sha,size_bytes=len(data)))
            archive.writestr('manifest.json',json_util.dumps(manifest,ensure_ascii=False,indent=2))
        if temporary.stat().st_size>=90*1024*1024:raise ValueError('压缩包超过90MiB，请使用分包或独立附件交付，不直接推送大文件')
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    return manifest


def verify_bundle(bundle):
    with ZipFile(bundle) as archive:
        manifest=json_util.loads(archive.read('manifest.json'))
        if manifest.get('schema')!=1:raise ValueError('不支持的交付包版本')
        expected={'manifest.json'}
        artifacts={row['sha256'] for row in manifest['artifacts']}
        def references(doc):
            if isinstance(doc,list):
                for item in doc:yield from references(item)
            elif isinstance(doc,dict):
                for key,value in doc.items():
                    if key in {'artifact','details_artifact'} and isinstance(value,dict) and value.get('sha256'):
                        yield value['sha256']
                    if key=='delivery_override' and isinstance(value,str):yield value
                    yield from references(value)
        for row in manifest['collections']:
            name=row['name'];member=row['member']
            if not re.fullmatch('[A-Za-z0-9_-]+',name) or member!='database/'+name+'.bson':raise ValueError('集合路径无效')
            expected.add(member);hasher=hashlib.sha256();count=0
            with archive.open(member) as stream:
                for doc in decode_file_iter(stream):
                    count+=1;hasher.update(BSON.encode(doc))
                    for sha in references(doc):
                        if sha not in artifacts:raise ValueError('缺少业务引用的受管附件：'+sha)
            if count!=row['count'] or hasher.hexdigest()!=row['sha256']:raise ValueError('集合计数或摘要错误：'+name)
        for row in manifest['artifacts']:
            sha=row['sha256'];member=row['member']
            if not re.fullmatch('[a-f0-9]{64}',sha) or member!='artifacts/'+sha[:2]+'/'+sha:raise ValueError('附件路径无效')
            expected.add(member);hasher=hashlib.sha256();size=0
            with archive.open(member) as stream:
                while chunk:=stream.read(1024*1024):hasher.update(chunk);size+=len(chunk)
            if hasher.hexdigest()!=sha or size!=row['size_bytes']:raise ValueError('附件校验失败：'+sha)
        if set(archive.namelist())!=expected or len(archive.namelist())!=len(expected):raise ValueError('包内含未声明或重复文件')
    return manifest


def restore_bundle(client,database,bundle,artifact_root):
    from metaforge.data_foundation.artifacts import ArtifactStore
    manifest=verify_bundle(bundle);db=client[database]
    if any(not name.startswith('system.') for name in db.list_collection_names()):
        raise ValueError('目标数据库非空，拒绝覆盖；请指定新的空数据库')
    if not topology_capabilities(client.admin.command('hello'))['transactions_supported']:
        raise ValueError('目标MongoDB需要配置副本集，不能导入后再以单机模式运行业务')
    store=ArtifactStore(artifact_root)
    with ZipFile(bundle) as archive:
        for row in manifest['artifacts']:
            with archive.open(row['member']) as stream:
                if store.put(stream)['sha256']!=row['sha256']:raise ValueError('附件还原摘要错误')
        for row in manifest['collections']:
            collection=db.create_collection(row['name'])
            with archive.open(row['member']) as stream:
                batch=[]
                for doc in decode_file_iter(stream):
                    batch.append(doc)
                    if len(batch)>=200:collection.insert_many(batch);batch=[]
                if batch:collection.insert_many(batch)
            for index in row['indexes']:
                keys=list(index['key'].items())
                if any(k=='_fts' for k,_ in keys):
                    keys=[(k,'text') for k in index.get('weights',{})]
                collection.create_index(keys,**{k:v for k,v in index.items() if k in INDEX_OPTIONS})
            if collection.count_documents({})!=row['count']:raise ValueError('导入数量不一致：'+row['name'])
    return manifest


def main():
    parser=argparse.ArgumentParser(description='项目业务数据导出、校验与空库恢复')
    parser.add_argument('command',choices=['export','verify','restore'])
    parser.add_argument('--bundle',type=Path,required=True)
    parser.add_argument('--database',help='restore必须明确指定空目标库')
    parser.add_argument('--uri',help='默认读取.env的MONGO_URL')
    parser.add_argument('--artifact-root',type=Path,default=ROOT/'data/data_foundation/artifacts')
    parser.add_argument('--start-mongo',action='store_true',help='按.env配置启动项目托管副本集')
    args=parser.parse_args();load_dotenv(ROOT/'.env',override=True)
    if args.command=='verify':manifest=verify_bundle(args.bundle)
    else:
        if args.command=='restore' and not args.database:parser.error('restore必须通过--database明确目标空库')
        if args.start_mongo:
            from metaforge.data_foundation.managed_mongo import ensure_from_env
            ensure_from_env()
        config=FoundationConfig.from_env()
        from dataclasses import replace
        config=replace(config,mongo_url=args.uri or config.mongo_url,database=args.database or config.database)
        with config.sync_client() as client:
            if args.command=='export':
                manifest=export_bundle(client,config.database,args.bundle,args.artifact_root,secrets=_secrets())
                verify_bundle(args.bundle)
            else:manifest=restore_bundle(client,config.database,args.bundle,args.artifact_root)
    print(json.dumps({'command':args.command,'collections':len(manifest['collections']),
        'documents':sum(r['count'] for r in manifest['collections']),'artifacts':len(manifest['artifacts']),
        'bundle_sha256':file_hash(args.bundle)},ensure_ascii=False))


if __name__=='__main__':main()
