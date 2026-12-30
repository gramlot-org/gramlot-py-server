"""Virtual Grid selection scoped to one PageStore and one database owner."""
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import logging
import re
from time import perf_counter
from uuid import uuid4

from genro_bag import Bag
from gramlot import PageStore
from .group_report import _GroupControls, _structure


@dataclass(frozen=True)
class _Measure:
    expression: str
    parameters: tuple


def _measure(model, table, field, operations, separator):
    """Compile each inverse edge in its own child scope, inside out."""
    from ..asqueel_relations import _relation_table

    if not isinstance(field, str) or not re.fullmatch(r'(?:@[A-Za-z_]\w*\.)+[A-Za-z_]\w*', field, re.ASCII):
        raise ValueError('Expected a related field')
    if not isinstance(separator, str) or len(separator) > 64 or '\x00' in separator:
        raise ValueError('Invalid separator')
    owner = model.table(table)
    *steps, leaf = field.split('.')
    scopes, path = [], []
    for step in steps:
        link = owner.relations.get_node(step)
        if link is None:
            raise ValueError('Unknown relation')
        path.append(step)
        if link.attr['joiner']['mode'] == 'M':
            scopes.append('.'.join(path))
            path = []
        owner = model.table(_relation_table(link))
    column = owner.column(leaf)
    if column is None:
        raise ValueError('Unknown column')
    if not isinstance(operations, str):
        raise ValueError('Invalid aggregate')
    ops = operations.split(',')
    if 'join' in ops[:-1]:
        raise ValueError('Asqueel supports Join only on the outermost to-many relation.')
    if len(ops) != len(scopes):
        raise ValueError('Choose an aggregate for each to-many relation')
    dtype = column.dtype
    expr = '.'.join([*path, leaf]) if path else '$' + leaf
    title = expr.lstrip('$').replace('@', '')
    digest = sha256(repr((field, operations, separator if 'join' in ops else '')).encode()).hexdigest()
    alias = 'agg_' + digest[:20]
    params = {}
    for scope, op in zip(reversed(scopes), ops):
        numeric = dtype in ('I', 'L', 'N', 'R')
        text = dtype in ('A', 'C', 'T')
        label = scope.replace('@', '') + '.' + title
        title = f'count(distinct {label})' if op == 'distinct' else f'{op}({label})'
        if op == 'join' and text:
            param = alias + '_sep'
            params[param] = separator
            expr = f'{scope}.aggregate(join({expr}, :{param}) AS {alias})'
            dtype = 'T'
            continue
        if op in ('count', 'distinct'):
            if op == 'distinct':
                expr = 'DISTINCT ' + expr
            op, dtype = 'count', 'L'
        elif numeric and op in ('sum', 'avg'):
            dtype = 'N'
        elif op in ('min', 'max') and (numeric or text or dtype in ('D','H','DHZ')):
            dtype = {'A':'T', 'C':'T', 'I':'L'}.get(dtype, dtype)
        else:
            raise ValueError('Invalid aggregate for this field type')
        expr = f'{scope}.{op}({expr})'
    if ops[-1] != 'join':
        expr += ' AS ' + alias
    return alias, title, dtype, _Measure(expr, tuple(params.items()))


def _sort_criteria(sorted_by, fields):
    """Validate the public field/direction protocol before composing SQL order_by."""
    criteria = []
    for item in sorted_by.split(',') if sorted_by else []:
        field, direction = item.split(':')
        if field not in fields or direction not in ('a', 'd') or field in [c[0] for c in criteria]:
            raise ValueError('Invalid sort column')
        criteria.append((field, direction))
    return criteria


class _ColumnError(ValueError):
    """A field validation failure safe to display in the configurator."""

def _initial_group_structure():
    return _structure([('dimension', 'Group', 'T', '70%', {}), ('nrows', 'Count', 'L', '30%', {})])


