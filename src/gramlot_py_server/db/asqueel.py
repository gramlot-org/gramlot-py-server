# Copyright 2026 Softwell S.r.l. - SPDX-License-Identifier: Apache-2.0
"""A page using the extended Asqueel table API of the Kajenn database handler."""
from gramlot.db import DbPage


class AsqueelPage(DbPage):
    """The database must offer both portable queries and Asqueel tables."""

    requires = {"db": ["extended.table"]}
