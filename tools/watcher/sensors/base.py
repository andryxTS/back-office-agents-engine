#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Contratto base per i sensori deterministici di tools/watcher."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List


@dataclass
class RawSignal:
    """Segnale grezzo emesso da un sensore prima del motore di regole."""

    source: str
    account: str
    external_id: str
    title: str
    sender: str = ""
    sender_name: str = ""
    subject: str = ""
    body_snippet: str = ""
    headers: Dict[str, str] = field(default_factory=dict)
    attachments: List[Dict[str, Any]] = field(default_factory=list)
    uid: str = ""
    uidvalidity: str = ""
    message_id: str = ""
    source_path: str = ""
    in_rubrica: bool = False
    rubrica_roles: List[str] = field(default_factory=list)
    already_handled_imap: bool = False
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source": self.source,
            "account": self.account,
            "external_id": self.external_id,
            "title": self.title,
            "sender": self.sender,
            "sender_name": self.sender_name,
            "subject": self.subject,
            "body_snippet": self.body_snippet,
            "attachments": self.attachments,
            "uid": self.uid,
            "uidvalidity": self.uidvalidity,
            "message_id": self.message_id,
            "source_path": self.source_path,
            "in_rubrica": self.in_rubrica,
            "rubrica_roles": self.rubrica_roles,
            "already_handled_imap": self.already_handled_imap,
            "metadata": self.metadata,
        }


class BaseSensor(ABC):
    sensor_name: str = "base"

    @abstractmethod
    def poll(self) -> Dict[str, Any]:
        """Restituisce {'signals': List[RawSignal], 'diagnostics': Dict[str, Any]}."""
        raise NotImplementedError