class VirtualSelectionStore(_GroupControls, PageStore):
    """The application supplies the projection, table, ordering and authorized limits."""

    _column_specs = ()
    _column_types = {}
    _relation_columns = {}
    display_fields = {}
    group_by = None
    database = None
    order_by = None
    table = None
    columns = None
    fields = ()
    limits = ()

    @property
    def provider(self):
        return getattr(self.application, self.database)

    @property
    def cache_threshold(self):
        return self.provider.cache_threshold

    def main(self, root):
        self._owner = 'grid_' + uuid4().hex
        self._cached = False
        self._records = None
        self._resident = None
        self._limit = None
        self._seed = ''
        self._sort = ''
        self._revision = 0
        self._timings = dict(count_ms=0, materialize_ms=0, search_ms=0, sort_ms=0)
        if self.group_by and (self.group_by not in self.fields or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', self.group_by)):
            raise ValueError('Invalid grouping column')
        self.data.set_item('selection_group_structure', _initial_group_structure())
        self.data.set_item('selection_groups', Bag())
        self.data.set_item('selection_ready', True)
        self.data.set_item('selection_window', Bag())
        root.dataController(func='selection_request', subscribe_selection_request=True)

        if self.group_by:
            self._group_revision = 0
            self._report = None
            self._selected = []
            root.dataController(func='selection_branch', subscribe_selection_branch=True)
        if self._column_specs:
            self._bind_fields_tree(root)

    def _refresh_detail(self):
        self._branch_total = None
        self._revision += 1
        self.data.set_item('selection_window', Bag(dict(branch_revision=self._revision)))

    def _bind_fields_tree(self, root):
        self.primary = deepcopy(list(self._column_specs))
        names = {column['field'] for column in self.primary}
        if len(names) != len(self.primary) or not any(c['active'] for c in self.primary):
            raise ValueError('Expected unique columns and at least one visible column')
        self._logical_fields = {spec['field']: name for name, spec in self._relation_columns.items()}
        for name in names:
            spec = self._relation_columns.get(name)
            required = (spec['field'], spec['field_getter']) if spec else (name,)
            if not all(field in self.fields for field in required):
                raise ValueError('Column outside the authorized projection')
        self._column_types = dict(self._column_types)
        self._relation_columns = dict(self._relation_columns)
        self.display_fields = dict(self.display_fields)
        self._extra_fields = {}
        self._projected_paths = {}
        self._materialized = {}
        self._column_names = {item['field']: item['caption'] for item in self.primary}
        self._columnsets = []
        self._publish_structure()
        root.dataController(func='selection_column', subscribe_selection_column=True)
        self._total_context = None
        root.dataController(func='selection_totals', subscribe_selection_totals=True)

    def selection_totals(self, node, request, revision, plan, _subscription_metadata=None, subtotal=None, start=None, count=None):
        from .selection_totals import totals_projection, closing_totals
        response = dict(request=request)
        try:
            if self._total_context is None or revision != self._revision:
                raise ValueError('Selection changed')
            fields, where, params, dimensions, order = self._total_context
            columns, literals = totals_projection(plan, fields)
            if literals.keys() & params.keys():
                raise ValueError('Conflicting parameters')
            with self.provider.cached_database.open() as db:
                cached = db.table(self.table).cached(self._owner + ':rows')
                query = cached.query(columns=columns, where=where, sqlparams={**params, **literals})
                record = query.fetch(row_factory=dict)[0]
                if subtotal is not None:
                    response['subtotals'] = closing_totals(cached, plan, fields, dimensions, order, where, params,
                                                           subtotal, start, count, self._detail_total)
                response['values'] = [record['grid_sum_'+str(i)] for i in range(len(record))]
        except Exception:
            logging.getLogger(__name__).exception('Selection totals failed')
            response['error'] = 'Cannot compute totals on this selection.'
        self.publish('selection_totals_result', response, page_id=_subscription_metadata['pageId'])


    def _publish_structure(self):
        cells = Bag()
        for item in self.primary:
            if not item['active']:
                continue
            key = item['field']
            options = dict(item['style'], totalize=item.get('totalize', False))
            if key in self._relation_columns:
                spec = self._relation_columns[key]
                options['field_getter'] = spec['field_getter']
                key = spec['field']
            cells.set_item(key, None, tag='cell', field=key, name=item['caption'],
                           dtype=self._column_types[item['field']], **options)
        sets = Bag()
        for entry in self._columnsets:
            sets.set_item(entry['code'], None, tag='columnset',
                          **{k: entry[k] for k in ('code', 'name', 'color', 'background') if entry.get(k)})
        self.data.set_item('selection_structure', Bag(dict(view_0=Bag(dict(rows_0=cells)),
                                                          info=Bag(dict(columnsets=sets)))))

    def _resolve_column(self, field, operations=None, separator=', '):
        if operations is not None:
            key, name, dtype, measure = _measure(self.provider.cached_database.model, self.table,
                                                 field, operations, separator)
            if key in self.fields or key in self._extra_fields and self._extra_fields[key] != measure:
                raise ValueError('Duplicate column alias')
            if key not in self._column_names:
                self._extra_fields[key] = measure
                self._column_names[key] = name
                self._column_types[key] = dtype
                self._relation_columns[key] = dict(field=key, field_getter=key, fieldpath=field)
                self.display_fields[key] = key
                self.primary.append(dict(field=key, caption=name, active=False, style=dict(width='240px')))
            return key
        from .asqueel import _resolved_fieldcell
        spec = _resolved_fieldcell(self.provider.cached_database.model, self.table, field)
        key = self._logical_fields.get(spec['field'], spec['field'])
        if key in self._column_names:
            return key
        path = spec['fieldpath']
        dtype = {'A':'T', 'C':'T', 'I':'L'}.get(spec['dtype'], spec['dtype'])
        if dtype not in {'T', 'B', 'L', 'R', 'N', 'D', 'H', 'DHZ'}:
            raise ValueError('Unsupported field type: ' + str(dtype))
        additions = {}
        for alias, expression in ((spec['field'], path), (spec['field_getter'], spec.get('caption_field'))):
            if expression is None or alias in self.fields:
                continue
            # Use the exact relation path, never a guess based on a matching leaf name.
            if not expression.startswith('@'):
                virtual = self.provider.cached_database.model.table(self.table).virtual_columns.get(expression)
                if virtual is not None and virtual.tag == 'aliasColumn':
                    expression = virtual.attributes['relation_path']
                    _resolved_fieldcell(self.provider.cached_database.model, self.table, expression)
                else:
                    expression = '$' + expression
            if alias in self._extra_fields and self._extra_fields[alias] != expression:
                raise ValueError('Duplicate column alias')
            additions[alias] = expression
        self._extra_fields.update(additions)
        self._column_names[key] = spec['name']
        self._column_types[key] = dtype
        self._relation_columns[key] = spec
        self.display_fields[key] = spec['field_getter']
        self.primary.append(dict(field=key, caption=spec['name'], active=False, style=dict(width='145px')))
        return key

    def selection_column(self, node, field, placement, target=None, caption=None, operations=None, separator=', ', _subscription_metadata=None):
        """Keep the last working view if validation or the new projection fails."""
        previous = (self.primary, self._extra_fields, self._column_names, self._column_types,
                    self._relation_columns, self.display_fields)
        self.primary = [dict(column) for column in self.primary]
        self._extra_fields = self._extra_fields.copy()
        self._column_names = self._column_names.copy()
        self._column_types = self._column_types.copy()
        self._relation_columns = self._relation_columns.copy()
        self.display_fields = self.display_fields.copy()
        try:
            self._apply_column(field, placement, target, operations, separator)
        except Exception as exc:
            (self.primary, self._extra_fields, self._column_names, self._column_types,
             self._relation_columns, self.display_fields) = previous
            if _subscription_metadata is None:
                raise
            if isinstance(exc, _ColumnError):
                reason = str(exc)
            else:
                logging.getLogger(__name__).exception('Cannot project selection column %r', field)
                reason = 'The database could not compute this field for the current selection.'
            self.publish('selection_column_error', dict(field=caption or field, reason=reason),
                         page_id=_subscription_metadata['pageId'])

    def _apply_column(self, field, placement, target, operations, separator):
        if placement not in ('remove', 'toggle', 'before', 'after'):
            raise ValueError('Invalid column drop')
        if target is not None and not any(c['active'] and c['field'] == self._logical_fields.get(target, target)
                                          for c in self.primary):
            raise _ColumnError('The destination column is no longer visible.')
        before = {item['field'] for item in self.primary if item['active']}
        if placement != 'remove':
            try:
                field = self._resolve_column(field, operations, separator)
            except ValueError as exc:
                raise _ColumnError(str(exc)) from exc
        if placement in ('remove', 'toggle'):
            key = self._logical_fields.get(field, field) if placement == 'remove' else field
            column = next((c for c in self.primary if c['field'] == key), None)
            if column is None or (not column['active'] and placement == 'remove'):
                return
            column['active'] = not column['active']
        else:
            self._place_column(self.primary, field, self._logical_fields.get(target, target), placement)
        if self._extra_fields and field not in before and any(c['active'] and c['field'] == field for c in self.primary):
            self.details(self._detail_start, self._detail_count, False)
        self._publish_structure()

    def _load_selection(self, mydb, table, limit):
        tick = perf_counter()
        selected = min(int(limit), table.query().count())
        self._timings = dict(count_ms=(perf_counter() - tick) * 1000,
                             materialize_ms=0, search_ms=0, sort_ms=0)
        tick = perf_counter()
        query = self._primary_query(table, limit, self._materialized if self._column_specs else {})
        if self._column_specs:
            self._projected_paths = self._projection_paths(query)
        if selected > self.cache_threshold:
            self._total = query.fetch(destinationName=self._owner + ':rows')
            self._timings['materialize_ms'] = (perf_counter() - tick) * 1000
            self._cached = True
            self._records = self._resident = None
        else:
            if self._cached:
                mydb.cleanup_cached_tables(owner=self._owner)
            self._cached = False
            self._records = [dict(row.items()) for row in query.fetch()]
            self._total = len(self._records)
        self._limit = limit
        self._revision += 1

    @staticmethod
    def _place_column(columns, field, target, placement):
        """Activate or move an authorized field, preserving its column options."""
        by_field = {column['field']: column for column in columns}
        if field not in by_field or placement not in ('before', 'after'):
            raise ValueError('Invalid column drop')
        if target is not None and (target not in by_field or not by_field[target]['active']):
            raise _ColumnError('The destination column is no longer visible.')
        column = by_field[field]
        column['active'] = True
        if target == field:
            return
        columns.remove(column)
        position = len(columns) if target is None else columns.index(by_field[target]) + (placement == 'after')
        columns.insert(position, column)

    def _cached_selection(self, db, limit):
        """Resolve the same page-owned cache for the primary and grouped views."""
        table = db.table(self.table)
        if self._limit != limit:
            self._load_selection(db, table, limit)
        if not self._cached:
            raise ValueError('Grouping requires a materialized selection')
        return table.cached(self._owner + ':rows')

    def _primary_query(self, table, limit, additions):
        columns = [self.columns]
        params = {}
        for name, path in additions.items():
            if isinstance(path, _Measure):
                columns.append(path.expression)
                params.update(path.parameters)
            else:
                columns.append(f'{path} AS {name}')
        return table.query(columns=', '.join(columns), order_by=self.order_by, limit=int(limit), sqlparams=params)

    @staticmethod
    def _projection_paths(query):
        paths = {}
        for column in query.compiled.columns:
            origin = column.origin
            if origin:
                path = '.'.join((*origin.scope[1:], origin.source.rsplit('.', 1)[-1]))
                paths.setdefault(path, column.name)
        return paths

    def _extend_projection(self, table, requested):
        """Keep removed fields cached. Only a new expression replaces the snapshot."""
        additions = self._materialized.copy()
        paths = self._projected_paths.copy()
        for alias in requested:
            path = self._extra_fields[alias]
            if isinstance(path, _Measure):
                additions[alias] = path
                continue
            if alias in additions or path.startswith('$') and path[1:] in self.fields:
                continue
            if path.removeprefix('$') in paths:
                continue
            additions[alias] = path
            paths[path.removeprefix('$')] = alias
        if additions == self._materialized:
            return False
        query = self._primary_query(table, self._limit, additions)
        paths = self._projection_paths(query)
        # Asqueel replaces this owner/name transactionally. Publish the new
        # projection only after the database has committed the materialization.
        self._total = query.fetch(destinationName=self._owner + ':rows')
        self._materialized = additions
        self._projected_paths = paths
        return True

    def _cached_field(self, name):
        if name in self.fields or name in self._materialized:
            return name
        expression = self._extra_fields[name].removeprefix('$')
        if expression in self.fields or expression in self._materialized:
            return expression
        return self._projected_paths[expression]

    def _detail_window(self, db, limit, start, count, where, params, criteria, reset):
        cached = self._cached_selection(db, limit)
        extra = {}
        changed = False
        table = db.table(self.table)
        if self._column_specs:
            for column in self.primary:
                if not column['active']:
                    continue
                spec = self._relation_columns.get(column['field'])
                if spec:
                    for key in (spec['field'], spec['field_getter']):
                        if key in self._extra_fields:
                            extra[key] = self._extra_fields[key]
            changed = self._extend_projection(table, extra)
            if changed:
                cached = table.cached(self._owner + ':rows')
        if reset:
            self._revision += 1
        if reset or changed:
            self._detail_total = cached.query(where=where, sqlparams=params).count() if where else self._total
        start = min(start, max(0, self._detail_total - count))
        self._detail_start, self._detail_count = start, count
        columns = ['$' + f for f in self.fields]
        columns.extend(f'${self._cached_field(alias)} AS {alias}' for alias in extra)
        order = []
        allowed = (*self.fields, *self._extra_fields) if self._column_specs else self.fields
        for field, direction in _sort_criteria(criteria, allowed):
            getter = self.display_fields.get(field, field)
            sort_field = self._cached_field(getter) if self._column_specs else getter
            order.append('$' + sort_field + (' ASC' if direction == 'a' else ' DESC'))
        key = self._projected_paths.get(table.model.pkey) if self._column_specs else None
        if key and key not in self.fields:
            columns.append('$' + key)
        if key and not any(item.startswith('$' + key + ' ') for item in order):
            order.append('$' + key)
        elif not key and 'id' in self.fields and not any(item.startswith('$id ') for item in order):
            order.append('$id')
        query = cached.query(columns=', '.join(columns),
                             where=where, sqlparams=params, order_by=', '.join(order) or None,
                             offset=start, limit=count)
        rows = Bag()
        for index, record in enumerate(query.fetch(row_factory=dict), start):
            # Grid selection follows Bag labels. A position is not a record key.
            label = 'k' + str(record[key]).encode().hex() if key else f'r{index}'
            rows.set_item(label, None, _attributes=record)
        if self._column_specs:
            aliases = {k: self._cached_field(k) for k in (*self.fields, *extra)
                       if self._column_types.get(k) in ('N', 'R', 'L', 'I', 'F')}
            dimensions = {k: self._cached_field(self.display_fields.get(k, k)) for k in (*self.fields, *extra)
                          if k not in aliases}
            self._total_context = (aliases, where, dict(params or {}), dimensions, ', '.join(order) or None)
        return Bag(dict(rows=rows, window=dict(start=start, total=self._detail_total, sum_columns=bool(self._column_specs),
                        revision=self._revision, sortedBy=criteria)))

    def _filter_resident(self, seed, criteria):
        """Small selections also search/sort on the server, without materialization."""
        tick = perf_counter()
        tokens = seed.casefold().split()
        records = []
        for record in self._records:
            text = ' '.join(value for value in record.values() if isinstance(value, str)).casefold()
            if all(token in text for token in tokens):
                records.append(record)
        self._timings['search_ms'] = (perf_counter() - tick) * 1000
        tick = perf_counter()
        for field, direction in reversed(criteria):
            records.sort(key=lambda row: (row[field] is None, row[field]), reverse=direction == 'd')
        self._timings['sort_ms'] = (perf_counter() - tick) * 1000
        self._resident = records
        self._total = len(records)

    def _cached_window(self, table, seed, sorted_by, criteria, start, count, changed, criteria_changed):
        cached = table.cached(self._owner + ':rows')
        if changed or sorted_by != self._sort:
            tick = perf_counter()
            order_by = ', '.join(f'"{field}" {"ASC" if direction == "a" else "DESC"}'
                                 for field, direction in criteria)
            cached.sort(order_by or None)
            self._timings['sort_ms'] = (perf_counter() - tick) * 1000
        if changed or seed != self._seed:
            tick = perf_counter()
            self._total = self._base_total = cached.search(seed.strip() or None)
            self._timings['search_ms'] = (perf_counter() - tick) * 1000
        self._total = self._base_total
        if self.group_by and self._selected and not changed and seed == self._seed:
            where, params = self._report.branch_filter(self._selected)
            if self._branch_total is None:
                self._branch_total = cached.query(where=where, sqlparams=params).count()
            self._total = self._branch_total
            start = 0 if criteria_changed else min(start, max(0, self._total-count))
            tick = perf_counter()
            order = [f'${field} {"ASC" if direction == "a" else "DESC"}' for field, direction in criteria]
            order.append('$' + self.fields[0])
            records = cached.query(columns=', '.join('$'+f for f in self.fields),
                where=where, sqlparams=params, order_by=', '.join(order),
                limit=count, offset=start).fetch(row_factory=dict)
            return start, records, (perf_counter()-tick)*1000
        start = 0 if criteria_changed else min(start, max(0, self._total - count))
        tick = perf_counter()
        records = [dict(row.items()) for row in cached.query(start=start, count=count).fetch()]
        return start, records, (perf_counter() - tick) * 1000

    def _groups(self, table):
        groups = Bag()
        if self._cached:
            cached = table.cached(self._owner + ':rows')
            field = '$' + self.group_by
            result = cached.query(columns=f'{field} AS dimension, COUNT(*) AS nrows',
                                  group_by=field, order_by=field).fetch(row_factory=dict)
        else:
            counts = Counter(row[self.group_by] for row in self._resident)
            result = (dict(dimension=k, nrows=n) for k, n in counts.items())
        for index, row in enumerate(result):
            groups.set_item(f'g{index}', None, _attributes=row)
        return groups

    def selection_request(self, node, request_id, limit, seed, sorted_by, start, count, refresh=False):
        try:
            if (limit not in tuple(map(str, self.limits)) or type(start) is not int or start < 0
                    or type(count) is not int or not 1 <= count <= 1000 or type(refresh) is not bool):
                raise ValueError('Invalid selection bounds')
            if not isinstance(seed, str) or not isinstance(sorted_by, str):
                raise ValueError('Invalid selection criteria')
            criteria = _sort_criteria(sorted_by, self.fields)
            with self.provider.cached_database.open() as mydb:
                table = mydb.table(self.table)
                changed = refresh or limit != self._limit
                if changed:
                    self._load_selection(mydb, table, limit)
                criteria_changed = changed or seed != self._seed or sorted_by != self._sort
                if self._cached:
                    start, records, window_ms = self._cached_window(
                        table, seed, sorted_by, criteria, start, count, changed, criteria_changed)
                else:
                    if criteria_changed:
                        self._filter_resident(seed, criteria)
                    records, start, window_ms = self._resident, 0, 0
                if self.group_by and (changed or seed != self._seed):
                    self._report_limit = limit
                    if self._cached:
                        plan = self._report.plan if self._report else [
                            dict(field=self.group_by, caption=self.group_by, mode='break')]
                        self._render_groups(mydb, plan, self._tree if self._report else True,
                                            self._counter if self._report else True)
                    else:
                        self._selected = []
                        self._report = None
                        self.data.set_item('selection_group_window', None)
                        self.data.set_item('selection_group_metadata', None)
                        self.data.set_item('selection_group_state', None)
                        self.data.set_item('selection_group_structure', _initial_group_structure())
                        self.data.set_item('selection_groups', self._groups(table))
                if criteria_changed and not changed:
                    self._revision += 1
                self._seed, self._sort = seed, sorted_by
                rows = Bag()
                for index, record in enumerate(records, start):
                    record = {field: record[field] for field in self.fields}
                    rows.set_item(f'r{index}', None, _attributes=record)
                result = Bag(dict(request_id=request_id, rows=rows,
                    window=dict(start=start, total=self._total, revision=self._revision, sortedBy=sorted_by),
                    mode='cachedFetch' if self._cached else 'resident', threshold=self.cache_threshold,
                    window_ms=window_ms, **self._timings))
            self.data.set_item('selection_window', result)
        except Exception as error:
            self.data.set_item('selection_window', Bag(dict(request_id=request_id, error=str(error))))

    def close(self):
        try:
            if self._cached:
                with self.provider.cached_database.open() as mydb:
                    mydb.cleanup_cached_tables(owner=self._owner)
                self._cached = False
            self._records = self._resident = None
        finally:
            super().close()
