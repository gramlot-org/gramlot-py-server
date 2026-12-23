# Copyright 2026 Softwell S.r.l. - SPDX-License-Identifier: Apache-2.0
"""Gramlot Form clusters for Asqueel tables (GenroPy crud.py at 6fa90fcf52).

Call only after authorizing the full change set. The caller owns commit and
rollback. No page endpoint is registered by importing this module.
"""

import json
from copy import deepcopy
from pathlib import Path

from asqueel.contracts import UnsupportedFeatureError
from genro_bag import Bag


def _write_cluster(table, recordCluster, recordClusterAttr, policies, debugPath=None):
    """Write a form changeset: the record, its related-one and related-many records.

    ``recordCluster`` is the Bag of changed fields and relation nodes;
    ``recordClusterAttr`` carries ``_pkey``, ``_newrecord``, ``_deleterecord``
    and ``lastTS``. The function removes the relation nodes from
    ``recordCluster`` and writes ``lastTS_<relation>`` into
    ``recordClusterAttr``. It returns the written record as a dict, or None
    after a delete. It never commits: the caller owns the transaction.
    """
    with table.db._write_operation():
        main_changeSet, relatedOne, relatedMany = _splitRecordCluster(
            table, recordCluster, debugPath=debugPath
        )
        isNew = recordClusterAttr.get('_newrecord')
        toDelete = recordClusterAttr.get('_deleterecord')
        pkey = recordClusterAttr.get('_pkey')
        package = table.fullname.rsplit('.', 1)[0]
        options = {**policies.get(package, {}), **policies.get(table.fullname, {})}
        unknown = options.keys() - {'noTestForMerge', 'noChangeMerge', 'invalidFields'}
        if unknown:
            raise ValueError(f'{table.fullname}: unknown record cluster options {sorted(unknown)}')
        for flag in ('noTestForMerge', 'noChangeMerge'):
            if flag in options and not isinstance(options[flag], bool):
                raise TypeError(f'{table.fullname}: {flag} must be a boolean')
        noTestForMerge = options.get('noTestForMerge')
        if isNew and toDelete:
            return None
        if isNew:
            main_record = {node.label: _cluster_value(node.value) for node in main_changeSet or ()}
        else:
            old_record = table._reread(pkey)
            if old_record is None:
                raise table.exception(
                    'save',
                    record={table.model.pkey: pkey},
                    msg='Another user deleted the record. Operation aborted.',
                )
            main_record = deepcopy(old_record)
            if main_changeSet or toDelete:
                lastTs = recordClusterAttr.get('lastTS')
                if lastTs and not table.lastTS:
                    raise ValueError(f'{table.fullname}: lastTS received, but the table has no lastTS column')
                changed_TS = bool(lastTs) and str(lastTs) != str(main_record[table.lastTS])
                if changed_TS and (options.get('noChangeMerge') or toDelete):
                    raise table.exception(
                        'save',
                        record=main_record,
                        msg='Another user modified the record. Operation aborted.',
                        lastTS=lastTs,
                        currentTS=str(main_record[table.lastTS]),
                    )
                if toDelete:
                    table.delete(old_record)
                    return None
                testForMerge = not noTestForMerge and (changed_TS or not lastTs)
                for fnode in main_changeSet:
                    fname = fnode.label
                    if testForMerge:
                        incompatible = False
                        if fnode.get_attr('_gnrbag'):
                            pass
                        elif fnode.value != main_record.get(fname):
                            incompatible = fnode.get_attr('oldValue') != main_record.get(fname)
                        if incompatible:
                            raise table.exception(
                                'save',
                                record=main_record,
                                msg=(
                                    'Incompatible changes: another user modified field '
                                    '%(fldname)s from %(oldValue)s to %(newValue)s'
                                ),
                                fldname=fname,
                                oldValue=fnode.get_attr('oldValue'),
                                newValue=main_record.get(fname),
                            )
                    main_record[fname] = _cluster_value(fnode.value)

        for rel_name, rel_recordClusterNode in relatedOne.items():
            joiner = _cluster_joiner(table, '@' + rel_name, 'O')
            rel_tblobj = table.db.table(joiner['one_relation'].rsplit('.', 1)[0])
            rel_record = _write_cluster(
                rel_tblobj, rel_recordClusterNode.value, rel_recordClusterNode.attr, policies
            )
            if rel_record is None:
                raise UnsupportedFeatureError(
                    f'{table.fullname}.@{rel_name}: a record cluster cannot delete a related-one record'
                )
            _copy_relation_key(
                table, joiner['one_relation'], rel_record, joiner['many_relation'], main_record
            )
            recordClusterAttr[f'lastTS_{rel_name}'] = (
                str(rel_record[rel_tblobj.lastTS]) if rel_tblobj.lastTS else None
            )

        invalid_column = options.get('invalidFields')
        if invalid_column:
            if invalid_column not in table.model.columns:
                raise ValueError(f'{table.fullname}: invalidFields must name a physical column')
            invalid = recordClusterAttr.get('_invalidFields')
            main_record[invalid_column] = json.dumps(invalid) if invalid else None
        if isNew:
            table.insert(main_record)
        elif main_changeSet or (relatedOne and main_record != old_record):
            table.update(main_record, old_record=dict(old_record), pkey=pkey)

        for rel_name, rel_recordClusterNode in relatedMany.items():
            rel_recordCluster = rel_recordClusterNode.value
            rel_recordClusterAttr = rel_recordClusterNode.attr
            if rel_name.endswith('_removed'):
                rel_name = rel_name[:-8]
            joiner = _cluster_joiner(table, rel_name, 'M')
            many_tblobj = table.db.table(joiner['many_relation'].rsplit('.', 1)[0])
            if rel_recordClusterAttr.get('one_one', None):
                _copy_relation_key(
                    table, joiner['one_relation'], main_record, joiner['many_relation'], rel_recordCluster
                )
                _write_cluster(many_tblobj, rel_recordCluster, rel_recordClusterAttr, policies)
            else:
                for sub_recordClusterNode in rel_recordCluster:
                    if sub_recordClusterNode.attr.get('_newrecord') and not sub_recordClusterNode.attr.get(
                        '_deleterecord'
                    ):
                        if sub_recordClusterNode.value is None:
                            sub_recordClusterNode.value = Bag()
                        _copy_relation_key(
                            table,
                            joiner['one_relation'],
                            main_record,
                            joiner['many_relation'],
                            sub_recordClusterNode.value,
                        )
                    _write_cluster(
                        many_tblobj, sub_recordClusterNode.value, sub_recordClusterNode.attr, policies
                    )
        return main_record


