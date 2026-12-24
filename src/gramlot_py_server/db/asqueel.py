# Copyright 2026 Softwell S.r.l. - SPDX-License-Identifier: Apache-2.0
"""A page using the extended Asqueel table API of the Kajenn database handler."""
from gramlot.db import DbPage
from .virtual_selection import VirtualSelectionStore as VirtualSelectionStore


class AsqueelPage(DbPage):
    """The database must offer both portable queries and Asqueel tables."""

    requires = {"db": ["extended.table"]}
    recordClusterOptions = {}

    def writeRecordCluster(self, table, recordCluster, recordClusterAttr, debugPath=None):
        """Write a previously authorized cluster in the caller's transaction."""
        from .record_cluster import _write_cluster

        return _write_cluster(self.db.table(table), recordCluster, recordClusterAttr,
                              self.recordClusterOptions, debugPath=debugPath)


def fieldcell(source, table, field):
    """Compile a declared physical field and its optional to-one caption."""
    import re

    def columns(name):
        package, entity = name.split('.')
        return source.get_node(f'db.packages.{package}.tables.{entity}')

    def links(owner):
        for col in owner.value.get_node('columns').value:
            if col.value is not None:
                for link in col.value:
                    if link.node_tag == 'relation':
                        yield col.label, '@' + link.attr.get('name', col.label), link.attr['related_column'].rsplit('.', 1)[0]

    if not re.fullmatch(r'(?:@[A-Za-z_]\w*\.)*[A-Za-z_]\w*', field, re.ASCII):
        raise ValueError('Invalid field path')
    *steps, leaf = field.split('.')
    owner = columns(table)
    for step in steps:
        target, = [name for _, path, name in links(owner) if path == step]
        owner = columns(target)
    column = owner.value.get_node('columns.' + leaf)
    if column is None:
        raise ValueError('Unknown column')
    attr = column.attr
    direct = [(path, name) for key_name, path, name in links(owner) if key_name == leaf]
    if not direct:
        return _cell_projection(field, attr)
    (path, target), = direct
    related = columns(target)
    caption = attr.get('caption_field') or related.attr.get('caption_field')
    if caption and not any(n.label == caption for n in related.value.get_node('columns').value):
        raise ValueError('Unknown caption column')
    return _cell_projection(field, attr, path, target, caption)


def _cell_projection(field, attr, path=None, target=None, caption=None):
    *steps, leaf = field.split('.')
    alias = field.replace('@', '_').replace('.', '_')
    key = f'{field} AS {alias}' if steps else '$' + leaf
    result = dict(field=alias, field_getter=alias, name=attr.get('name_long') or attr.get('name_short') or leaf,
                  dtype=attr.get('dtype'), sqlcolumn=key)
    if not target:
        return result
    result['related_table'] = target
    if not caption:
        return result
    expression = '.'.join([*steps, path, caption])
    getter = expression.replace('@', '_').replace('.', '_')
    result.update(caption_field=expression, field_getter=getter,
                  sqlcolumn=f'{key},{expression} AS {getter}')
    return result

def _resolved_fieldcell(model, table, field):
    """Compile the resolver's fieldpath, never a caption or a client SQL expression."""
    import re
    from ..asqueel_relations import _display_caption, _relation_table

    if not isinstance(field, str) or not re.fullmatch(r'@?[A-Za-z_]\w*(?:\.@?[A-Za-z_]\w*)*', field, re.ASCII):
        raise ValueError('Invalid field path')
    owner = model.table(table)
    *steps, leaf = field.split('.')
    for step in steps:
        if not step.startswith('@'):
            raise ValueError('Expected a relation')
        link = owner.relations.get_node(step)
        if link is None:
            raise ValueError('Unknown relation')
        if link.attr['joiner']['mode'] != 'O':
            raise ValueError('This relation can return several values per row. An aggregate is required.')
        owner = model.table(_relation_table(link))
    link = owner.relations.get_node('@' + leaf.removeprefix('@'))
    if link is not None:
        if link.attr['joiner']['mode'] != 'O':
            raise ValueError('This relation can return several values per row. An aggregate is required.')
        leaf = link.attr['joiner']['many_relation'].split('.')[-1]
    if leaf.startswith('@'):
        raise ValueError('Unknown relation')
    column = owner.column(leaf)
    if column is None:
        raise ValueError('Unknown column')
    definition = owner.virtual_columns.get(leaf, column)
    attr = dict(dtype=column.dtype, name_long=_display_caption(definition.name_long))
    path = '.'.join([*steps, leaf])
    if link is None:
        result = _cell_projection(path, attr)
    else:
        target = _relation_table(link)
        related = model.table(target)
        caption = column.attributes.get('caption_field') or related.attributes.get('caption_field')
        if caption and related.column(caption) is None:
            raise ValueError('Unknown caption column')
        attr['name_long'] = _display_caption(related.name_long)
        result = _cell_projection(path, attr, link.label, target, caption)
    result['fieldpath'] = path
    return result
