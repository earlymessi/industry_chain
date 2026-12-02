"""Cached road geometry for display; never changes published scheduling matrices."""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import threading
import time
from uuid import uuid4

import requests

DEFAULT_BASE = 'https://router.project-osrm.org'
CACHE_DIR = Path(__file__).resolve().parents[1] / 'data' / 'road_geometry'
_LOCK = threading.Lock()
_FAILED = {}


def coordinates(value):
    if not isinstance(value, list) or not 2 <= len(value) <= 100:
        raise ValueError('路线需要2至100个经纬度点')
    result = []
    for point in value:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise ValueError('经纬度格式错误')
        lon, lat = map(float, point)
        if not math.isfinite(lon) or not math.isfinite(lat) or not (-180 <= lon <= 180 and -90 <= lat <= 90):
            raise ValueError('经纬度超出范围')
        result.append([round(lon, 6), round(lat, 6)])
    return result


def _valid_geometry(geometry):
    if not isinstance(geometry, dict) or geometry.get('type') != 'LineString':
        return False
    points = geometry.get('coordinates')
    return isinstance(points, list) and len(points) >= 2 and all(
        isinstance(p, list) and len(p) == 2 and all(isinstance(v, (int, float)) and math.isfinite(v) for v in p)
        and -180 <= p[0] <= 180 and -90 <= p[1] <= 90 for p in points)


def route_geometry(points, *, base=None, cache_dir=None):
    points = coordinates(points)
    base = (base or os.getenv('LOGISTICS_OSRM_BASE') or DEFAULT_BASE).rstrip('/')
    key = hashlib.sha256(json.dumps([base, 'driving', points], separators=(',', ':')).encode()).hexdigest()
    target = Path(cache_dir or CACHE_DIR) / (key + '.json')
    # Serialize cache misses: the public routing service should not receive a burst
    # when several browser frames load the same published plan.
    with _LOCK:
        try:
            cached = json.loads(target.read_text(encoding='utf-8'))
            if _valid_geometry(cached.get('geometry')):
                return {**cached, 'source': 'cache'}
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        if _FAILED.get(key, 0) > time.monotonic():
            raise ValueError('道路接口暂不可用，稍后重试；当前显示示意线')
        try:
            path = ';'.join(f'{lon},{lat}' for lon, lat in points)
            response = requests.get(f'{base}/route/v1/driving/{path}',
                params={'overview': 'full', 'geometries': 'geojson', 'steps': 'false'}, timeout=(3, 6))
            response.raise_for_status()
            data = response.json()
            routes = data.get('routes') or []
            if data.get('code') != 'Ok' or not routes or not _valid_geometry(routes[0].get('geometry')):
                raise ValueError('这些配送点之间没有可用道路路线')
            result = {'geometry': routes[0]['geometry'], 'source': 'osrm',
                      'distance_m': routes[0].get('distance'), 'duration_s': routes[0].get('duration')}
        except (requests.RequestException, ValueError, TypeError, KeyError) as exc:
            # A short negative cache prevents repeated requests on every iframe reload.
            if len(_FAILED) > 1024:
                _FAILED.clear()
            _FAILED[key] = time.monotonic() + 30
            raise ValueError('道路接口暂不可用，当前显示示意线') from exc
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix('.' + uuid4().hex + '.tmp')
        try:
            temporary.write_text(json.dumps(result, separators=(',', ':')), encoding='utf-8')
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
        return result