def _cluster_value(value):
    """Keep change tracking in the submitted Bag, outside persisted XML."""
    if not isinstance(value, Bag):
        return value
    result = deepcopy(value)
    pending = [result]
    while pending:
        for node in pending.pop().nodes:
            node.del_attr('__old', '_newrecord')
            if isinstance(node.value, Bag):
                pending.append(node.value)
    return result


def _splitRecordCluster(table, recordCluster, debugPath=None):
    """Remove the ``@`` relation nodes from ``recordCluster``; return it with the related-one and related-many nodes."""
    relatedOne = {}
    relatedMany = {}
    if recordCluster:
        for n in reversed(list(recordCluster.nodes)):
            if not n.label.startswith('@'):
                continue
            node = recordCluster.pop_node([n.label])
            if node.value is None:
                # A relation node without a cluster carries nothing to write (genropy#998).
                continue
            mode = node.get_attr('mode')
            if mode is None:
                # Cluster copies can lose the wire attribute (genropy#998): the model knows the mode.
                mode = _cluster_joiner(table, node.label.removesuffix('_removed'))['mode']
            if mode == 'O':
                relatedOne[node.label[1:]] = node
            else:
                relatedMany[node.label] = node
    if debugPath is not None:
        # The caller supplies the directory. Relation names come from input, so
        # validate each name against the model before creating any files.
        dumps = [(table.name, recordCluster)]
        for name, node in relatedOne.items():
            _cluster_joiner(table, '@' + name, 'O')
            dumps.append((name, node.value))
        for name, node in relatedMany.items():
            _cluster_joiner(table, name.removesuffix('_removed'), 'M')
            dumps.append((name, node.value))
        directory = Path(debugPath)
        directory.mkdir(parents=True, exist_ok=True)
        for name, data in dumps:
            if Path(name).name != name or '\\' in name:
                raise ValueError('Invalid cluster file name')
            if data is not None:
                data.to_xml(str(directory / (name + '.xml')))
    return recordCluster, relatedOne, relatedMany


def _cluster_joiner(table, label, mode=None):
    """The model joiner of relation ``label``; legacy relatedColumnJoiner and getRelationBlock.

    ``mode`` is the direction the cluster node declares. A virtual relation is read-only.
    """
    node = table.db.model.relations.get_node(f'{table.fullname}.{label}')
    if node is None:
        raise ValueError(f'{table.fullname}: {label} is not a relation of the table')
    if node.attr.get('virtual'):
        raise UnsupportedFeatureError(f'{table.fullname}.{label}: a virtual relation is read-only')
    if mode is not None and node.attr['mode'] != mode:
        raise ValueError(
            f'{table.fullname}.{label}: the cluster node has mode {mode!r}, '
            f'the model relation has mode {node.attr["mode"]!r}'
        )
    return node.attr


def _copy_relation_key(table, source_column, source, target_column, target):
    """Copy the key of ``source_column`` in ``source`` to ``target_column`` in ``target``.

    Composite columns copy each physical member. ``target`` is a dict or a cluster Bag.
    """
    source_table, source_fld = source_column.rsplit('.', 1)
    target_table, target_fld = target_column.rsplit('.', 1)
    source_fields = table.db.table(source_table).model.physical_columns(source_fld)
    target_fields = table.db.table(target_table).model.physical_columns(target_fld)
    for target_name, source_name in zip(target_fields, source_fields):
        if isinstance(target, Bag):
            target.set_item([target_name], source[source_name])
        else:
            target[target_name] = source[source_name]
