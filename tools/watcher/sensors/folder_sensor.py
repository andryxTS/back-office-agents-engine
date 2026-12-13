#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Stub sensore cartella locale/scansioni multifunzione. Estendibile in v2."""

from __future__ import annotations

from typing import Any, Dict
from .base import BaseSensor


class FolderSensor(BaseSensor):
    sensor_name = "folder"

    def __init__(self, enabled: bool = False) -> None:
        self.enabled = enabled

    def poll(self) -> Dict[str, Any]:
        return {
            "signals": [],
            "diagnostics": {"mode": "stub", "enabled": self.enabled},
        }
