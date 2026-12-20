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
    normalize_remote_path,
)

__all__ = [
    "NextcloudClient",
    "NextcloudError",
    "NextcloudAuthError",
    "NextcloudNotFoundError",
    "NextcloudConflictError",
    "NextcloudConfigError",
    "normalize_remote_path",
]
