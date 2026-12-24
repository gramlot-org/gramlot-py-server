# Copyright 2026 Softwell S.r.l. - SPDX-License-Identifier: Apache-2.0
"""Server-side report for an authorized Asqueel projection."""
import json
from uuid import uuid4
from decimal import Decimal
from genro_bag import Bag
from .grouped_view import _GroupedSelection

_DATE_PARTS = frozenset("YYYY YY MM Q TMMonth TMMon DD TMDay TMDy D ID W WW IW".split())
_TIME_PARTS = frozenset("HH HH12 HH24 MI".split())


def _date_pattern(item, dtype):
    parts = item.get('pattern', '').split('-')
    allowed = _DATE_PARTS if dtype == 'D' else _DATE_PARTS | _TIME_PARTS
    if not 1 <= len(parts) <= 8 or not set(parts) <= allowed:
        raise ValueError('Invalid date format')
    return '-'.join(parts)




def _structure(columns):
    cells = Bag()
    for field, name, dtype, width, options in columns:
        cells.set_item(field, None, tag='cell', field=field, name=name, dtype=dtype,
                       width=width, **options)
    return Bag(dict(view_0=Bag(dict(rows_0=cells)), info=Bag(dict(columnsets=Bag()))))


class _Report(_GroupedSelection):
    def __init__(self, columns):
        super().__init__(f for f, _, _ in columns)
        self.types = {f: t for f, _, t in columns}
        self.plan = []
        self.branches = {}
        self._previous_groups = {}

    def validate(self, plan):
        if not isinstance(plan, list) or not 1 <= len(plan) <= 16:
            raise ValueError('Choose between one and sixteen fields')
        dimensions = set()
        for item in plan:
            field, mode = item['field'], item['mode']
            if field not in self.types:
                raise ValueError('This column is outside the current selection.')
            dtype = self.types[field]
            allowed = {'break', 'join', 'distinct'}
            if dtype in ('I', 'L', 'N', 'R'):
                allowed.update(('sum', 'avg', 'min', 'max'))
            if dtype in ('D', 'DH', 'DHZ'):
                allowed.update(('year', 'month', 'day', 'date'))
            if mode not in allowed or not item['caption'].strip() or len(item['caption']) > 80:
                raise ValueError('Invalid field or operation')
            if mode in ('break', 'join', 'year', 'month', 'day', 'date'):
                key = (field, 'break' if mode == 'join' else mode)
                if mode == 'date':
                    key = (field, _date_pattern(item, dtype))
                if key in dimensions or (not dimensions and (mode == 'join' or item.get('noBreak'))):
                    raise ValueError('A level must be unique and have a parent before joining')
                dimensions.add(key)
            if item.get('minimum') not in ('', None) and item.get('maximum') not in ('', None):
                if Decimal(str(item['minimum'])) > Decimal(str(item['maximum'])):
                    raise ValueError('Minimum exceeds maximum')
            for k in ('minimum', 'maximum'):
                if item.get(k) not in ('', None) and not Decimal(str(item[k])).is_finite():
                    raise ValueError('Invalid threshold')
        if not dimensions:
            raise ValueError('Keep at least one grouping level')

    def _reload_projection(self, cached, adapter, tree, where, params, offset=0):
        """Recompute aggregates and open branches, retaining identities by grouping tuple."""
        paths = {token: path for path, (token, _) in self.paths.items()}
        previous = {values: (token, paths.get(token)) for token, values in self.branches.items()}
        loaded = sorted(self.loaded, key=lambda path: path.count('/'))
        self._previous_groups = previous
        try:
            _, rows, meta = self.render(cached, adapter, self.plan, tree, where, params, offset=offset)
            for path in loaded:
                if path not in self.paths:
                    continue
                _, children, labels = self.render(cached, adapter, self.plan, True, where, params, parent_path=path)
                for label in labels:
                    meta.set_item(label.label, label.value.deepcopy())
                if not len(children):
                    meta[path].set_item('hasChildren', False)
                for child in children:
                    rows.set_item(child.label, None, _attributes=child.attr)
            return rows, meta
        finally:
            self._previous_groups = {}

    def render(self, cached, adapter, plan, tree, where=None, params=None, *, offset=0, parent_path=None):
        self.validate(plan)
        available = {m['name'] for m in cached.metadata if m['kind'] != 'technical'}
        if not set(self.fields) <= available:
            raise ValueError('Missing projected field')
        levels, measures, having = [], [], []
        bindings = dict(params or {})
        for i, item in enumerate(plan):
            mode, field = item['mode'], '$' + item['field']
            if mode in ('sum', 'avg', 'min', 'max', 'distinct'):
                expr = f'COUNT(DISTINCT {field})' if mode == 'distinct' else f'{mode.upper()}({field})'
                measures.append((expr, item))
                if item.get('nonzero'):
                    having.append(expr + ' <> 0')
                for k, op in [('minimum', '>='), ('maximum', '<=')]:
                    if item.get(k) not in (None, ''):
                        name = f'bound_{i}_{k}'
                        bindings[name] = Decimal(str(item[k]))
                        having.append(f'{expr} {op} :{name}')
                continue
            if mode in ('year', 'month', 'day'):
                field = adapter.extract_part(mode.upper(), field)
            if mode == 'date':
                pattern = _date_pattern(item, self.types[item['field']])
                field = f"TO_CHAR({field}, '{pattern}')"
            if mode != 'join' and not (mode == 'date' and item.get('noBreak')):
                levels.append([])
            levels[-1].append((field, item))

        dims = [pair for level in levels for pair in level]
        columns = [('path', 'Group', 'T', '62%', dict(hierarchical='/'))] if tree else [
            (f'd{i}', item['caption'], 'T', '145px', {'white_space':'normal'}) for i, (_, item) in enumerate(dims)]

        columns.extend((f'm{i}', item['caption'], 'L' if item['mode'] == 'distinct' else 'N',
                        '114px', {} if item['mode'] == 'distinct' else {'format': '#,##0.00'})
                       for i, (_, item) in enumerate(measures))
        columns.append(('nrows', 'Cnt', 'L', '72px', {'format':'#,##0'}))
        rows, meta, branches, paths = Bag(), Bag(), {}, {}
        serial = uuid4().hex[:12]
        depth = 0 if tree else len(levels) - 1
        if parent_path is not None:
            if not tree or parent_path not in self.paths or plan != self.plan:
                raise ValueError('Group expired')
            token, parent_depth = self.paths[parent_path]
            depth = parent_depth + 1
            if depth >= len(levels) or parent_path in self.loaded:
                raise ValueError('Branch already complete')
            clause, values = self.branch_filter([token])
            bindings.update(values)
            where = f'({where}) AND ({clause})' if where else clause
        length = sum(map(len, levels[:depth + 1]))
        level = levels[depth]
        exprs = [pair[0] for pair in dims[:length]]
        projection = [f'{e} AS d{i}' for i, e in enumerate(exprs)] + ['COUNT(*) AS nrows']
        projection.extend(f'{e} AS m{i}' for i, (e, _) in enumerate(measures))
        ordered = []
        for prefix, pairs in [('d', dims[:length]), ('m', measures)]:
            for index, (_, item) in enumerate(pairs):
                priority = item.get('sort', 0)
                if type(priority) is not int:
                    raise ValueError('Invalid sort priority')
                if priority:
                    direction = 'DESC' if priority < 0 else 'ASC'
                    ordered.append((abs(priority), f'{prefix}{index} {direction}'))
        order = [alias for _, alias in sorted(ordered)]
        query = cached.query(columns=', '.join(projection), group_by=', '.join(exprs),
                             order_by=', '.join(order + exprs), where=where, sqlparams=bindings,
                             having=' AND '.join(having) or None)
        result = query.fetch(row_factory=dict)
        if parent_path is None:
            self.total = len(result)
            self._flat = None
        if not tree:
            self._flat = (result, serial, exprs, dims, self._previous_groups)
            self.plan, self.branches, self.paths, self.loaded = plan, {}, {}, set()
            return _structure(columns), self._flat_rows(offset, 200), meta
        for row in result:
            values = tuple(row[f'd{i}'] for i in range(length))
            token = f'g{serial}_{len(branches)}'
            def display(j):
                return str(values[j]) if values[j] is not None else (dims[j][1].get('empty') or '—')
            parent = values[:-len(level)]
            part = f'p{serial}_{len(paths)}'
            path = parent_path + '/' + part if parent_path else part
            token, path = self._previous_groups.get(tuple(zip(exprs, values)), (token, path))
            paths[path] = (token, depth)
            row['path'] = path
            title = ' · '.join(display(j) for j in range(len(parent), length))
            meta.set_item(path, Bag(dict(caption=title, hasChildren=depth < len(levels)-1, background='color-mix(in srgb, #f8de52 14%, var(--gramlot-surface, Canvas))' if depth==0 else None,
                                         color='var(--gramlot-success, #31753b)' if 0 < depth < len(levels)-1 else None)))
            if depth < len(levels)-1:
                for i, (_, item) in enumerate(measures):
                    if not item.get('totalize', True):
                        row.pop(f'm{i}')
            branches[token] = tuple(zip(exprs, values))
            rows.set_item(token, None, _attributes=row)
        if parent_path is None:
            self.plan, self.branches = plan, branches
            self.paths, self.loaded = paths, set()
        else:
            self.paths.update(paths)
            self.branches.update(branches)
            self.loaded.add(parent_path)
        return _structure(columns), rows, meta

    def _flat_rows(self, start, count):
        """One aggregate per plan. Only send the visible rows to the Grid."""
        result, serial, exprs, dims, previous = self._flat
        rows = Bag()
        for index, source in enumerate(result[start:start + count], start):
            token = f'g{serial}_{index}'
            row = dict(source)
            values = tuple(row[f'd{j}'] for j in range(len(exprs)))
            token, _ = previous.get(tuple(zip(exprs, values)), (token, None))
            self.branches[token] = tuple(zip(exprs, values))
            for j, value in enumerate(values):
                row[f'd{j}'] = str(value) if value is not None else (dims[j][1].get('empty') or '—')
            rows.set_item(token, None, _attributes=row)
        return rows

    def branch_filter(self, selected):
        if not isinstance(selected, list) or len(selected) > 200:
            raise ValueError('Select up to 200 groups')
        params, clauses = {}, []
        for i, label in enumerate(selected):
            if label not in self.branches:
                raise ValueError('Group expired')
            terms = []
            for j, (expr, value) in enumerate(self.branches[label]):
                if value is None:
                    terms.append(f'{expr} IS NULL')
                else:
                    name = f'v{i}_{j}'
                    terms.append(f'{expr} = :{name}')
                    params[name] = value
            clauses.append('(' + ' AND '.join(terms) + ')')
        return ' OR '.join(clauses) or None, params