def enhance_map_html(html, endpoint):
    """Upgrade archived straight-line maps in the response, without rewriting history."""
    if 'metaforge-road-map' in html:
        return html
    match = re.search(r'var\s+(map_[a-f0-9]+)\s*=\s*L\.map\(', html)
    if not match:
        return html
    controls = re.findall(r'(?:var|let|const)\s+(layer_control_[a-f0-9]+)\s*=\s*L\.control\.layers\(', html)
    script = r'''
<script id="metaforge-road-map">
document.addEventListener('DOMContentLoaded', async function () {
    const map = window[MAP_NAME];
    if (!map || typeof L === 'undefined') return;
    // Older Folium exports enabled every base layer. The last (HTTP Gaode)
    // covered the others, leaving a grey map and also mixing GCJ-02 with WGS84.
    const bases = Object.keys(window).filter(k => k.startsWith('tile_layer_'))
        .map(k => window[k]).filter(x => x instanceof L.TileLayer);
    const controls = MAP_CONTROLS;
    const usable = bases.filter(b => /tile\.openstreetmap\.org/.test(b._url || ''));
    for (const base of bases) {
        map.removeLayer(base);
        // CARTO now serves API-key placeholder images on unauthenticated tiles.
        if (!usable.includes(base)) controls.forEach(c => c.removeLayer(base));
    }
    const primary = usable[0];
    if (primary) primary.addTo(map);
    const routes = [], bounds = L.latLngBounds([]), visited = new Set();
    function visit(layer) {
        if (visited.has(layer)) return;
        visited.add(layer);
        if (layer instanceof L.Polyline) {
            const points = layer.getLatLngs();
            if (points.length && points[0].lat !== undefined) {
                points.forEach(p => bounds.extend(p)); routes.push(layer);
            }
        } else if (layer.getLatLng) bounds.extend(layer.getLatLng());
        if (layer.eachLayer) layer.eachLayer(visit);
    }
    // Include initially hidden days as well as visible layers.
    Object.keys(window).filter(k => k.startsWith('feature_group_')).forEach(k => {
        if (window[k] && window[k].eachLayer) visit(window[k]);
    });
    map.eachLayer(visit);
    if (bounds.isValid()) map.fitBounds(bounds, {padding: [35, 35], maxZoom: 13});
    const status = L.control({position: 'bottomleft'});
    let box;
    status.onAdd = () => {
        box = L.DomUtil.create('div');
        box.style.cssText = 'background:white;padding:8px 12px;border-radius:4px;max-width:340px;font:13px sans-serif;box-shadow:0 1px 5px #999';
        box.textContent = '正在加载道路路线…'; return box;
    };
    status.addTo(map);
    let roads = 0, fallback = 0;
    map.attributionControl.addAttribution('Routing © OSRM / OpenStreetMap');
    for (const route of routes) {
        const points = route.getLatLngs();
        // Detailed road polylines in older real-network snapshots need no replacement.
        if (points.length > 100) { roads++; continue; }
        try {
            const url = new URL(ENDPOINT, location.href);
            url.searchParams.set('coords', JSON.stringify(points.map(p => [p.lng, p.lat])));
            const response = await fetch(url);
            const data = await response.json();
            if (!response.ok || !data.geometry) throw new Error('road unavailable');
            const path = data.geometry.coordinates.map(p => [p[1], p[0]]);
            route.setLatLngs(path); route.setStyle({dashArray: null});
            path.forEach(p => bounds.extend(p)); roads++;
        } catch (_) {
            route.setStyle({dashArray: '7 7'}); fallback++;
            const tip = route.getTooltip();
            route.bindTooltip((tip ? tip.getContent() : '') + ' · 示意线（道路未加载）');
        }
        box.textContent = `道路路线 ${roads}/${routes.length}` + (fallback ? ` · ${fallback}条示意线` : '');
    }
    if (bounds.isValid()) map.fitBounds(bounds, {padding: [35, 35], maxZoom: 13});
    box.textContent = (routes.length ? `道路路线 ${roads}/${routes.length}` : '暂无配送路线')
        + (fallback ? ` · ${fallback}条示意线，道路服务暂不可用` : '')
        + '。计划时刻以调度结果为准。';
});
</script>
'''.replace('MAP_NAME', json.dumps(match[1])).replace('MAP_CONTROLS', '[' + ','.join(controls) + ']')
    script = script.replace('ENDPOINT', json.dumps(endpoint))
    return html + script
