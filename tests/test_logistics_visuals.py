"""Road display must preserve plan timing, and Pareto reports must not invent diversity."""
import json
from pathlib import Path

import pytest
import requests

from zhenjie import road_network as roads
from zhenjie.pareto_report import legacy_report, make_report


POINTS = [[120.75, 30.75], [121.5, 31.22]]
GEOMETRY = {'type': 'LineString', 'coordinates': [POINTS[0], [121.0, 30.9], POINTS[1]]}


def test_road_geometry_caches_across_calls_and_provider_changes(monkeypatch, tmp_path):
    calls = []
    class Response:
        def raise_for_status(self): pass
        def json(self): return {'code': 'Ok', 'routes': [{'geometry': GEOMETRY, 'distance': 1000, 'duration': 60}]}
    def get(url, **kwargs):
        calls.append(url)
        assert kwargs['timeout'] == (3, 6)
        return Response()
    monkeypatch.setattr(roads.requests, 'get', get)
    assert roads.route_geometry(POINTS, cache_dir=tmp_path)['source'] == 'osrm'
    assert roads.route_geometry(POINTS, cache_dir=tmp_path)['source'] == 'cache'
    assert roads.route_geometry(POINTS, base='http://localhost:5001', cache_dir=tmp_path)['source'] == 'osrm'
    assert len(calls) == 2
    assert len(list(tmp_path.glob('*.json'))) == 2


def test_road_outage_is_explicit_and_does_not_poison_persistent_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(roads, '_FAILED', {})
    def offline(*args, **kwargs): raise requests.Timeout('offline')
    monkeypatch.setattr(roads.requests, 'get', offline)
    for _ in range(2):
        with pytest.raises(ValueError, match='示意线'):
            roads.route_geometry(POINTS, cache_dir=tmp_path)
    assert not list(tmp_path.glob('*.json'))


@pytest.mark.parametrize('points', [[], [[0, 0]], [[float('nan'), 0], [1, 1]], [[181, 0], [1, 1]], [[1], [2]], 'bad'])
def test_invalid_coordinates_never_contact_routing_service(monkeypatch, tmp_path, points):
    monkeypatch.setattr(roads.requests, 'get', lambda *a, **kw: pytest.fail('unexpected request'))
    with pytest.raises((ValueError, TypeError)):
        roads.route_geometry(points, cache_dir=tmp_path)


def test_archived_map_response_keeps_history_immutable_and_uses_mounted_endpoint(tmp_path):
    from zhenjie import app as vrp
    original = '<script>var map_abc123 = L.map("map_abc123");</script>'
    path = tmp_path / 'map.html'; path.write_text(original, encoding='utf-8')
    with vrp.app.test_request_context('/api/artifact/map.html', environ_overrides={'SCRIPT_NAME': '/logistics-vrp'}):
        response = vrp._serve_artifact(tmp_path, 'map.html')
    assert 'metaforge-road-map' in response.get_data(as_text=True)
    assert '/logistics-vrp/api/road-geometry' in response.get_data(as_text=True)
    assert path.read_text(encoding='utf-8') == original


def test_map_upgrade_is_idempotent():
    original = '<script>var map_abc123 = L.map("map_abc123");</script>'
    upgraded = roads.enhance_map_html(original, '/api/road-geometry')
    assert roads.enhance_map_html(upgraded, '/api/road-geometry') == upgraded
    assert 'map.fitBounds' in upgraded and '示意线' in upgraded


def test_road_endpoint_works_for_readonly_history(monkeypatch):
    from zhenjie import app as vrp
    monkeypatch.setattr(roads, 'route_geometry', lambda points: {'source': 'cache', 'geometry': GEOMETRY})
    client = vrp.app.test_client()
    response = client.get('/api/road-geometry', query_string={'coords': json.dumps(POINTS), 'record': 'frozen-history'})
    assert response.status_code == 200 and response.json['geometry'] == GEOMETRY
    assert client.get('/api/road-geometry', query_string={'coords': '[[200,0],[0,0]]'}).status_code == 400


def test_single_pareto_point_reports_structural_limit_without_fabricating_front():
    report = make_report([(10, 20), (10, 20)], (10, 20), (10, 20), (10, 20), {'T': 1, 'N_DEPOTS': 1})
    assert report['point_count'] == 1 and report['comparison_coincident']
    assert report['points'] == [(10., 20.)]
    assert '更换同规格车辆编号' in report['message']


def test_real_pareto_front_preserves_distinct_objectives():
    report = make_report([(10, 20), (11, 10), (12, 5)], (10, 20), (11, 10), (11, 10))
    assert report['point_count'] == 3 and not report['single_point']
    assert report['title'].endswith('帕累托前沿')


def test_legacy_csv_cannot_prove_full_front_count():
    rows = [{'run_id': 0, 'scheme': scheme, 'total_cost': 10, 'var_worktime': 20}
            for scheme in ['Baseline1', 'Baseline2', 'Stage2_Balanced']]
    report = legacy_report(rows, {'T': 1, 'N_DEPOTS': 1})
    assert report['point_count'] is None and '历史结果未保存完整前沿' in report['message']


def test_legacy_one_strategy_does_not_claim_three_strategies_coincide():
    report = legacy_report([{'run_id': 0, 'scheme': 'Stage2_Balanced', 'total_cost': 10, 'var_worktime': 20}])
    assert not report.get('comparison_coincident')


