#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/kross_booking/__init__.py
-------------------------------
Pacchetto READ-ONLY per la sincronizzazione e la consultazione locale di Kross Booking.
"""

from .db import (
    init_db,
    query_arrivals,
    query_charges,
    query_db_stats,
    query_departures,
    query_property_summary,
    query_reservations,
    query_search,
    upsert_sync_bundle,
)
from .providers import (
    ApiV5ReadOnlyProvider,
    CdpFallbackProvider,
    KrossAuthRequiredError,
    KrossProvider,
    KrossProviderError,
    MockKrossProvider,
    SyncBundle,
    get_provider,
)

__all__ = [
    "ApiV5ReadOnlyProvider",
    "CdpFallbackProvider",
    "KrossAuthRequiredError",
    "KrossProvider",
    "KrossProviderError",
    "MockKrossProvider",
    "SyncBundle",
    "get_provider",
    "init_db",
    "query_arrivals",
    "query_charges",
    "query_db_stats",
    "query_departures",
    "query_property_summary",
    "query_reservations",
    "query_search",
    "upsert_sync_bundle",
]
