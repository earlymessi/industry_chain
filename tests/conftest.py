"""pytest 全局：测试默认使用内存 Session/HITL，关闭 MCP。"""

import os

import pytest
from pathlib import Path
from uuid import uuid4


@pytest.fixture(scope="session", autouse=True)
def _test_store_defaults():
    from dotenv import dotenv_values
    from pymongo import MongoClient
    from pymongo.errors import PyMongoError
    values = dotenv_values(Path(__file__).resolve().parents[1] / '.env')
    owned_database = 'metaforge_pytest_' + uuid4().hex
    client = MongoClient(os.getenv('DF_TEST_MONGO_URI') or values.get('MONGO_URL') or 'mongodb://localhost:27017',
                         serverSelectionTimeoutMS=1000, connectTimeoutMS=1000)
    env_keys = ['SESSION_STORE', 'MCP_ENABLED', 'LLM_SUMMARIZE_ENABLED', 'METAFORGE_ENV_OVERRIDE',
                'MONGO_URL', 'MONGO_DB_NAME', 'MONGO_DB', 'DATA_FOUNDATION_MODE', 'RAG_STREAMLIT_AUTOSTART',
                'METAFORGE_PERFORMANCE_DIR']
    previous = {key: os.environ.get(key) for key in env_keys}
    os.environ["SESSION_STORE"] = "memory"
    os.environ["MCP_ENABLED"] = "0"
    os.environ["LLM_SUMMARIZE_ENABLED"] = "0"
    os.environ['METAFORGE_ENV_OVERRIDE'] = '0'
    os.environ['MONGO_URL'] = os.getenv('DF_TEST_MONGO_URI') or values.get('MONGO_URL') or 'mongodb://localhost:27017'
    os.environ['MONGO_DB_NAME'] = owned_database
    os.environ['MONGO_DB'] = owned_database
    os.environ['DATA_FOUNDATION_MODE'] = 'unified'
    os.environ['RAG_STREAMLIT_AUTOSTART'] = '0'
    os.environ['METAFORGE_PERFORMANCE_DIR'] = str(Path(__file__).resolve().parents[1] / '.integration' / ('performance-tests-' + owned_database))
    connected = False
    try:
        try:
            client.admin.command('ping')
            client[owned_database].legacy_purchased_supply.insert_one({'_id': 'state', 'state': {'materials': {}, 'deliveries': []}})
            connected = True
        except PyMongoError:
            pass  # Pure contract tests still work without a running MongoDB.
        yield
    finally:
        if connected:
            assert owned_database.startswith('metaforge_pytest_') and len(owned_database) == 49
            client.drop_database(owned_database)
        client.close()
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


@pytest.fixture(scope='session',autouse=True)
def _frozen_legacy_result_fixtures():
    # Compatibility tests must not depend on or restore the user's active data.
    from metaforge.operations import history,chain_sources
    fixture=Path(__file__).parent/'fixtures/legacy_results'
    old_directory=history.DIRECTORY
    old_source_defaults=chain_sources.route_source.__defaults__
    old_catalog_defaults=chain_sources.route_catalog.__defaults__
    history.DIRECTORY=fixture/'data/module_history'
    chain_sources.route_source.__defaults__=(fixture,)
    chain_sources.route_catalog.__defaults__=(fixture,)
    try:yield
    finally:
        history.DIRECTORY=old_directory
        chain_sources.route_source.__defaults__=old_source_defaults
        chain_sources.route_catalog.__defaults__=old_catalog_defaults