def test_delivery_archive_retains_actual_pareto_report(monkeypatch, tmp_path):
    from metaforge.operations import history
    from zhenjie.result_versions import publish
    source = tmp_path / 'input' / 'zhenjie'; source.mkdir(parents=True)
    monkeypatch.setattr(history, 'DIRECTORY', tmp_path / 'history')
    (source / 'customers_day1.csv').write_text('cust_id,demand\n1,80\n', encoding='utf-8')
    for name in ['best_stage2_balanced_vehicle_route_sequence.csv', 'best_stage2_balanced_vehicle_timeline.csv']:
        (source / name).write_text('day,route\n1,0\n', encoding='utf-8')
    from zhenjie.result_versions import capture_inputs
    publish(source, capture_inputs(source), {'T': 1, 'N_DEPOTS': 1})
    report = make_report([(10, 20)], (10, 20), (10, 20), (10, 20))
    (source / 'representative_pareto_front.json').write_text(json.dumps(report), encoding='utf-8')
    record = history.archive_delivery(source)
    archived = history.delivery_dataset(record['id']) / 'zhenjie' / 'representative_pareto_front.json'
    assert json.loads(archived.read_text(encoding='utf-8'))['point_count'] == 1


def test_actual_single_point_plot_groups_identical_markers(monkeypatch, tmp_path):
    from zhenjie import shili_run2 as engine
    calls = []
    original = engine.plt.scatter
    def scatter(x, y, **kwargs):
        calls.append((x, y, kwargs.get('label')))
        return original(x, y, **kwargs)
    monkeypatch.setattr(engine.plt, 'scatter', scatter)
    output = tmp_path / 'one.png'
    engine.plot_pareto_with_baselines([(10, 20)], (10, 20), (10, 20), (10, 20), output)
    assert output.is_file()
    assert calls[-1][2] == 'Baseline1 / Baseline2 / Balanced'
    assert all(call[:2] == ([10.], [20.]) for call in calls)


def test_pareto_json_follows_representative_run_and_reloads(monkeypatch, tmp_path):
    from zhenjie import app as vrp, shili_run2 as engine
    monkeypatch.setattr(engine, 'plot_pareto_with_baselines', lambda **kw: None)
    monkeypatch.setattr(engine, 'plot_vehicle_worktime_histograms', lambda *a, **kw: None)
    cfg = {**engine.CFG, 'REP_PARETO_JSON': str(tmp_path / 'representative_pareto_front.json'), 'T': 1, 'N_DEPOTS': 1}
    engine.produce_representative_figures(0, [{'stage2': {'pareto_points': [(10, 20)], 'balanced_cost': 10,
        'balanced_var': 20, 'balanced_Ak': [0, 1]}, 'baseline1': {'cost': 10, 'var_worktime': 20, 'Ak': [0, 1]},
        'baseline2': {'cost': 10, 'var_worktime': 20, 'Ak': [0, 1]}}], cfg)
    (tmp_path / engine.CFG['RUN_SUMMARY_CSV']).write_text('scheme,total_cost_mean\nStage2_Balanced,10\n', encoding='utf-8')
    result = vrp._load_existing_results(tmp_path)
    assert result['pareto_report']['point_count'] == 1
    assert result['pareto_report']['rep_run_id'] == 0


def test_localized_chart_uses_saved_objectives_and_keeps_history_immutable(tmp_path):
    from zhenjie import app as vrp
    from zhenjie.localized_charts import _worktimes
    report={'model':'calendar_multi_trip','points':[[200,100],[300,0]],'base1':[200,100],'base2':[300,0],'chosen':[300,0],
        'solutions':[{'total_cost':200,'var_worktime':100,'vehicle_trips':[2,0],
            'routes':[{'vehicle_id':1,'loading_start_min':0,'end_time_min':10},
                      {'vehicle_id':1,'loading_start_min':20,'end_time_min':30}]},
                     {'total_cost':300,'var_worktime':0,'vehicle_trips':[1,1],
            'routes':[{'vehicle_id':1,'loading_start_min':0,'end_time_min':10},
                      {'vehicle_id':2,'loading_start_min':20,'end_time_min':30}]}]}
    assert _worktimes(report)=={'Baseline1':[20.,0.],'Baseline2':[10.,10.],'Stage2_Balanced':[10.,10.]}
    raw=json.dumps(report);(tmp_path/'representative_pareto_front.json').write_text(raw,encoding='utf-8')
    for name in ['representative_pareto_front.png','representative_vehicle_worktime_hist.png']:
        (tmp_path/name).write_bytes(b'original historical artifact')
        with vrp.app.test_request_context('/api/artifact/'+name):
            response=vrp._serve_artifact(tmp_path,name)
        assert response.mimetype=='image/png' and response.get_data().startswith(b'\x89PNG')
        assert (tmp_path/name).read_bytes()==b'original historical artifact'
    assert (tmp_path/'representative_pareto_front.json').read_text(encoding='utf-8')==raw


def test_localized_histogram_does_not_guess_missing_baseline_vehicle_loads():
    from zhenjie.localized_charts import _worktimes
    assert _worktimes({'base1':[10,20],'base2':[20,10],'chosen':[15,15],'solutions':[]}) is None
