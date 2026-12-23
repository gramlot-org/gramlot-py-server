# Copyright 2026 Softwell S.r.l. - SPDX-License-Identifier: Apache-2.0
"""A page using the extended Asqueel table API of the Kajenn database handler."""
from gramlot.db import DbPage


class AsqueelPage(DbPage):
    """The database must offer both portable queries and Asqueel tables."""

    requires = {"db": ["extended.table"]}
    recordClusterOptions = {}

    def writeRecordCluster(self, table, recordCluster, recordClusterAttr, debugPath=None):
        """Write a previously authorized cluster in the caller's transaction."""
        from .record_cluster import _write_cluster

        return _write_cluster(self.db.table(table), recordCluster, recordClusterAttr,
                              self.recordClusterOptions, debugPath=debugPath)
