#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Stub sensore PEC (>24h mancate consegne via tools/pec_engine.py). Estendibile in v2."""

from __future__ import annotations

from typing import Any, Dict
from .base import BaseSensor


class PecSensor(BaseSensor):
    sensor_name = "pec"

    def __init__(self, enabled: bool = False) -> None:
        self.enabled = enabled

    def poll(self) -> Dict[str, Any]:
        return {
            "signals": [],
            "diagnostics": {"mode": "stub", "enabled": self.enabled},
        }
