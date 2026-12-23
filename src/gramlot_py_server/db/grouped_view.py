# Copyright 2026 Softwell S.r.l. - SPDX-License-Identifier: Apache-2.0
"""Group an authorized Asqueel cached selection without moving its keys to the client."""
import re
from uuid import uuid4

from genro_bag import Bag


class _GroupedSelection:
    """One PageStore's current group window. Only the server supplies SQL and cache identity."""

    def __init__(self, fields):
        self.fields = tuple(fields)
        if not self.fields or any(not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', f) for f in self.fields):
            raise ValueError('Expected declared column aliases')
        self.clear()

    def clear(self):
        self._window = None
        self._keys = {}
        self._dimensions = ()
        self._revision = None

    def update_store(self, target, cached, revision, **options):
        """Publish only changed windows, preserving the selected rows on detail requests."""
        result = self.window(cached, revision, **options)
        if not options['opened']:
            target.set_item('rows', Bag())
            target.set_item('total', 0)
        elif 'rows' in result:
            target.set_item('rows', result['rows'])
            target.set_item('total', result['total'])
        target.set_item('details', result['details'])
        target.set_item('count', result['count'])

    def window(self, cached, revision, *, opened, dimension, metric, offset, selected,
               start=0, limit=50, where=None, sqlparams=None):
        """Refresh the group window only when its source or controls change."""
        if type(opened) is not bool:
            raise ValueError('Invalid panel state')
        result = Bag()
        if not opened:
            self.clear()
            selected = []
        else:
            if not isinstance(metric, str):
                raise ValueError('Invalid measure')
            signature = (revision, dimension, metric, offset)
            if signature != self._window:
                operation, separator, field = metric.partition(':')
                rows, total = self.groups(cached, revision, [dimension], operation=operation,
                                          measure=field if separator else None, offset=offset,
                                          where=where, sqlparams=sqlparams)
                self._window = signature
                result.set_item('rows', rows)
                result.set_item('total', total)
                selected = []
        details, total = self.details(cached, revision, selected, offset=start, limit=limit,
                                      where=where, sqlparams=sqlparams)
        records = Bag()
        for index, row in enumerate(details, start):
            records.set_item(f'r{index}', None, _attributes=dict(row.items()))
        result.set_item('details', records)
        result.set_item('count', total)
        return result

    def groups(self, cached, revision, dimensions, *, operation='count', measure=None,
               offset=0, limit=50, where=None, sqlparams=None):
        self.clear()
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError('Invalid group window')
        if not isinstance(dimensions, (list, tuple)) or not dimensions or any(
                not isinstance(f, str) or f not in self.fields for f in dimensions
        ) or len(set(dimensions)) != len(dimensions):
            raise ValueError('Invalid grouping columns')
        allowed = {m['name']: m['dtype'] for m in cached.metadata
                   if m['kind'] != 'technical' and m['name'] in self.fields}
        if not all(f in allowed for f in dimensions):
            raise ValueError('Grouping field unavailable in this selection')
        expressions = [f'${field}' for field in dimensions]
        columns = [f'{expr} AS dim{i}' for i, expr in enumerate(expressions)]
        columns.append('COUNT(*) AS nrows')
        if operation != 'count':
            if (operation not in ('sum', 'avg', 'min', 'max') or not isinstance(measure, str)
                    or allowed.get(measure) not in ('I', 'L', 'N', 'R')):
                raise ValueError('Invalid numeric aggregate')
            columns.append(f'{operation.upper()}(${measure}) AS amount')
        elif measure is not None:
            raise ValueError('Row count does not take a measure')
        query = cached.query(columns=', '.join(columns), group_by=', '.join(expressions),
                             order_by=', '.join(expressions), where=where,
                             sqlparams=dict(sqlparams or {}), offset=offset, limit=limit)
        total = query.count()
        rows = Bag()
        keys = {}
        window = uuid4().hex
        for i, row in enumerate(query.fetch(row_factory=dict)):
            label = f'g{window}_{i}'
            keys[label] = tuple(row[f'dim{j}'] for j in range(len(dimensions)))
            rows.set_item(label, None, _attributes=dict(row.items()))
        self._keys = keys
        self._revision = revision
        self._dimensions = tuple(dimensions)
        return rows, total

    def detail_filter(self, revision, selected, *, where=None, sqlparams=None):
        """Intersect the active filter with complete group tuples, including SQL NULL."""
        params = dict(sqlparams or {})
        if not isinstance(selected, list) or len(selected) > len(self._keys):
            raise ValueError('Invalid group selection')
        if not selected:
            return where, params
        if revision != self._revision:
            raise ValueError('Selection changed')
        groups = []
        for i, label in enumerate(selected):
            if not isinstance(label, str) or label not in self._keys:
                raise ValueError('Unknown group')
            terms = []
            for j, (field, value) in enumerate(zip(self._dimensions, self._keys[label], strict=True)):
                if value is None:
                    terms.append(f'${field} IS NULL')
                else:
                    name = f'grp_{i}_{j}'
                    if name in params:
                        raise ValueError('Group parameter collision')
                    params[name] = value
                    terms.append(f'${field} = :{name}')
            groups.append('(' + ' AND '.join(terms) + ')')
        clause = '(' + ' OR '.join(groups) + ')'
        return (f'({where}) AND {clause}' if where else clause), params

    def details(self, cached, revision, selected, *, offset=0, limit=50, where=None, sqlparams=None, sort=()):
        """Read a window of the main grid, retaining the cache search and the original filter."""
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError('Invalid detail window')
        where, params = self.detail_filter(revision, selected, where=where, sqlparams=sqlparams)
        allowed = {m['name'] for m in cached.metadata if m['kind'] != 'technical'}
        if not set(self.fields) <= allowed:
            raise ValueError('Detail field unavailable in this selection')
        ordering = []
        for field, direction in sort:
            if field not in self.fields or direction not in ('ASC', 'DESC'):
                raise ValueError('Invalid detail ordering')
            ordering.append(f'${field} {direction}')
        query = cached.query(columns=', '.join(f'${f}' for f in self.fields),
                             order_by=', '.join(ordering) or None,
                             where=where, sqlparams=params, offset=offset, limit=limit)
        return query.fetch(row_factory=dict), query.count()


def _left_opener(bar):
    bar.menuline(caption='Group by', icon='panel-left', labelPosition='tooltip',
                 checked='^.groups.open', action="this.SET('.groups.open', !this.GET('.groups.open'))")


def _group_panel(frame, columns):
    """The host binds group requests and the selected labels to its existing PageStore."""
    frame.dataSetter('.groups.open', False)
    frame.dataFormula('.groups.hidden', '!open', open='^.groups.open', _init=True)
    left = frame.left
    left.set_attr(dict(width='340px', splitter=True, hidden='^.groups.hidden'))
    panel = left.div(datapath='.groups', display='flex', flex_direction='column',
                     height='100%', min_height=0, gap='6px', padding='8px', box_sizing='border-box')
    panel.dataSetter('.rows', Bag())
    panel.dataSetter('.offset', 0)
    panel.dataSetter('.total', 0)
    panel.dataSetter('.dimension', columns[0][0])
    panel.dataSetter('.metric', 'count')
    group = panel.select(value='^.dimension', lbl='Group by')
    metric = panel.select(value='^.metric', lbl='Measure')
    metric.option('Row count', value='count')
    for field, caption, dtype in columns:
        group.option(caption, value=field)
        if dtype in ('I', 'L', 'N', 'R'):
            for op, label in [('sum', 'Sum'), ('avg', 'Average'), ('min', 'Minimum'), ('max', 'Maximum')]:
                metric.option(f'{label} · {caption}', value=f'{op}:{field}')
    panel.dataController("this.SET('.offset', 0); this.SET('.selected', []);",
                         dimension='^.dimension', metric='^.metric', opened='^.open')
    panel.dataController("this.SET('.selected', [])", offset='^.offset')
    panel.dataFormula('.first', 'offset === 0', offset='^.offset', _init=True)
    panel.dataFormula('.last', 'offset + 50 >= total', offset='^.offset', total='^.total', _init=True)
    grid = panel.grid(storepath='.rows', rowMode='attributes', selectedPkeys='^.selected',
                      selectionMode='multi', flex=1, min_height=0)
    struct = grid.struct()
    struct.column('dim0', name='Group', width='45%')
    struct.column('nrows', name='Rows', dtype='L', width='22%')
    struct.column('amount', name='Value', dtype='N', width='33%')
    nav = panel.menu(presentation='bar', aria_label='Group pages')
    nav.menuline(caption='Previous', disabled='^.first', action="this.SET('.offset', this.GET('.offset') - 50)")
    nav.spacer(flex=1)
    nav.menuline(group=True).span('^.total', mask='Groups: {}')
    nav.spacer(flex=1)
    nav.menuline(caption='Next', disabled='^.last', action="this.SET('.offset', this.GET('.offset') + 50)")
    return panel
