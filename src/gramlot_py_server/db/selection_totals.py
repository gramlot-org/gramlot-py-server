"""Aggregate a bounded arithmetic tree over the current cached selection."""

import json
import re


def totals_projection(plan, fields):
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
            return ':' + key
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

    projection = [f'SUM({expression(tree)}) AS grid_sum_{i}' for i, tree in enumerate(columns)]
    return ', '.join(projection), parameters
