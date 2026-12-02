"""Reject invalid native KDCEA inputs before writing solver files or starting work."""
import math


def _number(value, label, *, positive=False):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f'{label}必须是有效数值') from None
    if not math.isfinite(number) or number < 0 or (positive and number <= 0):
        raise ValueError(f'{label}必须是{"正" if positive else "非负"}有限数值')
    return number


def validate_solver_inputs(order_pairs, items, products, vehicles):
    ids = [str(oid) for oid, _ in order_pairs]
    if len(set(ids)) != len(ids):
        raise ValueError('请勿重复提交同一订单')
    if not vehicles:
        raise ValueError('请先配置配送车辆')
    max_capacity = max(_number(v.get('capacity'), '车辆容量', positive=True) for v in vehicles)
    catalog = {str(p['product_id']): p for p in products}
    for vehicle in vehicles:
        from metaforge.services.vehicle_availability import available_at
        available_at(vehicle.get('available_at'))
        for field in ('constcost', 'varcost'):
            _number(vehicle.get(field), f'车辆{vehicle.get("vehicle_id")}的成本')
    for oid in ids:
        lines = items.get(oid, [])
        if not lines:
            raise ValueError(f'订单{oid}缺少商品明细')
        load = 0
        for line in lines:
            pid = str(line.get('product_id'))
            if pid not in catalog:
                raise ValueError(f'订单{oid}的产品{pid}不存在，请先维护产品参数')
            product = catalog[pid]
            qty = _number(line.get('quantity'), f'订单{oid}数量', positive=True)
            if not qty.is_integer():
                raise ValueError(f'订单{oid}数量必须为整数台')
            pallet = _number(product.get('pallet'), f'产品{pid}托盘占用', positive=True)
            _number(product.get('takt'), f'产品{pid}加工时长', positive=True)
            _number(product.get('pc'), f'产品{pid}生产成本')
            load += qty * pallet
        if load > max_capacity + 1e-7:
            raise ValueError(f'订单{oid}需要{load:g}个托盘位，最大单车容量为{max_capacity:g}。'
                '当前订单算法按整单分配车辆，请拆分该订单或配置足够容量的车辆后重算；增加车辆数量不能解决单笔超载。')


def assert_snapshot_current(snapshot, orders, items, products, vehicles):
    """Do not synchronize an old objective against inputs edited during search."""
    from metaforge.services.order_dates import absolute_date
    by_id = {str(o['order_id']): o for o in orders}
    def lines(rows):
        return sorted((str(i['product_id']), float(i['quantity'])) for i in rows)
    changed = False
    for frozen in snapshot['orders']:
        oid = str(frozen['order_id'])
        current = by_id.get(oid)
        if not current or str(current['customer_id']) != str(frozen['customer_id']):
            changed = True; break
        changed |= any(absolute_date(current[a]) != absolute_date(frozen[b]) for a,b in [
            ('order_time_start','window_start'),('order_time_end','window_end')])
        changed |= lines([i for i in items if str(i['order_id']) == oid]) != lines(frozen['items'])
    def specs(rows, key, fields):
        return sorted((str(r[key]), *(round(float(r[name]) * scale,9) for name,scale in fields)) for r in rows)
    params = snapshot['parameters']
    changed |= specs(products,'product_id',[('takt',60),('pc',1),('pallet',1)]) != specs(params['products'],'product_id',[('takt_minutes',1),('production_cost',1),('pallet',1)])
    changed |= specs(vehicles,'vehicle_id',[('capacity',1),('constcost',1),('varcost',1)]) != specs(params['vehicles'],'vehicle_id',[('capacity',1),('fixed_cost',1),('variable_cost',1)])
    from metaforge.services.vehicle_availability import available_at
    changed |= sorted((str(v['vehicle_id']), available_at(v.get('available_at')) or '') for v in vehicles) != sorted(
        (str(v['vehicle_id']), available_at(v.get('available_at')) or '') for v in params['vehicles'])
    if changed:
        raise ValueError('计算期间订单或产品/车辆参数已修改，订单结果已留存，但不能与现行数据混合下发；请按新参数重新计算')