class _GroupControls:
    """Shared report controls for windowSelection and the configurable detail Grid."""

    _report_fields = ()

    def _configure_groups(self, plan, tree, counter):
        with self.provider.cached_database.open() as db:
            self._render_groups(db, plan, tree, counter)
        self._refresh_detail()

    def _render_groups(self, db, plan, tree, counter):
        if type(tree) is not bool or type(counter) is not bool:
            raise ValueError('Invalid view options')
        cache = self._cached_selection(db, self._report_limit)
        columns = {f: (f, n, t) for f, n, t in self._report_fields}
        for m in cache.metadata:
            if m['kind'] != 'technical' and m['name'] not in columns:
                columns[m['name']] = (m['name'], m['name'], m['dtype'])
        report = _Report(list(columns.values()))
        structure, rows, meta = report.render(cache, db.adapter, plan, tree)
        if not counter:
            structure.pop_node('view_0.rows_0.nrows')
        self._group_revision += 1
        self._report = report
        self._tree, self._counter = tree, counter
        self._selected = []
        # A tree must never be rendered with a virtual viewport.
        self.data.set_item('selection_groups', Bag())
        if tree:
            self.data.set_item('selection_group_window', None)
        self.data.set_item('selection_group_structure', structure)
        if not tree:
            self.data.set_item('selection_group_window', self._group_window(0))
        self.data.set_item('selection_group_metadata', meta)
        self.data.set_item('selection_groups', rows)
        self.data.set_item('selection_group_state', Bag(dict(
            tree=tree, counter=counter, plan=json.dumps(plan), revision=self._group_revision)))

    def _group_window(self, start):
        if not self._tree:
            return Bag(dict(start=start, total=self._report.total, revision=self._group_revision, sortedBy=''))

    def selection_branch(self, node, path=None, keys=None, plan=None, tree=None, counter=None,
                         start=None, count=None, revision=None, _subscription_metadata=None):
        report = self._report
        if report is None:
            return
        if revision is not None and revision != self._group_revision:
            return
        if plan is not None:
            try:
                if not isinstance(plan, str) or len(plan) > 32768:
                    raise ValueError('Invalid grouping request')
                self._configure_groups(json.loads(plan), tree, counter)
            except (KeyError, ValueError, TypeError, ArithmeticError, AttributeError) as exc:
                reason = str(exc) if isinstance(exc, ValueError) else 'Invalid field or aggregation.'
                self.publish('selection_column_error', dict(field='Grouped view', reason=reason),
                             page_id=_subscription_metadata['pageId'])
            return
        if start is not None:
            if self._tree or type(start) is not int or type(count) is not int or start < 0 or not 1 <= count <= 1000:
                return
            start = min(start, max(0, report.total-count))
            self.data.set_item('selection_groups', report._flat_rows(start, count))
            self.data.set_item('selection_group_window', self._group_window(start))
            return
        if path is not None:
            if not self._tree or not isinstance(path, str) or path not in report.paths or path in report.loaded:
                return
            with self.provider.cached_database.open() as db:
                cached = self._cached_selection(db, self._report_limit)
                _, children, labels = report.render(cached, db.adapter, report.plan, True, parent_path=path)
            meta = self.data['selection_group_metadata'].deepcopy()
            rows = self.data['selection_groups'].deepcopy()
            for item in labels:
                meta.set_item(item.label, item.value.deepcopy())
            if not len(children):
                meta[path].set_item('hasChildren', False)
            for item in children:
                rows.set_item(item.label, None, _attributes=item.attr)
            self.data.set_item('selection_group_metadata', meta)
            self.data.set_item('selection_groups', rows)
        elif isinstance(keys, list) and len(keys) <= 200 and keys != self._selected and all(isinstance(k, str) and k in report.branches for k in keys):
            self._selected = keys
            self._refresh_detail()


class _BranchSelection:
    """Bind a declared hierarchical report and its detail to a single selection."""

    def main(self, root):
        super().main(root)
        self._selected = []
        self._group_revision = 0
        self.order = ''
        self._configure_groups(self._report_plan, True, True)
        root.dataController(func='selection_branch', subscribe_selection_branch=True)
        root.dataController(func='selection_viewport', subscribe_selection_viewport=True)

    def _refresh_detail(self):
        self.details()

    def details(self, start=0, count=200, reset=True):
        where, params = self._report.branch_filter(self._selected)
        with self.provider.cached_database.open() as db:
            frame = self._detail_window(db, self._report_limit, start, count, where, params, self.order, reset)
        self.data.set_item('selection_detail', frame)

    def selection_viewport(self, node, start=0, count=200, order=None, _subscription_metadata=None):
        if type(start) is not int or type(count) is not int or start < 0 or not 1 <= count <= 1000:
            return
        previous = self.order
        if order is not None:
            self.order = order
        try:
            self.details(start, count, order is not None)
        except Exception:
            self.order = previous
            raise
