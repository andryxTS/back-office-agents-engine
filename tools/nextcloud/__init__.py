#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/nextcloud/__init__.py
---------------------------
Client WebDAV + OCS API per l'integrazione Nextcloud (Files & Cartelle).
"""

from tools.nextcloud.client import (
    NextcloudAuthError,
    NextcloudClient,
    NextcloudConfigError,
    NextcloudConflictError,
    NextcloudError,
    NextcloudNotFoundError,
    discover_desktop_clients,
    login_flow_poll,
    login_flow_start,
    map_local_to_remote,
    map_remote_to_local,
    normalize_remote_path,
    probe_server_status,
)

__all__ = [
    "NextcloudClient",
    "NextcloudError",
    "NextcloudAuthError",
    "NextcloudNotFoundError",
    "NextcloudConflictError",
    "NextcloudConfigError",
    "discover_desktop_clients",
    "login_flow_poll",
    "login_flow_start",
    "map_local_to_remote",
    "map_remote_to_local",
    "normalize_remote_path",
    "probe_server_status",
]
