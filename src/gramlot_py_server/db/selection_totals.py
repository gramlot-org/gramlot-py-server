"""Aggregate a bounded arithmetic tree over the current cached selection."""

import json
import re


def totals_projection(plan, fields, *, aggregate=True):
    """Identifiers are server-owned projection aliases. Values never become SQL."""
    if not isinstance(plan, str) or len(plan) > 32768:
        raise ValueError('Invalid totals request')
    columns = json.loads(plan)
    if not isinstance(columns, list) or not 1 <= len(columns) <= 64:
        raise ValueError('Invalid number of totals')
    parameters = {}
    remaining = 512

    def expression(node, depth=0):
        nonlocal remaining
        remaining -= 1
        if depth > 24 or remaining < 0 or not isinstance(node, dict):
            raise ValueError('Formula too complex')
        kind, value = node.get('kind'), node.get('value')
        if kind == 'name' and isinstance(value, str) and value in fields:
            alias = fields[value]
            if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', alias):
                raise ValueError('Invalid projection alias')
            return '$' + alias
        if kind == 'number' and isinstance(value, str) and re.fullmatch(r'(?:[0-9]{1,18}(?:[.][0-9]{0,16})?|[.][0-9]{1,16})', value):
            from decimal import Decimal
            key = 'grid_literal_' + str(len(parameters))
            parameters[key] = Decimal(value)
            return 'CAST(:' + key + ' AS NUMERIC)'
        op = node.get('operator')
        if kind == 'unary' and op in ('+', '-'):
            return '(' + op + expression(node.get('child'), depth+1) + ')'
        if kind == 'binary' and op in ('+', '-', '*', '/', '%'):
            left = expression(node.get('left'), depth+1)
            right = expression(node.get('right'), depth+1)
            if op in ('/', '%'):
                right = f'NULLIF({right}, 0)'
            if op == '/':
                left = f'(1.0 * {left})'
            return f'({left} {op} {right})'
        raise ValueError('Unsupported field or expression for a selection total')

    project = 'SUM' if aggregate else ''
    projection = [f'{project}({expression(tree)}) AS grid_sum_{i}' for i, tree in enumerate(columns)]
    return ', '.join(projection), parameters


def closing_totals(cached, plan, fields, dimensions, order, where, params, subtotal, start, count, total):
    """Walk backwards to the first open run, retaining only this window's closures."""
    if (not isinstance(subtotal, list) or not 1 <= len(subtotal) <= 64
            or len(set(subtotal)) != len(subtotal) or not set(subtotal) <= dimensions.keys()
            or type(start) is not int or type(count) is not int or start < 0
            or not 1 <= count <= 2000 or start + count > total):
        raise ValueError('Invalid subtotal window')
    columns, literals = totals_projection(plan, fields, aggregate=False)
    names = [f'grid_sum_{i}' for i in range(len(json.loads(plan)))]
    columns += ', ' + ', '.join('$' + dimensions[f] + ' AS dimension_' + str(i) for i, f in enumerate(subtotal))
    result, runs = {}, {}
    end = start + count
    stop = min(total, end + 1)
    while stop:
        offset = max(0, stop - 2048)
        records = cached.query(columns=columns, where=where, sqlparams={**params, **literals},
                               order_by=order, offset=offset, limit=stop-offset).fetch(row_factory=dict)
        if len(records) != stop - offset:
            raise ValueError('Selection changed')
        for position in reversed(range(offset, stop)):
            row = records[position-offset]
            for i, field in enumerate(subtotal):
                value = row['dimension_' + str(i)]
                if field not in runs or runs[field][0] != value:
                    sums = [0] * len(names)
                    runs[field] = (value, sums, position)
                    if start <= position < end:
                        result.setdefault(str(position), []).append(dict(field=field, values=sums))
                for j, name in enumerate(names):
                    runs[field][1][j] += row[name] or 0
            if position < start and all(run[2] < start or run[2] >= end for run in runs.values()):
                return result
        stop = offset
    return result
