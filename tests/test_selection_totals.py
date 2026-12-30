"""Projection and branch checks for the virtual selection."""
import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from gramlot_py_server.db.group_report import _GroupControls
from gramlot_py_server.db.selection_totals import totals_projection


def test_totals_use_authorized_aliases_and_bound_literals():
    plan = [dict(kind='binary', operator='/', left=dict(kind='name', value='amount'),
                 right=dict(kind='number', value='2.5'))]
    sql, params = totals_projection(json.dumps(plan), {'amount': 'line_total'})
    assert sql == 'SUM(((1.0 * $line_total) / NULLIF(CAST(:grid_literal_0 AS NUMERIC), 0))) AS grid_sum_0'
    assert params == {'grid_literal_0': Decimal('2.5')}


@pytest.mark.parametrize('tree', [dict(kind='name', value='missing'), dict(kind='number', value='NaN'),
                                  dict(kind='call'), dict(kind='binary', operator='**')])
def test_totals_reject_invalid_nodes(tree):
    with pytest.raises(ValueError):
        totals_projection(json.dumps([tree]), {'amount': 'line_total'})


def test_branch_selection_uses_known_keys_and_clears_detail_filter():
    calls = []
    store = SimpleNamespace(_selected=[], _report=SimpleNamespace(branches={'known': ('state', None)}))
    store._refresh_detail = lambda: calls.append(store._selected)
    for keys in (['unknown'], ['known'], ['known'], []):
        _GroupControls.selection_branch(store, None, keys=keys)
    assert calls == [['known'], []]
