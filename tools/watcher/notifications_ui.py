#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/watcher/notifications_ui.py
---------------------------------
Server HTTP locale per il Centro Back-Office (stile iOS minimalista):
- Prima schermata pulita: Mittente + Richiesta -> Risposta preparata + Allegati -> Azioni -> Correzioni -> PDF inline
- Dettagli extra, cronologia e opzioni espandibili in 1 clic
- Tema chiaro/scuro automatico (sistema) con override in Impostazioni
- Endpoint /api/quote-pdf per anteprima PDF inline sicura senza esporre porte tecniche
"""

from __future__ import annotations

import datetime
import email
import email.policy
import html as _html_mod
import json
import logging
import mimetypes
import os
import re
import socket
import subprocess
import sys
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import live_bridge  # noqa: E402
import rule_engine  # noqa: E402
from state_store import WatcherStateStore  # noqa: E402
import wakeup_adapter  # noqa: E402
import win_notify  # noqa: E402

logger = logging.getLogger("backoffice_watcher")

MEMORY_STALE_OVERDUE_DAYS = 5


def _classify_todo_due(
    it: Dict[str, Any],
    today_date: Optional[datetime.date] = None,
) -> Tuple[str, int, bool, bool]:
    """Classifica un promemoria rispetto alla data odierna: (due_display, days_overdue, is_overdue, is_stale_overdue)."""
    today = today_date if today_date is not None else datetime.date.today()
    due_raw = str(it.get("due") or it.get("due_date") or "").strip()
    trig_raw = str(it.get("trigger_at") or "").strip()
    due_display = due_raw or (trig_raw[:10] if len(trig_raw) >= 10 else "")
    days_overdue = 0
    if len(due_display) >= 10:
        try:
            ref_date = datetime.date.fromisoformat(due_display[:10])
            days_overdue = (today - ref_date).days
        except ValueError:
            days_overdue = 0
    is_overdue = days_overdue > 0
    is_stale_overdue = days_overdue > MEMORY_STALE_OVERDUE_DAYS
    return due_display, days_overdue, is_overdue, is_stale_overdue


_HTML_PAGE = r"""<!DOCTYPE html>
<html lang="it">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Centro Back-Office</title>
<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Crect width='64' height='64' rx='16' fill='%230071e3'/%3E%3Cpath d='M16 22h32v20H16z' fill='none' stroke='%23ffffff' stroke-width='4' stroke-linejoin='round'/%3E%3Cpath d='M16 23l16 12 16-12' fill='none' stroke='%23ffffff' stroke-width='4' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E" />
<style>
  :root {
    color-scheme: light dark;
    --bg: #f5f5f7;
    --surface: #ffffff;
    --surface-soft: #f5f5f7;
    --surface-hover: #ececf1;
    --border: rgba(60, 60, 67, 0.14);
    --text: #1d1d1f;
    --text-soft: #3a3a3c;
    --muted: #6e6e73;
    --accent: #0071e3;
    --accent-hover: #0062c4;
    --accent-fg: #ffffff;
    --accent-soft: rgba(0, 113, 227, 0.10);
    --ok-bg: rgba(52, 199, 89, 0.15);
    --ok-fg: #1b7f37;
    --work-bg: rgba(0, 113, 227, 0.12);
    --work-fg: #0062c4;
    --warn-bg: rgba(255, 159, 10, 0.16);
    --warn-fg: #9a5700;
    --err-bg: rgba(255, 59, 48, 0.14);
    --err-fg: #c62828;
    --shadow: 0 2px 10px rgba(0, 0, 0, 0.04);
    --shadow-lg: 0 18px 40px rgba(0, 0, 0, 0.18);
  }
  @media (prefers-color-scheme: dark) {
    :root:not([data-theme="light"]) {
      --bg: #000000;
      --surface: #1c1c1e;
      --surface-soft: #2c2c2e;
      --surface-hover: #3a3a3c;
      --border: rgba(255, 255, 255, 0.12);
      --text: #f5f5f7;
      --text-soft: #d1d1d6;
      --muted: #8e8e93;
      --accent: #0a84ff;
      --accent-hover: #2994ff;
      --accent-fg: #ffffff;
      --accent-soft: rgba(10, 132, 255, 0.18);
      --ok-bg: rgba(48, 209, 88, 0.20);
      --ok-fg: #5de384;
      --work-bg: rgba(10, 132, 255, 0.22);
      --work-fg: #66b2ff;
      --warn-bg: rgba(255, 159, 10, 0.22);
      --warn-fg: #ffb340;
      --err-bg: rgba(255, 69, 58, 0.22);
      --err-fg: #ff6961;
      --shadow: 0 2px 12px rgba(0, 0, 0, 0.40);
      --shadow-lg: 0 20px 44px rgba(0, 0, 0, 0.65);
    }
  }
  :root[data-theme="dark"] {
    --bg: #000000;
    --surface: #1c1c1e;
    --surface-soft: #2c2c2e;
    --surface-hover: #3a3a3c;
    --border: rgba(255, 255, 255, 0.12);
    --text: #f5f5f7;
    --text-soft: #d1d1d6;
    --muted: #8e8e93;
    --accent: #0a84ff;
    --accent-hover: #2994ff;
    --accent-fg: #ffffff;
    --accent-soft: rgba(10, 132, 255, 0.18);
    --ok-bg: rgba(48, 209, 88, 0.20);
    --ok-fg: #5de384;
    --work-bg: rgba(10, 132, 255, 0.22);
    --work-fg: #66b2ff;
    --warn-bg: rgba(255, 159, 10, 0.22);
    --warn-fg: #ffb340;
    --err-bg: rgba(255, 69, 58, 0.22);
    --err-fg: #ff6961;
    --shadow: 0 2px 12px rgba(0, 0, 0, 0.40);
    --shadow-lg: 0 20px 44px rgba(0, 0, 0, 0.65);
  }
  * {
    box-sizing: border-box;
    scrollbar-width: thin;
    scrollbar-color: var(--border) transparent;
  }
  *::-webkit-scrollbar { width: 6px; height: 6px; }
  *::-webkit-scrollbar-track { background: transparent; }
  *::-webkit-scrollbar-thumb { background: var(--border); border-radius: 999px; }
  body {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI Variable", "Segoe UI", system-ui, sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.5;
    -webkit-font-smoothing: antialiased;
  }
  .topbar {
    position: sticky;
    top: 0;
    z-index: 20;
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    padding: 11px 20px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
  }
  .brand {
    display: flex;
    align-items: center;
    gap: 10px;
  }
  .brand h1 {
    margin: 0;
    font-size: 1.05rem;
    font-weight: 700;
    letter-spacing: -0.02em;
  }
  .pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 0.75rem;
    font-weight: 600;
    padding: 3px 10px;
    border-radius: 999px;
    background: var(--surface-soft);
    color: var(--text-soft);
  }
  .pill.badge-unread { background: var(--work-bg); color: var(--work-fg); }
  .pill.badge-ok { background: var(--ok-bg); color: var(--ok-fg); }
  .pill.badge-warn { background: var(--warn-bg); color: var(--warn-fg); }
  .pill.badge-err { background: var(--err-bg); color: var(--err-fg); }
  .dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: currentColor;
  }
  .dot.pulse { animation: pulseDot 1.2s infinite ease-in-out; }
  @keyframes pulseDot {
    0%, 100% { opacity: 1; transform: scale(1); }
    50% { opacity: 0.4; transform: scale(1.3); }
  }
  .top-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }
  button, a.btn-doc {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    border: 1px solid transparent;
    border-radius: 980px;
    padding: 8px 15px;
    font-size: 0.84rem;
    font-weight: 600;
    cursor: pointer;
    font-family: inherit;
    text-decoration: none;
    transition: background 0.14s ease, opacity 0.14s ease, transform 0.08s ease;
  }
  button:active:not(:disabled) { transform: scale(0.985); }
  button:disabled { opacity: 0.5; cursor: not-allowed; }
  .btn-primary { background: var(--accent); color: var(--accent-fg); }
  .btn-primary:hover:not(:disabled) { background: var(--accent-hover); }
  .btn-secondary { background: var(--surface-soft); color: var(--text); border-color: var(--border); }
  .btn-secondary:hover:not(:disabled) { background: var(--surface-hover); }
  .btn-ghost { background: transparent; color: var(--text-soft); border-color: var(--border); }
  .btn-ghost:hover:not(:disabled) { background: var(--surface-soft); }
  .btn-done { background: var(--ok-bg); color: var(--ok-fg); border-color: rgba(27, 127, 55, 0.24); }
  .btn-done:hover:not(:disabled) { opacity: 0.88; }
  .btn-danger-soft { background: var(--err-bg); color: var(--err-fg); border-color: rgba(255, 59, 48, 0.24); }
  .btn-danger-soft:hover:not(:disabled) { opacity: 0.88; }
  .opt-section { margin-top: 12px; }
  .opt-section-lbl { font-size: 0.74rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); margin-bottom: 4px; }
  .btn-sm { padding: 6px 12px; font-size: 0.79rem; }
  .ico { width: 15px; height: 15px; flex-shrink: 0; }

  .wrap {
    max-width: 1160px;
    margin: 12px auto;
    padding: 0 18px 44px;
    overflow-x: clip;
  }
  .single-wrap {
    max-width: 840px;
    margin: 0 auto;
    min-width: 0;
  }
  .single-nav {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 8px;
    gap: 10px;
  }
  .layout-split {
    display: grid;
    grid-template-columns: minmax(220px, 290px) minmax(0, 1fr);
    gap: 16px;
    align-items: start;
  }
  .layout-split > * {
    min-width: 0;
  }
  @media (max-width: 900px) {
    .layout-split { grid-template-columns: minmax(0, 1fr); }
  }
  .list-panel {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 16px;
    overflow: hidden;
    box-shadow: var(--shadow);
  }
  .list-head {
    padding: 11px 14px;
    border-bottom: 1px solid var(--border);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .list-head-title {
    font-size: 0.78rem;
    font-weight: 700;
    color: var(--muted);
    text-transform: uppercase;
    letter-spacing: 0.03em;
  }
  .seg-tabs {
    display: flex;
    background: var(--surface-soft);
    padding: 2px;
    border-radius: 999px;
  }
  .seg-tab {
    padding: 4px 10px;
    font-size: 0.74rem;
    border-radius: 999px;
    background: transparent;
    color: var(--muted);
    border: none;
  }
  .seg-tab.active {
    background: var(--surface);
    color: var(--text);
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.08);
  }
  .list-item {
    padding: 12px 14px;
    border-bottom: 1px solid var(--border);
    cursor: pointer;
    transition: background 0.12s ease;
  }
  .list-item:last-child { border-bottom: none; }
  .list-item:hover { background: var(--surface-soft); }
  .list-item.active {
    background: var(--accent-soft);
  }
  .li-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    margin-bottom: 2px;
  }
  .li-sender {
    font-size: 0.87rem;
    font-weight: 600;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .list-item.unread .li-sender { font-weight: 700; }
  .li-time { font-size: 0.73rem; color: var(--muted); flex-shrink: 0; }
  .li-subj {
    font-size: 0.81rem;
    color: var(--text-soft);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    margin-bottom: 6px;
  }
  .li-bottom {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .li-amount { font-size: 0.79rem; font-weight: 700; color: var(--accent); }

  .stack {
    display: flex;
    flex-direction: column;
    gap: 10px;
    min-width: 0;
    max-width: 100%;
  }
  .ios-card, .detail-card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 16px;
    padding: 14px 18px;
    box-shadow: var(--shadow);
    min-width: 0;
    max-width: 100%;
  }
  .card-eyebrow {
    font-size: 0.72rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted);
    margin-bottom: 6px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
  }
  .sender-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
    margin-bottom: 8px;
  }
  .sender-id {
    display: flex;
    align-items: center;
    gap: 11px;
    min-width: 0;
  }
  .avatar {
    width: 38px;
    height: 38px;
    border-radius: 50%;
    background: var(--accent-soft);
    color: var(--accent);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    font-size: 0.86rem;
    font-weight: 700;
    flex-shrink: 0;
  }
  .sender-name {
    font-size: 0.94rem;
    font-weight: 700;
    color: var(--text);
  }
  .sender-email {
    font-size: 0.79rem;
    color: var(--muted);
  }
  .mail-subject {
    margin: 0 0 6px;
    font-size: 1.02rem;
    font-weight: 700;
    letter-spacing: -0.01em;
    overflow-wrap: anywhere;
    word-break: break-word;
  }
  .mail-body {
    font-size: 0.89rem;
    line-height: 1.46;
    color: var(--text-soft);
    white-space: pre-line;
    overflow-wrap: anywhere;
    word-break: break-word;
  }
  .mail-body.rich-email {
    white-space: normal;
  }
  .mail-body.rich-email p {
    margin: 0 0 9px;
  }
  .mail-body.rich-email p:last-child {
    margin-bottom: 0;
  }
  .mail-body.rich-email ul {
    margin: 4px 0 11px 18px;
    padding: 0;
  }
  .mail-body.rich-email li {
    margin: 3px 0;
  }
  .mail-body.rich-email strong {
    color: var(--text);
    font-weight: 650;
  }
  .reply-meta {
    display: flex;
    flex-direction: column;
    gap: 3px;
    padding: 10px 13px;
    border-radius: 11px;
    background: var(--surface-soft);
    font-size: 0.83rem;
    margin-bottom: 12px;
  }
  .reply-meta-row {
    display: flex;
    gap: 6px;
    align-items: baseline;
    flex-wrap: wrap;
  }
  .reply-meta-lbl { color: var(--muted); font-weight: 600; min-width: 58px; }
  .reply-body {
    font-size: 0.93rem;
    color: var(--text);
    white-space: pre-line;
    overflow-wrap: anywhere;
    word-break: break-word;
  }
  .att-row {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    margin-top: 12px;
    padding-top: 12px;
    border-top: 1px solid var(--border);
  }
  .att-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 5px 12px;
    border-radius: 980px;
    background: var(--accent-soft);
    color: var(--accent);
    font-size: 0.8rem;
    font-weight: 600;
    text-decoration: none;
    border: none;
    cursor: pointer;
  }
  .att-pill:hover { opacity: 0.88; }
  .trig-note {
    font-size: 0.82rem;
    border-radius: 10px;
    padding: 8px 12px;
    margin-top: 10px;
    background: var(--warn-bg);
    color: var(--warn-fg);
  }
  .err-note {
    font-size: 0.82rem;
    border-radius: 10px;
    padding: 8px 12px;
    margin-bottom: 10px;
    background: var(--err-bg);
    color: var(--err-fg);
  }
  .working-row {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 11px 14px;
    border-radius: 11px;
    background: var(--work-bg);
    color: var(--work-fg);
    font-size: 0.88rem;
    font-weight: 600;
  }
  .spinner {
    width: 16px;
    height: 16px;
    border: 2px solid currentColor;
    border-right-color: transparent;
    border-radius: 50%;
    animation: spin 0.8s linear infinite;
    flex-shrink: 0;
  }
  .btn-spinner {
    display: inline-block;
    width: 12px;
    height: 12px;
    border: 2px solid currentColor;
    border-right-color: transparent;
    border-radius: 50%;
    animation: spin 0.7s linear infinite;
    flex-shrink: 0;
    vertical-align: middle;
  }
  .sched-form-msg {
    margin-top: 8px;
    font-size: 0.82rem;
    color: var(--muted);
  }
  .sched-form-msg.err {
    color: #ef4444;
    font-weight: 600;
  }
  @keyframes spin { to { transform: rotate(360deg); } }

  .actions-row {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    margin-top: 14px;
    padding-top: 14px;
    border-top: 1px solid var(--border);
  }
  .correction-box {
    margin-top: 12px;
  }
  .optimistic-strip {
    display: flex;
    flex-direction: column;
    gap: 6px;
    margin-bottom: 8px;
  }
  .bubble {
    padding: 8px 12px;
    border-radius: 11px;
    font-size: 0.85rem;
    background: var(--surface-soft);
  }
  .bubble.user {
    background: var(--accent-soft);
    color: var(--text);
  }
  .correction-row {
    display: flex;
    gap: 8px;
    align-items: center;
  }
  .correction-row input {
    flex: 1;
    padding: 9px 14px;
    border-radius: 980px;
    border: 1px solid var(--border);
    background: var(--surface-soft);
    color: var(--text);
    font-size: 0.87rem;
    font-family: inherit;
  }
  .correction-row input:focus {
    outline: 2px solid var(--accent);
    background: var(--surface);
  }

  details.more-panel {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 16px;
    padding: 13px 18px;
    box-shadow: var(--shadow);
  }
  details.more-panel summary {
    cursor: pointer;
    font-size: 0.87rem;
    font-weight: 600;
    color: var(--text-soft);
    list-style: none;
    display: flex;
    align-items: center;
    justify-content: space-between;
  }
  details.more-panel summary::-webkit-details-marker { display: none; }
  details.more-panel summary .toggle-label-open { display: none; }
  details.more-panel[open] summary .toggle-label-closed { display: none; }
  details.more-panel[open] summary .toggle-label-open { display: inline; }
  details.more-panel[open] summary { margin-bottom: 14px; padding-bottom: 10px; border-bottom: 1px solid var(--border); }

  /* === Scadenziario dedicated layout === */
  .scad-stack {
    display: flex;
    flex-direction: column;
    gap: 20px;
    min-width: 0;
    max-width: 100%;
  }
  .scad-header-card {
    padding: 18px 22px;
  }
  .scad-title {
    margin: 4px 0 0;
    font-size: 1.15rem;
    font-weight: 700;
    letter-spacing: -0.02em;
    color: var(--text);
  }
  .scad-date {
    margin-top: 4px;
    font-size: 0.8rem;
    color: var(--muted);
  }
  .scad-section-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
    padding: 0 4px;
    margin-bottom: -8px;
  }
  .scad-section-title {
    font-size: 0.8rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted);
  }
  .scad-anomaly-list {
    display: flex;
    flex-direction: column;
    gap: 22px;
  }
  .scad-anomaly-card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-left: 4px solid var(--muted);
    border-radius: 16px;
    padding: 22px 24px;
    box-shadow: var(--shadow);
    display: flex;
    flex-direction: column;
    gap: 14px;
    min-width: 0;
    max-width: 100%;
  }
  .scad-anomaly-card.sev-critical,
  .scad-anomaly-card.sev-high { border-left-color: var(--err-fg); }
  .scad-anomaly-card.sev-medium { border-left-color: var(--warn-fg); }
  .scad-anomaly-card.sev-info { border-left-color: var(--accent); }
  .scad-anom-header {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .scad-anom-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
  }
  .scad-anom-left {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    min-width: 0;
  }
  .scad-anom-cp {
    font-size: 0.96rem;
    font-weight: 700;
    color: var(--text);
  }
  .scad-anom-ref {
    font-size: 0.76rem;
    font-weight: 600;
    color: var(--muted);
    background: var(--surface-soft);
    border: 1px solid var(--border);
    border-radius: 999px;
    padding: 2px 9px;
  }
  .scad-anom-amount {
    font-size: 1.02rem;
    font-weight: 700;
    color: var(--text);
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
    flex-shrink: 0;
  }
  .nowrap { white-space: nowrap; }
  .scad-anom-title {
    font-size: 0.98rem;
    font-weight: 700;
    color: var(--text);
    letter-spacing: -0.01em;
  }
  .scad-anom-detail {
    font-size: 0.9rem;
    color: var(--text-soft);
    line-height: 1.55;
    overflow-wrap: anywhere;
    word-break: break-word;
  }
  .scad-block {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .scad-block-label {
    font-size: 0.72rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted);
  }
  .scad-src-links {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
  }
  .scad-src-chip {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 6px 12px;
    border-radius: 980px;
    background: var(--surface-soft);
    color: var(--text);
    border: 1px solid var(--border);
    font-size: 0.8rem;
    font-weight: 600;
    text-decoration: none;
    transition: background 0.14s ease, border-color 0.14s ease;
  }
  .scad-src-chip:hover {
    background: var(--accent-soft);
    border-color: var(--accent);
    color: var(--accent);
  }
  .scad-advice-box {
    background: var(--surface-soft);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 12px 15px;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .scad-advice-text {
    font-size: 0.88rem;
    color: var(--text-soft);
    line-height: 1.5;
    overflow-wrap: anywhere;
    word-break: break-word;
  }
  .scad-preset-row {
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
  }
  .scad-custom-msg {
    padding-top: 14px;
    border-top: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .scad-feedback {
    font-size: 0.8rem;
    font-weight: 600;
  }
  .scad-feedback.ok { color: var(--ok-fg); }
  .scad-feedback.err { color: var(--err-fg); }
  .scad-general-card {
    padding: 18px 22px;
  }
  .scad-docs-row {
    display: flex;
    gap: 10px;
    flex-wrap: wrap;
    align-items: center;
  }
  .kpi-grid {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 10px;
    margin-bottom: 12px;
  }
  @media (max-width: 560px) { .kpi-grid { grid-template-columns: 1fr; } }
  .kpi-cell {
    background: var(--surface-soft);
    border-radius: 11px;
    padding: 9px 12px;
  }
  .kpi-label { font-size: 0.72rem; font-weight: 700; color: var(--muted); text-transform: uppercase; }
  .kpi-val { font-size: 1rem; font-weight: 700; font-variant-numeric: tabular-nums; }
  .chips-row { display: flex; gap: 6px; flex-wrap: wrap; margin: 10px 0; }
  .chip-btn {
    padding: 5px 11px;
    font-size: 0.77rem;
    border-radius: 980px;
    background: var(--surface-soft);
    color: var(--text-soft);
    border: 1px solid var(--border);
  }
  .chip-btn:hover { background: var(--accent-soft); color: var(--accent); }
  .md-box { font-size: 0.88rem; color: var(--text-soft); overflow-wrap: anywhere; word-break: break-word; }
  .md-box h4 { margin: 8px 0 4px; font-size: 0.92rem; color: var(--text); }
  .md-box p { margin: 5px 0; }
  .md-box ul { margin: 5px 0 6px 18px; padding: 0; }
  .md-box table { width: 100%; border-collapse: collapse; margin: 8px 0; font-size: 0.83rem; }
  .md-box th, .md-box td { border: 1px solid var(--border); padding: 6px 9px; text-align: left; }
  .md-box th { background: var(--surface-soft); }
  .md-box a { color: var(--accent); }

  .pdf-card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 16px;
    overflow: hidden;
    box-shadow: var(--shadow);
  }
  .pdf-head {
    padding: 12px 18px;
    border-bottom: 1px solid var(--border);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
  }
  .pdf-title { font-size: 0.88rem; font-weight: 700; color: var(--text); }
  .pdf-embed {
    width: 100%;
    height: 680px;
    border: none;
    display: block;
    background: var(--surface-soft);
  }

  .empty {
    background: var(--surface);
    border: 1px dashed var(--border);
    border-radius: 16px;
    padding: 44px 24px;
    text-align: center;
    color: var(--muted);
  }
  .empty h2 { margin: 0 0 8px; font-size: 1.05rem; color: var(--text); }

  dialog {
    border: 1px solid var(--border);
    border-radius: 16px;
    background: var(--surface);
    color: var(--text);
    padding: 0;
    width: min(500px, calc(100vw - 24px));
    box-shadow: var(--shadow-lg);
  }
  dialog::backdrop {
    background: rgba(0, 0, 0, 0.45);
    backdrop-filter: blur(4px);
  }
  .dlg-head {
    padding: 14px 18px;
    border-bottom: 1px solid var(--border);
    display: flex;
    align-items: center;
    justify-content: space-between;
  }
  .dlg-head h3 { margin: 0; font-size: 1rem; }
  .dlg-body { padding: 16px 18px; }
  .dlg-field { margin-bottom: 10px; }
  .dlg-field label { display: block; font-size: 0.78rem; font-weight: 600; color: var(--muted); margin-bottom: 4px; }
  .dlg-field input, .dlg-field textarea {
    width: 100%;
    padding: 8px 11px;
    border-radius: 10px;
    border: 1px solid var(--border);
    background: var(--surface-soft);
    color: var(--text);
    font-family: inherit;
    font-size: 0.88rem;
  }
  .dlg-field textarea { min-height: 150px; resize: vertical; line-height: 1.45; }
  .dlg-foot {
    padding: 12px 18px;
    border-top: 1px solid var(--border);
    display: flex;
    justify-content: flex-end;
    gap: 8px;
  }
  .setting-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 10px 0;
    border-bottom: 1px solid var(--border);
  }
  .setting-row:last-child { border-bottom: none; }
  .setting-name { font-size: 0.89rem; font-weight: 600; color: var(--text); }
  .setting-desc { font-size: 0.78rem; color: var(--muted); line-height: 1.4; margin-top: 2px; }
  dialog#settingsDialog {
    width: min(640px, calc(100vw - 24px));
    max-height: 86vh;
    overflow: hidden;
  }
  dialog#settingsDialog[open] {
    display: flex;
    flex-direction: column;
  }
  .settings-tabs {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 10px 18px;
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    overflow-x: auto;
    flex-shrink: 0;
  }
  .settings-tab {
    padding: 7px 14px;
    border-radius: 999px;
    border: 1px solid transparent;
    background: transparent;
    color: var(--muted);
    font-size: 0.82rem;
    font-weight: 600;
    cursor: pointer;
    white-space: nowrap;
    transition: background 0.14s ease, color 0.14s ease, border-color 0.14s ease;
  }
  .settings-tab:hover {
    background: var(--surface-soft);
    color: var(--text);
  }
  .settings-tab.active {
    background: var(--accent-soft);
    color: var(--accent);
    border-color: rgba(0, 113, 227, 0.22);
  }
  .settings-scroll {
    overflow-y: auto;
    padding: 18px 20px 24px;
    background: var(--bg);
    display: flex;
    flex-direction: column;
    gap: 18px;
    flex: 1;
  }
  .time-range-row {
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
    padding-top: 2px;
  }
  .time-field {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 0.82rem;
    color: var(--text-soft);
    font-weight: 600;
  }
  input.time-input {
    padding: 5px 10px;
    border-radius: 10px;
    border: 1px solid var(--border);
    background: var(--surface-soft);
    color: var(--text);
    font-family: inherit;
    font-size: 0.83rem;
  }
  .settings-note {
    font-size: 0.78rem;
    color: var(--muted);
    line-height: 1.45;
  }
  .settings-sec-head {
    font-size: 0.73rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted);
    margin: 0 0 6px 6px;
  }
  .settings-card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 14px;
    overflow: hidden;
    box-shadow: var(--shadow);
  }
  .s-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 14px;
    padding: 13px 16px;
    border-bottom: 1px solid var(--border);
  }
  .s-row:last-child { border-bottom: none; }
  .s-row-col {
    display: flex;
    flex-direction: column;
    gap: 10px;
    padding: 14px 16px;
    border-bottom: 1px solid var(--border);
  }
  .s-row-col:last-child { border-bottom: none; }
  .seg-control {
    display: inline-flex;
    align-items: center;
    background: var(--surface-soft);
    border: 1px solid var(--border);
    padding: 3px;
    border-radius: 999px;
    gap: 2px;
    flex-shrink: 0;
  }
  .seg-control.full {
    display: grid;
    grid-template-columns: 1fr 1fr;
    width: 100%;
  }
  .seg-opt {
    padding: 6px 13px;
    font-size: 0.8rem;
    font-weight: 600;
    border-radius: 999px;
    border: none;
    background: transparent;
    color: var(--muted);
    cursor: pointer;
    transition: background 0.14s ease, color 0.14s ease, box-shadow 0.14s ease;
  }
  .seg-opt:hover { color: var(--text); }
  .seg-opt.active {
    background: var(--surface);
    color: var(--text);
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.10);
  }
  .seg-opt.active-ok {
    background: var(--accent);
    color: var(--accent-fg);
    box-shadow: 0 1px 4px rgba(0, 113, 227, 0.25);
  }
  .seg-opt.active-warn {
    background: var(--warn-fg);
    color: #ffffff;
    box-shadow: 0 1px 4px rgba(154, 87, 0, 0.25);
  }
  .ios-switch {
    position: relative;
    width: 44px;
    height: 26px;
    padding: 0;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: var(--surface-soft);
    cursor: pointer;
    flex-shrink: 0;
    transition: background 0.16s ease, border-color 0.16s ease;
  }
  .ios-switch.on {
    background: #34c759;
    border-color: #2eb350;
  }
  .ios-switch-knob {
    position: absolute;
    top: 2px;
    left: 2px;
    width: 20px;
    height: 20px;
    border-radius: 50%;
    background: #ffffff;
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.22);
    transition: transform 0.16s ease;
  }
  .ios-switch.on .ios-switch-knob {
    transform: translateX(18px);
  }
  select.theme-select {
    padding: 6px 12px;
    border-radius: 980px;
    border: 1px solid var(--border);
    background: var(--surface-soft);
    color: var(--text);
    font-family: inherit;
    font-size: 0.83rem;
  }
  dialog#antigravityGuideDialog {
    width: min(490px, calc(100vw - 24px));
    overflow: hidden;
  }
  .guide-head-title {
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
  }
  .guide-check-ico {
    width: 30px;
    height: 30px;
    border-radius: 50%;
    background: var(--ok-bg);
    color: var(--ok-fg);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
  }
  .guide-close-btn {
    width: 30px;
    height: 30px;
    padding: 0;
    border-radius: 50%;
    background: transparent;
    color: var(--muted);
    border: 1px solid transparent;
    font-size: 1.2rem;
    line-height: 1;
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }
  .guide-close-btn:hover {
    background: var(--surface-soft);
    color: var(--text);
  }
  .guide-body {
    padding: 20px 22px 18px;
    display: flex;
    flex-direction: column;
    gap: 18px;
  }
  .guide-chat-box {
    background: var(--surface-soft);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 12px 15px;
    display: flex;
    flex-direction: column;
    gap: 3px;
  }
  .guide-chat-label {
    font-size: 0.72rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted);
  }
  .guide-chat-title {
    font-size: 0.95rem;
    font-weight: 700;
    color: var(--text);
    word-break: break-word;
  }
  .guide-steps {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 13px;
  }
  .guide-step {
    display: flex;
    align-items: flex-start;
    gap: 12px;
    font-size: 0.92rem;
    color: var(--text);
    line-height: 1.45;
  }
  .guide-step-num {
    width: 26px;
    height: 26px;
    border-radius: 50%;
    background: var(--accent-soft);
    color: var(--accent);
    font-size: 0.82rem;
    font-weight: 700;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
    margin-top: 1px;
  }
  .guide-step-text {
    padding-top: 2px;
  }
  .guide-feedback {
    display: none;
    font-size: 0.82rem;
    font-weight: 600;
    padding: 8px 12px;
    border-radius: 10px;
  }
  .guide-feedback.ok {
    display: block;
    background: var(--ok-bg);
    color: var(--ok-fg);
  }
  .guide-feedback.err {
    display: block;
    background: var(--err-bg);
    color: var(--err-fg);
  }
  .toast {
    position: fixed;
    left: 50%;
    transform: translateX(-50%);
    bottom: 20px;
    z-index: 50;
    background: var(--text);
    color: var(--bg);
    padding: 9px 18px;
    border-radius: 980px;
    font-size: 0.83rem;
    font-weight: 600;
    display: none;
    box-shadow: var(--shadow-lg);
  }
  .main-nav {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    background: var(--surface-soft);
    border: 1px solid var(--border);
    border-radius: 980px;
    padding: 3px;
  }
  .main-nav-btn {
    border: none;
    background: transparent;
    color: var(--muted);
    font-size: 0.82rem;
    font-weight: 600;
    padding: 6px 13px;
    border-radius: 980px;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    transition: background 0.15s ease, color 0.15s ease, box-shadow 0.15s ease;
  }
  .main-nav-btn:hover {
    color: var(--text);
  }
  .main-nav-btn.active {
    background: var(--surface);
    color: var(--text);
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.08);
  }
  .mem-nav-badge {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    min-width: 18px;
    height: 18px;
    padding: 0 6px;
    border-radius: 980px;
    background: var(--accent);
    color: var(--accent-fg);
    font-size: 0.7rem;
    font-weight: 700;
    line-height: 1;
  }
  .mem-wrap {
    max-width: 1020px;
    margin: 0 auto;
    display: flex;
    flex-direction: column;
    gap: 18px;
  }
  .mem-hero {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 18px;
    padding: 18px 20px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    flex-wrap: wrap;
    box-shadow: 0 1px 2px rgba(0,0,0,0.03);
  }
  .mem-hero h2 {
    margin: 0 0 4px;
    font-size: 1.15rem;
    font-weight: 700;
    letter-spacing: -0.01em;
  }
  .mem-hero p {
    margin: 0;
    font-size: 0.86rem;
    color: var(--muted);
    line-height: 1.45;
  }
  .mem-hero-meta {
    margin-top: 6px;
    font-size: 0.76rem;
    color: var(--muted);
  }
  .mem-section {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 18px;
    padding: 18px 20px;
    box-shadow: 0 1px 2px rgba(0,0,0,0.03);
  }
  .mem-sec-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
    margin-bottom: 14px;
  }
  .mem-sec-title {
    margin: 0;
    font-size: 0.98rem;
    font-weight: 700;
    display: inline-flex;
    align-items: center;
    gap: 8px;
  }
  .mem-sec-sub {
    margin: 2px 0 0;
    font-size: 0.8rem;
    color: var(--muted);
  }
  .mem-list {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .mem-card {
    background: var(--surface-soft);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 13px 15px;
    display: flex;
    flex-direction: column;
    gap: 8px;
    min-width: 0;
    max-width: 100%;
  }
  .mem-card-top {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
  }
  .mem-card-title {
    font-size: 0.92rem;
    font-weight: 650;
    color: var(--text);
    line-height: 1.35;
  }
  .mem-card-body {
    font-size: 0.84rem;
    color: var(--text-soft);
    line-height: 1.48;
    white-space: pre-line;
    overflow-wrap: anywhere;
    word-break: break-word;
  }
  .mem-meta-row {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }
  .mem-chip {
    display: inline-flex;
    align-items: center;
    padding: 2px 9px;
    border-radius: 980px;
    background: var(--surface);
    border: 1px solid var(--border);
    font-size: 0.73rem;
    color: var(--muted);
  }
  .mem-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    margin-top: 2px;
  }
  .mem-form {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    margin-bottom: 14px;
    padding: 12px;
    border-radius: 14px;
    background: var(--surface-soft);
    border: 1px solid var(--border);
  }
  .mem-form input[type="text"] {
    flex: 1 1 260px;
    min-width: 180px;
    padding: 8px 12px;
    border-radius: 10px;
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--text);
    font-size: 0.85rem;
  }
  .mem-form select {
    padding: 8px 10px;
    border-radius: 10px;
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--text);
    font-size: 0.83rem;
  }
  .mem-search {
    padding: 6px 11px;
    border-radius: 980px;
    border: 1px solid var(--border);
    background: var(--surface-soft);
    color: var(--text);
    font-size: 0.81rem;
    min-width: 190px;
  }
  .mem-empty {
    padding: 18px 14px;
    text-align: center;
    color: var(--muted);
    font-size: 0.85rem;
    background: var(--surface-soft);
    border-radius: 12px;
    border: 1px dashed var(--border);
  }
  .mem-day-group {
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin-bottom: 14px;
  }
  .mem-day-group:last-child {
    margin-bottom: 0;
  }
  .mem-day-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 4px 2px 2px;
    font-size: 0.78rem;
    font-weight: 700;
    color: var(--muted);
    text-transform: uppercase;
    letter-spacing: 0.03em;
  }
  .mem-card-overdue {
    border-left: 3px solid #d93025;
  }
  .mem-card-prio-high:not(.mem-card-overdue) {
    border-left: 3px solid #d97706;
  }
  .mem-card-interrupted {
    opacity: 0.82;
    border-style: dashed;
  }
  .mem-card-muted {
    opacity: 0.78;
    background: var(--surface);
  }
  .mem-archive-panel {
    margin-top: 12px;
    border: 1px solid var(--border);
    border-radius: 12px;
    background: var(--surface-soft);
    overflow: hidden;
  }
  .mem-archive-panel > summary {
    list-style: none;
    cursor: pointer;
    padding: 10px 14px;
    font-size: 0.83rem;
    font-weight: 600;
    color: var(--muted);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    user-select: none;
  }
  .mem-archive-panel > summary::-webkit-details-marker {
    display: none;
  }
  .mem-archive-panel > summary:hover {
    color: var(--text);
    background: var(--surface-hover);
  }
  .mem-archive-panel .toggle-label-open { display: none; }
  .mem-archive-panel[open] .toggle-label-closed { display: none; }
  .mem-archive-panel[open] .toggle-label-open { display: inline; }
  .mem-archive-body {
    padding: 0 12px 12px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .mem-archive-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
    padding: 2px 2px 4px;
    font-size: 0.79rem;
    color: var(--muted);
  }
  .pill-info {
    background: rgba(0, 113, 227, 0.12);
    color: var(--accent);
  }
  .pill-danger {
    background: rgba(217, 48, 37, 0.12);
    color: #c5221f;
  }
  .btn-soft-accent {
    background: rgba(0, 113, 227, 0.1);
    color: var(--accent);
    border: 1px solid rgba(0, 113, 227, 0.22);
    border-radius: 980px;
    font-weight: 600;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 5px;
    transition: background 0.15s ease, border-color 0.15s ease;
  }
  .btn-soft-accent:hover {
    background: rgba(0, 113, 227, 0.18);
    border-color: rgba(0, 113, 227, 0.36);
  }
  .btn-quick-cmd {
    position: relative;
    background: var(--surface-soft);
    color: var(--accent);
    border: 1px solid rgba(0, 113, 227, 0.22);
    border-radius: 980px;
    font-weight: 600;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 5px;
    transition: background 0.14s ease, border-color 0.14s ease, color 0.14s ease;
  }
  .btn-quick-cmd:hover:not(:disabled) {
    background: var(--accent-soft);
    border-color: rgba(0, 113, 227, 0.38);
  }
  .btn-quick-cmd.active {
    background: var(--accent-soft);
    border-color: var(--accent);
    color: var(--accent);
  }
  .qcmd-draft-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--accent);
    display: inline-block;
    flex-shrink: 0;
  }
  @keyframes qcmdSlideIn {
    from { opacity: 0; transform: translateY(-4px); }
    to { opacity: 1; transform: translateY(0); }
  }
  .quick-cmd-drawer {
    margin-top: 10px;
    padding: 9px 10px 8px;
    border-radius: 13px;
    background: var(--surface-soft);
    border: 1px solid var(--border);
    animation: qcmdSlideIn 0.15s ease-out;
    min-width: 0;
    max-width: 100%;
  }
  .quick-cmd-bar {
    display: flex;
    align-items: flex-end;
    gap: 7px;
  }
  .quick-cmd-input {
    flex: 1 1 auto;
    min-width: 0;
    min-height: 36px;
    max-height: 96px;
    resize: none;
    overflow-y: auto;
    padding: 8px 12px;
    border-radius: 11px;
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--text);
    font-family: inherit;
    font-size: 0.85rem;
    line-height: 1.38;
  }
  .quick-cmd-input:focus {
    outline: 2px solid var(--accent);
    outline-offset: -1px;
    border-color: var(--accent);
  }
  .quick-cmd-send {
    flex-shrink: 0;
    height: 36px;
    padding: 0 13px;
  }
  .quick-cmd-close {
    width: 28px;
    height: 28px;
    padding: 0;
    border-radius: 50%;
    background: transparent;
    color: var(--muted);
    border: 1px solid transparent;
    font-size: 1.15rem;
    line-height: 1;
    flex-shrink: 0;
    align-self: center;
  }
  .quick-cmd-close:hover:not(:disabled) {
    background: var(--surface-hover);
    color: var(--text);
  }
  .quick-cmd-hint {
    margin-top: 5px;
    padding: 0 2px;
    font-size: 0.73rem;
    color: var(--muted);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
  }
  .quick-cmd-err {
    color: var(--err-fg);
    font-weight: 600;
  }
  .quick-cmd-receipt {
    margin-top: 9px;
    padding: 7px 11px;
    border-radius: 11px;
    background: var(--ok-bg);
    color: var(--ok-fg);
    font-size: 0.8rem;
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    animation: qcmdSlideIn 0.15s ease-out;
    min-width: 0;
    max-width: 100%;
  }
  .quick-cmd-receipt-text {
    flex: 1 1 140px;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .quick-cmd-receipt-link {
    background: transparent;
    border: none;
    padding: 2px 6px;
    border-radius: 8px;
    color: inherit;
    font-size: 0.77rem;
    font-weight: 700;
    text-decoration: underline;
    text-underline-offset: 2px;
    cursor: pointer;
    flex-shrink: 0;
  }
  .quick-cmd-receipt-link:hover {
    background: rgba(0, 0, 0, 0.06);
  }
  .quick-cmd-receipt-dismiss {
    width: 22px;
    height: 22px;
    padding: 0;
    border: none;
    border-radius: 50%;
    background: transparent;
    color: inherit;
    font-size: 1rem;
    line-height: 1;
    cursor: pointer;
    flex-shrink: 0;
    opacity: 0.75;
  }
  .quick-cmd-receipt-dismiss:hover {
    opacity: 1;
    background: rgba(0, 0, 0, 0.08);
  }
  .mem-file-link {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 3px 10px;
    border-radius: 980px;
    background: rgba(0, 113, 227, 0.08);
    border: 1px solid rgba(0, 113, 227, 0.24);
    color: var(--accent);
    font-size: 0.74rem;
    font-weight: 600;
    text-decoration: none;
    cursor: pointer;
    transition: background 0.15s ease, border-color 0.15s ease;
  }
  .mem-file-link:hover {
    background: rgba(0, 113, 227, 0.16);
    border-color: rgba(0, 113, 227, 0.42);
    text-decoration: underline;
  }
  .mem-file-link .ico {
    width: 12px;
    height: 12px;
    flex-shrink: 0;
  }
  .ml-email-link {
    color: inherit;
    text-decoration: none;
    display: inline-flex;
    align-items: center;
    gap: 5px;
    transition: color 0.15s ease;
  }
  .ml-email-link:hover {
    color: var(--accent);
    text-decoration: underline;
  }
  .ml-email-link .ico {
    width: 13px;
    height: 13px;
    opacity: 0.65;
    flex-shrink: 0;
  }
  .ml-email-link:hover .ico {
    opacity: 1;
  }
  .ml-manual-pill {
    text-decoration: none;
    cursor: pointer;
    transition: filter 0.14s ease, transform 0.08s ease;
  }
  .ml-manual-pill:hover {
    filter: brightness(0.92);
    text-decoration: underline;
  }
  .ml-manual-pill .ico {
    width: 12px;
    height: 12px;
    flex-shrink: 0;
  }
  .ml-manual-actions {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
    margin-top: 6px;
  }
  .guide-countdown {
    margin: 0 0 12px;
    padding: 10px 12px;
    border-radius: 12px;
    background: rgba(0, 113, 227, 0.08);
    border: 1px solid rgba(0, 113, 227, 0.22);
    display: flex;
    flex-direction: column;
    gap: 7px;
  }
  .guide-countdown.ready {
    background: rgba(24, 128, 56, 0.1);
    border-color: rgba(24, 128, 56, 0.28);
  }
  .guide-countdown-text {
    font-size: 0.82rem;
    font-weight: 600;
    color: var(--text);
  }
  .guide-progress-track {
    width: 100%;
    height: 5px;
    border-radius: 980px;
    background: rgba(128, 128, 128, 0.22);
    overflow: hidden;
  }
  .guide-progress-fill {
    height: 100%;
    width: 0%;
    border-radius: 980px;
    background: var(--accent);
    transition: width 0.25s linear, background-color 0.2s ease;
  }
  .guide-countdown.ready .guide-progress-fill {
    background: #188038;
  }
  .chat-model-sel {
    padding: 5px 10px;
    border-radius: 980px;
    border: 1px solid var(--border);
    background: var(--surface-soft);
    color: var(--text);
    font-size: 0.78rem;
    font-weight: 500;
    cursor: pointer;
    max-width: 195px;
  }
  .seg-tab-empty {
    opacity: 0.55;
  }
  @media (prefers-color-scheme: dark) {
    :root:not([data-theme="light"]) .mem-card {
      background: rgba(255, 255, 255, 0.045);
      border-color: rgba(255, 255, 255, 0.13);
    }
    :root:not([data-theme="light"]) .mem-sec-sub,
    :root:not([data-theme="light"]) .mem-hero-meta,
    :root:not([data-theme="light"]) .mem-day-head {
      color: #b4b4bd;
    }
    :root:not([data-theme="light"]) .mem-chip {
      background: rgba(255, 255, 255, 0.07);
      border-color: rgba(255, 255, 255, 0.15);
      color: #d1d1d8;
    }
    :root:not([data-theme="light"]) .pill-danger {
      background: rgba(255, 99, 91, 0.2);
      color: #ff8a80;
    }
    :root:not([data-theme="light"]) .pill-info {
      background: rgba(64, 156, 255, 0.2);
      color: #6cb4ff;
    }
    :root:not([data-theme="light"]) .btn-soft-accent {
      background: rgba(64, 156, 255, 0.16);
      color: #7cc0ff;
      border-color: rgba(64, 156, 255, 0.32);
    }
    :root:not([data-theme="light"]) .btn-quick-cmd {
      background: rgba(255, 255, 255, 0.06);
      color: #7cc0ff;
      border-color: rgba(64, 156, 255, 0.28);
    }
    :root:not([data-theme="light"]) .btn-quick-cmd.active,
    :root:not([data-theme="light"]) .btn-quick-cmd:hover:not(:disabled) {
      background: rgba(64, 156, 255, 0.18);
      border-color: rgba(64, 156, 255, 0.52);
    }
    :root:not([data-theme="light"]) .quick-cmd-drawer {
      background: rgba(255, 255, 255, 0.05);
      border-color: rgba(255, 255, 255, 0.14);
    }
    :root:not([data-theme="light"]) .quick-cmd-input {
      background: rgba(0, 0, 0, 0.32);
      border-color: rgba(255, 255, 255, 0.16);
    }
    :root:not([data-theme="light"]) .quick-cmd-receipt-link:hover,
    :root:not([data-theme="light"]) .quick-cmd-receipt-dismiss:hover {
      background: rgba(255, 255, 255, 0.10);
    }
    :root:not([data-theme="light"]) .mem-file-link {
      background: rgba(64, 156, 255, 0.14);
      color: #7cc0ff;
      border-color: rgba(64, 156, 255, 0.32);
    }
  }
  :root[data-theme="dark"] .mem-card {
    background: rgba(255, 255, 255, 0.045);
    border-color: rgba(255, 255, 255, 0.13);
  }
  :root[data-theme="dark"] .mem-sec-sub,
  :root[data-theme="dark"] .mem-hero-meta,
  :root[data-theme="dark"] .mem-day-head {
    color: #b4b4bd;
  }
  :root[data-theme="dark"] .mem-chip {
    background: rgba(255, 255, 255, 0.07);
    border-color: rgba(255, 255, 255, 0.15);
    color: #d1d1d8;
  }
  :root[data-theme="dark"] .pill-danger {
    background: rgba(255, 99, 91, 0.2);
    color: #ff8a80;
  }
  :root[data-theme="dark"] .pill-info {
    background: rgba(64, 156, 255, 0.2);
    color: #6cb4ff;
  }
  :root[data-theme="dark"] .btn-soft-accent {
    background: rgba(64, 156, 255, 0.16);
    color: #7cc0ff;
    border-color: rgba(64, 156, 255, 0.32);
  }
  :root[data-theme="dark"] .btn-quick-cmd {
    background: rgba(255, 255, 255, 0.06);
    color: #7cc0ff;
    border-color: rgba(64, 156, 255, 0.28);
  }
  :root[data-theme="dark"] .btn-quick-cmd.active,
  :root[data-theme="dark"] .btn-quick-cmd:hover:not(:disabled) {
    background: rgba(64, 156, 255, 0.18);
    border-color: rgba(64, 156, 255, 0.52);
  }
  :root[data-theme="dark"] .quick-cmd-drawer {
    background: rgba(255, 255, 255, 0.05);
    border-color: rgba(255, 255, 255, 0.14);
  }
  :root[data-theme="dark"] .quick-cmd-input {
    background: rgba(0, 0, 0, 0.32);
    border-color: rgba(255, 255, 255, 0.16);
  }
  :root[data-theme="dark"] .quick-cmd-receipt-link:hover,
  :root[data-theme="dark"] .quick-cmd-receipt-dismiss:hover {
    background: rgba(255, 255, 255, 0.10);
  }
  :root[data-theme="dark"] .mem-file-link {
    background: rgba(64, 156, 255, 0.14);
    color: #7cc0ff;
    border-color: rgba(64, 156, 255, 0.32);
  }
  @media (max-width: 620px) {
    .topbar {
      padding: 10px 12px;
      gap: 8px;
      flex-wrap: wrap;
    }
    .topbar .brand {
      flex: 1 1 auto;
      min-width: 0;
      gap: 6px;
    }
    .topbar .brand h1 {
      font-size: 0.96rem;
      white-space: nowrap;
    }
    .topbar .top-actions {
      gap: 4px;
      flex-shrink: 0;
    }
    .topbar .top-btn-label {
      display: none;
    }
    .topbar #presenceHandoffBtn {
      display: none;
    }
    .topbar .main-nav {
      order: 3;
      width: 100%;
      justify-content: stretch;
    }
    .topbar .main-nav-btn {
      flex: 1 1 50%;
      justify-content: center;
      padding: 6px 10px;
    }
    .quick-cmd-bar {
      flex-wrap: wrap;
    }
    .quick-cmd-input {
      flex: 1 1 100%;
    }
    .quick-cmd-send {
      flex: 1 1 auto;
    }
    .quick-cmd-receipt-text {
      white-space: normal;
      overflow-wrap: anywhere;
    }
  }
</style>
</head>
<body>
<header class="topbar">
  <div class="brand">
    <h1>Centro Back-Office</h1>
    <span id="unreadBadge" class="pill badge-ok">Aggiornato</span>
    <span id="livePill" class="pill" style="display:none;"><span class="dot pulse"></span><span id="liveText">Elaborazione in corso</span></span>
  </div>
  <nav class="main-nav" aria-label="Sezioni principali">
    <button type="button" id="navTabRequests" class="main-nav-btn active" onclick="switchMainView('requests')">Richieste <span id="requestsNavBadge" class="mem-nav-badge" style="display:none;">0</span></button>
    <button type="button" id="navTabScheduled" class="main-nav-btn" onclick="switchMainView('scheduled')">In programma</button>
    <button type="button" id="navTabMemory" class="main-nav-btn" onclick="switchMainView('memory')">Memoria &amp; Sospesi <span id="memoryNavBadge" class="mem-nav-badge" style="display:none;">0</span></button>
  </nav>
  <div class="top-actions">
    <button class="btn-secondary btn-sm" id="presenceHandoffBtn" onclick="togglePresenceHandoff()" title="Scegli se gestire le notifiche email su questo PC o su Telegram">Monitoraggio attivo</button>
    <button class="btn-ghost btn-sm" onclick="pollNow()" title="Controlla nuove richieste"><svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12a9 9 0 1 1-2.64-6.36"/><polyline points="21 3 21 9 15 9"/></svg><span class="top-btn-label">Aggiorna</span></button>
    <button class="btn-ghost btn-sm" onclick="openDedicatedWindow()" title="Apri in finestra dedicata"><svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg><span class="top-btn-label">Finestra dedicata</span></button>
    <button class="btn-ghost btn-sm" onclick="openSettingsModal()" title="Impostazioni"><svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg><span class="top-btn-label">Impostazioni</span></button>
  </div>
</header>

<div id="remoteBridgeBanner" style="display:none;max-width:1200px;margin:14px auto 0;padding:0 18px;"></div>

<main class="wrap" id="appRoot">
  <div class="empty">Caricamento in corso...</div>
</main>

<main class="wrap" id="memoryRoot" style="display:none;">
  <div class="empty">Caricamento memoria in corso...</div>
</main>

<main class="wrap" id="scheduledRoot" style="display:none;">
  <div class="empty">Caricamento attività in programma...</div>
</main>

<dialog id="settingsDialog">
  <div class="dlg-head">
    <h3>Impostazioni</h3>
    <button class="btn-ghost btn-sm" onclick="closeDialog('settingsDialog')">Chiudi</button>
  </div>
  <div class="settings-scroll" id="settingsBody"></div>
</dialog>

<dialog id="confirmSendDialog">
  <div class="dlg-head">
    <h3>Conferma invio email</h3>
    <button class="btn-ghost btn-sm" onclick="closeDialog('confirmSendDialog')">Annulla</button>
  </div>
  <div class="dlg-body" id="confirmSendBody" style="font-size:0.9rem;"></div>
  <div class="dlg-foot">
    <button class="btn-secondary" onclick="closeDialog('confirmSendDialog')">Annulla</button>
    <button id="confirmSendBtn" class="btn-primary" onclick="executeConfirmedSend()">Conferma e Invia</button>
  </div>
</dialog>

<dialog id="manualReplyDialog" style="max-width:580px;">
  <div class="dlg-head">
    <h3>Risposta manuale</h3>
    <button class="btn-ghost btn-sm" onclick="closeDialog('manualReplyDialog')">Chiudi</button>
  </div>
  <div class="dlg-body">
    <div class="dlg-field">
      <label for="manualTo">Destinatario</label>
      <input id="manualTo" type="email" />
    </div>
    <div class="dlg-field">
      <label for="manualSubject">Oggetto</label>
      <input id="manualSubject" type="text" />
    </div>
    <div class="dlg-field">
      <label for="manualBody">Messaggio</label>
      <textarea id="manualBody" placeholder="Scrivi qui la tua risposta..."></textarea>
    </div>
  </div>
  <div class="dlg-foot" style="justify-content:space-between;flex-wrap:wrap;">
    <a id="manualMailtoLink" class="btn-doc btn-ghost btn-sm" href="#" target="_blank">Apri nel client email</a>
    <div style="display:flex;gap:8px;">
      <button class="btn-secondary btn-sm" onclick="submitManualReply('draft')">Salva bozza</button>
      <button class="btn-primary btn-sm" onclick="submitManualReply('send')">Invia ora</button>
    </div>
  </div>
</dialog>

<dialog id="antigravityGuideDialog" aria-labelledby="agGuideHeading">
  <div class="dlg-head">
    <div class="guide-head-title">
      <span class="guide-check-ico" aria-hidden="true">
        <svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>
      </span>
      <h3 id="agGuideHeading">Chat pronta in Antigravity</h3>
    </div>
    <button type="button" class="guide-close-btn" onclick="closeDialog('antigravityGuideDialog')" aria-label="Chiudi" title="Chiudi">&times;</button>
  </div>
  <div class="guide-body">
    <div id="agGuideCountdownBox" class="guide-countdown">
      <div id="agGuideCountdownText" class="guide-countdown-text">Preparazione della nuova chat in corso...</div>
      <div class="guide-progress-track"><div id="agGuideProgressFill" class="guide-progress-fill"></div></div>
    </div>
    <div class="guide-chat-box">
      <span class="guide-chat-label">Chat creata</span>
      <span class="guide-chat-title" id="agGuideTitle">Scadenziario</span>
    </div>
    <ol class="guide-steps">
      <li class="guide-step">
        <span class="guide-step-num">1</span>
        <span class="guide-step-text"><strong>Apri Antigravity</strong></span>
      </li>
      <li class="guide-step">
        <span class="guide-step-num">2</span>
        <span class="guide-step-text">Vai sulla cartella <strong>&ldquo;<span id="agGuideProjectName">Back-Office</span>&rdquo;</strong></span>
      </li>
      <li class="guide-step">
        <span class="guide-step-num">3</span>
        <span class="guide-step-text">Accedi alla chat più recente, l'agente ti aspetta lì.</span>
      </li>
    </ol>
    <div id="agGuideFeedback" class="guide-feedback" role="status" aria-live="polite"></div>
  </div>
  <div class="dlg-foot">
    <button type="button" class="btn-secondary" onclick="closeDialog('antigravityGuideDialog')">Chiudi</button>
    <button type="button" id="agGuideLaunchBtn" class="btn-primary" onclick="launchAntigravityFromGuide()">Avvia Antigravity</button>
  </div>
</dialog>

<div id="toastMsg" class="toast"></div>

<script>
const urlEventId = (() => {
  const v = new URLSearchParams(window.location.search).get('event');
  return v && /^\d+$/.test(v) ? Number(v) : null;
})();
const urlOpenSettings = new URLSearchParams(window.location.search).get('settings') === '1';
const urlInitialView = (new URLSearchParams(window.location.search).get('view') || '').toLowerCase() === 'memory' ? 'memory' : 'requests';
let activeMainView = urlInitialView;
let memoryState = null;
const autoAckedIds = new Set();
let autoAckTimer = null;
let autoAckTargetId = null;
let currentRenderedActiveEv = null;
let memoryTimelineTab = 'recent';
let memorySearchQuery = '';
let memoryResumePayloads = {};
let memoryDigestBusy = false;
let memoryDigestNotice = '';
let memShowStaleOverdue = false;
let memShowCompletedTodos = false;
let memShowCompletedTimeline = false;
let lastOpenSettingsSeq = null;
let selectedId = urlEventId;
let userSelectedManually = false;
let forceListView = false;
let currentFilter = 'unread';
let lastState = null;
let lastFingerprint = '';
let pollTimer = null;
let pendingSendEventId = null;
let pendingManualEventId = null;
let currentThemePref = 'system';
const draftInputs = {};
const pendingMessages = {};
const scadAnomalyInputs = {};
const scadAnomalyFeedback = {};
const scadPresetPrompts = {};
const scadSummaryFeedback = {};
const emailAgyInputs = {};
const mlDraftDecisions = {};
const mlDraftCleanup = {};
let activeQuickCmdKey = null;
let quickCmdSendingKey = null;
const quickCmdDrafts = {};
const quickCmdErrors = {};
const quickCmdReceipts = {};
let quickCmdTargets = {};
let agGuideCountdownTimer = null;
function getPreferredChatModel() {
  const fromState = lastState && lastState.interactive_model;
  const clean = String(fromState || '').trim();
  return clean || 'gemini-4-neon-low';
}

function updateTopbarStatusPills(unreadCount, activeWorking) {
  const badge = document.getElementById('unreadBadge');
  const livePill = document.getElementById('livePill');
  const reqNavBadge = document.getElementById('requestsNavBadge');
  if (livePill) {
    livePill.style.display = activeWorking ? 'inline-flex' : 'none';
    livePill.className = 'pill badge-unread';
  }
  if (badge) {
    if (activeWorking && unreadCount <= 0) {
      badge.style.display = 'none';
    } else {
      badge.style.display = 'inline-flex';
      badge.textContent = unreadCount > 0 ? `${unreadCount} nuove` : 'Aggiornato';
      badge.className = 'pill ' + (unreadCount > 0 ? 'badge-unread' : 'badge-ok');
    }
  }
  if (reqNavBadge) {
    if (unreadCount > 0) {
      reqNavBadge.textContent = String(unreadCount);
      reqNavBadge.style.display = 'inline-flex';
    } else {
      reqNavBadge.style.display = 'none';
    }
  }
}

function getBasePath() {
  let p = (window.location.pathname || '/').replace(/\/{2,}/g, '/').replace(/\/index\.html$/i, '/');
  if (!p.endsWith('/')) p += '/';
  return p;
}

function apiUrl(ep) {
  return getBasePath() + String(ep || '').replace(/^\/+/, '');
}

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

function initials(name) {
  const parts = String(name || 'BO').trim().split(/\s+/).filter(Boolean);
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
  return (parts[0] || 'BO').slice(0, 2).toUpperCase();
}

function svgIcon(name) {
  const paths = {
    pdf: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/>',
    send: '<line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/>',
    bookmark: '<path d="m19 21-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z"/>',
    tag: '<path d="M20.59 13.41 13.42 20.58a2 2 0 0 1-2.83 0L2 12V2h10l8.59 8.59a2 2 0 0 1 0 2.82z"/><line x1="7" y1="7" x2="7.01" y2="7"/>',
    doc: '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
    check: '<polyline points="20 6 9 17 4 12"/>',
    trash: '<polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>',
    ban: '<circle cx="12" cy="12" r="10"/><line x1="4.93" y1="4.93" x2="19.07" y2="19.07"/>',
    edit: '<path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/>',
    sparkles: '<path d="m12 3-1.9 5.8L4.3 10.7l5.8 1.9L12 18.4l1.9-5.8 5.8-1.9-5.8-1.9Z"/>',
    zap: '<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>',
    table: '<rect x="3" y="3" width="18" height="18" rx="2"/><line x1="3" y1="9" x2="21" y2="9"/><line x1="3" y1="15" x2="21" y2="15"/><line x1="9" y1="9" x2="9" y2="21"/>',
    split: '<rect x="3" y="3" width="18" height="18" rx="2"/><line x1="12" y1="3" x2="12" y2="21"/>',
    shield_check: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><polyline points="9 12 11 14 15 10"/>',
    copy: '<rect x="9" y="9" width="13" height="13" rx="2" ry="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
    external: '<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/>'
  };
  return `<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name] || ''}</svg>`;
}

function applyTheme(pref) {
  const clean = (pref === 'light' || pref === 'dark') ? pref : 'system';
  currentThemePref = clean;
  if (clean === 'system') document.documentElement.removeAttribute('data-theme');
  else document.documentElement.setAttribute('data-theme', clean);
  const sel = document.getElementById('themeSelect');
  if (sel) sel.value = clean;
  document.querySelectorAll('[data-theme-opt]').forEach(btn => {
    btn.classList.toggle('active', btn.getAttribute('data-theme-opt') === clean);
  });
}

function setThemePreference(pref) {
  try { localStorage.setItem('bo_theme', pref); } catch (e) {}
  applyTheme(pref);
}

(() => {
  let saved = 'system';
  try { saved = localStorage.getItem('bo_theme') || 'system'; } catch (e) {}
  applyTheme(saved);
})();

function showMsg(txt) {
  const el = document.getElementById('toastMsg');
  el.textContent = txt;
  el.style.display = 'block';
  clearTimeout(showMsg._t);
  showMsg._t = setTimeout(() => { el.style.display = 'none'; }, 3000);
}

function qcmdDomId(key) {
  return 'qcmd-input-' + String(key || '').replace(/[^a-zA-Z0-9_-]/g, '_');
}

function registerQuickCmdTarget(key, meta) {
  quickCmdTargets[key] = Object.assign({ view: 'requests', placeholder: "Scrivi un comando breve per l'agente..." }, meta || {});
  return key;
}

function renderQuickCmdButton(key, opts) {
  const o = opts || {};
  const isOpen = activeQuickCmdKey === key;
  const hasDraft = Boolean(String(quickCmdDrafts[key] || '').trim());
  const safeKey = esc(String(key).replace(/\\/g, '\\\\').replace(/'/g, "\\'"));
  const titleAttr = o.title || 'Lascia un comando veloce all’agente in background senza aprire la chat';
  const labelTxt = o.label || 'Comando rapido';
  return `<button type="button" class="btn-quick-cmd btn-sm${isOpen ? ' active' : ''}" onclick="toggleQuickCmd('${safeKey}')" aria-expanded="${isOpen ? 'true' : 'false'}" title="${esc(titleAttr)}">${svgIcon('zap')}<span>${esc(labelTxt)}</span>${hasDraft && !isOpen ? '<span class="qcmd-draft-dot" title="Bozza non ancora inviata"></span>' : ''}</button>`;
}

function renderQuickCmdSlot(key) {
  const target = quickCmdTargets[key] || {};
  const isOpen = activeQuickCmdKey === key;
  const isSending = quickCmdSendingKey === key;
  const draftVal = String(quickCmdDrafts[key] || '');
  const errTxt = String(quickCmdErrors[key] || '');
  const receipt = quickCmdReceipts[key] || null;
  const domId = qcmdDomId(key);
  const safeKey = esc(String(key).replace(/\\/g, '\\\\').replace(/'/g, "\\'"));

  let drawerHtml = '';
  if (isOpen) {
    const placeholder = target.placeholder || "Scrivi un comando breve per l'agente...";
    drawerHtml = `
      <div class="quick-cmd-drawer" role="region" aria-label="Comando rapido all'agente">
        <div class="quick-cmd-bar">
          <textarea id="${domId}" class="quick-cmd-input" rows="1" placeholder="${esc(placeholder)}" ${isSending ? 'disabled' : ''} oninput="onQuickCmdInput('${safeKey}', this)" onkeydown="onQuickCmdKeydown(event, '${safeKey}')">${esc(draftVal)}</textarea>
          <button type="button" class="btn-primary btn-sm quick-cmd-send" onclick="submitQuickCmd('${safeKey}')" ${isSending ? 'disabled' : ''}>${isSending ? '<span class="btn-spinner"></span><span>Invio...</span>' : `${svgIcon('send')}<span>Invia all'agente</span>`}</button>
          <button type="button" class="quick-cmd-close" onclick="closeQuickCmd('${safeKey}')" title="Chiudi (Esc)" aria-label="Chiudi comando rapido" ${isSending ? 'disabled' : ''}>&times;</button>
        </div>
        <div class="quick-cmd-hint">
          <span>${errTxt ? `<span class="quick-cmd-err">${esc(errTxt)}</span>` : "Invio esegue in background senza cambiare finestra · Shift+Invio va a capo · Esc chiude"}</span>
        </div>
      </div>`;
  }

  let receiptHtml = '';
  if (receipt && !isOpen) {
    const cmdPreview = String(receipt.text || '').replace(/\s+/g, ' ').trim();
    const shortCmd = cmdPreview.length > 72 ? cmdPreview.slice(0, 69) + '…' : cmdPreview;
    receiptHtml = `
      <div class="quick-cmd-receipt" role="status" aria-live="polite">
        <span class="quick-cmd-receipt-text" title="${esc(cmdPreview)}">✓ Inviato all'agente: &ldquo;${esc(shortCmd)}&rdquo; · In esecuzione in background</span>
        <button type="button" class="quick-cmd-receipt-link" onclick="launchAntigravityFromReceipt()" title="Apri Antigravity se vuoi seguire l'esecuzione">Apri Antigravity ↗</button>
        <button type="button" class="quick-cmd-receipt-dismiss" onclick="dismissQuickCmdReceipt('${safeKey}')" aria-label="Nascondi conferma" title="Nascondi">&times;</button>
      </div>`;
  }

  return drawerHtml + receiptHtml;
}

function autoResizeQuickCmdInput(el) {
  if (!el) return;
  el.style.height = 'auto';
  el.style.height = Math.min(Math.max(el.scrollHeight, 36), 96) + 'px';
}

function rerenderQuickCmdView(view) {
  const v = view || 'requests';
  if (v === 'scheduled') {
    renderScheduledView();
    return;
  }
  if (v === 'memory') {
    renderMemoryView();
    return;
  }
  lastFingerprint = '';
  if (lastState) render(lastState);
}

function toggleQuickCmd(key) {
  const target = quickCmdTargets[key] || { view: 'requests' };
  if (activeQuickCmdKey === key) {
    activeQuickCmdKey = null;
    delete quickCmdErrors[key];
    rerenderQuickCmdView(target.view);
    return;
  }
  activeQuickCmdKey = key;
  delete quickCmdErrors[key];
  rerenderQuickCmdView(target.view);
  setTimeout(() => {
    const inp = document.getElementById(qcmdDomId(key));
    if (inp) {
      inp.focus({ preventScroll: true });
      autoResizeQuickCmdInput(inp);
      try {
        const len = inp.value.length;
        inp.setSelectionRange(len, len);
      } catch (e) {}
      if (typeof inp.scrollIntoView === 'function') {
        inp.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      }
    }
  }, 10);
}

function closeQuickCmd(key) {
  if (quickCmdSendingKey === key) return;
  const target = quickCmdTargets[key] || { view: 'requests' };
  if (activeQuickCmdKey === key) {
    activeQuickCmdKey = null;
    delete quickCmdErrors[key];
    rerenderQuickCmdView(target.view);
  }
}

function onQuickCmdInput(key, el) {
  if (!el) return;
  quickCmdDrafts[key] = el.value;
  if (quickCmdErrors[key]) {
    delete quickCmdErrors[key];
    const hint = el.closest('.quick-cmd-drawer') && el.closest('.quick-cmd-drawer').querySelector('.quick-cmd-hint span');
    if (hint) hint.textContent = "Invio esegue in background senza cambiare finestra · Shift+Invio va a capo · Esc chiude";
  }
  autoResizeQuickCmdInput(el);
}

function onQuickCmdKeydown(evt, key) {
  if (evt.key === 'Escape') {
    evt.preventDefault();
    closeQuickCmd(key);
    return;
  }
  if (evt.key === 'Enter' && !evt.shiftKey && !evt.isComposing) {
    evt.preventDefault();
    submitQuickCmd(key);
  }
}

function dismissQuickCmdReceipt(key) {
  const target = quickCmdTargets[key] || { view: 'requests' };
  delete quickCmdReceipts[key];
  rerenderQuickCmdView(target.view);
}

async function launchAntigravityFromReceipt() {
  const res = await postJson('api/launch-antigravity', {});
  if (res && res.ok) {
    showMsg('Antigravity in primo piano.');
  } else {
    showMsg((res && (res.message || res.error)) || 'Impossibile aprire Antigravity.');
  }
}

async function submitQuickCmd(key) {
  if (quickCmdSendingKey) return;
  const target = quickCmdTargets[key];
  if (!target) return;
  const inp = document.getElementById(qcmdDomId(key));
  const rawTxt = inp ? inp.value : (quickCmdDrafts[key] || '');
  const txt = String(rawTxt || '').trim();
  if (!txt) {
    quickCmdErrors[key] = 'Scrivi un comando prima di inviare.';
    rerenderQuickCmdView(target.view);
    const el = document.getElementById(qcmdDomId(key));
    if (el) el.focus();
    return;
  }
  quickCmdDrafts[key] = rawTxt;
  delete quickCmdErrors[key];
  quickCmdSendingKey = key;
  rerenderQuickCmdView(target.view);

  let endpoint = 'api/open-in-antigravity';
  let payload = {
    id: Number(target.evId),
    mode: 'instruction',
    prompt: txt,
    focus: false,
    model: getPreferredChatModel()
  };
  if (target.kind === 'scad_anomaly') {
    payload.anomaly_idx = Number(target.anomalyIdx);
  } else if (target.kind === 'scheduled') {
    endpoint = 'api/scheduled/command';
    payload = {
      id: String(target.schedId || ''),
      mode: 'instruction',
      prompt: txt,
      model: getPreferredChatModel()
    };
  } else if (target.kind === 'memory') {
    const memPayload = memoryResumePayloads[target.memKey] || {};
    endpoint = 'api/memory/resume-chat';
    payload = Object.assign({}, memPayload, {
      mode: 'instruction',
      prompt: txt,
      focus: false,
      model: getPreferredChatModel()
    });
  }

  let res = null;
  try {
    res = await postJson(endpoint, payload);
  } catch (e) {
    res = { ok: false, error: 'Errore di rete durante l\'invio.' };
  }
  quickCmdSendingKey = null;

  if (res && res.ok) {
    delete quickCmdDrafts[key];
    delete quickCmdErrors[key];
    if (activeQuickCmdKey === key) activeQuickCmdKey = null;
    quickCmdReceipts[key] = { text: txt, title: res.title || '', ts: Date.now() };
    showMsg("Comando inviato all'agente in background.");
    rerenderQuickCmdView(target.view);
    if (target.view === 'requests') {
      fetchState().catch(() => {});
    }
  } else {
    quickCmdErrors[key] = (res && (res.message || res.error)) || "Impossibile inviare il comando all'agente.";
    activeQuickCmdKey = key;
    showMsg(quickCmdErrors[key]);
    rerenderQuickCmdView(target.view);
    setTimeout(() => {
      const el = document.getElementById(qcmdDomId(key));
      if (el) {
        el.focus({ preventScroll: true });
        autoResizeQuickCmdInput(el);
      }
    }, 10);
  }
}

async function withButtonBusy(btn, loadingLabel, fn) {
  const SPINNER_DELAY_MS = 180;
  const MIN_SPINNER_MS = 250;
  const target = (btn && btn.tagName === 'BUTTON') ? btn : null;
  const origHtml = target ? target.innerHTML : '';
  const prevMinWidth = target ? target.style.minWidth : '';
  const row = target ? target.closest('.actions-row') : null;
  const siblings = row ? Array.from(row.querySelectorAll('button')) : [];
  const prevDisabled = siblings.map(b => b.disabled);
  let spinnerShownAt = 0;
  let delayTimer = null;

  if (target) target.disabled = true;
  siblings.forEach(b => { b.disabled = true; });

  if (target) {
    delayTimer = setTimeout(() => {
      if (!target.isConnected) return;
      if (target.offsetWidth > 0) target.style.minWidth = `${target.offsetWidth}px`;
      target.innerHTML = `<span class="btn-spinner"></span><span>${esc(loadingLabel || 'Attendere...')}</span>`;
      spinnerShownAt = Date.now();
    }, SPINNER_DELAY_MS);
  }

  try {
    return await fn();
  } finally {
    if (delayTimer !== null) clearTimeout(delayTimer);
    if (spinnerShownAt > 0) {
      const elapsed = Date.now() - spinnerShownAt;
      if (elapsed < MIN_SPINNER_MS) {
        await new Promise(resolve => setTimeout(resolve, MIN_SPINNER_MS - elapsed));
      }
    }
    siblings.forEach((b, idx) => {
      if (b && b.isConnected) b.disabled = prevDisabled[idx];
    });
    if (target && target.isConnected) {
      if (spinnerShownAt > 0) {
        target.innerHTML = origHtml;
        target.style.minWidth = prevMinWidth;
      }
      target.disabled = false;
    }
  }
}

function openSettingsModal() {
  renderSettingsModal();
  const dlg = document.getElementById('settingsDialog');
  if (dlg && typeof dlg.showModal === 'function' && !dlg.open) dlg.showModal();
}

function closeDialog(id) {
  if (id === 'antigravityGuideDialog' && agGuideCountdownTimer) {
    clearInterval(agGuideCountdownTimer);
    agGuideCountdownTimer = null;
  }
  const dlg = document.getElementById(id);
  if (dlg && dlg.open) dlg.close();
}

function openAntigravityGuideModal(chatTitle, projectName, prepSeconds) {
  if (agGuideCountdownTimer) {
    clearInterval(agGuideCountdownTimer);
    agGuideCountdownTimer = null;
  }
  const waitSec = typeof prepSeconds === 'number' && prepSeconds >= 0 ? Math.round(prepSeconds) : 2;
  const headingEl = document.getElementById('agGuideHeading');
  const titleEl = document.getElementById('agGuideTitle');
  const projEl = document.getElementById('agGuideProjectName');
  const fbEl = document.getElementById('agGuideFeedback');
  const launchBtn = document.getElementById('agGuideLaunchBtn');
  const cdBox = document.getElementById('agGuideCountdownBox');
  const cdText = document.getElementById('agGuideCountdownText');
  const cdFill = document.getElementById('agGuideProgressFill');

  if (titleEl) titleEl.textContent = String(chatTitle || 'Back-Office');
  if (projEl) projEl.textContent = String(projectName || 'Centro Notifiche Back-Office');
  if (fbEl) {
    fbEl.textContent = '';
    fbEl.className = 'guide-feedback';
  }

  const markReady = () => {
    if (agGuideCountdownTimer) {
      clearInterval(agGuideCountdownTimer);
      agGuideCountdownTimer = null;
    }
    if (headingEl) headingEl.textContent = 'Chat pronta in Antigravity';
    if (cdBox) cdBox.classList.add('ready');
    if (cdText) cdText.textContent = 'Chat pronta! Ora puoi passare su Antigravity.';
    if (cdFill) cdFill.style.width = '100%';
    if (launchBtn) {
      launchBtn.disabled = false;
      launchBtn.textContent = 'Vai su Antigravity';
    }
  };

  if (waitSec <= 0) {
    markReady();
  } else {
    let remaining = waitSec;
    if (headingEl) headingEl.textContent = 'Preparazione chat in Antigravity...';
    if (cdBox) cdBox.classList.remove('ready');
    if (cdText) cdText.textContent = `La nuova chat sarà visibile su Antigravity tra ${remaining} secondi...`;
    if (cdFill) cdFill.style.width = '10%';
    if (launchBtn) {
      launchBtn.disabled = true;
      launchBtn.textContent = `Pronta tra ${remaining}s...`;
    }
    agGuideCountdownTimer = setInterval(() => {
      remaining -= 1;
      if (remaining <= 0) {
        markReady();
        return;
      }
      const pct = Math.min(95, Math.round(((waitSec - remaining) / waitSec) * 100));
      if (cdText) cdText.textContent = `La nuova chat sarà visibile su Antigravity tra ${remaining} ${remaining === 1 ? 'secondo' : 'secondi'}...`;
      if (cdFill) cdFill.style.width = `${pct}%`;
      if (launchBtn) launchBtn.textContent = `Pronta tra ${remaining}s...`;
    }, 1000);
  }

  const dlg = document.getElementById('antigravityGuideDialog');
  if (dlg && typeof dlg.showModal === 'function' && !dlg.open) dlg.showModal();
}
window.openAntigravityGuideModal = openAntigravityGuideModal;

async function launchAntigravityFromGuide() {
  const fbEl = document.getElementById('agGuideFeedback');
  const launchBtn = document.getElementById('agGuideLaunchBtn');
  if (launchBtn) {
    launchBtn.disabled = true;
    launchBtn.textContent = 'Apertura in corso...';
  }
  if (fbEl) {
    fbEl.textContent = '';
    fbEl.className = 'guide-feedback';
  }
  try {
    const res = await postJson('api/launch-antigravity', {});
    const ok = Boolean(res && res.ok);
    const msg = (res && (res.message || res.error)) || (ok ? 'Antigravity aperto.' : 'Impossibile avviare Antigravity.');
    if (fbEl) {
      fbEl.textContent = msg;
      fbEl.className = 'guide-feedback ' + (ok ? 'ok' : 'err');
    }
    showMsg(msg);
  } catch (err) {
    const msg = 'Impossibile contattare il servizio locale.';
    if (fbEl) {
      fbEl.textContent = msg;
      fbEl.className = 'guide-feedback err';
    }
    showMsg(msg);
  } finally {
    if (launchBtn) {
      launchBtn.disabled = false;
      launchBtn.textContent = 'Vai su Antigravity';
    }
  }
}

['settingsDialog', 'confirmSendDialog', 'manualReplyDialog', 'antigravityGuideDialog'].forEach(id => {
  const dlg = document.getElementById(id);
  if (dlg) dlg.addEventListener('click', (e) => { if (e.target === dlg) dlg.close(); });
});

let chromeBackOfficeHosts = ['antigravity.google.com', 'web.whatsapp.com', 'api.whatsapp.com', 'wa.me', 'web.telegram.org', 'keep.google.com'];

function isChromeBackOfficeUrl(rawUrl) {
  try {
    const u = new URL(String(rawUrl || '').trim());
    if (u.protocol !== 'https:' && u.protocol !== 'http:') return false;
    const host = (u.hostname || '').toLowerCase();
    return chromeBackOfficeHosts.some(h => host === h || host.endsWith('.' + h));
  } catch (_) {
    return false;
  }
}

async function openInChromeBackOffice(rawUrl, el) {
  const prevText = el ? el.textContent : '';
  const notify = (typeof showMsg === 'function') ? showMsg : (typeof showToast === 'function' ? showToast : null);
  if (el) { el.style.opacity = '0.65'; el.style.pointerEvents = 'none'; }
  try {
    const res = await postJson('api/open-chrome-backoffice', { url: rawUrl });
    if (res && res.ok) {
      if (notify) notify(res.message || 'Aperto in Chrome Back-Office.');
    } else {
      const errMsg = (res && (res.error || res.message)) || 'Impossibile aprire nel profilo Chrome dedicato.';
      if (notify) notify(errMsg);
    }
  } catch (_) {
    if (notify) notify('Errore di comunicazione con Chrome Back-Office.');
  } finally {
    if (el) { el.style.opacity = ''; el.style.pointerEvents = ''; if (prevText) el.textContent = prevText; }
  }
  return false;
}

async function copyActionLink(rawUrl, el) {
  const url = String(rawUrl || '').trim();
  const notify = (typeof showMsg === 'function') ? showMsg : (typeof showToast === 'function' ? showToast : null);
  if (!url) return false;
  let copied = false;
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      await navigator.clipboard.writeText(url);
      copied = true;
    }
  } catch (_) {}
  if (!copied) {
    try {
      const ta = document.createElement('textarea');
      ta.value = url;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      copied = Boolean(document.execCommand && document.execCommand('copy'));
      document.body.removeChild(ta);
    } catch (_) {}
  }
  if (copied) {
    if (notify) notify('Link copiato negli appunti.');
    if (el) {
      const prevHtml = el.innerHTML;
      el.innerHTML = `${svgIcon('check')}Copiato`;
      el.disabled = true;
      setTimeout(() => {
        el.innerHTML = prevHtml;
        el.disabled = false;
      }, 1600);
    }
  } else if (notify) {
    notify('Impossibile copiare automaticamente il link.');
  }
  return false;
}

function inlineFmt(txt) {
  let t = txt.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (m, label, url) => {
    if (isChromeBackOfficeUrl(url)) {
      return `<a href="#" class="cb-auth-link" data-cb-url="${url}" onclick="return openInChromeBackOffice(this.dataset.cbUrl, this)" title="Apre nel profilo Chrome Back-Office già connesso">${label}</a>`;
    }
    return `<a href="${url}" target="_blank" rel="noopener">${label}</a>`;
  });
  t = t.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  t = t.replace(/`([^`]+)`/g, '<code>$1</code>');
  return t;
}

function cleanHumanChatText(txt) {
  let s = String(txt || '').trim();
  s = s.replace(/👉\s*\*\*\[[^\]]+\]\([^)]+\)\*\*/g, '');
  s = s.replace(/\[([^\]]+)\]\(http:\/\/127\.0\.0\.1:\d+[^)]*\)/g, '$1');
  s = s.replace(/`([^`]+)`/g, '$1');
  s = s.replace(/\bTRIG-[A-Z0-9-]+\b[:\s-]*/gi, '');
  return s.replace(/\n{3,}/g, '\n\n').trim();
}

function formatEmailInlineHtml(rawEscaped) {
  let s = rawEscaped.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  if (!s.includes('<strong>')) {
    s = s.replace(/\b(PREV-\d{4}-\d{4})\b/g, '<strong>$1</strong>');
  }
  if (/^(?:Segreteria\s*(?:·|-)|Ufficio Preventivi\s*(?:—|-))/i.test(s) && !s.includes('<strong>')) {
    s = `<strong>${s}</strong>`;
  }
  const keyRe = /^((?:In sintesi|Ecco il riepilogo veloce|Totale complessivo(?:\s*\([^)]*\))?|Totale IVA compresa|Modalità di pagamento|Condizioni concordate|Validità offerta|Offerta valida fino al)\s*:)(.*)$/i;
  const m = s.match(keyRe);
  if (m) {
    let lbl = m[1].includes('<strong>') ? m[1] : `<strong>${m[1]}</strong>`;
    let rest = m[2];
    if (rest.trim() && rest.includes('€') && !rest.includes('<strong>')) {
      rest = ` <strong>${rest.trim()}</strong>`;
    }
    return `${lbl}${rest}`;
  }
  return s.replace(/(:\s*)(€\s*[0-9.,]+)\s*$/, '$1<strong>$2</strong>');
}

function renderEmailBodyHtml(rawText) {
  const lines = esc(rawText || '').split(/\r?\n/);
  const blocks = [];
  let para = [];
  let list = [];
  const flushPara = () => {
    if (!para.length) return;
    blocks.push(`<p>${para.map(l => formatEmailInlineHtml(l)).join('<br>')}</p>`);
    para = [];
  };
  const flushList = () => {
    if (!list.length) return;
    blocks.push(`<ul>${list.map(it => `<li>${formatEmailInlineHtml(it)}</li>`).join('')}</ul>`);
    list = [];
  };
  for (const raw of lines) {
    const line = raw.trim();
    if (!line) { flushList(); flushPara(); continue; }
    const li = line.match(/^(?:[-*]|\u2022)\s+(.+)$/);
    if (li) { flushPara(); list.push(li[1]); continue; }
    flushList();
    para.push(line);
  }
  flushList();
  flushPara();
  return blocks.join('');
}

function renderMarkdownSafe(md) {
  const lines = esc(md || '').split(/\r?\n/);
  const out = [];
  let inList = false;
  let tableRows = [];
  const flushTable = () => {
    if (!tableRows.length) return;
    const rows = tableRows.filter(r => !/^\s*\|?[\s:-]+\|[\s|:-]*$/.test(r));
    if (rows.length) {
      out.push('<table>');
      rows.forEach((row, idx) => {
        const cells = row.replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim());
        const tag = idx === 0 ? 'th' : 'td';
        if (idx === 0) out.push('<thead>');
        if (idx === 1) out.push('<tbody>');
        out.push('<tr>' + cells.map(c => `<${tag}>${inlineFmt(c)}</${tag}>`).join('') + '</tr>');
        if (idx === 0) out.push('</thead>');
      });
      if (rows.length > 1) out.push('</tbody>');
      out.push('</table>');
    }
    tableRows = [];
  };
  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (line.startsWith('|') && line.includes('|', 1)) {
      if (inList) { out.push('</ul>'); inList = false; }
      tableRows.push(line);
      continue;
    }
    flushTable();
    if (!line) { if (inList) { out.push('</ul>'); inList = false; } continue; }
    const hMatch = line.match(/^#{1,4}\s+(.+)$/);
    if (hMatch) { if (inList) { out.push('</ul>'); inList = false; } out.push(`<h4>${inlineFmt(hMatch[1])}</h4>`); continue; }
    const liMatch = line.match(/^(?:[-*]|\d+\.)\s+(.+)$/);
    if (liMatch) { if (!inList) { out.push('<ul>'); inList = true; } out.push(`<li>${inlineFmt(liMatch[1])}</li>`); continue; }
    if (inList) { out.push('</ul>'); inList = false; }
    out.push(`<p>${inlineFmt(line)}</p>`);
  }
  flushTable();
  if (inList) out.push('</ul>');
  return out.join('');
}

function isScadenziarioEvent(ev) {
  return String((ev && ev.source) || '').toLowerCase() === 'scadenziario';
}

const optNoteInputs = {};

function isAutoOptimizerEvent(ev) {
  const src = String((ev && ev.source) || '').toLowerCase();
  const rid = String((ev && ev.rule_id) || '').toLowerCase();
  return src === 'auto_optimizer' || rid === 'sys004_blocked';
}

function isAntigravityUpdateEvent(ev) {
  return String((ev && ev.source) || '').toLowerCase() === 'antigravity_update';
}

function isCloudAutomationsRefreshEvent(ev) {
  return String((ev && ev.source) || '').toLowerCase() === 'cloud_automations_refresh';
}

function isAgyLoginGateEvent(ev) {
  return String((ev && ev.source) || '').toLowerCase() === 'agy_login_gate';
}

function formatItalianDate(isoStr) {
  const raw = String(isoStr || '').trim();
  if (!raw) return '';
  const m = raw.match(/^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?/);
  if (!m) return raw.replace('T', ' ').slice(0, 16);
  const datePart = `${m[3]}/${m[2]}/${m[1]}`;
  return (m[4] && m[5]) ? `${datePart} · ${m[4]}:${m[5]}` : datePart;
}

function formatItalianShortTime(isoStr) {
  const raw = String(isoStr || '').trim();
  if (!raw) return '';
  const m = raw.match(/^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?/);
  if (!m) return raw.slice(11, 16) || raw.slice(0, 10);
  const now = new Date();
  const isToday = Number(m[1]) === now.getFullYear() && Number(m[2]) === (now.getMonth() + 1) && Number(m[3]) === now.getDate();
  if (isToday && m[4] && m[5]) return `${m[4]}:${m[5]}`;
  return `${m[3]}/${m[2]}`;
}

function formatEuro(val) {
  const num = Number(val);
  if (!Number.isFinite(num)) return '';
  const sign = num < 0 ? '-' : '';
  const absFixed = Math.abs(num).toFixed(2);
  const parts = absFixed.split('.');
  const intGrouped = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  return `${sign}€\u00A0${intGrouped},${parts[1]}`;
}

function cleanDisplayText(txt) {
  return String(txt || '')
    .replace(/\b(\d{4})-(\d{2})-(\d{2})\b/g, '$3/$2/$1')
    .replace(/\bnon_pagata\b/gi, 'non pagata');
}

function formatSnoozeTime(ev) {
  const dueAt = ev && ev.snoozed && ev.snoozed.due_at ? String(ev.snoozed.due_at) : '';
  const m = dueAt.match(/T(\d{2}:\d{2})/);
  return m ? m[1] : '';
}

function humanStatus(ev) {
  const live = ev.live || {};
  const payload = ev.payload || {};
  const phase = live.phase || '';
  if (ev.snoozed && ev.status === 'unread' && phase !== 'working' && phase !== 'starting' && !payload.dismissed_at && !payload.email_sent_at) {
    const hhmm = formatSnoozeTime(ev);
    return { text: hhmm ? 'Posticipata alle ' + hhmm : 'Posticipata', cls: 'badge-warn', working: false };
  }
  if (isScadenziarioEvent(ev)) {
    if (phase === 'working' || phase === 'starting') return { text: 'Analisi in corso...', cls: 'badge-unread', working: true };
    if (payload.dismissed_at) return { text: 'Archiviato', cls: 'badge-ok', working: false };
    if (ev.status === 'unread') return { text: 'Da verificare', cls: 'badge-warn', working: false };
    return { text: 'Gestito', cls: 'badge-ok', working: false };
  }
  if (isMailingListDigestEvent(ev)) {
    const mlExec = (payload && payload.ml_execution) || null;
    const mlSt = mlExec ? String(mlExec.status || '') : '';
    if (mlSt === 'running') return { text: 'Disiscrizione in corso...', cls: 'badge-unread', working: true };
    if (mlSt === 'completed') return { text: 'Gestite', cls: 'badge-ok', working: false };
    if (mlSt === 'error') return { text: 'Verifica richiesta', cls: 'badge-err', working: false };
    if (ev.status === 'unread') return { text: 'Da gestire', cls: 'badge-warn', working: false };
    return { text: 'Letto', cls: 'badge-ok', working: false };
  }
  if (isProactiveEvent(ev)) {
    const pro = live.proactive || {};
    const deliv = pro.deliverable || payload.deliverable || {};
    const hasDeliverable = Boolean(deliv && String(deliv.summary || '').trim());
    if (payload.email_sent_at) return { text: 'Email inviata', cls: 'badge-ok', working: false };
    if (payload.draft_saved_imap || payload.draft_saved_at) return { text: 'Bozza salvata', cls: 'badge-ok', working: false };
    if (hasDeliverable) return { text: 'Pronta', cls: 'badge-ok', working: false };
    if (ev.wakeup_status === 'deferred_offline') return { text: 'In attesa di connessione', cls: 'badge-warn', working: false };
    if (ev.wakeup_status === 'retry_pending') return { text: 'Nuovo tentativo in programma', cls: 'badge-warn', working: false };
    if (ev.wakeup_status === 'failed' || payload.ai_error) return { text: 'Verifica richiesta', cls: 'badge-err', working: false };
    if (ev.wakeup_status === 'pending' || ev.wakeup_status === 'running' || phase === 'working' || phase === 'starting') {
      return { text: 'In elaborazione...', cls: 'badge-unread', working: true };
    }
    if (phase === 'waiting_user') return { text: 'Pronta', cls: 'badge-ok', working: false };
    return ev.status === 'unread'
      ? { text: 'Da leggere', cls: 'badge-unread', working: false }
      : { text: 'Letto', cls: 'badge-ok', working: false };
  }
  if (isAutoOptimizerEvent(ev)) {
    const dec = (payload && payload.opt_decision) || null;
    const decSt = dec ? String(dec.status || '').toLowerCase() : '';
    if (decSt === 'running') return { text: 'Applicazione in corso...', cls: 'badge-unread', working: true };
    if (decSt === 'approved') return { text: 'Approvata e applicata', cls: 'badge-ok', working: false };
    if (decSt === 'rejected') return { text: 'Scartata', cls: 'badge-ok', working: false };
    if (decSt === 'error') return { text: 'Verifica richiesta', cls: 'badge-err', working: false };
    if (payload.dismissed_at) return { text: 'Archiviata', cls: 'badge-ok', working: false };
    if (ev.status === 'unread') return { text: 'Corsia Gialla · In attesa', cls: 'badge-warn', working: false };
    return { text: 'In attesa di decisione', cls: 'badge-warn', working: false };
  }
  if (isAntigravityUpdateEvent(ev)) {
    if (payload.dismissed_at) return { text: 'Archiviato', cls: 'badge-ok', working: false };
    if (ev.status === 'unread') return { text: 'Aggiornamento disponibile', cls: 'badge-warn', working: false };
    return { text: 'Letto', cls: 'badge-ok', working: false };
  }
  if (isAgyLoginGateEvent(ev)) {
    if (ev.status === 'unread') return { text: 'OBBLIGATORIO · Login richiesto', cls: 'badge-warn', working: false };
    return { text: 'Completato', cls: 'badge-ok', working: false };
  }
  if (isCloudAutomationsRefreshEvent(ev)) {
    if (payload.dismissed_at) return { text: 'Archiviato', cls: 'badge-ok', working: false };
    if (ev.status === 'unread') return { text: 'Rinnovo richiesto', cls: 'badge-warn', working: false };
    return { text: 'Letto', cls: 'badge-ok', working: false };
  }
  if (ev.action === 'notify_only') {
    if (phase === 'working' || phase === 'starting') return { text: 'Analisi in corso...', cls: 'badge-unread', working: true };
    if (payload.email_sent_at) return { text: 'Email inviata', cls: 'badge-ok', working: false };
    if (payload.draft_saved_imap || payload.draft_saved_at) return { text: 'Bozza salvata', cls: 'badge-ok', working: false };
    if (ev.status === 'unread') return { text: 'Avviso email · Da leggere', cls: 'badge-unread', working: false };
    return { text: 'Avviso letto', cls: 'badge-ok', working: false };
  }
  const quote = live.quote || null;
  const qState = String((quote && quote.stato) || '').toUpperCase();
  const isClarification = Boolean(quote && (qState === 'CHIARIMENTI' || (Number(quote.totale || 0) <= 0 && !quote.pdf_path)));
  if (phase === 'working' || phase === 'starting') return { text: 'In preparazione...', cls: 'badge-unread', working: true };
  if (phase === 'waiting_approval') return { text: 'In attesa di conferma', cls: 'badge-warn', working: true };
  if (payload.email_sent_at || qState === 'INVIATO') return { text: 'Email inviata', cls: 'badge-ok', working: false };
  if (payload.draft_saved_imap || payload.draft_saved_at || qState === 'IN_ATTESA') return { text: 'Bozza salvata', cls: 'badge-ok', working: false };
  if (isClarification) return { text: 'Chiarimenti richiesti', cls: 'badge-warn', working: false };
  if (quote || phase === 'waiting_user') return { text: 'Pronta', cls: 'badge-ok', working: false };
  if (ev.wakeup_status === 'deferred_offline') return { text: 'In attesa di connessione', cls: 'badge-warn', working: false };
  if (ev.wakeup_status === 'retry_pending') return { text: 'Nuovo tentativo in programma', cls: 'badge-warn', working: false };
  if (ev.wakeup_status === 'failed') return { text: 'Verifica richiesta', cls: 'badge-err', working: false };
  if (ev.wakeup_status === 'pending' || ev.wakeup_status === 'running') return { text: 'In preparazione...', cls: 'badge-unread', working: true };
  if (ev.wakeup_status === 'ready_for_user') return { text: 'Da preparare', cls: 'badge-warn', working: false };
  return { text: 'Notifica', cls: '', working: false };
}

function setFilter(f) {
  currentFilter = f;
  forceListView = true;
  lastFingerprint = '';
  if (lastState) render(lastState);
}

async function ackEventSilent(evId, source) {
  const numId = Number(evId);
  if (!numId || autoAckedIds.has(numId)) return;
  autoAckedIds.add(numId);
  const ackBody = source === 'click_view' ? { id: numId, source: 'click_view' } : { id: numId, source: 'auto_view' };
  const res = await postJson('api/ack', ackBody);
  if (res && res.ok) {
    if (lastState && Array.isArray(lastState.events)) {
      const match = lastState.events.find(item => Number(item.id) === numId);
      if (match) match.status = 'read';
      lastState.unread_count = Number(res.unread_count || 0);
      const activeWorking = lastState.events.some(e => e.live && (e.live.phase === 'starting' || e.live.phase === 'working'));
      updateTopbarStatusPills(lastState.unread_count, activeWorking);
    }
    document.querySelectorAll('.list-item.active.unread').forEach(el => el.classList.remove('unread'));
    const unreadTab = Array.from(document.querySelectorAll('.seg-tab')).find(el => (el.getAttribute('onclick') || '').includes('unread'));
    if (unreadTab && lastState) {
      unreadTab.textContent = lastState.unread_count > 0 ? `Attive (${lastState.unread_count})` : 'Attive';
    }
    if (lastState && Array.isArray(lastState.events)) {
      const match = lastState.events.find(item => Number(item.id) === numId);
      if (match) {
        const st = humanStatus(match);
        document.querySelectorAll('.list-item.active .pill').forEach(el => {
          el.className = `pill ${st.cls}`;
          el.textContent = st.text;
        });
        if (isMailingListDigestEvent(match) && lastFingerprint) {
          const view = computeRenderViewState(lastState);
          lastFingerprint = buildRenderFingerprint(lastState, view.visible, view.activeEv, view.singleMode);
        }
      }
    }
  } else {
    autoAckedIds.delete(numId);
  }
}

function selectEvent(id) {
  selectedId = Number(id);
  userSelectedManually = true;
  forceListView = true;
  lastFingerprint = '';
  if (lastState && Array.isArray(lastState.events)) {
    const clickedEv = lastState.events.find(item => Number(item.id) === selectedId);
    if (clickedEv && clickedEv.status === 'unread') {
      ackEventSilent(selectedId, 'click_view');
    }
  }
  if (lastState) render(lastState);
}

function showAllPracticesList() {
  forceListView = true;
  currentFilter = 'all';
  lastFingerprint = '';
  if (lastState) render(lastState);
}

function scrollToPdf(evId) {
  const el = document.getElementById(`pdf-preview-${evId}`);
  if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

function renderScadenziarioDetail(ev, baseArchiveUrl) {
  const evId = Number(ev.id);
  const sig = (ev.payload && ev.payload.signal) || {};
  const titleText = ev.title || sig.subject || 'Controllo Scadenziario';
  const dateLabel = formatItalianDate(ev.created_at);
  const st = humanStatus(ev);
  const live = ev.live || {};
  const scad = live.scadenziario || {};
  const anomalies = Array.isArray(scad.anomalies) ? scad.anomalies : [];
  const documents = Array.isArray(scad.documents) ? scad.documents : [];
  const stats = scad.stats || {};
  const sepa = scad.sepa || null;
  const pendingMsg = pendingMessages[evId] || null;
  const isBusy = st.working || Boolean(pendingMsg);
  const hasSession = Boolean(live.has_session);
  const humanTurns = (live.turns || []).filter(t => !t.is_system);

  const totalCount = anomalies.length || Number(scad.total_count || stats.triggers_count || 0);
  const priorityCount = anomalies.filter(a => a.severity === 'critical' || a.severity === 'high').length || Number(scad.priority_count || 0);
  const sepaApprovedTotal = Number((sepa && sepa.ctrl_sum) || stats.sepa_approved_total || 0);

  const sevMeta = (sev) => {
    const s = String(sev || 'info').toLowerCase();
    if (s === 'critical' || s === 'high') return { label: 'Urgente', cls: 'badge-err', cardCls: 'sev-critical' };
    if (s === 'medium') return { label: 'Attenzione', cls: 'badge-warn', cardCls: 'sev-medium' };
    return { label: 'Info', cls: 'badge-unread', cardCls: 'sev-info' };
  };

  const srcIconForKind = (k) => {
    const kind = String(k || '').toLowerCase();
    if (kind === 'split') return svgIcon('split');
    if (kind === 'excel' || kind === 'bank') return svgIcon('table');
    if (kind === 'sepa') return svgIcon('shield_check');
    if (kind === 'email') return svgIcon('edit');
    return svgIcon('doc');
  };

  const anomaliesHtml = anomalies.length
    ? `<div class="scad-anomaly-list">${anomalies.map((a, idx) => {
        const sm = sevMeta(a.severity);
        const amtStr = (a.amount !== null && a.amount !== undefined && Number.isFinite(Number(a.amount))) ? formatEuro(a.amount) : '';
        const srcLinks = Array.isArray(a.source_links) ? a.source_links : [];
        const anomDraft = (a.draft && a.draft.url_3016) ? a.draft : null;
        const presetActions = Array.isArray(a.preset_actions) ? a.preset_actions : [];
        const inputKey = `${evId}:${idx}`;
        const inputVal = scadAnomalyInputs[inputKey] || '';
        const fb = scadAnomalyFeedback[inputKey] || null;

        const srcLinksHtml = srcLinks.length
          ? `<div class="scad-block">
               <div class="scad-block-label">Documenti di origine</div>
               <div class="scad-src-links">${srcLinks.map(lk => `
                 <a class="scad-src-chip" href="${esc(lk.url)}" target="_blank" rel="noopener">${srcIconForKind(lk.kind)}${esc(lk.label)}</a>
               `).join('')}</div>
             </div>`
          : '';

        const adviceHtml = a.recommended_action
          ? `<div class="scad-advice-box">
               <div class="scad-block-label">Consiglio su come agire</div>
               <div class="scad-advice-text">${esc(cleanDisplayText(a.recommended_action))}</div>
             </div>`
          : '';

        const presetBtnsHtml = presetActions.map((act, pIdx) => {
          const pKey = `${evId}:${idx}:${pIdx}`;
          scadPresetPrompts[pKey] = String(act.prompt || '');
          return `<button type="button" class="btn-secondary btn-sm" onclick="triggerScadPreset(${evId}, ${idx}, ${pIdx})">${svgIcon('sparkles')}${esc(act.label || "Chiedi all'agente di procedere")}</button>`;
        }).join('');

        const aQKey = registerQuickCmdTarget(`scad:${evId}:${idx}`, {
          kind: 'scad_anomaly',
          view: 'requests',
          evId,
          anomalyIdx: idx,
          placeholder: 'Es. Prepara un sollecito cortese in bozza per questa fattura...'
        });
        const openAgyBtnCls = anomDraft ? 'btn-secondary btn-sm' : 'btn-primary btn-sm';
        const actionsBlockHtml = `
          <div class="scad-block">
            <div class="scad-block-label">Azioni rapide</div>
            <div class="scad-preset-row">
              ${anomDraft ? `<a class="btn-doc btn-primary btn-sm" href="${esc(anomDraft.url_3016)}" target="_blank" rel="noopener">${svgIcon('edit')}${esc(anomDraft.label || 'Apri bozza email/PEC pronta')}</a>` : ''}
              <button type="button" class="${openAgyBtnCls}" onclick="openAnomalyInAntigravity(${evId}, ${idx}, 'standby')" title="Apre una nuova chat in Antigravity con tutto il contesto di questo caso">${svgIcon('external')}Apri in Antigravity</button>
              ${renderQuickCmdButton(aQKey)}
              ${presetBtnsHtml}
            </div>
            ${renderQuickCmdSlot(aQKey)}
            ${fb ? `<div class="scad-feedback ${fb.ok ? 'ok' : 'err'}" style="margin-top:4px;">${esc(fb.text)}</div>` : ''}
          </div>`;

        return `
          <article class="scad-anomaly-card ${sm.cardCls}">
            <div class="scad-anom-header">
              <div class="scad-anom-top">
                <div class="scad-anom-left">
                  <span class="pill ${sm.cls}" style="font-size:0.72rem;padding:3px 9px;">${esc(sm.label)}</span>
                  ${a.counterparty ? `<span class="scad-anom-cp">${esc(a.counterparty)}</span>` : ''}
                  ${a.reference ? `<span class="scad-anom-ref">${esc(a.reference)}</span>` : ''}
                </div>
                ${amtStr ? `<span class="scad-anom-amount">${esc(amtStr)}</span>` : ''}
              </div>
              ${a.title ? `<div class="scad-anom-title">${esc(cleanDisplayText(a.title))}</div>` : ''}
            </div>
            ${a.detail ? `<div class="scad-anom-detail">${esc(cleanDisplayText(a.detail))}</div>` : ''}
            ${srcLinksHtml}
            ${adviceHtml}
            ${actionsBlockHtml}
          </article>
        `;
      }).join('')}</div>`
    : `<section class="ios-card"><div class="mail-body">${esc(cleanDisplayText(sig.body_snippet || 'Nessuna anomalia dettagliata disponibile.'))}</div></section>`;

  const generalLinks = [];
  const sepaDoc = documents.find(d => String(d.key || '').includes('sepa'));
  if (sepaDoc && sepaDoc.url) {
    const sepaLbl = sepaApprovedTotal > 0 ? `Distinta Bonifici SEPA completa (${formatEuro(sepaApprovedTotal)})` : 'Distinta Bonifici SEPA completa';
    generalLinks.push(`<a class="btn-doc btn-secondary btn-sm" href="${esc(sepaDoc.url)}" target="_blank" rel="noopener">${svgIcon('shield_check')}${esc(sepaLbl)}</a>`);
  }
  const regDoc = documents.find(d => String(d.key || '').includes('excel') || String(d.key || '').includes('sheet'));
  if (regDoc && regDoc.url) {
    generalLinks.push(`<a class="btn-doc btn-secondary btn-sm" href="${esc(regDoc.url)}" target="_blank" rel="noopener">${svgIcon('table')}Registro completo</a>`);
  }

  const assistantTurnsHtml = humanTurns.length
    ? `<div class="optimistic-strip" style="margin-top:12px;">${humanTurns.map(t => `<div class="bubble ${t.role === 'user' ? 'user' : ''}"><strong>${t.role === 'user' ? 'Tu' : 'Assistente'}:</strong> ${renderMarkdownSafe(cleanHumanChatText(t.text))}</div>`).join('')}</div>`
    : (live.last_reply ? `<div class="md-box" style="margin-top:12px;">${renderMarkdownSafe(cleanHumanChatText(live.last_reply))}</div>` : '');

  const optimisticHtml = pendingMsg
    ? `<div class="optimistic-strip" style="margin-top:10px;">
         <div class="bubble user"><strong>Tu:</strong> ${esc(pendingMsg.text)}</div>
         <div class="bubble" style="color:var(--accent);font-weight:600;">Sto elaborando la richiesta...</div>
       </div>`
    : '';

  const draftVal = draftInputs[evId] || '';
  const followupHtml = hasSession
    ? `<div class="correction-box">
         ${assistantTurnsHtml}
         ${optimisticHtml}
         <div class="correction-row" style="margin-top:10px;">
           <input id="followup-input-${evId}" type="text" placeholder="Scrivi una domanda generale all'assistente..." value="${esc(draftVal)}" oninput="draftInputs[${evId}]=this.value" onkeydown="if(event.key==='Enter'){event.preventDefault();sendFollowup(${evId});}" />
           <button class="btn-primary btn-sm" onclick="sendFollowup(${evId})">Invia</button>
         </div>
       </div>`
    : '';

  return `
    <div class="scad-stack">
      <section class="ios-card scad-header-card">
        <div class="card-eyebrow">
          <span>Controllo scadenziario</span>
          <span style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
            <span class="pill ${esc(isBusy ? 'badge-unread' : st.cls)}"><span class="dot ${isBusy ? 'pulse' : ''}"></span>${esc(pendingMsg ? 'Aggiornamento...' : st.text)}</span>
            ${ev.status === 'unread' ? `<button class="btn-ghost btn-sm" onclick="ackOne(${evId})">${svgIcon('check')}Segna gestito</button>` : ''}
            <button class="btn-ghost btn-sm" onclick="dismissEvent(${evId})" title="Archivia questo avviso di controllo scadenziario">${svgIcon('bookmark')}Archivia avviso</button>
          </span>
        </div>
        <h2 class="scad-title">${esc(titleText)}</h2>
        ${dateLabel ? `<div class="scad-date">Controllo del ${esc(dateLabel)}</div>` : ''}
      </section>

      <div class="scad-section-head">
        <span class="scad-section-title">Anomalie rilevate (${esc(totalCount)})</span>
        ${priorityCount > 0 ? `<span class="pill badge-err">${esc(priorityCount)} prioritarie</span>` : `<span class="pill badge-ok">Nessuna urgenza</span>`}
      </div>

      ${anomaliesHtml}

      <section class="ios-card scad-general-card">
        <div class="card-eyebrow">
          <span>Strumenti generali e assistente</span>
        </div>
        ${isBusy ? `<div class="working-row" style="margin-bottom:12px;"><span class="spinner"></span><span>${esc(live.current_activity || "L'assistente sta elaborando la richiesta...")}</span></div>` : ''}
        <div class="scad-docs-row">
          ${generalLinks.join('')}
          <button type="button" class="btn-primary btn-sm" onclick="openScadSummaryInAntigravity(${evId})">${svgIcon('external')}Apri riepilogo in Antigravity</button>
          ${(() => {
            const sumQKey = registerQuickCmdTarget(`ev:${evId}`, {
              kind: 'event',
              view: 'requests',
              evId,
              placeholder: 'Es. Riassumi le priorità di oggi o prepara un piano pagamenti...'
            });
            return renderQuickCmdButton(sumQKey);
          })()}
          <button type="button" class="btn-ghost btn-sm" onclick="wakeupEvent(${evId})">${svgIcon('sparkles')}Chiedi riepilogo generale all'assistente</button>
        </div>
        ${renderQuickCmdSlot(`ev:${evId}`)}
        ${scadSummaryFeedback[evId] ? `<div class="scad-feedback ${scadSummaryFeedback[evId].ok ? 'ok' : 'err'}" style="margin-top:10px;">${esc(scadSummaryFeedback[evId].text)}</div>` : ''}
        ${followupHtml}
      </section>
    </div>
  `;
}

function isProactiveEvent(ev) {
  const src = String((ev && ev.source) || '').toLowerCase();
  return src === 'scheduled_task' || src === 'calendar' || src === 'proactive_digest' || src === 'stale_followup';
}

function proactiveEyebrowLabel(ev) {
  const src = String((ev && ev.source) || '').toLowerCase();
  const sig = (ev && ev.payload && ev.payload.signal) || {};
  const kind = String(sig.kind || sig.event_kind || (ev && ev.rule_id) || '').toLowerCase();
  const pro = (ev && ev.live && ev.live.proactive) || {};
  if (src === 'scheduled_task') {
    if (pro.expired_catchup || kind.includes('expired')) return 'Attività scaduta';
    const hasDeliv = Boolean(pro.deliverable && String(pro.deliverable.summary || '').trim());
    if (hasDeliv || kind.includes('deliverable') || kind.includes('completed')) return 'Incarico completato';
    if (String(pro.action_mode || '').toLowerCase() === 'agent_task') return 'Incarico assistente';
    return 'Promemoria';
  }
  if (src === 'calendar') {
    if (kind.includes('conflict') || kind.includes('overlap')) return 'Conflitto in agenda';
    if (kind.includes('ai_tag')) return 'Attività Calendar [AI]';
    return 'Preparazione appuntamento';
  }
  if (src === 'proactive_digest') return 'Riepilogo giornaliero';
  if (src === 'stale_followup') return 'Follow-up consigliato';
  return 'Assistente proattivo';
}

function renderProactiveDetail(ev, baseArchiveUrl) {
  const evId = Number(ev.id);
  const sig = (ev.payload && ev.payload.signal) || {};
  const payload = ev.payload || {};
  const live = ev.live || {};
  const pro = live.proactive || {};
  const deliv = pro.deliverable || payload.deliverable || {};
  const eyebrow = proactiveEyebrowLabel(ev);
  const title = ev.title || sig.subject || eyebrow;
  const dateLabel = formatItalianDate(ev.created_at);
  const st = humanStatus(ev);
  const wakeSt = String(ev.wakeup_status || '').toLowerCase();
  const hasDeliverable = Boolean(deliv && String(deliv.summary || '').trim());
  const isRunning = !hasDeliverable && (wakeSt === 'running' || wakeSt === 'pending' || live.phase === 'working' || live.phase === 'starting');
  const resultText = String(
    (deliv && deliv.summary)
      || (!isRunning && live.phase === 'waiting_user' ? live.last_reply : '')
      || ''
  ).trim();
  const detailText = String((deliv && deliv.detail) || '').trim();
  const inlineReports = Array.isArray(deliv.inline_reports) ? deliv.inline_reports : [];
  const fallbackDesc = String(sig.body_snippet || ev.body || '').trim();
  const normTitle = String(title || '').replace(/^Task pianificato:\s*/i, '').trim().toLowerCase();
  const showFallbackDesc = Boolean(!resultText && fallbackDesc && fallbackDesc.toLowerCase() !== normTitle && fallbackDesc.toLowerCase() !== String(title || '').trim().toLowerCase());
  const alerts = Array.isArray(live.alerts) ? live.alerts : [];
  const aiError = String(payload.ai_error || '').trim();
  const isDeferredOffline = wakeSt === 'deferred_offline';
  const isRetryPending = wakeSt === 'retry_pending';
  const isFailed = wakeSt === 'failed' || Boolean(aiError);
  const isAgentTask = String(pro.action_mode || '').toLowerCase() === 'agent_task';
  const draftEmail = deliv.draft_email || null;
  const artifactLinks = Array.isArray(pro.artifact_links) ? pro.artifact_links : (Array.isArray(deliv.artifact_links) ? deliv.artifact_links : []);
  const expiredCatchup = Boolean(pro.expired_catchup || payload.expired_catchup || sig.expired_catchup) && !payload.expired_catchup_overridden;
  const hasTaskId = Boolean(pro.task_id || payload.task_id);
  const digestData = pro.digest_data || null;
  const isSent = Boolean(payload.email_sent_at);
  const isDraftSaved = Boolean(!isSent && (payload.draft_saved_imap || payload.draft_saved_at));
  const isDismissed = Boolean(payload.dismissed_at);

  const runningHtml = (isRunning && !resultText) ? `
    <div class="trig-note" style="margin-top:0;margin-bottom:10px;">
      <strong>In elaborazione...</strong> L’assistente sta eseguendo l’incarico${live.current_activity ? `: ${esc(live.current_activity)}` : '.'}
    </div>
  ` : (isDeferredOffline && !resultText) ? `
    <div class="trig-note" style="margin-top:0;margin-bottom:10px;">
      <strong>In attesa di connessione.</strong> Il PC era offline al momento previsto: l’attività partirà automaticamente appena torna la connessione.
    </div>
  ` : (isRetryPending && !resultText) ? `
    <div class="trig-note" style="margin-top:0;margin-bottom:10px;">
      <strong>Nuovo tentativo automatico in programma.</strong> Si è verificato un intoppo temporaneo: l’assistente riproverà automaticamente a breve.
    </div>
  ` : '';

  const alertsHtml = alerts.length
    ? alerts.map(a => {
        const cls = a.severity === 'error' ? 'err-note' : 'trig-note';
        const aTitle = a.title ? `<strong>${esc(a.title)}:</strong> ` : '';
        return `<div class="${cls}" style="margin-top:0;margin-bottom:10px;">${aTitle}${esc(a.message || '')}</div>`;
      }).join('')
    : (aiError ? `<div class="err-note" style="margin-top:0;margin-bottom:10px;"><strong>Errore di elaborazione:</strong> ${esc(aiError)}</div>` : '');

  const accordionBlocks = [];
  if (detailText && detailText !== resultText) {
    accordionBlocks.push(`
      <details class="more-panel" style="margin-top:10px;">
        <summary>
          <span>Leggi il riepilogo completo</span>
          <span class="toggle-label-closed" style="font-size:0.78rem;color:var(--muted);">Espandi ▾</span>
          <span class="toggle-label-open" style="font-size:0.78rem;color:var(--muted);">Comprimi ▴</span>
        </summary>
        <div class="md-box">${renderMarkdownSafe(detailText)}</div>
      </details>
    `);
  }
  for (const rep of inlineReports) {
    const repContent = String((rep && rep.content) || '').trim();
    if (!repContent) continue;
    const repTitle = String((rep && rep.title) || 'Leggi il riepilogo completo').trim();
    accordionBlocks.push(`
      <details class="more-panel" style="margin-top:10px;">
        <summary>
          <span>${esc(repTitle)}</span>
          <span class="toggle-label-closed" style="font-size:0.78rem;color:var(--muted);">Espandi ▾</span>
          <span class="toggle-label-open" style="font-size:0.78rem;color:var(--muted);">Comprimi ▴</span>
        </summary>
        <div class="md-box">${renderMarkdownSafe(repContent)}</div>
      </details>
    `);
  }
  const inlineReportsHtml = accordionBlocks.join('');

  const resultHtml = resultText ? `
    <div style="margin-top:8px;">
      <div style="font-size:0.75rem;font-weight:700;text-transform:uppercase;letter-spacing:0.04em;color:var(--muted);margin-bottom:6px;">Risultato dell'assistente</div>
      <div class="md-box">${renderMarkdownSafe(resultText)}</div>
      ${inlineReportsHtml}
    </div>
  ` : (inlineReportsHtml || (showFallbackDesc ? `<div class="mail-body">${esc(fallbackDesc)}</div>` : ''));

  const retryBtnHtml = ((isFailed || isDeferredOffline || isRetryPending) && (hasTaskId || isAgentTask)) ? `
    <button type="button" class="btn-primary btn-sm" onclick="runDeterministicAction(${evId}, 'run_expired_now', null, this)">${isFailed ? 'Riprova ora' : 'Esegui ora'}</button>
  ` : '';

  const expiredHtml = expiredCatchup ? `
    <div class="trig-note" style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-top:0;margin-bottom:10px;">
      <span><strong>Era previsto oltre 48 ore fa.</strong> L’attività non è stata eseguita automaticamente perché il PC era spento.</span>
      <button type="button" class="btn-primary btn-sm" onclick="runDeterministicAction(${evId}, 'run_expired_now', null, this)">Esegui comunque ora</button>
    </div>
  ` : '';

  let digestHtml = '';
  if (digestData) {
    const dParts = [];
    if (Array.isArray(digestData.calendar_today) && digestData.calendar_today.length) {
      dParts.push(`<div><strong>Agenda oggi:</strong> ${digestData.calendar_today.map(esc).join(' · ')}</div>`);
    }
    if (Array.isArray(digestData.todos_due) && digestData.todos_due.length) {
      dParts.push(`<div><strong>Scadenze:</strong> ${digestData.todos_due.map(esc).join(' · ')}</div>`);
    }
    if (Array.isArray(digestData.open_loops) && digestData.open_loops.length) {
      dParts.push(`<div><strong>In sospeso:</strong> ${digestData.open_loops.map(esc).join(' · ')}</div>`);
    }
    if (dParts.length) {
      digestHtml = `<div class="reply-meta" style="margin-top:10px;margin-bottom:0;">${dParts.join('')}</div>`;
    }
  }

  const draftHtml = draftEmail ? `
    <div class="ios-card">
      <div class="card-eyebrow">
        <span>Bozza email preparata</span>
        ${isSent ? '<span class="pill badge-ok">Inviata</span>' : (isDraftSaved ? '<span class="pill badge-ok">Salvata in Bozze</span>' : '<span class="pill badge-warn">Pronta per revisione</span>')}
      </div>
      <div class="reply-meta">
        ${draftEmail.to ? `<div class="reply-meta-row"><span class="reply-meta-lbl">A:</span><span>${esc(draftEmail.to)}</span></div>` : ''}
        ${draftEmail.subject ? `<div class="reply-meta-row"><span class="reply-meta-lbl">Oggetto:</span><strong>${esc(draftEmail.subject)}</strong></div>` : ''}
      </div>
      <div class="reply-body">${esc(draftEmail.body || '')}</div>
      <div class="actions-row">
        <button type="button" class="btn-secondary btn-sm" onclick="runDeterministicAction(${evId}, 'save_deliverable_draft', null, this)" ${isSent ? 'disabled' : ''}>Salva in Bozze</button>
        <button type="button" class="btn-primary btn-sm" onclick="confirmProactiveSendEmail(${evId}, '${esc(draftEmail.to || '').replace(/'/g, '&#39;')}', '${esc(draftEmail.subject || '').replace(/'/g, '&#39;')}')" ${isSent ? 'disabled' : ''}>Invia</button>
      </div>
    </div>
  ` : '';

  const linksHtml = artifactLinks.length ? `
    <div class="att-row">
      ${artifactLinks.map(lk => {
        const href = (typeof lk === 'string') ? lk : (lk.url || lk.href || '');
        const label = (typeof lk === 'string') ? lk : (lk.label || lk.name || 'Apri documento');
        if (!href) return '';
        return `<a class="att-pill" href="${esc(href)}" target="_blank" rel="noopener">${svgIcon('doc')}<span>${esc(label)}</span>${svgIcon('external')}</a>`;
      }).join('')}
    </div>
  ` : '';

  const taskButtonsHtml = hasTaskId ? `
    <button type="button" class="btn-done btn-sm" onclick="runDeterministicAction(${evId}, 'complete_todo', null, this)">Fatto</button>
    <button type="button" class="btn-secondary btn-sm" onclick="runDeterministicAction(${evId}, 'snooze', { preset: '+1h' }, this)">Posticipa +1h</button>
    <button type="button" class="btn-secondary btn-sm" onclick="runDeterministicAction(${evId}, 'snooze', { preset: 'tomorrow_morning' }, this)">Domani mattina</button>
  ` : '';

  const proQKey = registerQuickCmdTarget(`ev:${evId}`, {
    kind: 'event',
    view: 'requests',
    evId,
    placeholder: hasTaskId
      ? 'Es. Rimanda questo promemoria a domani, oppure ripetilo ogni lunedì...'
      : 'Es. Prepara una risposta, oppure crea un promemoria per domani...'
  });

  return `
    <div class="stack">
      <div class="ios-card">
        <div class="card-eyebrow">
          <span>${esc(eyebrow)}</span>
          <span class="pill ${esc(st.cls)}">${esc(st.text)}</span>
        </div>
        ${expiredHtml}
        ${runningHtml}
        ${alertsHtml}
        <h2 class="mail-subject">${esc(title)}</h2>
        ${dateLabel ? `<div style="font-size:0.78rem;color:var(--muted);margin-bottom:10px;">${esc(dateLabel)}</div>` : ''}
        ${resultHtml}
        ${digestHtml}
        ${linksHtml}
        <div class="actions-row">
          ${retryBtnHtml}
          ${taskButtonsHtml}
          <button type="button" class="btn-soft-accent btn-sm" onclick="openProactiveInChat(${evId}, this)">${svgIcon('sparkles')}Apri in chat</button>
          ${renderQuickCmdButton(proQKey)}
          ${!isDismissed ? `<button type="button" class="btn-ghost btn-sm" onclick="runDeterministicAction(${evId}, 'dismiss', null, this)">Archivia</button>` : ''}
        </div>
        ${renderQuickCmdSlot(proQKey)}
      </div>
      ${draftHtml}
    </div>
  `;
}

async function confirmProactiveSendEmail(evId, toAddr, subj) {
  const dest = toAddr ? ` a ${toAddr}` : '';
  const og = subj ? `\nOggetto: ${subj}` : '';
  if (!window.confirm(`Confermi di voler inviare questa email${dest}?${og}`)) return;
  await runDeterministicAction(evId, 'send_deliverable_draft');
}

async function openProactiveInChat(evId, btn) {
  await withButtonBusy(btn, 'Apertura...', async () => {
    showMsg('Apertura conversazione in corso...');
    const res = await postJson('api/open-in-antigravity', { id: Number(evId), mode: 'standby', focus: true, model: getPreferredChatModel() });
    showMsg((res && (res.message || res.error)) || 'Conversazione pronta.');
  });
}

function isMailingListDigestEvent(ev) {
  return String((ev && ev.source) || '').toLowerCase() === 'mailing_list_digest';
}

function closeMailingListEmailPreview() {
  const ov = document.getElementById('mlEmailPreviewOverlay');
  if (ov) ov.remove();
}

function openMailingListEmailPreview(evt, listId, title) {
  if (evt && (evt.metaKey || evt.ctrlKey || evt.shiftKey || evt.button === 1)) {
    return true;
  }
  if (evt && typeof evt.preventDefault === 'function') evt.preventDefault();
  closeMailingListEmailPreview();
  const inlineUrl = apiUrl(`api/mailing-lists/email-open?id=${Number(listId)}&inline=1`);
  const fullUrl = apiUrl(`api/mailing-lists/email-open?id=${Number(listId)}`);
  const ov = document.createElement('div');
  ov.id = 'mlEmailPreviewOverlay';
  ov.style.cssText = 'position:fixed;inset:0;z-index:9999;background:rgba(0,0,0,0.52);display:flex;align-items:center;justify-content:center;padding:16px;';
  ov.onclick = (e) => { if (e.target === ov) closeMailingListEmailPreview(); };
  ov.innerHTML = `
    <div style="width:min(920px,96vw);height:min(84vh,760px);background:var(--surface,#fff);color:var(--text,#1d1d1f);border-radius:14px;border:1px solid var(--border,rgba(0,0,0,0.14));display:flex;flex-direction:column;overflow:hidden;box-shadow:0 20px 60px rgba(0,0,0,0.35);">
      <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;padding:10px 14px;border-bottom:1px solid var(--border,rgba(0,0,0,0.12));">
        <div style="font-weight:600;font-size:0.95rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(title || 'Anteprima email')}</div>
        <div style="display:flex;align-items:center;gap:8px;flex-shrink:0;">
          <a href="${esc(fullUrl)}" target="_blank" rel="noopener" class="btn-secondary" style="text-decoration:none;padding:5px 10px;font-size:0.82rem;">Apri in nuova scheda</a>
          <button type="button" class="btn-secondary" style="padding:5px 10px;font-size:0.82rem;" onclick="closeMailingListEmailPreview()">Chiudi</button>
        </div>
      </div>
      <iframe src="${esc(inlineUrl)}" style="flex:1;width:100%;border:0;background:#fff;" title="Anteprima email"></iframe>
    </div>
  `;
  document.body.appendChild(ov);
  return false;
}

function setMlDraftDecision(evId, lid, val) {
  const key = String(evId);
  if (!mlDraftDecisions[key] || typeof mlDraftDecisions[key] !== 'object') {
    mlDraftDecisions[key] = {};
  }
  mlDraftDecisions[key][String(lid)] = String(val || '');
}

function setMlDraftCleanup(evId, checked) {
  mlDraftCleanup[String(evId)] = Boolean(checked);
}

function renderMailingListDigestDetail(ev) {
  const evId = Number(ev.id);
  const sig = (ev.payload && ev.payload.signal) || {};
  const meta = (sig && sig.metadata) || {};
  const items = Array.isArray(meta.items) ? meta.items : [];
  const cleanupDefault = Boolean(meta.cleanup_old_emails_default);
  const mlExec = (ev.payload && ev.payload.ml_execution) || null;
  const execStatus = mlExec ? String(mlExec.status || '') : '';
  const isRunning = execStatus === 'running';
  const isCompleted = execStatus === 'completed';
  const isError = execStatus === 'error';
  const isLocked = isRunning || isCompleted;
  const decisionsMap = (mlExec && mlExec.decisions && typeof mlExec.decisions === 'object') ? mlExec.decisions : {};
  const resultsById = {};
  if (mlExec && Array.isArray(mlExec.results)) {
    mlExec.results.forEach((r) => {
      if (r && r.id != null) resultsById[String(r.id)] = r;
    });
  }
  const hasDraftCleanup = Object.prototype.hasOwnProperty.call(mlDraftCleanup, String(evId));
  const cleanupChecked = isLocked
    ? Boolean(mlExec && mlExec.cleanup_old_emails)
    : (hasDraftCleanup ? Boolean(mlDraftCleanup[String(evId)]) : (mlExec ? Boolean(mlExec.cleanup_old_emails) : cleanupDefault));

  const rowsHtml = items.length
    ? items.map((it) => {
        const lid = Number(it.id);
        const safetyLvl = String(it.safety_level || 'safe');
        const isSusp = safetyLvl === 'suspicious';
        const isCaution = safetyLvl === 'caution';
        const isOneClick = Boolean(it.one_click_post);
        const alts = Array.isArray(it.associated_alt_emails) ? it.associated_alt_emails : [];
        const savedChoice = decisionsMap[String(lid)] || '';
        const draftChoice = (mlDraftDecisions[String(evId)] && mlDraftDecisions[String(evId)][String(lid)]) || '';
        const defChoice = isLocked
          ? (savedChoice || (isSusp ? 'ignore_spam' : 'unsubscribe'))
          : (draftChoice || savedChoice || (isSusp ? 'ignore_spam' : 'unsubscribe'));
        const rowRes = resultsById[String(lid)] || null;
        const openMailHref = lid > 0 ? apiUrl(`api/mailing-lists/email-open?id=${lid}`) : '';
        const previewTitle = String(it.sender_name || it.sender_email || 'Anteprima email');
        const safePreviewTitle = previewTitle.replace(/\\/g, '\\\\').replace(/'/g, "\\'");
        const unsubUrl = String((rowRes && rowRes.url) || it.unsubscribe_url || '').trim();
        const safeUnsubUrl = unsubUrl.replace(/\\/g, '\\\\').replace(/'/g, "\\'");
        const hasSafeUnsubUrl = !isSusp && /^https?:\/\//i.test(unsubUrl);

        let badgeHtml = isSusp
          ? '<span class="pill" style="background:rgba(220,38,38,0.12);color:#dc2626;">⚠️ Sospetta — non cliccare</span>'
          : (isCaution
              ? '<span class="pill" style="background:rgba(217,119,6,0.14);color:#d97706;">⚠️ Verifica mittente</span>'
              : (isOneClick
                  ? '<span class="pill" style="background:rgba(22,163,74,0.12);color:#16a34a;">Disiscrizione rapida</span>'
                  : '<span class="pill">Pagina web</span>'));
        let rowOutcomeNote = '';
        let isManualOutcome = false;
        if (isLocked && savedChoice) {
          if (savedChoice === 'whitelist') {
            badgeHtml = '<span class="pill" style="background:rgba(22,163,74,0.14);color:#16a34a;">✓ Mantenuta</span>';
          } else if (savedChoice === 'ignore_spam') {
            badgeHtml = '<span class="pill" style="background:rgba(100,116,139,0.14);color:var(--muted);">Ignorata / Spam</span>';
          } else if (savedChoice === 'defer') {
            badgeHtml = '<span class="pill" style="background:rgba(100,116,139,0.14);color:var(--muted);">Nessuna azione</span>';
          } else if (savedChoice === 'unsubscribe') {
            if (isRunning) {
              badgeHtml = '<span class="pill" style="background:rgba(37,99,235,0.14);color:#2563eb;">In corso...</span>';
            } else if (isCompleted) {
              const out = String((rowRes && rowRes.outcome) || '');
              const makeManualBadge = (label, bgStyle) => {
                if (hasSafeUnsubUrl) {
                  return `<a class="pill ml-manual-pill" style="${bgStyle}" href="${esc(unsubUrl)}" target="_blank" rel="noopener noreferrer" onclick="return openMailingListUnsubscribePage(event, ${lid}, '${esc(safeUnsubUrl)}')" title="Apri la pagina di disiscrizione nel browser"><span>${label}</span>${svgIcon('external')}</a>`;
                }
                if (!isSusp && openMailHref) {
                  return `<a class="pill ml-manual-pill" style="${bgStyle}" href="${esc(openMailHref)}" target="_blank" rel="noopener" onclick="return openMailingListEmailPreview(event, ${lid}, '${esc(safePreviewTitle)}')" title="Apri l'email originale per verificare la disiscrizione"><span>${label}</span>${svgIcon('external')}</a>`;
                }
                return `<span class="pill" style="${bgStyle}">${label}</span>`;
              };
              if (out === 'success') {
                badgeHtml = '<span class="pill" style="background:rgba(22,163,74,0.14);color:#16a34a;">✓ Disiscritta</span>';
              } else if (out === 'suspicious_blocked') {
                badgeHtml = '<span class="pill" style="background:rgba(220,38,38,0.14);color:#dc2626;">Bloccata (sospetta)</span>';
              } else if (out === 'requires_login') {
                isManualOutcome = true;
                badgeHtml = makeManualBadge('Richiede accesso', 'background:rgba(217,119,6,0.14);color:#d97706;');
              } else if (out === 'captcha_blocked') {
                isManualOutcome = true;
                badgeHtml = makeManualBadge('Verifica anti-bot', 'background:rgba(217,119,6,0.14);color:#d97706;');
              } else if (out === 'env_error') {
                badgeHtml = '<span class="pill" style="background:rgba(217,119,6,0.14);color:#d97706;">Riprova più tardi</span>';
              } else if (out === 'ambiguous_needs_ai') {
                isManualOutcome = true;
                badgeHtml = makeManualBadge('Verifica manuale', 'background:rgba(217,119,6,0.14);color:#d97706;');
              } else {
                isManualOutcome = true;
                badgeHtml = makeManualBadge('Non riuscita', 'background:rgba(220,38,38,0.14);color:#dc2626;');
              }
              if (rowRes && rowRes.detail && out !== 'success') {
                rowOutcomeNote = `<div style="font-size:0.78rem;color:var(--muted);margin-top:2px;">${esc(String(rowRes.detail))}</div>`;
              }
              if (isManualOutcome && !isSusp) {
                const openBtnHtml = hasSafeUnsubUrl
                  ? `<a class="btn-doc btn-secondary btn-sm" href="${esc(unsubUrl)}" target="_blank" rel="noopener noreferrer" onclick="return openMailingListUnsubscribePage(event, ${lid}, '${esc(safeUnsubUrl)}')">${svgIcon('external')}<span>Apri pagina disiscrizione</span></a>`
                  : (openMailHref
                      ? `<a class="btn-doc btn-secondary btn-sm" href="${esc(openMailHref)}" target="_blank" rel="noopener" onclick="return openMailingListEmailPreview(event, ${lid}, '${esc(safePreviewTitle)}')">${svgIcon('doc')}<span>Apri email originale</span></a>`
                      : '');
                rowOutcomeNote += `<div class="ml-manual-actions">${openBtnHtml}<button type="button" class="btn-done btn-sm" onclick="resolveMailingListManual(${evId}, ${lid}, this)">✓ Segna come disiscritta</button></div>`;
              }
            }
          }
        }

        const altHtml = alts.length
          ? `<div style="font-size:0.78rem;color:var(--muted);margin-top:2px;">Inoltrata da: <strong>${esc(alts.join(', '))}</strong></div>`
          : '';
        const senderTitleHtml = openMailHref
          ? `<a class="ml-email-link" href="${esc(openMailHref)}" target="_blank" rel="noopener" onclick="return openMailingListEmailPreview(event, ${lid}, '${esc(safePreviewTitle)}')" title="Apri l'ultima email ricevuta per valutarla"><span>${esc(it.sender_name || it.sender_email)}</span>${svgIcon('external')}</a>`
          : `${esc(it.sender_name || it.sender_email)}`;
        const subjectTitleHtml = openMailHref
          ? `<a class="ml-email-link" href="${esc(openMailHref)}" target="_blank" rel="noopener" onclick="return openMailingListEmailPreview(event, ${lid}, '${esc(safePreviewTitle)}')" title="Apri l'ultima email ricevuta per valutarla">${esc(it.last_subject || '(Senza oggetto)')}</a>`
          : `${esc(it.last_subject || '(Senza oggetto)')}`;
        const disAttr = isLocked ? 'disabled' : '';
        return `
          <div class="ml-digest-row" data-ml-id="${lid}" style="padding:10px 12px;border:1px solid var(--border);border-radius:10px;display:flex;flex-direction:column;gap:6px;${isLocked ? 'opacity:0.92;' : ''}">
            <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;flex-wrap:wrap;">
              <div>
                <div style="font-weight:600;display:flex;align-items:center;gap:6px;flex-wrap:wrap;">${senderTitleHtml} <span style="font-weight:400;color:var(--muted);font-size:0.82rem;">(${esc(it.sender_email)})</span></div>
                <div style="font-size:0.82rem;color:var(--muted);display:flex;align-items:center;gap:4px;flex-wrap:wrap;">${subjectTitleHtml} <span>· ${Number(it.seen_count || 1)} email</span></div>
                ${altHtml}
                ${rowOutcomeNote}
              </div>
              <div>${badgeHtml}</div>
            </div>
            <div style="display:flex;gap:12px;flex-wrap:wrap;font-size:0.84rem;">
              <label style="display:inline-flex;align-items:center;gap:4px;cursor:${isLocked ? 'default' : 'pointer'};"><input type="radio" name="ml_dec_${evId}_${lid}" value="unsubscribe" ${defChoice === 'unsubscribe' ? 'checked' : ''} ${disAttr} onchange="setMlDraftDecision(${evId}, ${lid}, this.value)" /> Disiscrivimi</label>
              <label style="display:inline-flex;align-items:center;gap:4px;cursor:${isLocked ? 'default' : 'pointer'};" title="Approva questa newsletter per riceverla sempre"><input type="radio" name="ml_dec_${evId}_${lid}" value="whitelist" ${defChoice === 'whitelist' ? 'checked' : ''} ${disAttr} onchange="setMlDraftDecision(${evId}, ${lid}, this.value)" /> Mantieni</label>
              <label style="display:inline-flex;align-items:center;gap:4px;cursor:${isLocked ? 'default' : 'pointer'};" title="Ignora e sposta in Spam senza cliccare il link"><input type="radio" name="ml_dec_${evId}_${lid}" value="ignore_spam" ${defChoice === 'ignore_spam' ? 'checked' : ''} ${disAttr} onchange="setMlDraftDecision(${evId}, ${lid}, this.value)" /> Spam</label>
              <label style="display:inline-flex;align-items:center;gap:4px;cursor:${isLocked ? 'default' : 'pointer'};" title="Non fare nulla ora: verrà riproposta alla prossima email"><input type="radio" name="ml_dec_${evId}_${lid}" value="defer" ${defChoice === 'defer' ? 'checked' : ''} ${disAttr} onchange="setMlDraftDecision(${evId}, ${lid}, this.value)" /> Nessuna azione</label>
            </div>
          </div>
        `;
      }).join('')
    : '<div style="color:var(--muted);padding:12px 0;">Nessuna newsletter in attesa in questo riepilogo.</div>';

  let statusBannerHtml = '';
  if (isRunning) {
    statusBannerHtml = `
      <div style="padding:10px 12px;border-radius:10px;background:rgba(37,99,235,0.10);border:1px solid rgba(37,99,235,0.28);color:#1d4ed8;display:flex;align-items:flex-start;gap:10px;font-size:0.88rem;">
        <span class="btn-spinner" style="margin-top:2px;flex-shrink:0;"></span>
        <div>
          <div style="font-weight:600;">${esc((mlExec && mlExec.message) || 'Disiscrizione in corso...')}</div>
          <div style="font-size:0.8rem;opacity:0.85;margin-top:2px;">L'esito apparirà qui automaticamente al termine.</div>
        </div>
      </div>
    `;
  } else if (isCompleted) {
    const hasFailures = Boolean(mlExec && Number(mlExec.failed || 0) > 0);
    const bg = hasFailures ? 'rgba(217,119,6,0.10)' : 'rgba(22,163,74,0.10)';
    const bd = hasFailures ? 'rgba(217,119,6,0.32)' : 'rgba(22,163,74,0.30)';
    const col = hasFailures ? '#b45309' : '#15803d';
    statusBannerHtml = `
      <div style="padding:10px 12px;border-radius:10px;background:${bg};border:1px solid ${bd};color:${col};font-size:0.88rem;font-weight:600;">
        ${hasFailures ? '⚠️ ' : '✓ '}${esc((mlExec && mlExec.message) || 'Operazione completata.')}
      </div>
    `;
  } else if (isError) {
    statusBannerHtml = `
      <div style="padding:10px 12px;border-radius:10px;background:rgba(220,38,38,0.10);border:1px solid rgba(220,38,38,0.30);color:#b91c1c;font-size:0.88rem;font-weight:600;">
        ⚠️ ${esc((mlExec && mlExec.message) || 'Si è verificato un problema durante la disiscrizione.')}
      </div>
    `;
  }

  let actionBtnHtml = `<button type="button" class="btn-primary" onclick="submitMailingListDigest(${evId}, this)">${isError ? 'Riprova' : 'Conferma ed esegui'}</button>`;
  if (isRunning) {
    actionBtnHtml = `<button type="button" class="btn-primary" disabled><span class="btn-spinner"></span><span>Disiscrizione in corso...</span></button>`;
  } else if (isCompleted) {
    actionBtnHtml = `<button type="button" class="btn-secondary" disabled>✓ Operazione completata</button>`;
  }

  return `
    <div class="detail-card" id="ml-digest-card-${evId}">
      <div class="detail-head" style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
        <div>
          <div style="font-size:0.75rem;text-transform:uppercase;color:var(--muted);font-weight:700;">Riepilogo giornaliero newsletter</div>
          <h2 style="margin:4px 0 0 0;">${esc(ev.title || 'Newsletter da gestire')}</h2>
        </div>
        <button class="btn-ghost btn-sm" onclick="dismissEvent(${evId})">Archivia</button>
      </div>
      <div style="margin-top:12px;display:flex;flex-direction:column;gap:8px;">
        ${rowsHtml}
      </div>
      <div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--border);display:flex;flex-direction:column;gap:10px;">
        <label style="display:inline-flex;align-items:center;gap:6px;font-size:0.86rem;cursor:${isLocked ? 'default' : 'pointer'};">
          <input type="checkbox" id="ml-cleanup-old-${evId}" ${cleanupChecked ? 'checked' : ''} ${isLocked ? 'disabled' : ''} onchange="setMlDraftCleanup(${evId}, this.checked)" />
          Sposta nel Cestino anche le vecchie email delle liste disiscritte
        </label>
        ${statusBannerHtml}
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          ${actionBtnHtml}
        </div>
      </div>
    </div>
  `;
}

async function submitMailingListDigest(evId, btn) {
  const card = document.getElementById(`ml-digest-card-${evId}`);
  if (!card) return;
  const rows = card.querySelectorAll('.ml-digest-row[data-ml-id]');
  const decisions = [];
  rows.forEach((row) => {
    const lid = Number(row.getAttribute('data-ml-id') || 0);
    const sel = row.querySelector(`input[name="ml_dec_${evId}_${lid}"]:checked`);
    if (lid > 0 && sel) {
      decisions.push({ id: lid, decision: sel.value });
    }
  });
  const cleanupEl = document.getElementById(`ml-cleanup-old-${evId}`);
  const cleanupOld = Boolean(cleanupEl && cleanupEl.checked);
  const origHtml = btn ? btn.innerHTML : '';
  if (btn) {
    btn.disabled = true;
    btn.innerHTML = '<span class="btn-spinner"></span><span>Avvio in corso...</span>';
  }
  try {
    const res = await postJson('api/mailing-lists/confirm-digest', {
      event_id: Number(evId),
      decisions,
      cleanup_old_emails: cleanupOld,
    });
    if (res && res.ok) {
      delete mlDraftDecisions[String(evId)];
      delete mlDraftCleanup[String(evId)];
      showMsg(res.message || 'Operazione avviata.');
      await fetchState();
      scheduleNextPoll();
    } else {
      showMsg((res && (res.message || res.error)) || 'Errore durante l\'avvio.');
      if (btn && btn.isConnected) {
        btn.disabled = false;
        btn.innerHTML = origHtml;
      }
    }
  } catch (e) {
    showMsg('Errore durante l\'avvio dell\'operazione.');
    if (btn && btn.isConnected) {
      btn.disabled = false;
      btn.innerHTML = origHtml;
    }
  }
}

async function openMailingListUnsubscribePage(evt, listId, fallbackUrl) {
  if (evt && (evt.metaKey || evt.ctrlKey || evt.shiftKey || evt.button === 1)) {
    return true;
  }
  if (evt && typeof evt.preventDefault === 'function') evt.preventDefault();
  try {
    const res = await postJson('api/mailing-lists/open-unsubscribe', { id: Number(listId) });
    if (res && res.ok) {
      showMsg(res.message || 'Pagina di disiscrizione aperta nel browser.');
      return false;
    }
    if (res && res.error === 'suspicious_blocked') {
      showMsg(res.message || 'Link bloccato per sicurezza.');
      return false;
    }
  } catch (e) {
    // Fallback apertura client-side se la chiamata al server locale fallisce
  }
  if (fallbackUrl && /^https?:\/\//i.test(fallbackUrl)) {
    window.open(fallbackUrl, '_blank', 'noopener,noreferrer');
    showMsg('Pagina di disiscrizione aperta.');
    return false;
  }
  showMsg('Impossibile aprire la pagina di disiscrizione.');
  return false;
}

async function resolveMailingListManual(evId, listId, btn) {
  const origHtml = btn ? btn.innerHTML : '';
  if (btn) {
    btn.disabled = true;
    btn.innerHTML = '<span class="btn-spinner"></span><span>Salvataggio...</span>';
  }
  try {
    const res = await postJson('api/mailing-lists/manual-resolve', {
      event_id: Number(evId),
      id: Number(listId),
      status: 'unsubscribed_grace',
    });
    if (res && res.ok) {
      showMsg(res.message || 'Newsletter segnata come disiscritta.');
      await fetchState();
      return;
    }
    showMsg((res && (res.message || res.error)) || 'Impossibile aggiornare la newsletter.');
  } catch (e) {
    showMsg('Errore durante l\'aggiornamento della newsletter.');
  }
  if (btn && btn.isConnected) {
    btn.disabled = false;
    btn.innerHTML = origHtml;
  }
}

function renderAutoOptimizerDetail(ev, baseArchiveUrl) {
  const evId = Number(ev.id);
  const payload = ev.payload || {};
  const live = ev.live || {};
  const review = (live && live.optimizer_review) || payload.optimizer_review || {};
  const dec = payload.opt_decision || null;
  const decStatus = dec ? String(dec.status || '').toLowerCase() : '';
  const isRunning = decStatus === 'running';
  const isApproved = decStatus === 'approved';
  const isRejected = decStatus === 'rejected';
  const isError = decStatus === 'error';
  const isLocked = isRunning || isApproved || isRejected;
  const isDismissed = Boolean(payload.dismissed_at);
  const st = humanStatus(ev);
  const dateLabel = formatItalianDate(ev.created_at);
  const kind = String(review.kind || 'yellow_proposal').toLowerCase();
  const eyebrow = kind === 'dirty_tree'
    ? 'Ottimizzazione sistema'
    : 'Ottimizzazione sistema · Approvazione richiesta';
  const title = review.proposal_title || ev.title || 'Proposta di ottimizzazione';
  const summaryText = String(payload.summary || '').trim();
  const detailsText = String(payload.details || '').trim();
  const problemText = String(review.problem_summary || '').trim();
  const fixText = String(review.fix_summary || '').trim();
  const canApprove = Boolean(review.can_approve);
  const noteVal = optNoteInputs[evId] !== undefined ? optNoteInputs[evId] : '';

  const blockReasonHtml = review.block_reason
    ? `<div class="trig-note" style="margin-top:0;margin-bottom:12px;"><strong>Perché richiede approvazione:</strong> ${esc(review.block_reason)}</div>`
    : '';

  let contentBlocksHtml = '';
  if (kind !== 'dirty_tree' && (problemText || fixText)) {
    if (problemText) {
      contentBlocksHtml += `
        <div class="opt-section">
          <div class="opt-section-lbl">Il problema</div>
          <div class="md-box">${renderMarkdownSafe(problemText)}</div>
        </div>`;
    }
    if (fixText) {
      contentBlocksHtml += `
        <div class="opt-section">
          <div class="opt-section-lbl">Il fix proposto</div>
          <div class="md-box">${renderMarkdownSafe(fixText)}</div>
        </div>`;
    }
  } else {
    if (summaryText) {
      contentBlocksHtml += `<div class="md-box" style="margin-top:6px;">${renderMarkdownSafe(summaryText)}</div>`;
    }
    if (detailsText && detailsText !== summaryText) {
      contentBlocksHtml += `<div class="md-box" style="margin-top:8px;">${renderMarkdownSafe(detailsText)}</div>`;
    }
  }

  let statusBannerHtml = '';
  if (isRunning) {
    statusBannerHtml = `
      <div class="working-row" style="margin-bottom:12px;">
        <span class="spinner"></span>
        <div>
          <div>${esc((dec && dec.message) || 'Applicazione in corso con Orchestrator...')}</div>
          <div style="font-size:0.79rem;font-weight:400;opacity:0.88;margin-top:2px;">L'esito apparirà qui automaticamente al termine (nessuna finestra verrà aperta).</div>
        </div>
      </div>
    `;
  } else if (isApproved) {
    const commitBadge = dec && dec.commit_sha ? ` · Commit ${esc(String(dec.commit_sha).slice(0, 8))}` : '';
    const pubBadge = dec && dec.published ? ' · Pubblicata su release' : '';
    statusBannerHtml = `
      <div style="padding:11px 14px;border-radius:11px;background:var(--ok-bg);color:var(--ok-fg);font-size:0.88rem;font-weight:600;margin-bottom:12px;">
        ✓ ${esc((dec && dec.message) || 'Proposta approvata e applicata.')}${commitBadge}${pubBadge}
      </div>
    `;
  } else if (isRejected) {
    const notePart = dec && dec.note ? `<div style="font-size:0.8rem;font-weight:400;margin-top:3px;opacity:0.88;">Nota: ${esc(dec.note)}</div>` : '';
    statusBannerHtml = `
      <div style="padding:11px 14px;border-radius:11px;background:var(--surface-soft);border:1px solid var(--border);color:var(--text-soft);font-size:0.88rem;font-weight:600;margin-bottom:12px;">
        ✕ ${esc((dec && dec.message) || 'Proposta scartata e archiviata.')}${notePart}
      </div>
    `;
  } else if (isError) {
    statusBannerHtml = `
      <div class="err-note" style="margin-bottom:12px;">
        <strong>Errore durante l'applicazione:</strong> ${esc((dec && dec.message) || 'Verifica lo stato del repository o riprova.')}
      </div>
    `;
  }

  const optQKey = registerQuickCmdTarget(`ev:${evId}`, {
    kind: 'event',
    view: 'requests',
    evId,
    placeholder: "Es. Verifica l'impatto sui test o applica solo una parte..."
  });
  let actionsSectionHtml = '';
  if (canApprove && !isLocked) {
    actionsSectionHtml = `
      <div class="correction-row" style="margin-bottom:10px;">
        <input id="opt-note-${evId}" type="text" placeholder="Nota opzionale (es. modifica approccio o motivo dello scarto)..." value="${esc(noteVal)}" oninput="optNoteInputs[${evId}]=this.value" />
      </div>
      <div class="actions-row" style="margin-top:0;padding-top:0;border-top:none;">
        <button type="button" class="btn-primary" onclick="submitOptimizerDecision(${evId}, 'approve', this)">${svgIcon('check')}${isError ? 'Riprova applicazione' : 'Approva e applica'}</button>
        <button type="button" class="btn-danger-soft" onclick="submitOptimizerDecision(${evId}, 'reject', this)">${svgIcon('trash')}Scarta proposta</button>
        <button type="button" class="btn-ghost btn-sm" onclick="openOptimizerInChat(${evId}, this)">${svgIcon('sparkles')}Discuti in chat</button>
        ${renderQuickCmdButton(optQKey)}
      </div>
      ${renderQuickCmdSlot(optQKey)}
    `;
  } else {
    actionsSectionHtml = `
      <div class="actions-row" style="margin-top:0;padding-top:0;border-top:none;">
        <button type="button" class="btn-ghost btn-sm" onclick="openOptimizerInChat(${evId}, this)">${svgIcon('sparkles')}Apri in chat</button>
        ${renderQuickCmdButton(optQKey)}
        ${!isDismissed ? `<button type="button" class="btn-ghost btn-sm" onclick="dismissEvent(${evId})">Archivia</button>` : ''}
      </div>
      ${renderQuickCmdSlot(optQKey)}
    `;
  }

  return `
    <div class="stack">
      <section class="ios-card">
        <div class="card-eyebrow">
          <span>${esc(eyebrow)}</span>
          <span style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
            <span class="pill ${esc(st.cls)}"><span class="dot ${st.working ? 'pulse' : ''}"></span>${esc(st.text)}</span>
            ${!isDismissed ? `<button class="btn-ghost btn-sm" onclick="dismissEvent(${evId})" title="Archivia questo avviso">${svgIcon('trash')}Archivia</button>` : ''}
          </span>
        </div>
        <h2 class="mail-subject">${esc(title)}</h2>
        ${dateLabel ? `<div style="font-size:0.78rem;color:var(--muted);margin-bottom:10px;">${esc(dateLabel)}</div>` : ''}
        ${blockReasonHtml}
        ${contentBlocksHtml}
      </section>

      <section class="ios-card">
        <div class="card-eyebrow">
          <span>Decisione</span>
        </div>
        ${statusBannerHtml}
        ${actionsSectionHtml}
      </section>
    </div>
  `;
}

async function submitOptimizerDecision(evId, decision, btn) {
  const isApprove = decision === 'approve';
  const confirmMsg = isApprove
    ? "Confermi di voler approvare e applicare questa proposta in background?\nVerrà eseguita in 1 singola chat silenziosa (Orchestrator), testata e pubblicata su main/release."
    : "Confermi di voler scartare questa proposta?\nVerrà archiviata e non verrà riproposta nei cicli successivi.";
  if (!window.confirm(confirmMsg)) return;
  const noteEl = document.getElementById(`opt-note-${evId}`);
  const noteVal = noteEl ? noteEl.value.trim() : (optNoteInputs[evId] || '').trim();
  await withButtonBusy(btn, isApprove ? 'Avvio...' : 'Scarto...', async () => {
    showMsg(isApprove ? 'Avvio applicazione in background...' : 'Scarto proposta in corso...');
    const res = await postJson('api/optimizer/decision', {
      event_id: Number(evId),
      decision,
      note: noteVal,
    });
    if (res && res.ok) {
      delete optNoteInputs[evId];
      showMsg(res.message || (isApprove ? 'Applicazione avviata in background.' : 'Proposta scartata.'));
      await fetchState();
      scheduleNextPoll();
    } else {
      showMsg((res && (res.message || res.error)) || 'Operazione non riuscita.');
    }
  });
}

async function openOptimizerInChat(evId, btn) {
  await withButtonBusy(btn, 'Apertura...', async () => {
    showMsg('Apertura conversazione in Antigravity...');
    const res = await postJson('api/open-in-antigravity', { id: Number(evId), mode: 'standby', focus: true });
    showMsg((res && (res.message || res.error)) || 'Conversazione pronta.');
  });
}

function renderAgyLoginGateDetail(ev) {
  const payload = ev.payload || {};
  const sig = payload.signal || {};
  const info = payload.agy_login_gate || {};
  const title = ev.title || sig.subject || 'Azione obbligatoria da Andrea — Login Telegram';
  const detailText = String(info.detail || sig.body_snippet || 'Andrea ha modificato il sistema Telegram e ti chiede di fare un login Google una-tantum. Senza questo accesso il sistema Telegram non può funzionare.').trim();
  const detailHtml = detailText
    .split(/\n{2,}/)
    .map(p => `<p style="margin:0 0 10px 0;line-height:1.55;">${esc(p).replace(/\n/g, '<br>')}</p>`)
    .join('');
  return `
    <div class="detail-pane">
      <div class="detail-card" style="border:2px solid #dc2626;">
        <div class="detail-head">
          <div>
            <div class="eyebrow" style="color:#dc2626;font-weight:700;">Azione obbligatoria · Non saltabile</div>
            <h2 class="detail-title">${esc(title)}</h2>
          </div>
          <span class="pill badge-warn"><span class="dot"></span>Login richiesto</span>
        </div>
        <div class="detail-body" style="margin-top:14px;">
          ${detailHtml}
          <div id="agyLoginGateMsg" style="margin-top:10px;font-size:0.9rem;color:#991b1b;font-weight:500;"></div>
        </div>
        <div style="margin-top:16px;padding-top:12px;border-top:1px solid var(--border);display:flex;gap:10px;flex-wrap:wrap;align-items:center;">
          <button type="button" class="btn-primary" style="background:#dc2626;border-color:#dc2626;" onclick="triggerAgyLoginGate()">${svgIcon('check')}Accedi ora con Google (1 clic)</button>
          <button type="button" class="btn-ghost" onclick="verifyAgyLoginGate()">Ho fatto — Verifica accesso</button>
        </div>
      </div>
    </div>
  `;
}

async function triggerAgyLoginGate() {
  const el = document.getElementById('agyLoginGateMsg');
  if (el) el.textContent = 'Apertura pagina di accesso Google nel browser...';
  const res = await postJson('api/agy-login', {});
  if (el) {
    el.textContent = (res && res.ok)
      ? 'Pagina Google aperta nel browser! Seleziona il tuo account e clicca Continua / Consenti, poi premi «Ho fatto — Verifica accesso».'
      : 'Impossibile aprire automaticamente la pagina di accesso. Riprova tra qualche secondo.';
  }
}

async function verifyAgyLoginGate() {
  const el = document.getElementById('agyLoginGateMsg');
  if (el) el.textContent = 'Verifica in corso...';
  const res = await postJson('api/agy-check', {});
  if (res && res.authenticated) {
    showMsg('Perfetto! Accesso confermato.');
    selectedId = null;
    lastFingerprint = '';
    await fetchState();
  } else if (el) {
    el.textContent = 'Accesso non ancora rilevato: completa il clic su «Continua / Consenti» nel browser e poi riprova.';
  }
}

function renderAntigravityUpdateDetail(ev) {
  const evId = Number(ev.id);
  const payload = ev.payload || {};
  const sig = payload.signal || {};
  const info = payload.antigravity_update || {};
  const st = humanStatus(ev);
  const title = ev.title || sig.subject || 'Aggiornamento di Antigravity disponibile';
  const detailText = String(info.detail || sig.body_snippet || '').trim();
  const detailHtml = detailText
    ? detailText.split(/\n{2,}/).map(p => `<p style="margin:0 0 10px 0;line-height:1.5;">${esc(p).replace(/\n/g, '<br>')}</p>`).join('')
    : '<p style="margin:0;">Ti consigliamo di installare l\'aggiornamento per mantenere allineati gli strumenti Back-Office e le protezioni di sicurezza.</p>';
  const btnStep = info.cta_mode === 'button'
    ? 'Pulsante in alto a destra nella barra superiore della finestra'
    : 'Chiudi e riapri Antigravity appena possibile';
  const dateFmt = formatItalianDate(ev.created_at);
  return `
    <div class="detail-pane">
      <div class="detail-card">
        <div class="detail-head">
          <div>
            <div class="eyebrow">Aggiornamento Antigravity</div>
            <h2 class="detail-title">${esc(title)}</h2>
            ${dateFmt ? `<div class="meta-line">${esc(dateFmt)}</div>` : ''}
          </div>
          <span class="pill ${esc(st.cls)}"><span class="dot"></span>${esc(st.text)}</span>
        </div>
        <div class="detail-body" style="margin-top:14px;">
          ${detailHtml}
          <div style="margin-top:12px;padding:10px 12px;border-radius:10px;border:1px solid var(--border);background:var(--bg-soft, rgba(127,127,127,0.06));font-size:0.88rem;">
            <strong>Come fare:</strong> ${esc(btnStep)}
          </div>
        </div>
        <div style="margin-top:16px;padding-top:12px;border-top:1px solid var(--border);display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
          ${ev.status === 'unread' ? `<button type="button" class="btn-primary" onclick="ackOne(${evId})">${svgIcon('check')}Segna come letto</button>` : ''}
          ${!payload.dismissed_at ? `<button type="button" class="btn-ghost btn-sm" onclick="dismissEvent(${evId})">${svgIcon('trash')}Archivia</button>` : ''}
        </div>
      </div>
    </div>
  `;
}

function renderCloudAutomationsRefreshDetail(ev) {
  const evId = Number(ev.id);
  const payload = ev.payload || {};
  const sig = payload.signal || {};
  const info = payload.cloud_automations_refresh || {};
  const st = humanStatus(ev);
  const title = ev.title || sig.subject || 'Rinnovo accesso assistente Telegram richiesto';
  const bodyText = String(sig.body_snippet || info.detail || '').trim();
  const actionUrl = String(info.action_url || 'https://antigravity.google.com/remote/sidecars').trim();
  const steps = Array.isArray(info.steps) && info.steps.length
    ? info.steps
    : [
        'Apri la pagina delle automazioni remote tramite il pulsante qui sotto.',
        'Controlla di essere collegato all\'account Google dell\'assistente Telegram.',
        'Clicca «Refresh all credentials» in alto a destra.'
      ];
  const dateFmt = formatItalianDate(ev.created_at);
  return `
    <div class="detail-pane">
      <div class="detail-card">
        <div class="detail-head">
          <div>
            <div class="eyebrow">Assistente Telegram</div>
            <h2 class="detail-title">${esc(title)}</h2>
            ${dateFmt ? `<div class="meta-line">${esc(dateFmt)}</div>` : ''}
          </div>
          <span class="pill ${esc(st.cls)}"><span class="dot"></span>${esc(st.text)}</span>
        </div>
        <div class="detail-body" style="margin-top:14px;">
          <p style="margin:0 0 10px 0;line-height:1.5;">${esc(bodyText)}</p>
          <div style="margin-top:12px;padding:10px 12px;border-radius:10px;border:1px solid var(--border);background:var(--bg-soft, rgba(127,127,127,0.06));font-size:0.88rem;">
            <strong>Come fare:</strong>
            <ol style="margin:6px 0 0 18px;padding:0;line-height:1.55;">
              ${steps.map(s => `<li>${esc(s)}</li>`).join('')}
            </ol>
          </div>
        </div>
        <div style="margin-top:16px;padding-top:12px;border-top:1px solid var(--border);display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
          <button type="button" class="btn-primary" data-cb-url="${esc(actionUrl)}" onclick="return openInChromeBackOffice(this.dataset.cbUrl, this)" title="Apre nel browser Chrome Back-Office così l'accesso rimane salvato per i rinnovi automatici">Apri Automazioni Web ↗</button>
          <button type="button" class="btn-secondary btn-sm" data-copy-url="${esc(actionUrl)}" onclick="return copyActionLink(this.dataset.copyUrl, this)" title="Copia il link negli appunti per aprirlo su un altro browser o account">${svgIcon('copy')}Copia link</button>
          ${ev.status === 'unread' ? `<button type="button" class="btn-ghost btn-sm" onclick="ackOne(${evId})">${svgIcon('check')}Segna come letto</button>` : ''}
          ${!payload.dismissed_at ? `<button type="button" class="btn-ghost btn-sm" onclick="dismissEvent(${evId})">${svgIcon('trash')}Archivia</button>` : ''}
        </div>
      </div>
    </div>
  `;
}

function renderDetail(ev, baseArchiveUrl) {
  if (isScadenziarioEvent(ev)) {
    return renderScadenziarioDetail(ev, baseArchiveUrl);
  }
  if (isMailingListDigestEvent(ev)) {
    return renderMailingListDigestDetail(ev);
  }
  if (isProactiveEvent(ev)) {
    return renderProactiveDetail(ev, baseArchiveUrl);
  }
  if (isAutoOptimizerEvent(ev)) {
    return renderAutoOptimizerDetail(ev, baseArchiveUrl);
  }
  if (isAgyLoginGateEvent(ev)) {
    return renderAgyLoginGateDetail(ev);
  }
  if (isAntigravityUpdateEvent(ev)) {
    return renderAntigravityUpdateDetail(ev);
  }
  if (isCloudAutomationsRefreshEvent(ev)) {
    return renderCloudAutomationsRefreshDetail(ev);
  }
  const evId = Number(ev.id);
  const sig = (ev.payload && ev.payload.signal) || {};
  const senderName = sig.sender_name || ev.sender || 'Mittente';
  const senderEmail = ev.sender || sig.sender || '';
  const subject = sig.subject || ev.title || 'Richiesta';
  const bodySnippet = sig.body_snippet || '';
  const attachments = sig.attachments || [];
  const srcPath = sig.source_path || '';
  const normSrc = srcPath.replace(/\\/g, '/');
  const viewerHref = srcPath && baseArchiveUrl ? `${baseArchiveUrl}?file=${encodeURI(normSrc).replace(/#/g, '%23')}` : '';
  const hasImapUid = Boolean((ev.source === 'email' || ev.source === 'pec') && (ev.uid || sig.uid));
  const openEmailHref = viewerHref || (hasImapUid ? apiUrl(`api/event-email-open?id=${evId}`) : '');
  const emailAccountLbl = ev.account || sig.account || '';
  const emailAttsHtml = attachments.length
    ? `<div style="margin-top:12px;display:flex;flex-direction:column;gap:8px;">
         <div style="font-size:0.75rem;font-weight:700;color:var(--muted);text-transform:uppercase;letter-spacing:0.03em;">Allegati (${attachments.length})</div>
         <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
           ${attachments.map((att, idx) => {
             const fname = (typeof att === 'string' ? att : (att.filename || att.name || `allegato_${idx + 1}`));
             const ctype = String((att && att.content_type) || '').toLowerCase();
             const isPdfAtt = ctype.includes('pdf') || fname.toLowerCase().endsWith('.pdf');
             const attHref = apiUrl(`api/event-attachment?id=${evId}&idx=${idx}`);
             return `
               <a class="mem-file-link" href="${esc(attHref)}" target="_blank" rel="noopener" title="Apri allegato ${esc(fname)}">${svgIcon(isPdfAtt ? 'pdf' : 'doc')}<span>${esc(fname)}</span>${svgIcon('external')}</a>
               ${isPdfAtt ? `<button type="button" class="btn-ghost btn-sm" onclick="toggleEmailAttachmentPreview(${evId}, ${idx}, '${esc(fname).replace(/'/g, '&#39;')}')">${svgIcon('pdf')}Anteprima qui</button>` : ''}
             `;
           }).join('')}
         </div>
         <div id="email-att-preview-${evId}" style="display:none;margin-top:6px;"></div>
       </div>`
    : '';
  const emailQKey = registerQuickCmdTarget(`ev:${evId}`, {
    kind: 'event',
    view: 'requests',
    evId,
    placeholder: 'Es. Rispondi che confermiamo, oppure imposta un promemoria per domani...'
  });
  const emailQuickBarHtml = `
    <div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--border);">
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
        ${(openEmailHref || hasImapUid) ? `<button type="button" class="btn-secondary btn-sm" onclick="openEmailNative(${evId})" title="Apre questa email nel tuo programma di posta predefinito">${svgIcon('external')}Apri nel programma di posta</button>` : ''}
        ${openEmailHref ? `<a class="btn-doc btn-ghost btn-sm" href="${esc(openEmailHref)}" target="_blank" rel="noopener" title="Visualizza email nel browser">${svgIcon('doc')}Anteprima browser</a>` : ''}
        <button type="button" class="btn-soft-accent btn-sm" onclick="openEmailInAntigravity(${evId})" title="Apre una nuova chat dedicata a questa email in Antigravity">${svgIcon('sparkles')}Apri in Antigravity</button>
        ${renderQuickCmdButton(emailQKey, { title: 'Invia in nuova chat in background senza cambiare finestra' })}
      </div>
      ${renderQuickCmdSlot(emailQKey)}
    </div>`;

  const st = humanStatus(ev);
  const live = ev.live || {};
  const quote = live.quote || null;
  const payload = ev.payload || {};
  const deliv = (live && live.deliverable) || (payload && payload.deliverable) || null;
  const draft = (quote && quote.draft_email) || (deliv && deliv.draft_email) || null;
  const relatedEvents = Array.isArray(payload.related_events) ? payload.related_events : [];
  const relatedEventsHtml = relatedEvents.length
    ? `<details style="margin-top:10px;padding:8px 12px;border-radius:10px;background:var(--surface-soft);border:1px solid var(--border);font-size:0.82rem;">
         <summary style="cursor:pointer;font-weight:600;color:var(--text-soft);">Email collegate accorpate (${relatedEvents.length})</summary>
         <div style="margin-top:8px;display:flex;flex-direction:column;gap:6px;">
           ${relatedEvents.map(reEv => `
             <div style="padding-top:6px;border-top:1px solid var(--border);">
               <div style="font-weight:600;color:var(--text);">${esc(reEv.sender_name || reEv.sender || 'Mittente')} · ${esc(reEv.subject || '')}</div>
               ${reEv.body_snippet ? `<div style="color:var(--muted);font-size:0.79rem;margin-top:2px;">${esc(String(reEv.body_snippet).slice(0, 180))}</div>` : ''}
             </div>
           `).join('')}
         </div>
       </details>`
    : '';
  const links = live.links || {};
  const steps = live.steps || [];
  const humanTurns = (live.turns || []).filter(t => !t.is_system);
  const firstUserIdx = humanTurns.findIndex(t => t.role === 'user');
  const postInitialTurns = firstUserIdx >= 0
    ? humanTurns.slice(firstUserIdx)
    : humanTurns.filter(t => !t.is_initial_report && t.role === 'user');
  const alerts = live.alerts || [];
  const pendingMsg = pendingMessages[evId] || null;
  const isBusy = st.working || Boolean(pendingMsg);
  const hasSession = Boolean(live.has_session);
  const isNotifyOnly = ev.action === 'notify_only';
  const isQuoteRule = String(ev.rule_id || '').toLowerCase().includes('preventiv') || Boolean(quote);
  const qState = String((quote && quote.stato) || '').toUpperCase();
  const isClarification = Boolean(quote && (qState === 'CHIARIMENTI' || (Number(quote.totale || 0) <= 0 && !quote.pdf_path)));
  const isPricedQuote = Boolean(quote && !isClarification && Number(quote.totale || 0) > 0);
  const delivSummary = deliv && deliv.summary ? String(deliv.summary) : '';
  const hasReplyContent = Boolean(draft || live.clean_reply_fallback || delivSummary);
  const isSent = Boolean(payload.email_sent_at || qState === 'INVIATO');
  const isDraftSaved = Boolean(!isSent && (payload.draft_saved_imap || payload.draft_saved_at || qState === 'IN_ATTESA'));
  const aiError = payload.ai_error || '';
  const dateLabel = formatItalianDate(ev.created_at);

  let replyContentHtml = '';
  if (isBusy && !draft && !live.clean_reply_fallback) {
    replyContentHtml = `<div class="working-row"><span class="spinner"></span><span>${esc(live.current_activity || (isQuoteRule ? 'Sto preparando la risposta e il preventivo...' : 'Sto analizzando la richiesta...'))}</span></div>`;
  } else if (draft) {
    const draftAtts = (draft.attachments || []).map(fn => {
      const isPdf = fn.toLowerCase().endsWith('.pdf') && (links.pdf_url || (quote && quote.pdf_path));
      if (isPdf) {
        return `<button type="button" class="att-pill" onclick="scrollToPdf(${evId})">${svgIcon('pdf')}${esc(fn)}</button>`;
      }
      return `<span class="att-pill">${esc(fn)}</span>`;
    }).join('');
    replyContentHtml = `
      <div class="sender-row">
        <div class="sender-id">
          <span class="avatar">${svgIcon('send')}</span>
          <div>
            <div class="sender-name">A: ${esc(senderName)}</div>
            <div class="sender-email">${esc(draft.to || senderEmail)}</div>
          </div>
        </div>
        ${draftAtts ? `<span>${draftAtts}</span>` : ''}
      </div>
      <h2 class="mail-subject">${esc(draft.subject || subject)}</h2>
      <div class="mail-body rich-email">${renderEmailBodyHtml(draft.body || '')}</div>
    `;
  } else if (live.clean_reply_fallback || delivSummary) {
    const fallbackBody = live.clean_reply_fallback || delivSummary;
    replyContentHtml = `
      <div class="sender-row">
        <div class="sender-id">
          <span class="avatar">${svgIcon('send')}</span>
          <div>
            <div class="sender-name">A: ${esc(senderName)}</div>
            <div class="sender-email">${esc(senderEmail)}</div>
          </div>
        </div>
      </div>
      <h2 class="mail-subject">Re: ${esc(subject)}</h2>
      <div class="mail-body rich-email">${renderEmailBodyHtml(fallbackBody)}</div>
    `;
  } else {
    replyContentHtml = isQuoteRule
      ? `<div style="color:var(--muted);font-size:0.9rem;">Premi <strong>Prepara risposta e preventivo</strong> per creare la bozza email e il preventivo.</div>`
      : `<div style="color:var(--muted);font-size:0.9rem;">Premi <strong>Analizza con l'assistente</strong> per ottenere un riepilogo o una bozza di risposta.</div>`;
  }

  let actionsHtml = '';
  if (!hasSession) {
    actionsHtml = `<div class="actions-row">
        ${isNotifyOnly && ev.status === 'unread' ? `<button class="btn-primary" onclick="ackOne(${evId})">${svgIcon('check')}Segna letta</button>` : ''}
        <button class="${isNotifyOnly && ev.status === 'unread' ? 'btn-secondary' : 'btn-primary'}" onclick="wakeupEvent(${evId})">${svgIcon('sparkles')}${isQuoteRule ? 'Prepara risposta e preventivo' : "Analizza con l'assistente"}</button>
        <button class="btn-ghost btn-sm" onclick="openManualReplyDialog(${evId})">${svgIcon('edit')}Rispondi manualmente</button>
      </div>`;
  } else if (isPricedQuote) {
    actionsHtml = `<div class="actions-row">
        ${isSent
          ? `<button class="btn-done btn-sm" disabled>${svgIcon('check')}Email inviata</button>`
          : `<button class="btn-primary" onclick="openSendConfirmDialog(${evId})">${svgIcon('send')}Invia email</button>`}
        <button class="${isDraftSaved ? 'btn-done' : 'btn-secondary'} btn-sm" onclick="${quote ? `runDeterministicAction(${evId}, 'save_draft')` : `sendQuickAction(${evId}, 'draft_todo')`}">${svgIcon(isDraftSaved ? 'check' : 'bookmark')}${isDraftSaved ? 'Bozza salvata' : 'Salva bozza'}</button>
        <button class="btn-secondary btn-sm" onclick="sendQuickAction(${evId}, 'discount10')">${svgIcon('tag')}Sconto 10%</button>
        ${links.docx_url
          ? `<a class="btn-doc btn-done btn-sm" href="${esc(links.docx_url)}" target="_blank">${svgIcon('check')}Apri Word</a>`
          : `<button class="btn-secondary btn-sm" onclick="${quote ? `runDeterministicAction(${evId}, 'generate_docx')` : `sendQuickAction(${evId}, 'docx')`}">${svgIcon('doc')}Versione Word</button>`}
        <button class="btn-ghost btn-sm" onclick="openManualReplyDialog(${evId})">${svgIcon('edit')}Rispondi manualmente</button>
      </div>`;
  } else if (isClarification || hasReplyContent) {
    actionsHtml = `<div class="actions-row">
        ${isSent
          ? `<button class="btn-done btn-sm" disabled>${svgIcon('check')}Email inviata</button>`
          : `<button class="btn-primary" onclick="openSendConfirmDialog(${evId})">${svgIcon('send')}Invia email</button>`}
        <button class="${isDraftSaved ? 'btn-done' : 'btn-secondary'} btn-sm" onclick="${quote ? `runDeterministicAction(${evId}, 'save_draft')` : `sendQuickAction(${evId}, 'draft_todo')`}">${svgIcon(isDraftSaved ? 'check' : 'bookmark')}${isDraftSaved ? 'Bozza salvata' : 'Salva bozza'}</button>
        <button class="btn-ghost btn-sm" onclick="openManualReplyDialog(${evId})">${svgIcon('edit')}Rispondi manualmente</button>
      </div>`;
  } else {
    actionsHtml = `<div class="actions-row">
        <button class="btn-ghost btn-sm" onclick="openManualReplyDialog(${evId})">${svgIcon('edit')}Rispondi manualmente</button>
      </div>`;
  }

  const followupTurnsHtml = postInitialTurns.length
    ? `<div class="optimistic-strip" style="margin-bottom:8px;">${postInitialTurns.map(t => `<div class="bubble ${t.role === 'user' ? 'user' : ''}"><strong>${t.role === 'user' ? 'Tu' : 'Assistente'}:</strong> ${renderMarkdownSafe(cleanHumanChatText(t.text))}</div>`).join('')}</div>`
    : '';

  const optimisticHtml = pendingMsg
    ? `<div class="optimistic-strip">
         <div class="bubble user"><strong>Tu:</strong> ${esc(pendingMsg.text)}</div>
         <div class="bubble" style="color:var(--accent);font-weight:600;">Sto aggiornando la risposta...</div>
       </div>`
    : '';

  const draftVal = draftInputs[evId] || '';
  const correctionFormHtml = hasSession
    ? `<div class="correction-box">
         ${followupTurnsHtml}
         ${optimisticHtml}
         <div class="correction-row">
           <input id="followup-input-${evId}" type="text" placeholder="Chiedi una correzione all'assistente..." value="${esc(draftVal)}" oninput="draftInputs[${evId}]=this.value" onkeydown="if(event.key==='Enter'){event.preventDefault();sendFollowup(${evId});}" />
           <button class="btn-primary btn-sm" onclick="sendFollowup(${evId})">Invia</button>
         </div>
       </div>`
    : '';

  const totVal = quote ? Number(quote.totale || 0) : 0;
  const impVal = quote ? Number(quote.imponibile || 0) : 0;
  const ivaVal = quote ? Number(quote.iva_totale || 0) : 0;
  const extraDocs = [
    viewerHref ? `<a class="btn-doc btn-ghost btn-sm" href="${esc(viewerHref)}" target="_blank">Apri email originale</a>` : '',
    links.eml_draft_url ? `<a class="btn-doc btn-ghost btn-sm" href="${esc(links.eml_draft_url)}" target="_blank">Apri file bozza</a>` : '',
    links.docx_url ? `<a class="btn-doc btn-ghost btn-sm" href="${esc(links.docx_url)}" target="_blank">Apri versione Word</a>` : '',
    links.registry_url ? `<a class="btn-doc btn-ghost btn-sm" href="${esc(links.registry_url)}" target="_blank">Registro Preventivi</a>` : ''
  ].filter(Boolean).join('');

  const fullChatAccordionHtml = humanTurns.length
    ? `<div class="optimistic-strip" style="margin-top:10px;">${humanTurns.map(t => `<div class="bubble ${t.role === 'user' ? 'user' : ''}"><strong>${t.role === 'user' ? 'Tu' : 'Assistente'}:</strong> ${renderMarkdownSafe(t.text)}</div>`).join('')}</div>`
    : (live.last_reply ? `<div class="md-box" style="margin-top:10px;">${renderMarkdownSafe(live.last_reply)}</div>` : '');

  const stepsHtml = steps.length
    ? `<div style="font-size:0.8rem;color:var(--muted);margin-top:8px;"><strong>Passaggi svolti:</strong> ${steps.map(s => esc(s.label)).join(' · ')}</div>`
    : '';

  const alertsHtml = alerts.length
    ? alerts.map(a => {
        const cls = a.severity === 'error' ? 'err-note' : 'trig-note';
        const title = a.title ? `<strong>${esc(a.title)}:</strong> ` : '';
        return `<div class="${cls}" style="margin-bottom:10px;">${title}${esc(a.message || '')}</div>`;
      }).join('')
    : (aiError ? `<div class="err-note">${esc(aiError)}</div>` : '');

  const moreDetailsHtml = `
    <details class="more-panel">
      <summary><span>Chat con l'assistente, dettagli e documenti</span><span style="font-size:0.78rem;color:var(--muted);"><span class="toggle-label-closed">Espandi</span><span class="toggle-label-open">Comprimi</span></span></summary>
      ${quote ? `
        <div class="kpi-grid">
          <div class="kpi-cell"><div class="kpi-label">Numero</div><div class="kpi-val">${esc(quote.numero || '')}</div></div>
          <div class="kpi-cell"><div class="kpi-label">Imponibile + IVA</div><div class="kpi-val">€ ${impVal.toFixed(2)} + € ${ivaVal.toFixed(2)}</div></div>
          <div class="kpi-cell"><div class="kpi-label">Totale</div><div class="kpi-val" style="color:var(--accent);">€ ${totVal.toFixed(2)}</div></div>
        </div>
      ` : ''}
      ${extraDocs ? `<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px;">${extraDocs}</div>` : ''}
      ${hasSession ? `
        <div class="chips-row">
          <button class="chip-btn" onclick="sendQuickChip(${evId}, 'formal')">Tono più formale</button>
          <button class="chip-btn" onclick="sendQuickChip(${evId}, 'delivery')">Aggiungi nota tempi consegna</button>
          <button class="chip-btn" onclick="sendQuickChip(${evId}, 'discount5')">Riduci sconto al 5%</button>
        </div>
      ` : ''}
      ${fullChatAccordionHtml}
      ${stepsHtml}
    </details>
  `;

  const hasPdf = Boolean(links.pdf_url || (quote && quote.pdf_path));
  const pdfVer = encodeURIComponent((quote && quote.updated_at) || '');
  const pdfEmbedUrl = apiUrl(`api/quote-pdf?id=${evId}&v=${pdfVer}`);
  const pdfSectionHtml = hasPdf
    ? `<section id="pdf-preview-${evId}" class="pdf-card">
         <div class="pdf-head">
           <span class="pdf-title">${svgIcon('pdf')} ${(quote && quote.pdf_name) ? esc(quote.pdf_name) : 'Allegato Preventivo PDF'}</span>
           ${links.pdf_url ? `<a class="btn-doc btn-secondary btn-sm" href="${esc(links.pdf_url)}" target="_blank">Apri a schermo intero</a>` : ''}
         </div>
         <iframe class="pdf-embed" src="${esc(pdfEmbedUrl)}" title="Anteprima Preventivo PDF"></iframe>
       </section>`
    : '';

  return `
    <div class="stack">
      <section class="ios-card">
        <div class="card-eyebrow">
          <span style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
            <span>${String(ev.source || '').toLowerCase() === 'pec' ? 'PEC ricevuta' : (isNotifyOnly ? 'Avviso email' : 'Email ricevuta')}</span>
            ${payload.rule_origin === 'custom' && payload.rule_name ? `<span class="pill badge-unread">${esc(payload.rule_name)}</span>` : ''}
            ${payload.one_shot_consumed ? `<span class="pill badge-ok">Una tantum completato</span>` : ''}
          </span>
          <span style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
            <span class="pill ${esc(isBusy ? 'badge-unread' : st.cls)}"><span class="dot ${isBusy ? 'pulse' : ''}"></span>${esc(pendingMsg ? 'Aggiornamento...' : st.text)}</span>
            ${ev.status === 'unread' ? `<button class="${isNotifyOnly ? 'btn-secondary' : 'btn-ghost'} btn-sm" onclick="ackOne(${evId})">${svgIcon('check')}Segna letta</button>` : ''}
            <button class="btn-ghost btn-sm" onclick="dismissEvent(${evId})" title="Scarta definitivamente e marca letta sul server">${svgIcon('trash')}Scarta</button>
            ${String(ev.source || '').toLowerCase() === 'email' ? `<button class="btn-ghost btn-sm" onclick="spamBlockEvent(${evId})" title="Blocca questo mittente in blacklist e sposta l'email in Spam">${svgIcon('ban')}Spam &amp; Blocca</button>` : ''}
          </span>
        </div>
        <div class="sender-row">
          <div class="sender-id">
            <span class="avatar">${esc(initials(senderName))}</span>
            <div>
              <div class="sender-name">${esc(senderName)}</div>
              <div class="sender-email">${esc(senderEmail)}${dateLabel ? ` · ${esc(dateLabel)}` : ''}${emailAccountLbl ? ` · Casella: ${esc(emailAccountLbl)}` : ''}</div>
            </div>
          </div>
          ${attachments.length ? `<span class="pill badge-unread">${attachments.length === 1 ? '1 allegato' : `${attachments.length} allegati`}</span>` : ''}
        </div>
        <h2 class="mail-subject">${esc(subject)}</h2>
        <div class="mail-body">${esc(bodySnippet || '(Nessun testo disponibile)')}</div>
        ${relatedEventsHtml}
        ${emailAttsHtml}
        ${emailQuickBarHtml}
      </section>

      <section class="ios-card">
        <div class="card-eyebrow">
          <span>${isQuoteRule ? 'Risposta preparata' : 'Analisi e risposta'}</span>
          <span style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
            ${isSent ? `<span class="pill badge-ok">${svgIcon('check')}Email inviata</span>` : (isDraftSaved ? `<span class="pill badge-ok">${svgIcon('check')}Bozza salvata in posta</span>` : '')}
            ${isClarification ? `<span class="pill badge-warn">Chiarimenti / Dati mancanti</span>` : ''}
            ${isPricedQuote ? `<span class="pill badge-ok">${esc(quote.numero || 'Preventivo')} · € ${totVal.toFixed(2)}</span>` : ''}
          </span>
        </div>
        ${alertsHtml}
        ${isBusy && draft ? `<div class="working-row" style="margin-bottom:10px;"><span class="spinner"></span><span>${esc(live.current_activity || 'Aggiornamento in corso...')}</span></div>` : ''}
        ${replyContentHtml}
        ${actionsHtml}
        ${correctionFormHtml}
      </section>

      ${pdfSectionHtml}
      ${moreDetailsHtml}
    </div>
  `;
}

function buildRenderFingerprint(data, visible, activeEv, singleMode) {
  const pm = activeEv ? pendingMessages[Number(activeEv.id)] : null;
  const scadFb = activeEv ? Object.keys(scadAnomalyFeedback)
    .filter(k => k.startsWith(`${activeEv.id}:`))
    .map(k => `${k}=${scadAnomalyFeedback[k].text}`)
    .join('|') : '';
  const scadSumFb = activeEv && scadSummaryFeedback[Number(activeEv.id)] ? scadSummaryFeedback[Number(activeEv.id)].text : '';
  const qcmdRecSig = Object.keys(quickCmdReceipts)
    .filter(k => !activeEv || k.includes(`:${activeEv.id}`) || k === `ev:${activeEv.id}`)
    .map(k => `${k}=${quickCmdReceipts[k].ts}`)
    .join('|');
  return JSON.stringify({
    f: currentFilter,
    fl: forceListView,
    sm: singleMode,
    uc: Number(data.unread_count || 0),
    sel: activeEv ? activeEv.id : null,
    pm: pm ? pm.text : null,
    sfb: scadFb,
    ssfb: scadSumFb,
    qck: activeQuickCmdKey,
    qcs: quickCmdSendingKey,
    qce: activeQuickCmdKey ? (quickCmdErrors[activeQuickCmdKey] || '') : '',
    qcr: qcmdRecSig,
    evs: visible.map(e => ({
      id: e.id,
      st: e.status,
      snz: (e.snoozed && e.snoozed.due_at) || null,
      ws: e.wakeup_status,
      ph: e.live && e.live.phase,
      act: e.live && e.live.current_activity,
      rep: e.live && e.live.last_reply,
      tl: e.live && e.live.turns ? e.live.turns.length : 0,
      qu: e.live && e.live.quote ? e.live.quote.updated_at : null,
      qt: e.live && e.live.quote ? e.live.quote.totale : null,
      qs: e.live && e.live.quote ? e.live.quote.stato : null,
      dl: e.live && e.live.links ? e.live.links.docx_url : null,
      sc: e.live && e.live.scadenziario ? (e.live.scadenziario.total_count || 0) : null,
      ds: e.payload ? e.payload.draft_saved_at : null,
      es: e.payload ? e.payload.email_sent_at : null,
      dm: e.payload ? e.payload.dismissed_at : null,
      ml: (e.payload && e.payload.ml_execution) ? `${e.payload.ml_execution.status || ''}:${e.payload.ml_execution.updated_at || ''}` : null,
      opt: (e.payload && e.payload.opt_decision) ? `${e.payload.opt_decision.status || ''}:${e.payload.opt_decision.updated_at || ''}` : null
    }))
  });
}

const STALE_EVENT_DAYS = 5;

function isEventCompleted(ev) {
  if (!ev) return false;
  const payload = ev.payload || {};
  if (payload.dismissed_at || payload.email_sent_at) return true;
  if (isAutoOptimizerEvent(ev)) {
    const decSt = String((payload.opt_decision && payload.opt_decision.status) || '').toLowerCase();
    if (decSt === 'approved' || decSt === 'rejected') return true;
  }
  if (isMailingListDigestEvent(ev)) {
    const mlSt = String((payload.ml_execution && payload.ml_execution.status) || '').toLowerCase();
    if (mlSt === 'completed') return true;
  }
  return false;
}

function isEventStaleExpired(ev) {
  if (!ev) return false;
  if (humanStatus(ev).working) return false;
  if (!isProactiveEvent(ev) && !isMailingListDigestEvent(ev)) return false;
  const rawTs = String(ev.created_at || '').trim();
  if (!rawTs) return false;
  const parsed = Date.parse(rawTs);
  if (!Number.isFinite(parsed)) return false;
  return (Date.now() - parsed) > (STALE_EVENT_DAYS * 86400000);
}

function computeRenderViewState(data) {
  const allEventsRaw = (data && data.events) || [];
  const allEvents = allEventsRaw.filter(e => e.action !== 'discard' && e.action !== 'triage_queue' && e.action !== 'merged');
  const activeEvents = allEvents.filter(e => {
    if (isEventCompleted(e) || isEventStaleExpired(e)) return false;
    return e.status === 'unread' || humanStatus(e).working || (selectedId && Number(e.id) === Number(selectedId));
  });
  if (urlEventId && currentFilter === 'unread') {
    const selActive = activeEvents.some(e => Number(e.id) === urlEventId);
    const selAll = allEvents.some(e => Number(e.id) === urlEventId);
    if (!selActive && selAll) currentFilter = 'all';
  }

  let visible = currentFilter === 'unread'
    ? activeEvents
    : allEvents;

  let activeEv = null;
  if (visible.length) {
    if (selectedId && visible.some(e => Number(e.id) === Number(selectedId))) {
      activeEv = visible.find(e => Number(e.id) === Number(selectedId));
    } else if (!userSelectedManually) {
      activeEv = visible.find(e => e.status === 'unread' && !e.snoozed) || visible.find(e => e.status === 'unread') || visible[0];
    } else {
      activeEv = visible[0];
    }
  }
  if (activeEv) {
    selectedId = Number(activeEv.id);
  }
  const singleMode = Boolean(activeEv && !forceListView && (visible.length === 1 || (urlEventId !== null && Number(activeEv.id) === urlEventId)));
  return { allEvents, visible, activeEv, singleMode };
}

function render(data) {
  lastState = data;
  const allEventsRaw = data.events || [];
  allEventsRaw.forEach(ev => {
    const eid = Number(ev.id);
    const pm = pendingMessages[eid];
    if (!pm) return;
    const live = ev.live || {};
    const turns = live.turns || [];
    const reply = live.last_reply || '';
    if (turns.length > pm.baseTurnsLen || reply !== pm.baseReply || (Date.now() - pm.sentAt) > 45000) {
      delete pendingMessages[eid];
    }
  });

  const allEventsForStatus = allEventsRaw.filter(e => e.action !== 'discard' && e.action !== 'triage_queue' && e.action !== 'merged');
  const activeWorking = allEventsForStatus.some(e => humanStatus(e).working || Boolean(pendingMessages[Number(e.id)]));
  const unreadCount = Number(data.unread_count || 0);
  updateTopbarStatusPills(unreadCount, activeWorking);
  updateMemoryNavBadge(data.memory_summary || {});
  updateScheduledNavBadge(data.scheduled_count || 0);
  renderRemoteBridge(data.remote_bridge || {});
  renderPresence(data.presence || {});
  if (typeof data.open_settings_seq === 'number') {
    if (lastOpenSettingsSeq === null) {
      lastOpenSettingsSeq = data.open_settings_seq;
      if (urlOpenSettings) {
        openSettingsModal();
        try { window.history.replaceState({}, '', window.location.pathname); } catch (e) {}
      }
    } else if (data.open_settings_seq > lastOpenSettingsSeq) {
      lastOpenSettingsSeq = data.open_settings_seq;
      openSettingsModal();
    }
  }

  const { allEvents, visible, activeEv, singleMode } = computeRenderViewState(data);

  const fp = buildRenderFingerprint(data, visible, activeEv, singleMode);
  if (fp !== lastFingerprint) {
    lastFingerprint = fp;
    const activeEl = document.activeElement;
    const activeId = activeEl && activeEl.id ? activeEl.id : null;
    const selStart = activeEl && typeof activeEl.selectionStart === 'number' ? activeEl.selectionStart : null;
    const selEnd = activeEl && typeof activeEl.selectionEnd === 'number' ? activeEl.selectionEnd : null;

    const root = document.getElementById('appRoot');
    if (!visible.length) {
      root.innerHTML = `
        <div class="empty">
          <h2>Tutto in ordine</h2>
          <p style="margin:0 0 14px;">Nessuna richiesta, avviso o promemoria attivo da gestire.</p>
          <div style="display:flex;gap:8px;justify-content:center;flex-wrap:wrap;">
            <button class="btn-primary" onclick="pollNow()">Controlla ora</button>
            ${allEvents.length ? `<button class="btn-secondary" onclick="showAllPracticesList()">Mostra archivio (${allEvents.length})</button>` : ''}
          </div>
        </div>
      `;
    } else if (singleMode) {
      root.innerHTML = `
        <div class="single-wrap">
          ${allEvents.length > 1 ? `
            <div class="single-nav">
              <span style="font-size:0.8rem;color:var(--muted);">Pratica selezionata</span>
              <button class="btn-secondary btn-sm" onclick="showAllPracticesList()">Tutte le pratiche (${allEvents.length})</button>
            </div>
          ` : ''}
          ${renderDetail(activeEv, data.archive_base_url)}
        </div>
      `;
    } else {
      const listHtml = `
        <aside class="list-panel">
          <div class="list-head">
            <span class="list-head-title">Richieste (${visible.length})</span>
            <div class="seg-tabs">
              <button class="seg-tab ${currentFilter === 'unread' ? 'active' : ''}" onclick="setFilter('unread')">Attive${unreadCount > 0 ? ` (${unreadCount})` : ''}</button>
              <button class="seg-tab ${currentFilter === 'all' ? 'active' : ''}" onclick="setFilter('all')">Archivio</button>
            </div>
          </div>
          ${visible.map(ev => {
            const sig = (ev.payload && ev.payload.signal) || {};
            const st = humanStatus(ev);
            const isScad = isScadenziarioEvent(ev);
            const isPro = isProactiveEvent(ev);
            const isOpt = isAutoOptimizerEvent(ev);
            const isAgyGate = isAgyLoginGateEvent(ev);
            const isAgUpd = isAntigravityUpdateEvent(ev);
            const isCloudRef = isCloudAutomationsRefreshEvent(ev);
            const optRev = (ev.live && ev.live.optimizer_review) || (ev.payload && ev.payload.optimizer_review) || null;
            const q = ev.live && ev.live.quote;
            const scad = ev.live && ev.live.scadenziario;
            const rightMetric = isScad
              ? ((scad && scad.total_count) ? `${scad.total_count} anomalie` : '')
              : (isOpt
                  ? ((optRev && optRev.proposal_id) ? optRev.proposal_id : '')
                  : (q && Number(q.totale || 0) > 0 ? formatEuro(q.totale) : ''));
            const who = isAgyGate
              ? '⚠️ Andrea · Login obbligatorio'
              : (isScad
              ? 'Controllo scadenziario'
              : (isOpt
                  ? 'Ottimizzazione sistema'
                  : (isAgUpd
                      ? 'Aggiornamento Antigravity'
                      : (isCloudRef
                          ? 'Assistente Telegram'
                          : (isPro ? proactiveEyebrowLabel(ev) : (sig.sender_name || ev.sender || 'Mittente'))))));
            const subj = sig.subject || ev.title || 'Richiesta';
            const datePart = formatItalianShortTime(ev.created_at);
            return `
              <div class="list-item ${Number(ev.id) === Number(activeEv.id) ? 'active' : ''} ${(ev.status === 'unread' && !ev.snoozed) ? 'unread' : ''}" onclick="selectEvent(${ev.id})">
                <div class="li-top">
                  <span class="li-sender">${esc(who)}</span>
                  <span class="li-time">${esc(datePart)}</span>
                </div>
                <div class="li-subj">${esc(subj)}</div>
                <div class="li-bottom">
                  <span class="pill ${esc(st.cls)}" style="font-size:0.71rem;padding:2px 8px;">${esc(st.text)}</span>
                  ${rightMetric ? `<span class="li-amount">${esc(rightMetric)}</span>` : ''}
                </div>
              </div>
            `;
          }).join('')}
        </aside>
      `;
      root.innerHTML = `<div class="layout-split">${listHtml}<div>${renderDetail(activeEv, data.archive_base_url)}</div></div>`;
    }

    if (activeId) {
      const restored = document.getElementById(activeId);
      if (restored) {
        restored.focus({ preventScroll: true });
        if (restored.classList && restored.classList.contains('quick-cmd-input')) {
          autoResizeQuickCmdInput(restored);
        }
        if (selStart !== null && typeof restored.setSelectionRange === 'function') {
          try { restored.setSelectionRange(selStart, selEnd); } catch (e) {}
        }
      }
    }
  }

  scheduleAutoAckIfViewed(activeEv);
}

function renderSettingsModal() {
  const bodyEl = document.getElementById('settingsBody');
  if (!bodyEl) return;
  bodyEl.innerHTML = `
    <div>
      <div class="settings-sec-head">Impostazioni Back-Office</div>
      <div class="settings-card">
        <div class="s-row-col">
          <div class="setting-name">Configurazione completa in Impostazioni Back-Office</div>
          <div class="setting-desc">Controlli automatici, fascia silenziosa, email e PEC, avvisi personalizzati, scadenziario, assistente proattivo, Telegram e profilo aziendale si gestiscono dalla voce <strong>Impostazioni Back-Office</strong> nella barra laterale di Antigravity.</div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:4px;">
            <button type="button" class="btn-primary btn-sm" onclick="openAntigravityForSettings()">Apri Antigravity</button>
          </div>
        </div>
      </div>
    </div>

    <div>
      <div class="settings-sec-head">Preferenze di questa finestra</div>
      <div class="settings-card">
        <div class="s-row" style="flex-wrap:wrap;">
          <div>
            <div class="setting-name">Tema grafico</div>
            <div class="setting-desc">Segue il tema di Windows oppure forza chiaro o scuro.</div>
          </div>
          <div class="seg-control" role="group" aria-label="Tema grafico">
            <button type="button" class="seg-opt" data-theme-opt="system" onclick="setThemePreference('system')">Sistema</button>
            <button type="button" class="seg-opt" data-theme-opt="light" onclick="setThemePreference('light')">Chiaro</button>
            <button type="button" class="seg-opt" data-theme-opt="dark" onclick="setThemePreference('dark')">Scuro</button>
          </div>
        </div>
        <div class="s-row">
          <div>
            <div class="setting-name">Contatore notifiche</div>
            <div class="setting-desc">Segna come lette tutte le notifiche presenti sul PC.</div>
          </div>
          <button type="button" class="btn-secondary btn-sm" onclick="ackAll()">Segna tutto letto</button>
        </div>
      </div>
    </div>
  `;
  applyTheme(currentThemePref);
}

async function openAntigravityForSettings() {
  const res = await postJson('api/launch-antigravity', {});
  showMsg((res && res.ok) ? 'Antigravity aperto: scegli "Impostazioni Back-Office" nella barra laterale.' : ((res && (res.message || res.error)) || 'Apri Antigravity e scegli "Impostazioni Back-Office" nella barra laterale.'));
}

const QUICK_PROMPTS = {
  draft_todo: "Salva la bozza email nella cartella Bozze della posta e aggiungi il promemoria nella lista attività (NON inviare l'email).",
  docx: "Genera anche la versione Word modificabile di questo preventivo per la modifica a 4 mani.",
  discount10: "Ricalcola questo preventivo applicando uno sconto globale del 10%, rigenera il Pro-Forma PDF e aggiorna la bozza email (NON inviare).",
  send_confirm: "Confermo esplicitamente: invia adesso l'email al cliente (--confirm-send) e aggiorna lo stato del preventivo a INVIATO."
};

const QUICK_CHIPS = {
  formal: "Riscrivi la proposta email con un tono più formale e istituzionale (NON inviare).",
  delivery: "Aggiungi alla proposta una nota chiara sui tempi di avvio ed erogazione (5 giorni lavorativi) e aggiorna la bozza.",
  discount5: "Applica uno sconto massimo del 5%, ricalcola il preventivo e aggiorna Pro-Forma PDF e bozza email (NON inviare)."
};

async function postJson(ep, body) {
  try {
    const r = await fetch(apiUrl(ep), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {})
    });
    const txt = await r.text();
    try {
      return JSON.parse(txt);
    } catch (parseErr) {
      return {
        ok: false,
        error: `http_${r.status}`,
        message: 'Impossibile completare la richiesta. Riprova tra un attimo.'
      };
    }
  } catch (netErr) {
    return {
      ok: false,
      error: 'network_error',
      message: 'Connessione al Centro Back-Office non disponibile. Ricarica la pagina.'
    };
  }
}

async function fetchState() {
  try {
    const r = await fetch(apiUrl('api/state'), { cache: 'no-store' });
    const data = await r.json();
    if (data.ok) render(data);
  } catch (e) {}
}

function scheduleNextPoll() {
  if (pollTimer) clearTimeout(pollTimer);
  const evs = (lastState && lastState.events) || [];
  const hasPending = Object.keys(pendingMessages).length > 0;
  const active = hasPending || evs.some(e =>
    (e.live && (e.live.phase === 'starting' || e.live.phase === 'working' || e.live.phase === 'waiting_approval')) ||
    (e.payload && e.payload.ml_execution && e.payload.ml_execution.status === 'running')
  );
  pollTimer = setTimeout(async () => {
    await fetchState();
    scheduleNextPoll();
  }, active ? 1500 : 4000);
}

function clearAutoAckTimer() {
  if (autoAckTimer !== null) {
    clearTimeout(autoAckTimer);
    autoAckTimer = null;
  }
  autoAckTargetId = null;
}

function scheduleAutoAckIfViewed(ev) {
  currentRenderedActiveEv = ev || null;
  if (!ev || activeMainView !== 'requests' || document.visibilityState !== 'visible') {
    clearAutoAckTimer();
    return;
  }
  const evId = Number(ev.id);
  if (isAutoOptimizerEvent(ev)) {
    const optRev = (ev.live && ev.live.optimizer_review) || (ev.payload && ev.payload.optimizer_review) || {};
    const hasOptDec = Boolean(ev.payload && ev.payload.opt_decision);
    if (!hasOptDec && optRev.can_approve) {
      clearAutoAckTimer();
      return;
    }
  }
  if (ev.snoozed) {
    clearAutoAckTimer();
    return;
  }
  if (!evId || ev.status !== 'unread' || autoAckedIds.has(evId)) {
    if (autoAckTargetId !== evId) clearAutoAckTimer();
    return;
  }
  if (autoAckTargetId === evId && autoAckTimer !== null) return;
  clearAutoAckTimer();
  autoAckTargetId = evId;
  autoAckTimer = setTimeout(async () => {
    autoAckTimer = null;
    if (activeMainView !== 'requests' || document.visibilityState !== 'visible') return;
    if (!currentRenderedActiveEv || Number(currentRenderedActiveEv.id) !== evId) return;
    await ackEventSilent(evId, 'auto_view');
  }, 600);
}

document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible') {
    scheduleAutoAckIfViewed(currentRenderedActiveEv);
  } else {
    clearAutoAckTimer();
  }
});

async function pollNow() {
  showMsg('Controllo email in corso...');
  const res = await postJson('api/poll', {});
  showMsg(res.ok ? 'Controllo completato.' : (res.error || 'Errore durante il controllo.'));
  await fetchState();
}

async function ackOne(id) {
  const ev = ((lastState && lastState.events) || []).find(item => Number(item.id) === Number(id));
  await postJson('api/ack', { id: Number(id), source: 'manual' });
  lastFingerprint = '';
  showMsg(isScadenziarioEvent(ev) ? 'Avviso segnato come gestito.' : (ev && ev.action === 'notify_only' ? 'Avviso segnato come letto.' : 'Pratica segnata come letta.'));
  await fetchState();
}

async function dismissEvent(id) {
  const ev = ((lastState && lastState.events) || []).find(item => Number(item.id) === Number(id));
  const isNonEmail = isScadenziarioEvent(ev) || isAutoOptimizerEvent(ev) || isMailingListDigestEvent(ev) || isProactiveEvent(ev) || isAntigravityUpdateEvent(ev) || isCloudAutomationsRefreshEvent(ev);
  showMsg(isNonEmail ? 'Archiviazione avviso in corso...' : 'Scarto email in corso...');
  const res = await postJson('api/event-action', { id: Number(id), action: 'dismiss' });
  delete mlDraftDecisions[String(id)];
  delete mlDraftCleanup[String(id)];
  if (Number(selectedId) === Number(id)) selectedId = null;
  lastFingerprint = '';
  showMsg((res && (res.message || res.error)) || (isNonEmail ? 'Avviso archiviato.' : 'Email scartata.'));
  await fetchState();
}

async function spamBlockEvent(id) {
  showMsg('Blocco mittente e spostamento in Spam...');
  const res = await postJson('api/event-action', { id: Number(id), action: 'spam_block' });
  if (Number(selectedId) === Number(id)) selectedId = null;
  lastFingerprint = '';
  showMsg((res && (res.message || res.error)) || 'Mittente bloccato ed email spostata in Spam.');
  await fetchState();
}

function openManualReplyDialog(id) {
  const ev = ((lastState && lastState.events) || []).find(item => Number(item.id) === Number(id));
  if (!ev) return;
  pendingManualEventId = Number(id);
  const sig = (ev.payload && ev.payload.signal) || {};
  const q = (ev.live && ev.live.quote) || null;
  const draft = (q && q.draft_email) || null;
  const toVal = (draft && draft.to) || ev.sender || sig.sender || '';
  const subjVal = (draft && draft.subject) || ((sig.subject || ev.title || '').startsWith('Re:') ? (sig.subject || ev.title) : `Re: ${sig.subject || ev.title || ''}`);
  const bodyVal = (draft && draft.body) || (ev.live && ev.live.clean_reply_fallback) || '';
  document.getElementById('manualTo').value = toVal;
  document.getElementById('manualSubject').value = subjVal;
  document.getElementById('manualBody').value = bodyVal;
  const mailto = document.getElementById('manualMailtoLink');
  if (mailto) {
    mailto.href = `mailto:${encodeURIComponent(toVal)}?subject=${encodeURIComponent(subjVal)}&body=${encodeURIComponent(bodyVal)}`;
  }
  const dlg = document.getElementById('manualReplyDialog');
  if (dlg && typeof dlg.showModal === 'function') dlg.showModal();
}

async function submitManualReply(mode) {
  const id = pendingManualEventId;
  if (!id) return;
  const to = document.getElementById('manualTo').value.trim();
  const subject = document.getElementById('manualSubject').value.trim();
  const body = document.getElementById('manualBody').value.trim();
  if (!to || !body) {
    showMsg('Inserisci destinatario e messaggio.');
    return;
  }
  closeDialog('manualReplyDialog');
  showMsg(mode === 'send' ? 'Invio risposta manuale...' : 'Salvataggio bozza manuale...');
  const res = await postJson('api/manual-reply', { id, to, subject, body, mode });
  showMsg((res && (res.message || res.error)) || 'Operazione completata.');
  await fetchState();
}

async function ackAll() {
  await postJson('api/ack', { all: true, source: 'manual_all' });
  lastFingerprint = '';
  showMsg('Tutte le pratiche segnate come lette.');
  await fetchState();
}

async function wakeupEvent(id) {
  showMsg('Avvio preparazione risposta...');
  const res = await postJson('api/wakeup', { id });
  showMsg(res.message || res.error || 'Elaborazione avviata.');
  await fetchState();
}

async function openAnomalyInAntigravity(id, idx, mode, explicitPrompt) {
  const evId = Number(id);
  const inputKey = `${evId}:${idx}`;
  const modeClean = mode === 'instruction' ? 'instruction' : 'standby';
  scadAnomalyFeedback[inputKey] = { ok: true, text: 'Apertura chat in Antigravity...' };
  lastFingerprint = '';
  if (lastState) render(lastState);

  const res = await postJson('api/open-in-antigravity', {
    id: evId,
    anomaly_idx: Number(idx),
    mode: modeClean,
    prompt: explicitPrompt ? String(explicitPrompt) : '',
    focus: false
  });

  if (res && res.ok) {
    const titleStr = res.title || 'Scadenziario';
    const projName = res.project_name || 'Back-Office';
    const fbTxt = `✓ Chat pronta in Antigravity: "${titleStr}"`;
    scadAnomalyFeedback[inputKey] = { ok: true, text: fbTxt };
    openAntigravityGuideModal(titleStr, projName);
  } else {
    const errTxt = (res && (res.error || res.message)) || 'Impossibile aprire la chat in Antigravity.';
    scadAnomalyFeedback[inputKey] = { ok: false, text: errTxt };
    showMsg(errTxt);
  }
  lastFingerprint = '';
  if (lastState) render(lastState);
  await fetchState();
}

async function openScadSummaryInAntigravity(id) {
  const evId = Number(id);
  scadSummaryFeedback[evId] = { ok: true, text: 'Apertura riepilogo in Antigravity...' };
  lastFingerprint = '';
  if (lastState) render(lastState);

  const res = await postJson('api/open-in-antigravity', {
    id: evId,
    mode: 'standby',
    focus: false
  });

  if (res && res.ok) {
    const titleStr = res.title || 'Scadenziario';
    const projName = res.project_name || 'Back-Office';
    const fbTxt = `✓ Chat pronta in Antigravity: "${titleStr}"`;
    scadSummaryFeedback[evId] = { ok: true, text: fbTxt };
    openAntigravityGuideModal(titleStr, projName);
  } else {
    const errTxt = (res && (res.error || res.message)) || 'Impossibile aprire la chat in Antigravity.';
    scadSummaryFeedback[evId] = { ok: false, text: errTxt };
    showMsg(errTxt);
  }
  lastFingerprint = '';
  if (lastState) render(lastState);
  await fetchState();
}

async function triggerScadPreset(evId, idx, pIdx) {
  const prompt = scadPresetPrompts[`${evId}:${idx}:${pIdx}`] || '';
  if (!prompt) return;
  await openAnomalyInAntigravity(evId, idx, 'instruction', prompt);
}

async function sendScadAnomalyInstruction(id, idx, explicitPrompt) {
  const evId = Number(id);
  const inputKey = `${evId}:${idx}`;
  const inputEl = document.getElementById(`scad-anom-input-${evId}-${idx}`);
  const rawMsg = (explicitPrompt !== undefined ? String(explicitPrompt) : String(scadAnomalyInputs[inputKey] || (inputEl ? inputEl.value : ''))).trim();
  if (!rawMsg) {
    showMsg("Scrivi un'istruzione prima di inviare.");
    return;
  }
  if (explicitPrompt === undefined) {
    scadAnomalyInputs[inputKey] = '';
    if (inputEl) inputEl.value = '';
  }
  await openAnomalyInAntigravity(evId, idx, 'instruction', rawMsg);
}

async function sendFollowup(id, customPrompt) {
  const evId = Number(id);
  const inputEl = document.getElementById(`followup-input-${evId}`);
  const msg = (customPrompt !== undefined ? customPrompt : (draftInputs[evId] || (inputEl ? inputEl.value : ''))).trim();
  if (!msg) {
    showMsg('Scrivi un messaggio prima di inviare.');
    return;
  }
  const currentEv = ((lastState && lastState.events) || []).find(item => Number(item.id) === evId);
  const currentLive = (currentEv && currentEv.live) || {};
  pendingMessages[evId] = {
    text: msg,
    baseTurnsLen: (currentLive.turns || []).length,
    baseReply: currentLive.last_reply || '',
    sentAt: Date.now()
  };
  if (customPrompt === undefined) {
    draftInputs[evId] = '';
    if (inputEl) inputEl.value = '';
  }
  lastFingerprint = '';
  if (lastState) render(lastState);
  scheduleNextPoll();

  const res = await postJson('api/followup', { id: evId, prompt: msg });
  if (!res.ok) {
    delete pendingMessages[evId];
    lastFingerprint = '';
    if (lastState) render(lastState);
  }
  showMsg(res.message || res.error || 'Richiesta inviata.');
  await fetchState();
}

async function runDeterministicAction(id, action, extra, btn) {
  const evId = Number(id);
  const labelMap = {
    save_draft: 'Salvataggio bozza in corso...',
    send_email: 'Invio email in corso...',
    save_deliverable_draft: 'Salvataggio bozza in corso...',
    send_deliverable_draft: 'Invio email in corso...',
    generate_docx: 'Generazione versione Word...',
    complete_todo: 'Segno come completato...',
    snooze: 'Posticipo promemoria...',
    dismiss: 'Archiviazione in corso...',
    run_expired_now: 'Avvio esecuzione immediata...'
  };
  const shortBtnMap = {
    save_draft: 'Salvataggio...',
    send_email: 'Invio...',
    save_deliverable_draft: 'Salvataggio...',
    send_deliverable_draft: 'Invio...',
    generate_docx: 'Generazione...',
    complete_todo: 'Salvataggio...',
    snooze: 'Posticipo...',
    dismiss: 'Archiviazione...',
    run_expired_now: 'Avvio...'
  };
  await withButtonBusy(btn, shortBtnMap[action] || 'Attendere...', async () => {
    showMsg(labelMap[action] || 'Operazione in corso...');
    const payload = Object.assign({ id: evId, action }, extra || {});
    const res = await postJson('api/event-action', payload);
    if (res && res.fallback_ai) {
      const fallbackKey = action === 'save_draft' ? 'draft_todo' : (action === 'generate_docx' ? 'docx' : (action === 'send_email' ? 'send_confirm' : ''));
      if (fallbackKey) return await sendQuickAction(evId, fallbackKey);
    }
    showMsg((res && (res.message || res.error)) || 'Operazione completata.');
    await fetchState();
  });
}

async function sendQuickAction(id, key) {
  const msg = QUICK_PROMPTS[key];
  if (msg) await sendFollowup(id, msg);
}

async function sendQuickChip(id, key) {
  const msg = QUICK_CHIPS[key];
  if (msg) await sendFollowup(id, msg);
}

function openSendConfirmDialog(id) {
  const ev = ((lastState && lastState.events) || []).find(item => Number(item.id) === Number(id));
  if (!ev) return;
  pendingSendEventId = Number(id);
  const sig = (ev.payload && ev.payload.signal) || {};
  const q = (ev.live && ev.live.quote) || null;
  const recipient = sig.sender_name ? `${sig.sender_name} (${ev.sender || sig.sender || ''})` : (ev.sender || '');
  const totStr = q && Number(q.totale || 0) > 0 ? `€ ${Number(q.totale).toFixed(2)}` : 'come da proposta';
  document.getElementById('confirmSendBody').innerHTML = `
    <p style="margin:0 0 10px;">Stai per inviare realmente questa email al cliente:</p>
    <div style="background:var(--surface-soft);border-radius:11px;padding:11px 13px;">
      <div><strong>Destinatario:</strong> ${esc(recipient)}</div>
      <div><strong>Oggetto:</strong> ${esc((q && q.draft_email && q.draft_email.subject) || sig.subject || ev.title || '')}</div>
      <div><strong>Preventivo:</strong> ${esc(q ? (q.numero || 'Proposta') : 'Proposta')} · ${esc(totStr)}</div>
    </div>
  `;
  const dlg = document.getElementById('confirmSendDialog');
  if (dlg && typeof dlg.showModal === 'function') dlg.showModal();
}

async function executeConfirmedSend() {
  const id = pendingSendEventId;
  closeDialog('confirmSendDialog');
  if (!id) return;
  pendingSendEventId = null;
  const ev = ((lastState && lastState.events) || []).find(item => Number(item.id) === Number(id));
  if (ev && ev.live && ev.live.quote) {
    await runDeterministicAction(id, 'send_email');
  } else {
    await sendQuickAction(id, 'send_confirm');
  }
}

async function openDedicatedWindow() {
  const res = await postJson('api/open-app', { id: selectedId });
  showMsg(res.message || res.error || 'Finestra aperta.');
}

function renderRemoteBridge(rb) {
  const qCount = Number(rb.pending_queue_count || 0);
  const hasNotifs = Boolean(rb.has_notifications);
  const qItems = Array.isArray(rb.pending_queue_items) ? rb.pending_queue_items : [];
  const isRunning = Boolean(rb.running);
  const lastFailed = Boolean(rb.last_result && rb.last_result.ok === false);
  const banner = document.getElementById('remoteBridgeBanner');
  if (banner) {
    if (qCount > 0 || hasNotifs) {
      const parts = [];
      if (qCount > 0) {
        const titles = [];
        for (const it of qItems) {
          const t = String((it && it.title) || '').trim();
          if (t && !titles.includes(t)) titles.push(t);
        }
        const shown = titles.slice(0, 3).map(t => `«${t}»`).join(', ');
        const extra = titles.length > 3 ? ` e altri ${titles.length - 3}` : '';
        const titleSuffix = shown ? `: ${shown}${extra}` : '';
        if (isRunning) {
          parts.push(`Sincronizzazione promemoria dal telefono in corso${titleSuffix}...`);
        } else {
          const base = qCount === 1
            ? '1 promemoria dal telefono in attesa di sincronizzazione'
            : `${qCount} promemoria dal telefono in attesa di sincronizzazione`;
          const retryNote = lastFailed ? ' (ultimo tentativo automatico non riuscito: riprova con Sincronizza ora)' : '';
          parts.push(`${base}${titleSuffix}.${retryNote}`);
        }
      }
      if (hasNotifs) parts.push('Ci sono nuovi avvisi dall\'assistente remoto.');
      banner.style.display = 'block';
      banner.innerHTML = `
        <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;background:var(--surface);border:1px solid var(--border);border-radius:14px;padding:10px 14px;box-shadow:var(--shadow);">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:0.86rem;font-weight:500;">
            <span class="pill badge-unread">Promemoria</span>
            <span>${esc(parts.join(' '))}</span>
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            ${qCount > 0 ? `<button class="btn-secondary btn-sm" onclick="syncRemoteBridge()">Sincronizza ora</button>` : ''}
            ${hasNotifs ? `<button class="btn-ghost btn-sm" onclick="clearRemoteNotifications()">Segna letti</button>` : ''}
          </div>
        </div>
      `;
    } else {
      banner.style.display = 'none';
      banner.innerHTML = '';
    }
  }
  const infoEl = document.getElementById('remoteBridgeInfo');
  const statusPill = document.getElementById('remoteBridgeStatusPill');
  if (infoEl) {
    const syncTime = rb.last_sync_at ? `Ultimo controllo: ${String(rb.last_sync_at).replace('T', ' ').slice(0, 16)}.` : 'Controllo automatico attivo ogni 10 minuti.';
    if (qCount > 0) infoEl.textContent = `${qCount} promemoria dal telefono in attesa. ${syncTime}`;
    else infoEl.textContent = `Tutto allineato con il telefono. ${syncTime}`;
  }
  if (statusPill) {
    if (qCount > 0) {
      statusPill.className = 'pill badge-unread';
      statusPill.textContent = `${qCount} in sospeso`;
    } else {
      statusPill.className = 'pill badge-ok';
      statusPill.textContent = 'Allineato';
    }
  }
  const notifSec = document.getElementById('remoteNotifSection');
  const notifList = document.getElementById('remoteNotifList');
  if (notifSec && notifList) {
    if (hasNotifs && rb.notifications_text) {
      notifSec.style.display = 'block';
      notifList.textContent = rb.notifications_text;
    } else {
      notifSec.style.display = 'none';
      notifList.textContent = '';
    }
  }
}

async function syncRemoteBridge() {
  showMsg('Sincronizzazione promemoria in corso...');
  const res = await postJson('api/sync-remote', {});
  showMsg((res && (res.message || res.error)) || 'Sincronizzazione completata.');
  await fetchState();
}

async function clearRemoteNotifications() {
  const res = await postJson('api/clear-remote-notifications', {});
  showMsg((res && (res.message || res.error)) || 'Avvisi segnati come letti.');
  await fetchState();
}

function renderPresence(pr) {
  const paused = Boolean(pr && (pr.local_email_paused || pr.handoff_active));
  const topBtn = document.getElementById('presenceHandoffBtn');
  if (topBtn) {
    topBtn.textContent = paused ? 'Telegram attivo' : 'Monitoraggio attivo';
    topBtn.className = paused ? 'btn-sm pill badge-warn' : 'btn-secondary btn-sm';
  }
}

async function togglePresenceHandoff(explicitPaused) {
  const curPaused = Boolean(lastState && lastState.presence && (lastState.presence.local_email_paused || lastState.presence.handoff_active));
  const targetPaused = typeof explicitPaused === 'boolean' ? explicitPaused : !curPaused;
  const res = await postJson('api/presence/handoff', { paused: targetPaused });
  showMsg((res && (res.message || res.error)) || (targetPaused ? 'Passato a Telegram.' : 'Ripreso su questo PC.'));
  await fetchState();
}

function updateMemoryNavBadge(summary) {
  const badge = document.getElementById('memoryNavBadge');
  if (!badge) return;
  const total = Number((summary && (summary.active_open_total !== undefined ? summary.active_open_total : summary.open_total)) || 0);
  if (total > 0) {
    badge.textContent = String(total);
    badge.style.display = 'inline-flex';
  } else {
    badge.style.display = 'none';
  }
}

let scheduledState = null;

function updateScheduledNavBadge(count) {
  const badge = document.getElementById('scheduledNavBadge');
  if (!badge) return;
  badge.style.display = 'none';
}

function syncMainViewVisibility() {
  const reqBtn = document.getElementById('navTabRequests');
  const schBtn = document.getElementById('navTabScheduled');
  const memBtn = document.getElementById('navTabMemory');
  const appRoot = document.getElementById('appRoot');
  const schRoot = document.getElementById('scheduledRoot');
  const memRoot = document.getElementById('memoryRoot');
  const isMem = activeMainView === 'memory';
  const isSch = activeMainView === 'scheduled';
  if (reqBtn) reqBtn.classList.toggle('active', !isMem && !isSch);
  if (schBtn) schBtn.classList.toggle('active', isSch);
  if (memBtn) memBtn.classList.toggle('active', isMem);
  if (appRoot) appRoot.style.display = (!isMem && !isSch) ? '' : 'none';
  if (schRoot) schRoot.style.display = isSch ? '' : 'none';
  if (memRoot) memRoot.style.display = isMem ? '' : 'none';
}

async function switchMainView(viewName) {
  activeMainView = (viewName === 'memory' || viewName === 'scheduled') ? viewName : 'requests';
  syncMainViewVisibility();
  if (activeMainView === 'memory') {
    await fetchMemoryState(true);
  } else if (activeMainView === 'scheduled') {
    await fetchScheduledState(true);
  }
}

function isTypingInScheduledRoot() {
  const active = document.activeElement;
  const root = document.getElementById('scheduledRoot');
  if (!active || !root || !root.contains(active)) return false;
  const tag = (active.tagName || '').toUpperCase();
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT';
}

async function fetchScheduledState(forceRender) {
  try {
    const resp = await fetch(apiUrl('api/scheduled'), { cache: 'no-store' });
    const data = await resp.json();
    if (data && data.ok) {
      scheduledState = data;
      updateScheduledNavBadge(data.count || 0);
      if (activeMainView === 'scheduled' && (forceRender || !isTypingInScheduledRoot())) {
        renderScheduledView();
      }
    }
  } catch (e) {}
}

function renderScheduledView() {
  const root = document.getElementById('scheduledRoot');
  if (!root) return;
  if (!scheduledState) {
    root.innerHTML = '<div class="empty">Caricamento attività in programma...</div>';
    return;
  }
  const items = (scheduledState.items || []).slice().sort((a, b) => {
    const ta = String(a.trigger_at || a.due || '9999');
    const tb = String(b.trigger_at || b.due || '9999');
    return ta.localeCompare(tb);
  });
  const listHtml = items.length
    ? items.map((it, idx) => {
        const isAction = String(it.action_mode || '').toLowerCase() === 'agent_task';
        const badgeTxt = isAction ? 'Azione assistente' : 'Promemoria';
        const badgeCls = isAction ? 'badge-unread' : 'badge-ok';
        const whenTxt = formatItalianDate(it.trigger_at || it.due) || it.trigger_at || it.due || 'Da pianificare';
        const files = (it.file_links || []).map(f => `<a class="att-pill" href="${esc(f.url)}" target="_blank" rel="noopener">${svgIcon('doc')}<span>${esc(f.label)}</span>${svgIcon('external')}</a>`).join('');
        const sQKey = registerQuickCmdTarget(`sched:${String(it.id || idx)}`, {
          kind: 'scheduled',
          view: 'scheduled',
          schedId: String(it.id || ''),
          placeholder: 'Es. Rimandalo a domani alle 15, oppure cambialo in incarico AI...'
        });
        return `
          <div class="ios-card">
            <div class="card-eyebrow">
              <span>${esc(whenTxt)}${it.entity ? ` · ${esc(it.entity)}` : ''}</span>
              <span class="pill ${badgeCls}">${esc(badgeTxt)}</span>
            </div>
            <div class="mail-subject" style="margin-bottom:4px;">${esc(it.title || 'Attività')}</div>
            ${it.notes ? `<div class="mail-body" style="margin-bottom:6px;">${esc(it.notes)}</div>` : ''}
            ${files ? `<div class="att-row">${files}</div>` : ''}
            <div class="actions-row">
              <button type="button" class="btn-primary btn-sm" onclick="runScheduledAction('${esc(it.id)}', 'run_now', null, this)">Esegui ora</button>
              <button type="button" class="btn-secondary btn-sm" onclick="runScheduledAction('${esc(it.id)}', 'snooze', { preset: '+1h' }, this)">Posticipa +1h</button>
              <button type="button" class="btn-secondary btn-sm" onclick="runScheduledAction('${esc(it.id)}', 'snooze', { preset: 'tomorrow_morning' }, this)">Domani mattina</button>
              <button type="button" class="btn-done btn-sm" onclick="runScheduledAction('${esc(it.id)}', 'done', null, this)">Fatto</button>
              ${renderQuickCmdButton(sQKey)}
              <button type="button" class="btn-ghost btn-sm" onclick="runScheduledAction('${esc(it.id)}', 'cancel', null, this)">Annulla</button>
            </div>
            ${renderQuickCmdSlot(sQKey)}
          </div>
        `;
      }).join('')
    : '<div class="empty"><h2>Nessuna attività in programma</h2><p style="margin:0;">Aggiungi qui un promemoria o chiedilo direttamente all’assistente in chat.</p></div>';

  let listWrap = document.getElementById('schedListWrap');
  if (!listWrap || !document.getElementById('schedFormCard')) {
    root.innerHTML = `
      <div class="single-wrap stack">
        <div class="ios-card" id="schedFormCard">
          <div class="card-eyebrow"><span>Nuovo promemoria o incarico</span></div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
            <input id="newSchedTitle" type="text" placeholder="Es. Ricordami di chiamare Rossi domani mattina..." onkeydown="if(event.key==='Enter'){event.preventDefault();createScheduledItem(document.getElementById('schedAddBtn'));}" style="flex:2;min-width:220px;padding:8px 12px;border-radius:10px;border:1px solid var(--border);background:var(--surface-soft);color:var(--text);font-family:inherit;font-size:0.86rem;" />
            <input id="newSchedWhen" type="datetime-local" style="padding:7px 10px;border-radius:10px;border:1px solid var(--border);background:var(--surface-soft);color:var(--text);font-family:inherit;font-size:0.82rem;" />
            <select id="newSchedMode" style="padding:7px 10px;border-radius:10px;border:1px solid var(--border);background:var(--surface-soft);color:var(--text);font-family:inherit;font-size:0.82rem;">
              <option value="remind_only">Promemoria</option>
              <option value="agent_task">Azione assistente</option>
            </select>
            <button id="schedAddBtn" type="button" class="btn-primary btn-sm" onclick="createScheduledItem(this)">Aggiungi</button>
          </div>
          <div id="schedFormFeedback" class="sched-form-msg" style="display:none;"></div>
        </div>
        <div id="schedListWrap" class="stack"></div>
      </div>
    `;
    listWrap = document.getElementById('schedListWrap');
  }
  if (listWrap) {
    listWrap.innerHTML = listHtml;
  }
}

async function runScheduledAction(itemId, action, extra, btn) {
  const busyMap = {
    run_now: 'Avvio...',
    snooze: 'Posticipo...',
    done: 'Salvataggio...',
    cancel: 'Annullamento...'
  };
  await withButtonBusy(btn, busyMap[action] || 'Attendere...', async () => {
    showMsg('Aggiornamento attività in corso...');
    const payload = Object.assign({ id: itemId, action }, extra || {});
    const res = await postJson('api/scheduled/action', payload);
    if (res && res.scheduled) {
      scheduledState = res.scheduled;
      updateScheduledNavBadge(res.scheduled.count || 0);
      renderScheduledView();
    }
    showMsg((res && (res.message || res.error)) || 'Attività aggiornata.');
    fetchState().catch(() => {});
  });
}

async function createScheduledItem(btn) {
  if (createScheduledItem._busy) return;
  const titleEl = document.getElementById('newSchedTitle');
  const whenEl = document.getElementById('newSchedWhen');
  const modeEl = document.getElementById('newSchedMode');
  const fbEl = document.getElementById('schedFormFeedback');
  const title = (titleEl && titleEl.value || '').trim();
  if (!title) {
    if (fbEl) {
      fbEl.textContent = 'Inserisci un titolo prima di cliccare Aggiungi.';
      fbEl.className = 'sched-form-msg err';
      fbEl.style.display = 'block';
    }
    if (titleEl) titleEl.focus();
    showMsg('Inserisci un titolo per il promemoria.');
    return;
  }
  if (fbEl) {
    fbEl.textContent = '';
    fbEl.style.display = 'none';
  }
  createScheduledItem._busy = true;
  try {
    await withButtonBusy(btn || document.getElementById('schedAddBtn'), 'Aggiunta...', async () => {
      const res = await postJson('api/scheduled/create', {
        title,
        trigger_at: (whenEl && whenEl.value) ? whenEl.value : '',
        action_mode: (modeEl && modeEl.value) || 'remind_only'
      });
      if (res && res.ok) {
        if (titleEl) titleEl.value = '';
        if (whenEl) whenEl.value = '';
        if (res.scheduled) {
          scheduledState = res.scheduled;
          updateScheduledNavBadge(res.scheduled.count || 0);
          renderScheduledView();
        }
        showMsg('Attività aggiunta in programma.');
        fetchState().catch(() => {});
      } else {
        const errTxt = (res && (res.message || res.error)) || 'Impossibile creare attività.';
        if (fbEl && fbEl.isConnected) {
          fbEl.textContent = errTxt;
          fbEl.className = 'sched-form-msg err';
          fbEl.style.display = 'block';
        }
        showMsg(errTxt);
      }
    });
  } finally {
    createScheduledItem._busy = false;
  }
}

async function fetchMemoryState(forceRender) {
  try {
    const resp = await fetch(apiUrl('api/memory'), { cache: 'no-store' });
    const data = await resp.json();
    if (data && data.ok) {
      memoryState = data;
      updateMemoryNavBadge((data && data.counts) || {});
      if (activeMainView === 'memory' && (forceRender || !isTypingInMemoryRoot())) {
        renderMemoryView();
      }
    }
  } catch (e) {}
}

function isTypingInMemoryRoot() {
  const active = document.activeElement;
  const root = document.getElementById('memoryRoot');
  if (!active || !root || !root.contains(active)) return false;
  const tag = (active.tagName || '').toUpperCase();
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT';
}

function setMemoryTimelineTab(tab) {
  memoryTimelineTab = tab;
  memShowCompletedTimeline = true;
  renderMemoryView();
}

function onMemorySearchInput(val) {
  memorySearchQuery = String(val || '');
  const listEl = document.getElementById('memKnowledgeList');
  if (listEl && memoryState) {
    listEl.innerHTML = buildMemoryKnowledgeListHtml(memoryState.knowledge || []);
  }
}

function friendlyKnowledgeKind(kind) {
  const map = {
    preference: 'Preferenza',
    fact: 'Informazione',
    alias: 'Scorciatoia',
    lesson: 'Regola appresa'
  };
  return map[String(kind || '').toLowerCase()] || 'Appunto';
}

function registerResumePayload(key, payload) {
  memoryResumePayloads[key] = payload;
  return key;
}

function formatItalianDateShort(isoDate) {
  const s = String(isoDate || '').slice(0, 10);
  const m = s.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!m) return s;
  const months = ['gen', 'feb', 'mar', 'apr', 'mag', 'giu', 'lug', 'ago', 'set', 'ott', 'nov', 'dic'];
  const mo = months[Math.max(0, Math.min(11, Number(m[2]) - 1))];
  return `${Number(m[3])} ${mo}`;
}

function formatItalianDayHeading(isoDate) {
  const s = String(isoDate || '').slice(0, 10);
  const m = s.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!m) return s || 'Recenti';
  const dt = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  const today = new Date();
  const todayMid = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  const diffDays = Math.round((todayMid - dt) / 86400000);
  const days = ['Domenica', 'Lunedì', 'Martedì', 'Mercoledì', 'Giovedì', 'Venerdì', 'Sabato'];
  const months = ['gennaio', 'febbraio', 'marzo', 'aprile', 'maggio', 'giugno', 'luglio', 'agosto', 'settembre', 'ottobre', 'novembre', 'dicembre'];
  if (diffDays === 0) return 'Oggi';
  if (diffDays === 1) return 'Ieri';
  return `${days[dt.getDay()]} ${dt.getDate()} ${months[dt.getMonth()]}`;
}

function formatIsoWeekLabel(isoWeek) {
  const s = String(isoWeek || '').trim();
  const m = s.match(/^(\d{4})-W(\d{1,2})$/i);
  if (!m) return s ? `Settimana ${s}` : 'Riepilogo settimanale';
  return `Settimana ${Number(m[2])} · ${m[1]}`;
}

function episodeStatusBadge(status) {
  const st = String(status || 'DONE').toUpperCase();
  if (st === 'IN_PROGRESS') return { text: 'In corso oggi', cls: 'pill-info' };
  if (st === 'DRAFT') return { text: 'Bozza pronta', cls: 'pill-info' };
  if (st === 'PENDING') return { text: 'Da riprendere', cls: 'pill-danger' };
  if (st === 'BLOCKED') return { text: 'In attesa', cls: 'badge-warn' };
  return { text: 'Completato', cls: 'badge-ok' };
}

function buildMemoryKnowledgeListHtml(items) {
  const q = memorySearchQuery.trim().toLowerCase();
  const filtered = (items || []).filter(item => {
    if (!q) return true;
    const hay = [item.value, item.entity, friendlyKnowledgeKind(item.kind)].filter(Boolean).join(' ').toLowerCase();
    return hay.includes(q);
  });
  if (!filtered.length) {
    return `<div class="mem-empty">${q ? 'Nessuna preferenza trovata per questa ricerca.' : 'Nessuna preferenza o appunto salvato finora. Puoi aggiungerne uno qui sopra oppure dirlo in chat all’assistente.'}</div>`;
  }
  return filtered.map(item => {
    const isExplicit = item.source === 'explicit' || item.pinned;
    const badgeCls = isExplicit ? 'badge-ok' : 'badge-warn';
    const badgeTxt = isExplicit ? 'Impostata da te' : 'Appresa automaticamente';
    const kindLbl = friendlyKnowledgeKind(item.kind);
    const metaChips = [
      `<span class="mem-chip">${esc(kindLbl)}</span>`,
      item.entity ? `<span class="mem-chip">${esc(item.entity)}</span>` : ''
    ].filter(Boolean).join('');
    return `
      <div class="mem-card">
        <div class="mem-card-top">
          <div class="mem-card-title">${esc(item.value || '')}</div>
          <span class="pill ${badgeCls}" style="font-size:0.71rem;padding:2px 8px;">${esc(badgeTxt)}</span>
        </div>
        <div class="mem-meta-row">${metaChips}</div>
        <div class="mem-actions">
          ${!isExplicit ? `<button type="button" class="btn-soft-accent btn-sm" onclick="confirmMemoryItem('${esc(item.id || '')}')">${svgIcon('check')}Conferma</button>` : ''}
          <button type="button" class="btn-ghost btn-sm" onclick="forgetMemoryItem('${esc(item.id || '')}')">${svgIcon('trash')}Dimentica</button>
        </div>
      </div>
    `;
  }).join('');
}

function renderMemoryView() {
  const root = document.getElementById('memoryRoot');
  if (!root) return;
  if (!memoryState) {
    root.innerHTML = '<div class="empty">Caricamento memoria in corso...</div>';
    return;
  }

  memoryResumePayloads = {};
  const st = memoryState;
  const openLoops = st.open_loops || [];
  const openTodos = st.open_todos || [];
  const staleOverdue = st.stale_overdue_todos || [];
  const completedTodos = st.completed_todos || [];
  const allOpen = [
    ...openLoops.map(it => ({ ...it, _isAutoLoop: true })),
    ...openTodos.map(it => ({ ...it, _isAutoLoop: false }))
  ];
  const todayList = st.today || [];
  const dailyList = st.daily || [];
  const weeklyList = st.weekly || [];
  const monthlyList = st.monthly || [];
  const knowledgeList = st.knowledge || [];
  const autoProcs = st.auto_procedures || [];
  const trackingCount = Number(st.tracking_count || 0);

  const lastUpdateTxt = st.last_digest_at
    ? `Ultimo aggiornamento automatico: ${formatItalianShortTime(st.last_digest_at)}`
    : 'Primo riepilogo automatico in attesa delle prossime attività';

  const openHtml = !allOpen.length
    ? '<div class="mem-empty">Nessuna pratica attiva in sospeso al momento. Ottimo lavoro!</div>'
    : allOpen.map((it, idx) => {
        const rk = registerResumePayload(`todo_${idx}`, {
          title: it.title || 'Pratica in sospeso',
          summary: [it.title, it.notes].filter(Boolean).join(' — '),
          entity: it.entity || '',
          files: it.files || [],
          todo_id: it.id || ''
        });
        const isOverdue = Boolean(it.is_overdue);
        const isHighPrio = String(it.priority || '').toLowerCase() === 'alta';
        const cardExtraCls = isOverdue ? 'mem-card-overdue' : (isHighPrio ? 'mem-card-prio-high' : '');
        const showStatusPill = Boolean(it._isAutoLoop);
        const badgeCls = 'badge-warn';
        const badgeTxt = 'Rilevata dalle chat';
        const dueLabel = it.due_date ? formatItalianDateShort(it.due_date) : '';
        const dueChip = dueLabel
          ? (isOverdue
              ? `<span class="pill pill-danger" style="font-size:0.71rem;padding:2px 8px;">Scaduta · ${esc(dueLabel)}</span>`
              : `<span class="mem-chip">Entro il ${esc(dueLabel)}</span>`)
          : '';
        const prioChip = isHighPrio ? '<span class="pill badge-warn" style="font-size:0.71rem;padding:2px 8px;">Priorità alta</span>' : '';
        const fileChips = (it.file_links || []).slice(0, 3).map(fl =>
          `<a class="mem-file-link" href="${esc(fl.url)}" target="_blank" rel="noopener" title="Apri documento">${svgIcon('doc')}<span>${esc(fl.label)}</span>${svgIcon('external')}</a>`
        );
        const chips = [
          dueChip,
          prioChip,
          it.entity ? `<span class="mem-chip">${esc(it.entity)}</span>` : '',
          ...fileChips
        ].filter(Boolean).join('');
        const mQKey = registerQuickCmdTarget(`mem:${rk}`, {
          kind: 'memory',
          view: 'memory',
          memKey: rk,
          placeholder: 'Es. Prepara un breve aggiornamento o crea un promemoria per domani...'
        });
        return `
          <div class="mem-card ${cardExtraCls}">
            <div class="mem-card-top">
              <div class="mem-card-title">${esc(it.title || 'Pratica')}</div>
              ${showStatusPill ? `<span class="pill ${badgeCls}" style="font-size:0.71rem;padding:2px 8px;">${esc(badgeTxt)}</span>` : ''}
            </div>
            ${it.notes ? `<div class="mem-card-body">${esc(it.notes)}</div>` : ''}
            ${chips ? `<div class="mem-meta-row">${chips}</div>` : ''}
            <div class="mem-actions">
              <button type="button" class="btn-soft-accent btn-sm" onclick="resumeMemoryChat('${rk}')">${svgIcon('sparkles')}Riprendi in nuova chat</button>
              ${renderQuickCmdButton(mQKey)}
              <button type="button" class="btn-ghost btn-sm" onclick="todoMemoryAction('${esc(it.id || '')}', 'done')">${svgIcon('check')}Segna completata</button>
            </div>
            ${renderQuickCmdSlot(mQKey)}
          </div>
        `;
      }).join('');

  const staleOverdueHtml = staleOverdue.length ? `
    <details class="mem-archive-panel" ${memShowStaleOverdue ? 'open' : ''} ontoggle="memShowStaleOverdue = this.open">
      <summary>
        <span>Scaduti da oltre 5 giorni (${staleOverdue.length})</span>
        <span class="toggle-label-closed">Mostra ▾</span>
        <span class="toggle-label-open">Nascondi ▴</span>
      </summary>
      <div class="mem-archive-body">
        <div class="mem-archive-head">
          <span>Non sono conteggiati nel badge: puoi riprenderli oppure archiviarli tutti.</span>
          <button type="button" class="btn-secondary btn-sm" onclick="archiveStaleMemoryTodos()">Archivia tutti</button>
        </div>
        ${staleOverdue.map((it, idx) => {
          const rk = registerResumePayload(`stale_${idx}`, {
            title: it.title || 'Pratica scaduta',
            summary: [it.title, it.notes].filter(Boolean).join(' — '),
            entity: it.entity || '',
            files: it.files || [],
            todo_id: it.id || ''
          });
          const mQKey = registerQuickCmdTarget(`mem:${rk}`, {
            kind: 'memory',
            view: 'memory',
            memKey: rk,
            placeholder: 'Es. Aggiorna questa scadenza o verifica lo stato...'
          });
          const daysLbl = Number(it.days_overdue || 0) > 0 ? `Scaduta da ${Number(it.days_overdue)} gg` : 'Scaduta';
          return `
            <div class="mem-card mem-card-muted">
              <div class="mem-card-top">
                <div class="mem-card-title">${esc(it.title || 'Pratica')}</div>
                <span class="pill pill-danger" style="font-size:0.71rem;padding:2px 8px;">${esc(daysLbl)}</span>
              </div>
              ${it.notes ? `<div class="mem-card-body">${esc(it.notes)}</div>` : ''}
              <div class="mem-actions">
                <button type="button" class="btn-soft-accent btn-sm" onclick="resumeMemoryChat('${rk}')">${svgIcon('sparkles')}Riprendi in nuova chat</button>
                ${renderQuickCmdButton(mQKey)}
                <button type="button" class="btn-ghost btn-sm" onclick="todoMemoryAction('${esc(it.id || '')}', 'done')">${svgIcon('check')}Segna completata</button>
              </div>
              ${renderQuickCmdSlot(mQKey)}
            </div>
          `;
        }).join('')}
      </div>
    </details>
  ` : '';

  const completedTodosHtml = completedTodos.length ? `
    <details class="mem-archive-panel" ${memShowCompletedTodos ? 'open' : ''} ontoggle="memShowCompletedTodos = this.open">
      <summary>
        <span>Completati di recente (${completedTodos.length})</span>
        <span class="toggle-label-closed">Mostra ▾</span>
        <span class="toggle-label-open">Nascondi ▴</span>
      </summary>
      <div class="mem-archive-body">
        ${completedTodos.map(it => {
          const doneLbl = it.done_at ? formatItalianDateShort(it.done_at) : '';
          return `
            <div class="mem-card mem-card-muted">
              <div class="mem-card-top">
                <div class="mem-card-title" style="color:var(--muted);">${esc(it.title || 'Promemoria')}</div>
                ${doneLbl ? `<span class="mem-chip">${esc(doneLbl)}</span>` : '<span class="pill badge-ok" style="font-size:0.71rem;padding:2px 8px;">Completato</span>'}
              </div>
              <div class="mem-actions">
                <button type="button" class="btn-ghost btn-sm" onclick="todoMemoryAction('${esc(it.id || '')}', 'reopen')">Riapri</button>
              </div>
            </div>
          `;
        }).join('')}
      </div>
    </details>
  ` : '';

  // Normalizza episodi recenti (oggi + daily flat o annidati) e separa attivi vs completati
  const recentEpisodes = [];
  todayList.forEach(t => {
    recentEpisodes.push({
      conv_id: t.conv_id || '',
      date: new Date().toISOString().slice(0, 10),
      isToday: true,
      title: t.title || t.topic || 'Attività di oggi',
      summary: t.display_summary || t.summary || '',
      status: t.status || 'DONE',
      entities: t.entities || [],
      files: t.display_files || t.files || [],
      file_links: t.file_links || []
    });
  });
  dailyList.forEach(day => {
    if (Array.isArray(day.episodes) && day.episodes.length) {
      day.episodes.forEach(ep => {
        recentEpisodes.push({
          conv_id: ep.conv_id || '',
          date: day.date || ep.date || '',
          isToday: false,
          title: ep.title || ep.topic || 'Attività completata',
          summary: ep.display_summary || ep.summary || '',
          status: ep.status || 'DONE',
          entities: ep.entities || [],
          files: ep.display_files || ep.files || [],
          file_links: ep.file_links || []
        });
      });
    } else if (day.summary || day.title) {
      recentEpisodes.push({
        conv_id: day.conv_id || '',
        date: day.date || '',
        isToday: false,
        title: day.title || day.topic || 'Attività Back-Office',
        summary: day.display_summary || day.summary || '',
        status: day.status || 'DONE',
        entities: day.entities || [],
        files: day.display_files || day.files || [],
        file_links: day.file_links || []
      });
    }
  });
  const activeEpisodes = recentEpisodes.filter(ep => ['IN_PROGRESS', 'DRAFT', 'PENDING', 'BLOCKED'].includes(String(ep.status || '').toUpperCase()));
  const completedEpisodes = recentEpisodes.filter(ep => !['IN_PROGRESS', 'DRAFT', 'PENDING', 'BLOCKED'].includes(String(ep.status || '').toUpperCase()));
  const recentCount = completedEpisodes.length;
  const archiveTotalCount = completedEpisodes.length + weeklyList.length + monthlyList.length;

  const activeEpisodesHtml = activeEpisodes.map((ep, idx) => {
    const rk = registerResumePayload(`act_${idx}`, {
      conv_id: ep.conv_id || '',
      date: ep.date || '',
      title: ep.title,
      summary: ep.summary,
      entity: (ep.entities && ep.entities[0]) || '',
      files: ep.files || []
    });
    const badge = episodeStatusBadge(ep.status);
    const isInterrupted = String(ep.status || '').toUpperCase() === 'PENDING';
    const chips = (ep.file_links || []).slice(0, 3).map(fl =>
      `<a class="mem-file-link" href="${esc(fl.url)}" target="_blank" rel="noopener" title="Apri documento">${svgIcon('doc')}<span>${esc(fl.label)}</span>${svgIcon('external')}</a>`
    ).join('');
    const mQKey = registerQuickCmdTarget(`mem:${rk}`, {
      kind: 'memory',
      view: 'memory',
      memKey: rk,
      placeholder: 'Es. Prepara un breve aggiornamento o crea un promemoria per domani...'
    });
    return `
      <div class="mem-card ${isInterrupted ? 'mem-card-interrupted' : ''}">
        <div class="mem-card-top">
          <div class="mem-card-title">${esc(ep.title)}</div>
          <span class="pill ${badge.cls}" style="font-size:0.71rem;padding:2px 8px;">${esc(badge.text)}</span>
        </div>
        ${ep.summary ? `<div class="mem-card-body">${esc(ep.summary)}</div>` : ''}
        ${chips ? `<div class="mem-meta-row">${chips}</div>` : ''}
        <div class="mem-actions">
          <button type="button" class="btn-soft-accent btn-sm" onclick="resumeMemoryChat('${rk}')">${svgIcon('sparkles')}Riprendi in nuova chat</button>
          ${renderQuickCmdButton(mQKey)}
          <button type="button" class="btn-ghost btn-sm" onclick="resolveMemoryEpisode('${rk}')">${svgIcon('check')}Risolvi e archivia</button>
        </div>
        ${renderQuickCmdSlot(mQKey)}
      </div>
    `;
  }).join('');

  let timelineCardsHtml = '';
  if (memoryTimelineTab === 'recent') {
    if (!completedEpisodes.length) {
      timelineCardsHtml = '<div class="mem-empty">Nessun lavoro completato negli ultimi 7 giorni.</div>';
    } else {
      const grouped = [];
      const byDate = {};
      completedEpisodes.forEach(ep => {
        const dk = ep.isToday ? 'TODAY' : (ep.date || 'ALTRO');
        if (!byDate[dk]) {
          byDate[dk] = { key: dk, label: ep.isToday ? 'Oggi' : formatItalianDayHeading(ep.date), items: [] };
          grouped.push(byDate[dk]);
        }
        byDate[dk].items.push(ep);
      });
      timelineCardsHtml = grouped.map((grp, gIdx) => {
        const countLbl = grp.items.length === 1 ? '1 lavoro' : `${grp.items.length} lavori`;
        const cardsHtml = grp.items.map((ep, eIdx) => {
          const rk = registerResumePayload(`rec_${gIdx}_${eIdx}`, {
            title: ep.title,
            summary: ep.summary,
            entity: (ep.entities && ep.entities[0]) || '',
            files: ep.files || []
          });
          const badge = episodeStatusBadge(ep.status);
          const chips = (ep.file_links || []).slice(0, 3).map(fl =>
            `<a class="mem-file-link" href="${esc(fl.url)}" target="_blank" rel="noopener" title="Apri documento">${svgIcon('doc')}<span>${esc(fl.label)}</span>${svgIcon('external')}</a>`
          ).join('');
          const mQKey = registerQuickCmdTarget(`mem:${rk}`, {
            kind: 'memory',
            view: 'memory',
            memKey: rk,
            placeholder: 'Es. Prepara un breve aggiornamento o crea un promemoria per domani...'
          });
          return `
            <div class="mem-card mem-card-muted">
              <div class="mem-card-top">
                <div class="mem-card-title">${esc(ep.title)}</div>
                <span class="pill ${badge.cls}" style="font-size:0.71rem;padding:2px 8px;">${esc(badge.text)}</span>
              </div>
              ${ep.summary ? `<div class="mem-card-body">${esc(ep.summary)}</div>` : ''}
              ${chips ? `<div class="mem-meta-row">${chips}</div>` : ''}
              <div class="mem-actions">
                <button type="button" class="btn-soft-accent btn-sm" onclick="resumeMemoryChat('${rk}')">${svgIcon('sparkles')}Riprendi in nuova chat</button>
                ${renderQuickCmdButton(mQKey)}
              </div>
              ${renderQuickCmdSlot(mQKey)}
            </div>
          `;
        }).join('');
        return `
          <div class="mem-day-group">
            <div class="mem-day-head">
              <span>${esc(grp.label)}</span>
              <span>${esc(countLbl)}</span>
            </div>
            ${cardsHtml}
          </div>
        `;
      }).join('');
    }
  } else if (memoryTimelineTab === 'weekly') {
    timelineCardsHtml = weeklyList.length
      ? weeklyList.map((w, idx) => {
          const wLbl = formatIsoWeekLabel(w.iso_week || w.week || '');
          const rk = registerResumePayload(`week_${idx}`, {
            title: wLbl,
            summary: w.summary || ''
          });
          const mQKey = registerQuickCmdTarget(`mem:${rk}`, {
            kind: 'memory',
            view: 'memory',
            memKey: rk,
            placeholder: 'Es. Riassumi i punti aperti di questa settimana...'
          });
          return `
            <div class="mem-card">
              <div class="mem-card-top">
                <div class="mem-card-title">${esc(wLbl)}</div>
                <span class="pill badge-ok" style="font-size:0.71rem;padding:2px 8px;">Riepilogo settimanale</span>
              </div>
              <div class="mem-card-body">${esc(w.summary || '')}</div>
              <div class="mem-actions">
                <button type="button" class="btn-soft-accent btn-sm" onclick="resumeMemoryChat('${rk}')">${svgIcon('sparkles')}Riprendi in nuova chat</button>
                ${renderQuickCmdButton(mQKey)}
              </div>
              ${renderQuickCmdSlot(mQKey)}
            </div>
          `;
        }).join('')
      : '<div class="mem-empty">Nessun riepilogo settimanale ancora archiviato. I lavori più vecchi di 7 giorni verranno raggruppati qui automaticamente.</div>';
  } else {
    timelineCardsHtml = monthlyList.length
      ? monthlyList.map((m, idx) => {
          const rk = registerResumePayload(`month_${idx}`, {
            title: `Lavori mese ${m.month || ''}`,
            summary: m.summary || ''
          });
          const mQKey = registerQuickCmdTarget(`mem:${rk}`, {
            kind: 'memory',
            view: 'memory',
            memKey: rk,
            placeholder: 'Es. Confronta o riassumi i punti principali del mese...'
          });
          return `
            <div class="mem-card">
              <div class="mem-card-top">
                <div class="mem-card-title">Mese ${esc(m.month || '')}</div>
                <span class="pill badge-ok" style="font-size:0.71rem;padding:2px 8px;">Riepilogo mensile</span>
              </div>
              <div class="mem-card-body">${esc(m.summary || '')}</div>
              <div class="mem-actions">
                <button type="button" class="btn-soft-accent btn-sm" onclick="resumeMemoryChat('${rk}')">${svgIcon('sparkles')}Riprendi in nuova chat</button>
                ${renderQuickCmdButton(mQKey)}
              </div>
              ${renderQuickCmdSlot(mQKey)}
            </div>
          `;
        }).join('')
      : '<div class="mem-empty">Nessun riepilogo mensile ancora archiviato. I lavori più vecchi di un mese verranno compressi qui automaticamente.</div>';
  }

  const autoProcsSectionHtml = (autoProcs.length || trackingCount > 0) ? `
    <section class="mem-section">
      <div class="mem-sec-head">
        <div>
          <h3 class="mem-sec-title">Routine apprese automaticamente</h3>
          <p class="mem-sec-sub">Quando ripeti un lavoro almeno 3 volte, l’assistente crea una routine veloce per fartelo in un attimo.</p>
        </div>
        ${trackingCount > 0 ? `<span class="mem-chip">${trackingCount} attività in osservazione</span>` : ''}
      </div>
      <div class="mem-list">
        ${autoProcs.length ? autoProcs.map(p => `
          <div class="mem-card">
            <div class="mem-card-top">
              <div class="mem-card-title">${esc(p.title || 'Routine salvata')}</div>
              <span class="pill badge-ok" style="font-size:0.71rem;padding:2px 8px;">Attiva</span>
            </div>
            ${p.triggers ? `<div class="mem-card-body">Si attiva quando chiedi: ${esc(p.triggers)}</div>` : ''}
          </div>
        `).join('') : '<div class="mem-empty">L’assistente sta osservando le tue attività ricorrenti: appena una viene ripetuta 3 volte la troverai qui pronta all’uso.</div>'}
      </div>
    </section>
  ` : '';

  root.innerHTML = `
    <div class="mem-wrap">
      <section class="mem-hero">
        <div>
          <h2>Memoria &amp; Pratiche Aperte</h2>
          <p>Qui trovi le pratiche rimaste in sospeso, i lavori degli ultimi giorni e le preferenze che l’assistente ricorda per te.</p>
          <div class="mem-hero-meta">${esc(lastUpdateTxt)}</div>
          ${memoryDigestNotice ? `<div class="mem-hero-meta" style="color:var(--accent);font-weight:600;margin-top:4px;">${esc(memoryDigestNotice)}</div>` : ''}
        </div>
        <div>
          <button type="button" class="btn-secondary btn-sm" id="memRunDigestBtn" onclick="runMemoryDigestNow()" title="Legge subito le ultime chat concluse per aggiornare la cronologia" ${memoryDigestBusy ? 'disabled' : ''}>${memoryDigestBusy ? 'Controllo in corso...' : 'Aggiorna cronologia'}</button>
        </div>
      </section>

      <section class="mem-section">
        <div class="mem-sec-head">
          <div>
            <h3 class="mem-sec-title">Pratiche in sospeso &amp; Promemoria <span class="mem-chip">${allOpen.length}</span></h3>
            <p class="mem-sec-sub">Riparti subito da una nuova chat pulita senza dover rispiegare tutto da capo.</p>
          </div>
        </div>
        <div class="mem-list">${openHtml}</div>
        ${staleOverdueHtml}
        ${completedTodosHtml}
      </section>

      <section class="mem-section">
        <div class="mem-sec-head">
          <div>
            <h3 class="mem-sec-title">Lavori recenti</h3>
            <p class="mem-sec-sub">Attività in corso e archivio ordinato dei lavori completati.</p>
          </div>
        </div>
        ${activeEpisodes.length ? `<div class="mem-list">${activeEpisodesHtml}</div>` : ''}
        <details class="mem-archive-panel" ${memShowCompletedTimeline ? 'open' : ''} ontoggle="memShowCompletedTimeline = this.open">
          <summary>
            <span>Cronologia lavori completati (${archiveTotalCount})</span>
            <span class="toggle-label-closed">Mostra ▾</span>
            <span class="toggle-label-open">Nascondi ▴</span>
          </summary>
          <div class="mem-archive-body">
            <div class="mem-archive-head">
              <div class="seg-tabs">
                <button type="button" class="seg-tab ${memoryTimelineTab === 'recent' ? 'active' : ''}" onclick="setMemoryTimelineTab('recent')">Ultimi 7 giorni (${recentCount})</button>
                <button type="button" class="seg-tab ${memoryTimelineTab === 'weekly' ? 'active' : ''} ${weeklyList.length ? '' : 'seg-tab-empty'}" onclick="setMemoryTimelineTab('weekly')">Settimane (${weeklyList.length})</button>
                <button type="button" class="seg-tab ${memoryTimelineTab === 'monthly' ? 'active' : ''} ${monthlyList.length ? '' : 'seg-tab-empty'}" onclick="setMemoryTimelineTab('monthly')">Mesi (${monthlyList.length})</button>
              </div>
            </div>
            <div class="mem-list">${timelineCardsHtml}</div>
          </div>
        </details>
      </section>

      <section class="mem-section">
        <div class="mem-sec-head">
          <div>
            <h3 class="mem-sec-title">Preferenze, Scorciatoie &amp; Appunti ricordati <span class="mem-chip">${knowledgeList.length}</span></h3>
            <p class="mem-sec-sub">Puoi confermare, aggiungere o far dimenticare all’assistente qualsiasi regola.</p>
          </div>
          ${knowledgeList.length >= 5 ? `<input type="search" class="mem-search" placeholder="Cerca nelle preferenze..." value="${esc(memorySearchQuery)}" oninput="onMemorySearchInput(this.value)" />` : ''}
        </div>
        <form class="mem-form" onsubmit="saveMemoryNote(event)">
          <input type="text" id="memNewText" placeholder="Es. Nei preventivi usa sempre IVA 22%" required />
          <select id="memNewKind" aria-label="Tipo di appunto">
            <option value="preference">Preferenza di lavoro</option>
            <option value="fact">Informazione utile</option>
            <option value="alias">Scorciatoia / Nome file</option>
            <option value="lesson">Regola da ricordare</option>
          </select>
          <button type="submit" class="btn-primary btn-sm">Salva</button>
        </form>
        <div class="mem-list" id="memKnowledgeList">${buildMemoryKnowledgeListHtml(knowledgeList)}</div>
      </section>

      ${autoProcsSectionHtml}
    </div>
  `;
}

async function confirmMemoryItem(itemId) {
  if (!itemId) return;
  const res = await postJson('api/memory/confirm', { id: itemId });
  if (res && res.ok) {
    if (res.memory) {
      memoryState = res.memory;
      updateMemoryNavBadge((res.memory && res.memory.counts) || {});
    }
    showMsg(res.message || 'Preferenza confermata.');
    renderMemoryView();
  } else {
    showMsg((res && (res.message || res.error)) || 'Impossibile confermare la preferenza.');
  }
}

async function saveMemoryNote(ev) {
  if (ev && ev.preventDefault) ev.preventDefault();
  const inp = document.getElementById('memNewText');
  const sel = document.getElementById('memNewKind');
  const txt = inp ? String(inp.value || '').trim() : '';
  const kind = sel ? String(sel.value || 'preference') : 'preference';
  if (!txt) return;
  const res = await postJson('api/memory/remember', { text: txt, kind });
  if (res && res.ok) {
    if (res.memory) {
      memoryState = res.memory;
      updateMemoryNavBadge((res.memory && res.memory.counts) || {});
    }
    showMsg(res.message || 'Preferenza salvata.');
    renderMemoryView();
  } else {
    showMsg((res && (res.message || res.error)) || 'Impossibile salvare la preferenza.');
  }
}

async function forgetMemoryItem(itemId) {
  if (!itemId) return;
  const res = await postJson('api/memory/forget', { id: itemId });
  if (res && res.ok) {
    if (res.memory) {
      memoryState = res.memory;
      updateMemoryNavBadge((res.memory && res.memory.counts) || {});
    }
    showMsg(res.message || 'Elemento dimenticato.');
    renderMemoryView();
  } else {
    showMsg((res && (res.message || res.error)) || 'Impossibile rimuovere elemento.');
  }
}

async function todoMemoryAction(itemId, action) {
  if (!itemId) return;
  const res = await postJson('api/memory/todo-action', { id: itemId, action });
  if (res && res.ok) {
    if (res.memory) {
      memoryState = res.memory;
      updateMemoryNavBadge((res.memory && res.memory.counts) || {});
    }
    showMsg(res.message || 'Aggiornato.');
    renderMemoryView();
  } else {
    showMsg((res && (res.message || res.error)) || 'Operazione non riuscita.');
  }
}

async function archiveStaleMemoryTodos() {
  const res = await postJson('api/memory/todo-action', { action: 'archive_stale' });
  if (res && res.ok) {
    if (res.memory) {
      memoryState = res.memory;
      updateMemoryNavBadge((res.memory && res.memory.counts) || {});
    }
    showMsg(res.message || 'Elementi scaduti archiviati.');
    renderMemoryView();
  } else {
    showMsg((res && (res.message || res.error)) || 'Operazione non riuscita.');
  }
}

async function resolveMemoryEpisode(payloadKey) {
  const payload = memoryResumePayloads[payloadKey];
  if (!payload) return;
  const res = await postJson('api/memory/episode-action', {
    conv_id: payload.conv_id || '',
    date: payload.date || '',
    title: payload.title || '',
    action: 'resolve'
  });
  if (res && res.ok) {
    if (res.memory) {
      memoryState = res.memory;
      updateMemoryNavBadge((res.memory && res.memory.counts) || {});
    }
    showMsg(res.message || 'Attività segnata come risolta e archiviata.');
    renderMemoryView();
  } else {
    showMsg((res && (res.message || res.error)) || 'Operazione non riuscita.');
  }
}

async function resumeMemoryChat(payloadKey) {
  const payload = memoryResumePayloads[payloadKey];
  if (!payload) return;
  showMsg('Apertura nuova chat pulita...');
  const res = await postJson('api/memory/resume-chat', { ...payload, focus: false, model: getPreferredChatModel() });
  if (res && res.ok) {
    showMsg(res.message || 'Nuova chat pronta in Antigravity.');
    if (res.title) {
      openAntigravityGuideModal(res.title, res.project_name || 'Back-Office', 2);
    }
  } else {
    showMsg((res && (res.message || res.error)) || 'Impossibile aprire la nuova chat.');
  }
}

async function runMemoryDigestNow() {
  if (memoryDigestBusy) return;
  memoryDigestBusy = true;
  memoryDigestNotice = 'Controllo nuove attività in corso...';
  renderMemoryView();
  try {
    const res = await postJson('api/memory/run-digest', {});
    const msg = (res && (res.message || res.error)) || 'Controllo completato.';
    memoryDigestNotice = msg;
    showMsg(msg);
    if (res && res.started) {
      setTimeout(() => { fetchMemoryState(false); }, 12000);
      setTimeout(() => { fetchMemoryState(false); }, 25000);
    } else {
      await fetchMemoryState(false);
    }
  } finally {
    memoryDigestBusy = false;
    if (activeMainView === 'memory') renderMemoryView();
  }
}

function toggleEmailAttachmentPreview(evId, attIdx, filename) {
  const box = document.getElementById(`email-att-preview-${evId}`);
  if (!box) return;
  const curKey = box.getAttribute('data-open-idx');
  if (box.style.display !== 'none' && curKey === String(attIdx)) {
    box.style.display = 'none';
    box.innerHTML = '';
    box.removeAttribute('data-open-idx');
    return;
  }
  const attUrl = apiUrl(`api/event-attachment?id=${evId}&idx=${attIdx}`);
  box.setAttribute('data-open-idx', String(attIdx));
  box.style.display = 'block';
  box.innerHTML = `
    <div class="pdf-card" style="margin-top:4px;">
      <div class="pdf-head">
        <span class="pdf-title">${svgIcon('pdf')} ${esc(filename || 'Allegato PDF')}</span>
        <a class="btn-doc btn-secondary btn-sm" href="${esc(attUrl)}" target="_blank" rel="noopener">Apri a schermo intero</a>
      </div>
      <iframe class="pdf-embed" src="${esc(attUrl)}" title="${esc(filename || 'Anteprima Allegato')}"></iframe>
    </div>
  `;
}

async function openEmailNative(evId) {
  showMsg('Apertura nel programma di posta...');
  const res = await postJson('api/event-email-open-native', { id: Number(evId) });
  if (res && res.ok) {
    showMsg(res.message || 'Email aperta nel tuo programma di posta.');
  } else {
    showMsg((res && (res.message || res.error)) || 'Impossibile aprire il programma di posta.');
  }
}

async function openEmailInAntigravity(evId) {
  showMsg('Avvio nuova chat in Antigravity...');
  const res = await postJson('api/open-in-antigravity', {
    id: Number(evId),
    mode: 'standby',
    focus: false,
    model: getPreferredChatModel()
  });
  if (res && res.ok) {
    showMsg(res.message || 'Chat avviata in Antigravity.');
    if (res.title) {
      openAntigravityGuideModal(res.title, res.project_name || 'Back-Office', 2);
    }
  } else {
    showMsg((res && (res.message || res.error)) || 'Impossibile aprire la chat in Antigravity.');
  }
}

async function sendEmailInstructionToAntigravity(evId) {
  const idNum = Number(evId);
  const inp = document.getElementById(`email-agy-input-${idNum}`);
  const txt = String((inp ? inp.value : emailAgyInputs[idNum]) || '').trim();
  if (!txt) {
    if (inp) inp.focus();
    showMsg('Scrivi un’istruzione da inviare alla nuova chat.');
    return;
  }
  showMsg('Avvio nuova chat con la tua istruzione...');
  const res = await postJson('api/open-in-antigravity', {
    id: idNum,
    mode: 'instruction',
    prompt: txt,
    focus: false,
    model: getPreferredChatModel()
  });
  if (res && res.ok) {
    emailAgyInputs[idNum] = '';
    if (inp) inp.value = '';
    showMsg(res.message || 'Nuova chat avviata in Antigravity.');
    if (res.title) {
      openAntigravityGuideModal(res.title, res.project_name || 'Back-Office', 2);
    }
  } else {
    showMsg((res && (res.message || res.error)) || 'Impossibile avviare la nuova chat.');
  }
}

(async () => {
  syncMainViewVisibility();
  await fetchState();
  if (activeMainView === 'memory') {
    await fetchMemoryState(true);
  }
  scheduleNextPoll();
})();
</script>
</body>
</html>
"""


_GATEWAY_PREFIX_RE = re.compile(
    r"^(?:"
    r"/gateway/v\d+/sidecars/(?:[^/]+(?:/|%2f))?backoffice_watcher"
    r"|/gateway/v\d+/sidecars/[^/]+%2f[^/]+"
    r"|/gateway/v\d+/sidecars/[^/]+/(?!api(?:/|$)|events(?:/|$)|assets(?:/|$)|static(?:/|$)|index\.html(?:/|$)|health(?:/|$)|favicon\.ico$)[^/]+"
    r"|/gateway/v\d+/sidecars/[^/]+"
    r"|/backoffice_watcher"
    r")(?=/|$)",
    flags=re.IGNORECASE,
)


def _normalize_path(raw_url: str) -> str:
    raw = raw_url or "/"
    if raw.startswith("//"):
        raw = "/" + raw.lstrip("/")
    parsed = urllib.parse.urlsplit(raw)
    raw_path = re.sub(r"/{2,}", "/", parsed.path or "/")
    clean = _GATEWAY_PREFIX_RE.sub("", raw_path)
    clean = re.sub(r"/{2,}", "/", clean)
    return clean or "/"


class NotificationsUIServer:
    """Server HTTP locale per il Centro Back-Office (supporta porta fissa o effimera :0)."""

    def __init__(
        self,
        store: WatcherStateStore,
        rules_path: Path,
        user_root: Optional[Path] = None,
        dry_run: bool = False,
        archive_base_url: str = "http://127.0.0.1:3016/",
        port: int = 0,
        on_poll_now: Optional[Callable[[], Dict[str, Any]]] = None,
        on_run_scheduled_now: Optional[Callable[[], Dict[str, Any]]] = None,
        on_wakeup_event: Optional[Callable[..., Dict[str, Any]]] = None,
        on_followup_event: Optional[Callable[[int, str], Dict[str, Any]]] = None,
        on_deterministic_action: Optional[Callable[[int, str], Dict[str, Any]]] = None,
        on_manual_reply: Optional[Callable[[int, str, str, str, str], Dict[str, Any]]] = None,
        on_run_triage: Optional[Callable[[], Dict[str, Any]]] = None,
        on_focus_terminal: Optional[Callable[[int], Dict[str, Any]]] = None,
        on_open_app: Optional[Callable[[Optional[int]], Dict[str, Any]]] = None,
        on_badge_changed: Optional[Callable[[int], None]] = None,
        on_sync_remote: Optional[Callable[[bool], Dict[str, Any]]] = None,
        on_clear_remote_notifications: Optional[Callable[[], Dict[str, Any]]] = None,
        get_remote_bridge_state: Optional[Callable[[], Dict[str, Any]]] = None,
        on_toggle_presence: Optional[Callable[[bool], Dict[str, Any]]] = None,
        get_presence_state: Optional[Callable[[], Dict[str, Any]]] = None,
        on_open_in_antigravity: Optional[Callable[..., Dict[str, Any]]] = None,
        on_launch_antigravity: Optional[Callable[[], Dict[str, Any]]] = None,
        on_resume_memory_chat: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
        on_scheduled_command: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
        on_run_memory_digest: Optional[Callable[[], Dict[str, Any]]] = None,
        on_snooze_toast: Optional[Callable[[int, Optional[int]], Dict[str, Any]]] = None,
        on_mailing_list_confirm_digest: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
        on_mailing_list_trigger_digest: Optional[Callable[[], Dict[str, Any]]] = None,
        on_optimizer_decision: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
        cli_brain_dir: Optional[Path] = None,
        app_brain_dir: Optional[Path] = None,
    ) -> None:
        self.store = store
        self.rules_path = Path(rules_path)
        self.user_root = Path(user_root) if user_root is not None else self.rules_path.parent.parent
        self.dry_run = dry_run
        self.archive_base_url = archive_base_url
        self.port = int(port or 0)
        self.on_poll_now = on_poll_now
        self.on_run_scheduled_now = on_run_scheduled_now
        self.on_wakeup_event = on_wakeup_event
        self.on_followup_event = on_followup_event
        self.on_deterministic_action = on_deterministic_action
        self.on_manual_reply = on_manual_reply
        self.on_run_triage = on_run_triage
        self.on_focus_terminal = on_focus_terminal
        self.on_open_app = on_open_app
        self.on_badge_changed = on_badge_changed
        self.on_sync_remote = on_sync_remote
        self.on_clear_remote_notifications = on_clear_remote_notifications
        self.get_remote_bridge_state = get_remote_bridge_state
        self.on_toggle_presence = on_toggle_presence
        self.get_presence_state = get_presence_state
        self.on_open_in_antigravity = on_open_in_antigravity
        self.on_launch_antigravity = on_launch_antigravity
        self.on_resume_memory_chat = on_resume_memory_chat
        self.on_scheduled_command = on_scheduled_command
        self.on_run_memory_digest = on_run_memory_digest
        self.on_snooze_toast = on_snooze_toast
        self.on_mailing_list_confirm_digest = on_mailing_list_confirm_digest
        self.on_mailing_list_trigger_digest = on_mailing_list_trigger_digest
        self.on_optimizer_decision = on_optimizer_decision
        self._opt_review_cache: Dict[Tuple[int, str], Dict[str, Any]] = {}
        self.cli_brain_dir = Path(cli_brain_dir) if cli_brain_dir is not None else None
        self.app_brain_dir = Path(app_brain_dir) if app_brain_dir is not None else None
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._settings_lock = threading.Lock()
        self._open_settings_seq: int = 0

    def request_open_settings(self) -> int:
        with self._settings_lock:
            self._open_settings_seq += 1
            return self._open_settings_seq

    @property
    def url(self) -> str:
        if not self._httpd:
            return ""
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}/"

    def _build_state(self) -> Dict[str, Any]:
        cfg = rule_engine.load_watcher_rules(self.rules_path)
        events = self.store.recent_events(unread_only=False, limit=60)
        snoozed_by_event: Dict[int, Dict[str, Any]] = {}
        try:
            for snz in self.store.pending_snoozed_toasts():
                snz_ev_id = snz.get("event_id")
                if snz_ev_id is None:
                    continue
                snoozed_by_event[int(snz_ev_id)] = {
                    "due_at": str(snz.get("due_at") or ""),
                    "due_epoch": float(snz.get("due_epoch") or 0.0),
                    "minutes": int(snz.get("minutes") or 10),
                }
        except Exception:
            snoozed_by_event = {}
        enriched = 0
        for ev in events:
            snz_info = snoozed_by_event.get(int(ev["id"]))
            if snz_info:
                ev["snoozed"] = snz_info
            w_st = ev.get("wakeup_status")
            if enriched >= 20:
                continue
            if ev.get("action") == "discard" and w_st not in ("opened_terminal", "triggered", "running", "pending"):
                continue
            enriched += 1
            live = live_bridge.build_event_live_state(
                ev,
                user_root=self.user_root,
                archive_base_url=self.archive_base_url,
                cli_brain_dir=self.cli_brain_dir,
                app_brain_dir=self.app_brain_dir,
            )
            ev["live"] = live
            if str(ev.get("source") or "").lower() == "auto_optimizer" or str(ev.get("rule_id") or "").lower() == "sys004_blocked":
                opt_rev = self._enrich_auto_optimizer_event(ev)
                if opt_rev:
                    ev["live"]["optimizer_review"] = opt_rev
            payload = ev.get("payload") or {}
            if live.get("conv_id") and not payload.get("ai_conv_id"):
                self.store.update_event_payload(int(ev["id"]), {"ai_conv_id": live["conv_id"]})
        rb_state: Dict[str, Any] = {}
        if self.get_remote_bridge_state:
            try:
                rb_state = self.get_remote_bridge_state()
            except Exception:
                rb_state = {}
        else:
            try:
                tools_dir = str(Path(__file__).resolve().parent.parent)
                if tools_dir not in sys.path:
                    sys.path.insert(0, tools_dir)
                import todo_manager  # type: ignore
                rb_state = todo_manager.get_remote_bridge_status(user_root=self.user_root)
            except Exception:
                rb_state = {}
        pr_state: Dict[str, Any] = {}
        if self.get_presence_state:
            try:
                pr_state = self.get_presence_state()
            except Exception:
                pr_state = {}
        else:
            pr_cfg = cfg.get("presence") or {}
            paused = bool(pr_cfg.get("local_email_paused", False))
            pr_state = {
                "local_email_paused": paused,
                "handoff_active": paused,
                "kv_configured": None,
                "last_heartbeat_at": None,
                "expires_at": None,
            }
        scad_cfg = cfg.get("scadenziario") or {}
        scad_state = {
            "enabled": bool(scad_cfg.get("enabled", False)),
            "sync_todo": bool(scad_cfg.get("sync_todo", False)),
            "configured": bool(str(scad_cfg.get("sources_path") or "").strip()),
        }
        return {
            "ok": True,
            "unread_count": self.store.unread_count(),
            "triage_pending_count": self.store.triage_pending_count(),
            "doubtful_triage": cfg.get("doubtful_triage") or {"enabled": True, "interval_minutes": 120},
            "poll_interval_seconds": int(cfg.get("poll_interval_seconds") or 300),
            "quiet_hours": cfg.get("quiet_hours") or {"enabled": False, "start": "21:00", "end": "07:30"},
            "scadenziario": scad_state,
            "proactive": cfg.get("proactive") or {},
            "chrome_backoffice_hosts": sorted({
                "antigravity.google.com",
                "web.whatsapp.com",
                "api.whatsapp.com",
                "wa.me",
                "web.telegram.org",
                "keep.google.com",
                *[
                    str(h).strip().lower()
                    for h in ((cfg.get("proactive") or {}).get("chrome_backoffice_hosts") or [])
                    if str(h).strip()
                ],
            }),
            "scheduled_count": self._scheduled_count(),
            "dry_run": self.dry_run,
            "archive_base_url": self.archive_base_url,
            "events": events,
            "rules": cfg.get("rules") or [],
            "remote_bridge": rb_state,
            "presence": pr_state,
            "memory_summary": self._memory_summary_counts(),
            "interactive_model": str((cfg.get("wakeup") or {}).get("interactive_model") or "gemini-4-neon-low"),
            "open_settings_seq": self._open_settings_seq,
        }

    def _ensure_tools_path(self) -> None:
        tools_dir = str(Path(__file__).resolve().parent.parent)
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)

    def _enrich_auto_optimizer_event(self, ev: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Arricchisce in sola lettura (<2ms, cached) le notifiche Corsia Gialla con PROPOSAL.md e patch.diff."""
        ev_id = int(ev.get("id") or 0)
        cache_key = (ev_id, str(ev.get("updated_at") or ""))
        if cache_key in self._opt_review_cache:
            return self._opt_review_cache[cache_key]
        payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        stored = payload.get("optimizer_review") if isinstance(payload.get("optimizer_review"), dict) else {}
        if stored and (stored.get("problem_summary") or stored.get("fix_summary") or stored.get("kind") == "dirty_tree"):
            self._opt_review_cache[cache_key] = stored
            return stored
        try:
            engine_root = Path(__file__).resolve().parent.parent.parent
            sys004_dir = engine_root / "Procedure" / "_sistema" / "SYS-004-potenziamento-e-manutenzione-log"
            if sys004_dir.is_dir() and str(sys004_dir) not in sys.path:
                sys.path.insert(0, str(sys004_dir))
            import optimizer_engine  # type: ignore

            ctx = optimizer_engine.resolve_proposal_review_context(
                engine_root=engine_root,
                bundle_id=str(stored.get("bundle_id") or ""),
                proposal_id=str(stored.get("proposal_id") or ""),
                title=str(ev.get("title") or ""),
                summary=str(payload.get("summary") or ""),
                details=str(payload.get("details") or ""),
                kind=str(stored.get("kind") or ""),
                reason=str(stored.get("block_reason") or ""),
                problem=str(stored.get("problem_summary") or ""),
                fix=str(stored.get("fix_summary") or ""),
            )
            self._opt_review_cache[cache_key] = ctx
            return ctx
        except Exception:
            return stored or None

    def _handle_open_chrome_backoffice(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Apre un URL autenticato nel profilo ChromeBackOffice (:9223) senza duplicare tab WhatsApp."""
        raw_url = str((data or {}).get("url") or "").strip()
        dock_flag = bool((data or {}).get("dock", False))
        parsed = urllib.parse.urlsplit(raw_url)
        scheme = (parsed.scheme or "").lower()
        host = (parsed.hostname or "").lower()
        if scheme not in ("https", "http") or not host:
            return {"ok": False, "http_status": 400, "error": "URL non valido."}
        if scheme == "http" and host not in ("127.0.0.1", "localhost"):
            return {"ok": False, "http_status": 400, "error": "Sono ammessi solo URL HTTPS."}

        tools_dir = Path(__file__).resolve().parent.parent
        no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

        # Routing dedicato WhatsApp Web: evita conflitto doppia tab e precompila bozza sul profilo loggato
        wa_phone = ""
        wa_text = ""
        if host in ("web.whatsapp.com", "api.whatsapp.com", "wa.me"):
            qs = urllib.parse.parse_qs(parsed.query)
            wa_phone = re.sub(r"\D+", "", (qs.get("phone") or [""])[0])
            if not wa_phone and host == "wa.me":
                wa_phone = re.sub(r"\D+", "", parsed.path.strip("/"))
            wa_text = (qs.get("text") or [""])[0]

        if wa_phone and wa_text:
            wa_tool = tools_dir / "whatsapp_tool.py"
            if self.dry_run:
                return {
                    "ok": True,
                    "dry_run": True,
                    "mode": "whatsapp_draft",
                    "phone": wa_phone,
                    "message": "Simulazione apertura bozza WhatsApp in Chrome Back-Office.",
                }
            cmd = [sys.executable, str(wa_tool), "draft", "--phone", wa_phone, "--text", wa_text, "--show"]
            if dock_flag:
                cmd.append("--dock")
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=50,
                    creationflags=no_win,
                )
                out = (proc.stdout or "").strip()
                parsed_out = json.loads(out) if out.startswith("{") else {}
                if proc.returncode == 0 and parsed_out.get("ok"):
                    return {
                        "ok": True,
                        "mode": "whatsapp_draft",
                        "message": "Chat WhatsApp aperta in Chrome Back-Office con il messaggio pronto.",
                        "details": parsed_out,
                    }
                err_msg = parsed_out.get("action_required") or parsed_out.get("error") or (proc.stderr or "").strip()[:200] or "Impossibile aprire WhatsApp Web."
                return {"ok": False, "http_status": 200, "mode": "whatsapp_draft", "error": err_msg, "details": parsed_out}
            except Exception as exc:
                return {"ok": False, "http_status": 500, "mode": "whatsapp_draft", "error": str(exc)}

        cb_tool = tools_dir / "chrome_backoffice.py"
        if self.dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "mode": "chrome_backoffice",
                "url": raw_url,
                "message": "Simulazione apertura in Chrome Back-Office.",
            }
        try:
            cmd = [sys.executable, str(cb_tool), "show", "--foreground", "--url", raw_url]
            if dock_flag:
                cmd.append("--dock")
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                creationflags=no_win,
            )
            if proc.returncode != 0:
                cmd_start = [sys.executable, str(cb_tool), "start", "--visible", "--url", raw_url]
                if dock_flag:
                    cmd_start.append("--dock")
                proc = subprocess.run(
                    cmd_start,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=25,
                    creationflags=no_win,
                )
            if proc.returncode == 0:
                return {"ok": True, "mode": "chrome_backoffice", "url": raw_url, "message": "Aperto in Chrome Back-Office."}
            return {"ok": False, "http_status": 200, "mode": "chrome_backoffice", "error": (proc.stderr or proc.stdout or "Impossibile aprire Chrome Back-Office.")[:200]}
        except Exception as exc:
            return {"ok": False, "http_status": 500, "mode": "chrome_backoffice", "error": str(exc)}

    def _scheduled_count(self) -> int:
        """Conteggio rapido (<5ms, solo JSON) di promemoria/incarichi programmati aperti."""
        count = 0
        try:
            todo_path = self.user_root / "data" / "todo_backlog.json"
            if todo_path.is_file():
                raw = json.loads(todo_path.read_text(encoding="utf-8", errors="replace"))
                items = raw.get("items") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
                finished_states = {"ready", "notified", "expired_notice", "cancelled", "done"}
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    if str(it.get("status") or "open").lower() != "open":
                        continue
                    exec_state = str(it.get("execution_state") or "").strip().lower()
                    if exec_state in finished_states:
                        continue
                    act_mode = str(it.get("action_mode") or "none").strip().lower()
                    trig = str(it.get("trigger_at") or "").strip()
                    if act_mode != "none" or trig:
                        count += 1
        except Exception:
            pass
        return count

    def _build_scheduled_state(self) -> Dict[str, Any]:
        cfg = rule_engine.load_watcher_rules(self.rules_path)
        pro_cfg = cfg.get("proactive") or {}
        time_slots = pro_cfg.get("time_slots") or {"morning": "08:30", "afternoon": "14:30", "evening": "18:30"}
        items_out: List[Dict[str, Any]] = []
        try:
            self._ensure_tools_path()
            import memory_manager  # type: ignore
            import todo_manager  # type: ignore

            provider = todo_manager.get_provider(user_root=self.user_root)
            raw_items = provider.list_scheduled(include_done=False) if hasattr(provider, "list_scheduled") else []
            for it in raw_items:
                if not isinstance(it, dict):
                    continue
                raw_files = it.get("files") if isinstance(it.get("files"), list) else []
                items_out.append({
                    "id": str(it.get("id") or ""),
                    "title": str(it.get("title") or ""),
                    "trigger_at": str(it.get("trigger_at") or ""),
                    "due": str(it.get("due") or ""),
                    "action_mode": str(it.get("action_mode") or "none"),
                    "expected_output": str(it.get("expected_output") or ""),
                    "execution_state": str(it.get("execution_state") or ""),
                    "recurrence": it.get("recurrence"),
                    "entity": str(it.get("entity") or ""),
                    "notes": str(it.get("notes") or ""),
                    "file_links": self._resolve_viewable_file_links(raw_files, memory_manager),
                    "deliverable": it.get("deliverable"),
                })
        except Exception as exc:
            logger.warning("Errore caricamento _build_scheduled_state: %s", exc)
        return {
            "ok": True,
            "items": items_out,
            "count": len(items_out),
            "time_slots": time_slots,
        }

    def _memory_summary_counts(self) -> Dict[str, int]:
        """Conteggio ultra-rapido (<5ms, solo JSON) per il badge della topbar (solo attivi non scaduti)."""
        open_loops = 0
        open_todos = 0
        overdue_recent = 0
        stale_overdue = 0
        knowledge_count = 0
        today_date = datetime.date.today()
        try:
            todo_path = self.user_root / "data" / "todo_backlog.json"
            if todo_path.is_file():
                raw = json.loads(todo_path.read_text(encoding="utf-8", errors="replace"))
                items = raw.get("items") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    if str(it.get("status") or "open").lower() != "open":
                        continue
                    _due_d, _days_ov, is_ov, is_stale_ov = _classify_todo_due(it, today_date=today_date)
                    if is_stale_ov:
                        stale_overdue += 1
                    elif is_ov:
                        overdue_recent += 1
                    elif str(it.get("origin") or "").lower() == "auto_chat_loop":
                        open_loops += 1
                    else:
                        open_todos += 1
        except Exception:
            pass
        try:
            k_path = self.user_root / "memory" / "knowledge.json"
            if k_path.is_file():
                raw_k = json.loads(k_path.read_text(encoding="utf-8", errors="replace"))
                k_items = raw_k.get("items") if isinstance(raw_k, dict) else []
                for it in k_items:
                    if isinstance(it, dict) and str(it.get("status") or "active") == "active" and not it.get("superseded_by"):
                        knowledge_count += 1
        except Exception:
            pass
        active_open_total = open_loops + open_todos
        overdue_total = overdue_recent + stale_overdue
        return {
            "open_loops": open_loops,
            "open_todos": open_todos,
            "open_total": active_open_total,
            "active_open_total": active_open_total,
            "overdue_recent_count": overdue_recent,
            "stale_overdue_count": stale_overdue,
            "overdue_total": overdue_total,
            "open_all_total": active_open_total + overdue_total,
            "knowledge_count": knowledge_count,
        }

    def _resolve_viewable_file_links(self, raw_files: List[Any], memory_manager_mod: Any) -> List[Dict[str, str]]:
        """Risolve solo allegati/documenti reali esistenti su disco e apribili nella Suite :3016."""
        viewable_exts = {".docx", ".xlsx", ".csv", ".pdf", ".xml", ".p7m", ".sqlite", ".db", ".eml", ".ics", ".vcf"}
        roots: List[Path] = [self.user_root]
        try:
            import workspace_paths  # type: ignore

            wdir = workspace_paths.get_work_dir(user_root=self.user_root)
            if wdir is not None and wdir.is_dir():
                roots.append(wdir)
        except Exception:
            pass
        engine_root = Path(__file__).resolve().parent.parent.parent
        roots.append(engine_root)

        links: List[Dict[str, str]] = []
        seen_urls: set[str] = set()
        for raw in raw_files:
            s = str(raw or "").strip()
            if not s or not memory_manager_mod.is_user_facing_file(s):
                continue
            cand = Path(s)
            resolved: Optional[Path] = None
            if cand.is_absolute() and cand.is_file():
                resolved = cand
            else:
                rel = s.replace("\\", "/").lstrip("./")
                for base in roots:
                    p = base / rel
                    if p.is_file():
                        resolved = p
                        break
            if resolved is None:
                continue
            low_name = resolved.name.lower()
            if resolved.suffix.lower() not in viewable_exts and not low_name.endswith(".xml.p7m"):
                continue
            url = live_bridge._build_archive_file_url(str(resolved), self.archive_base_url)
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            links.append({"label": resolved.name, "url": url})
            if len(links) >= 3:
                break
        return links

    def _build_memory_state(self) -> Dict[str, Any]:
        """Stato completo della vista Zero-Tech 'Memoria & Pratiche Aperte'."""
        self._ensure_tools_path()
        import auto_procedure_manager  # type: ignore
        import memory_manager  # type: ignore
        import todo_manager  # type: ignore

        import datetime as _dt

        timeline = memory_manager.load_timeline(self.user_root)

        def _clean_ep(ep: Dict[str, Any]) -> Dict[str, Any]:
            raw_files = ep.get("files") if isinstance(ep.get("files"), list) else []
            file_links = self._resolve_viewable_file_links(raw_files, memory_manager)
            display_files = [
                Path(str(f)).name
                for f in raw_files
                if memory_manager.is_user_facing_file(str(f))
            ]
            out_ep = dict(ep)
            out_ep["title"] = memory_manager.derive_episode_title(ep)
            out_ep["display_summary"] = memory_manager.humanize_episode_summary(str(ep.get("summary") or ""))
            out_ep["display_files"] = display_files
            out_ep["file_links"] = file_links
            out_ep["files"] = [str(f) for f in raw_files if memory_manager.is_user_facing_file(str(f))]
            return out_ep

        daily_raw = sorted(
            [d for d in (timeline.get("daily") or []) if isinstance(d, dict)],
            key=lambda x: (str(x.get("date") or ""), str(x.get("ts") or "")),
            reverse=True,
        )
        daily: List[Dict[str, Any]] = []
        distilled_conv_ids: set[str] = {
            str(cid).strip()
            for cid in ((timeline.get("meta") or {}).get("dismissed_today_convs") or [])
            if str(cid).strip()
        }
        for d in daily_raw:
            if isinstance(d.get("episodes"), list):
                cleaned_eps = [_clean_ep(ep) for ep in d["episodes"] if isinstance(ep, dict)]
                for ce in cleaned_eps:
                    cid_e = str(ce.get("conv_id") or "").strip()
                    if cid_e:
                        distilled_conv_ids.add(cid_e)
                daily.append({
                    **d,
                    "episodes": cleaned_eps,
                })
            else:
                ce = _clean_ep(d)
                cid_e = str(ce.get("conv_id") or "").strip()
                if cid_e:
                    distilled_conv_ids.add(cid_e)
                daily.append(ce)

        weekly = []
        for w in sorted(
            [w for w in (timeline.get("weekly") or []) if isinstance(w, dict)],
            key=lambda x: str(x.get("iso_week") or x.get("week") or ""),
            reverse=True,
        ):
            iw = str(w.get("iso_week") or w.get("week") or "").strip()
            weekly.append({**w, "iso_week": iw, "week": iw})

        monthly = sorted(
            [m for m in (timeline.get("monthly") or []) if isinstance(m, dict)],
            key=lambda x: str(x.get("month") or ""),
            reverse=True,
        )
        last_digest_at = (timeline.get("meta") or {}).get("last_digest_at")

        today: List[Dict[str, Any]] = []
        try:
            for t in memory_manager.scan_today_activity(user_root=self.user_root):
                if not isinstance(t, dict):
                    continue
                t_cid = str(t.get("conv_id") or "").strip()
                if t_cid and t_cid in distilled_conv_ids:
                    continue
                raw_prompt = str(t.get("prompt") or t.get("summary") or "").strip()
                disp_sum = memory_manager.humanize_episode_summary(raw_prompt)
                raw_title = str(t.get("title") or "").strip()
                if not raw_title and disp_sum:
                    first_c = re.split(r"[\n:.;!?]", disp_sum)[0].strip()
                    raw_title = (first_c[0].upper() + first_c[1:])[:72] if first_c else ""
                if not raw_title and not disp_sum:
                    continue
                t_files = t.get("files") if isinstance(t.get("files"), list) else []
                today.append({
                    "conv_id": t_cid,
                    "date": _dt.date.today().isoformat(),
                    "title": raw_title or "Attività di oggi",
                    "display_summary": disp_sum,
                    "summary": disp_sum,
                    "status": "IN_PROGRESS",
                    "updated_at": str(t.get("updated_at") or ""),
                    "entities": [],
                    "files": [str(f) for f in t_files if memory_manager.is_user_facing_file(str(f))],
                    "file_links": self._resolve_viewable_file_links(t_files, memory_manager),
                })
        except Exception:
            today = []

        knowledge_doc = memory_manager.load_knowledge(self.user_root)
        active_knowledge = [
            {
                "id": it.get("id") or "",
                "kind": it.get("kind") or "fact",
                "scope": it.get("scope") or "global",
                "entity": it.get("entity") or "",
                "key": it.get("key") or "",
                "value": memory_manager.humanize_episode_summary(str(it.get("value") or "")) or str(it.get("value") or ""),
                "source": it.get("source") or "inferred",
                "pinned": bool(it.get("pinned")),
                "confidence": it.get("confidence") or "",
                "occurrences": int(it.get("occurrences") or 1),
                "updated_at": it.get("updated_at") or it.get("created_at") or "",
            }
            for it in (knowledge_doc.get("items") or [])
            if isinstance(it, dict) and str(it.get("status") or "active") == "active" and not it.get("superseded_by")
        ]
        active_knowledge.sort(
            key=lambda x: (0 if (x.get("pinned") or x.get("source") == "explicit") else 1, str(x.get("updated_at") or "")),
            reverse=False,
        )
        # Mantieni pinned/explicit prima, poi i piu' recenti in cima per ciascun gruppo
        explicit_k = sorted(
            [x for x in active_knowledge if x.get("pinned") or x.get("source") == "explicit"],
            key=lambda x: str(x.get("updated_at") or ""),
            reverse=True,
        )
        inferred_k = sorted(
            [x for x in active_knowledge if not (x.get("pinned") or x.get("source") == "explicit")],
            key=lambda x: str(x.get("updated_at") or ""),
            reverse=True,
        )
        knowledge_sorted = explicit_k + inferred_k

        open_loops: List[Dict[str, Any]] = []
        open_todos: List[Dict[str, Any]] = []
        stale_overdue_todos: List[Dict[str, Any]] = []
        completed_todos: List[Dict[str, Any]] = []
        active_open_loops_count = 0
        active_open_todos_count = 0
        overdue_recent_count = 0
        today_date = _dt.date.today()
        try:
            provider = todo_manager.get_provider(user_root=self.user_root)
            for it in provider.list_items(status_filter="open"):
                if not isinstance(it, dict):
                    continue
                due_display, days_overdue, is_overdue, is_stale_overdue = _classify_todo_due(it, today_date=today_date)
                clean_notes = re.sub(
                    r"(?:\s*[·•—–|-]\s*)?Totale\s*(?:€|EUR)?\s*0[.,]00\b",
                    "",
                    str(it.get("notes") or ""),
                    flags=re.IGNORECASE,
                ).strip(" ·•—–|-")
                row = {
                    "id": it.get("id") or "",
                    "title": it.get("title") or "",
                    "notes": clean_notes,
                    "due_date": due_display,
                    "days_overdue": days_overdue,
                    "is_overdue": is_overdue,
                    "is_stale_overdue": is_stale_overdue,
                    "priority": it.get("priority") or "media",
                    "origin": it.get("origin") or "user_explicit",
                    "sync_to_keep": bool(it.get("sync_to_keep", True)),
                    "entity": it.get("entity") or "",
                    "file_links": self._resolve_viewable_file_links(
                        it.get("files") if isinstance(it.get("files"), list) else [],
                        memory_manager,
                    ),
                    "files": [
                        Path(str(f)).name
                        for f in (it.get("files") if isinstance(it.get("files"), list) else [])
                        if memory_manager.is_user_facing_file(str(f))
                    ],
                    "created_at": it.get("created_at") or "",
                }
                if is_stale_overdue:
                    stale_overdue_todos.append(row)
                else:
                    if is_overdue:
                        overdue_recent_count += 1
                    elif row["origin"] == "auto_chat_loop":
                        active_open_loops_count += 1
                    else:
                        active_open_todos_count += 1
                    if row["origin"] == "auto_chat_loop":
                        open_loops.append(row)
                    else:
                        open_todos.append(row)
            stale_overdue_todos.sort(key=lambda x: str(x.get("due_date") or ""), reverse=True)

            done_raw = [it for it in provider.list_items(status_filter="done") if isinstance(it, dict)]
            done_raw.sort(key=lambda x: str(x.get("done_at") or x.get("updated_at") or ""), reverse=True)
            for it in done_raw[:25]:
                completed_todos.append({
                    "id": str(it.get("id") or ""),
                    "title": str(it.get("title") or ""),
                    "notes": str(it.get("notes") or ""),
                    "due_date": str(it.get("due") or it.get("due_date") or ""),
                    "done_at": str(it.get("done_at") or it.get("updated_at") or ""),
                    "entity": str(it.get("entity") or ""),
                    "origin": str(it.get("origin") or "user_explicit"),
                })
        except Exception:
            pass

        auto_procs: List[Dict[str, Any]] = []
        tracking_count = 0
        try:
            ap_status = auto_procedure_manager.get_status(self.user_root)
            by_st = ap_status.get("by_status") if isinstance(ap_status.get("by_status"), dict) else {}
            tracking_count = int(by_st.get("tracking") or 0)
            ap_root = Path(str(ap_status.get("auto_procedures_dir") or (self.user_root / "procedure" / "auto")))
            for entry in (ap_status.get("auto_procedures") or []):
                if isinstance(entry, dict):
                    p_meta = entry
                    dir_name = str(entry.get("id") or "")
                else:
                    dir_name = str(entry or "").strip()
                    p_meta = {}
                    meta_file = ap_root / dir_name / "origin_meta.json"
                    if meta_file.is_file():
                        try:
                            loaded = json.loads(meta_file.read_text(encoding="utf-8", errors="replace"))
                            if isinstance(loaded, dict):
                                p_meta = loaded
                        except Exception:
                            p_meta = {}
                triggers = p_meta.get("triggers")
                if isinstance(triggers, list):
                    trig_txt = ", ".join(str(x) for x in triggers if str(x).strip())
                else:
                    trig_txt = str(triggers or "").strip()
                pretty_fallback = re.sub(r"^APROC-\d+-", "", dir_name, flags=re.IGNORECASE).replace("-", " ").strip().capitalize()
                auto_procs.append({
                    "id": str(p_meta.get("id") or dir_name),
                    "title": str(p_meta.get("title") or pretty_fallback or "Routine salvata"),
                    "triggers": trig_txt,
                    "created_at": str(p_meta.get("created_at") or ""),
                })
        except Exception:
            pass

        active_open_total = active_open_loops_count + active_open_todos_count
        stale_overdue_count = len(stale_overdue_todos)
        return {
            "ok": True,
            "last_digest_at": last_digest_at,
            "today": today,
            "daily": daily,
            "weekly": weekly,
            "monthly": monthly,
            "open_loops": open_loops,
            "open_todos": open_todos,
            "stale_overdue_todos": stale_overdue_todos,
            "completed_todos": completed_todos,
            "knowledge": knowledge_sorted,
            "auto_procedures": auto_procs,
            "tracking_count": tracking_count,
            "counts": {
                "open_loops": active_open_loops_count,
                "open_todos": active_open_todos_count,
                "open_total": active_open_total,
                "active_open_total": active_open_total,
                "visible_open_total": len(open_loops) + len(open_todos),
                "overdue_recent_count": overdue_recent_count,
                "stale_overdue_count": stale_overdue_count,
                "overdue_total": overdue_recent_count + stale_overdue_count,
                "completed_count": len(completed_todos),
                "knowledge_count": len(knowledge_sorted),
                "daily": len(daily),
                "today": len(today),
                "auto_procedures": len(auto_procs),
            },
        }

    def _default_resume_memory_chat(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Apre una nuova chat pulita nel progetto Back-Office principale pre-caricata col contesto della pratica."""
        self._ensure_tools_path()
        import memory_manager  # type: ignore

        raw_title = str(data.get("title") or "Pratica Back-Office").strip()
        summary = str(data.get("summary") or "").strip()
        entity = str(data.get("entity") or "").strip()
        files = data.get("files") if isinstance(data.get("files"), list) else []
        mode_val = str(data.get("mode") or "standby").strip().lower()
        user_prompt = str(data.get("prompt") or "").strip()
        is_instruction = mode_val == "instruction" and bool(user_prompt)
        focus_flag = False if is_instruction else bool(data.get("focus", False))

        cfg = rule_engine.load_watcher_rules(self.rules_path)
        w_cfg = cfg.get("wakeup") if isinstance(cfg.get("wakeup"), dict) else {}
        target_pid = ""
        target_pname = "Back-Office"
        if is_instruction:
            target_pid, target_pname = wakeup_adapter.resolve_watcher_notification_project()
        if not target_pid:
            target_pid = str(w_cfg.get("project") or "").strip()
            if not target_pid:
                try:
                    discovered = memory_manager.discover_backoffice_project_ids(user_root=self.user_root)
                    if discovered:
                        target_pid = discovered[0]
                except Exception:
                    target_pid = ""
            if is_instruction:
                target_pname = "Back-Office"

        conv_title = (f"Comando · {raw_title}" if is_instruction else f"Ripresa · {raw_title}")[:90]
        lines = [
            (
                f"Contesto pratica/memoria per comando rapido: **{raw_title}**."
                if is_instruction
                else f"L'utente ha scelto di riprendere questa pratica in una nuova chat pulita: **{raw_title}**."
            ),
        ]
        if entity:
            lines.append(f"- Controparte / Entità: {entity}")
        if summary:
            lines.append(f"- Contesto recente: {summary}")
        clean_files = [str(f).strip() for f in files if str(f).strip()]
        if clean_files:
            lines.append("- Documenti collegati: " + ", ".join(clean_files[:6]))
        lines.append("")
        if is_instruction:
            lines.append(
                "COMANDO RAPIDO DALL'UTENTE (esecuzione diretta in background dal Centro Back-Office):\n"
                f"{user_prompt}\n\n"
                "Istruzioni: esegui subito questa richiesta usando il contesto sopra (richiama silenziosamente la memoria operativa solo se serve). "
                "Non inviare email né eseguire modifiche irreversibili senza istruzione esplicita."
            )
        else:
            lines.append(
                "Istruzioni: acquisisci subito questo contesto (richiama silenziosamente la memoria operativa se servono dettagli aggiuntivi), "
                "conferma all'utente in 2 righe chiare che sei allineato sulla pratica e chiedi come desidera procedere. "
                "Non inviare email né eseguire modifiche irreversibili senza conferma esplicita."
            )
        prompt = "\n".join(lines)

        if self.dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "title": conv_title,
                "project_id": target_pid,
                "project_name": target_pname if is_instruction else "Back-Office",
                "message": (
                    "Simulazione comando rapido completata."
                    if is_instruction
                    else "Simulazione apertura nuova chat completata."
                ),
            }

        req_model = str(data.get("model") or "").strip()
        resolved_model = (
            req_model
            or str(w_cfg.get("interactive_model") or "").strip()
            or str(w_cfg.get("model") or "gemini-4-neon-low").strip()
        )
        res = wakeup_adapter.create_antigravity_conversation(
            prompt=prompt,
            title=conv_title,
            model=resolved_model,
            tags=["memory_command"] if is_instruction else ["memory_resume"],
            project_id=target_pid,
            project=target_pid,
        )
        if res.get("ok"):
            if focus_flag:
                try:
                    win_notify.launch_or_focus_antigravity()
                except Exception:
                    pass
            else:
                try:
                    win_notify.ensure_antigravity_running_background()
                except Exception:
                    pass
        if res.get("ok"):
            res.setdefault(
                "message",
                "Comando inviato all'agente in background."
                if is_instruction
                else "Nuova chat pronta in Antigravity.",
            )
        else:
            res.setdefault("message", res.get("error") or "Impossibile aprire una nuova chat in Antigravity.")
        return res

    def _default_scheduled_command(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Invia un comando rapido in background all'agente su un promemoria o incarico in programma."""
        self._ensure_tools_path()
        import todo_manager  # type: ignore

        item_id = str(data.get("id") or "").strip()
        mode_val = str(data.get("mode") or "instruction").strip().lower()
        user_prompt = str(data.get("prompt") or "").strip()
        if mode_val == "instruction" and not user_prompt:
            return {
                "ok": False,
                "http_status": 400,
                "error": "comando_vuoto",
                "message": "Scrivi un comando prima di inviare.",
            }

        item: Optional[Dict[str, Any]] = None
        if item_id:
            try:
                provider = todo_manager.get_provider(user_root=self.user_root)
                candidates: List[Dict[str, Any]] = []
                if hasattr(provider, "list_scheduled"):
                    candidates.extend(provider.list_scheduled(include_done=False) or [])
                if not any(str(x.get("id") or "") == item_id for x in candidates) and hasattr(provider, "list_items"):
                    candidates.extend(provider.list_items(include_done=True) or [])
                item = next((x for x in candidates if str(x.get("id") or "") == item_id), None)
            except Exception as exc:
                logger.debug("Lookup todo_manager fallito per %s: %s", item_id, exc)

        title_val = str((item or {}).get("title") or data.get("title") or "Attività in programma").strip()
        trigger_val = str(
            (item or {}).get("trigger_at")
            or (item or {}).get("due")
            or data.get("trigger_at")
            or ""
        ).strip()
        action_mode_val = str((item or {}).get("action_mode") or data.get("action_mode") or "").strip()
        recurrence_val = str((item or {}).get("recurrence") or "").strip()
        entity_val = str((item or {}).get("entity") or "").strip()
        notes_val = str((item or {}).get("notes") or data.get("notes") or "").strip()
        action_prompt_val = str((item or {}).get("action_prompt") or "").strip()
        raw_files = (item or {}).get("files") if isinstance((item or {}).get("files"), list) else []
        clean_files = [str(f).strip() for f in raw_files if str(f).strip()]

        conv_title = f"Comando · {title_val}"[:90]
        ctx_lines: List[str] = [
            "Contesto attività in programma:",
            f"- Titolo: {title_val}",
        ]
        if item_id:
            ctx_lines.append(f"- Task ID (todo_manager): {item_id}")
        if trigger_val:
            ctx_lines.append(f"- Orario pianificato: {trigger_val}")
        if action_mode_val:
            ctx_lines.append(f"- Modalità: {action_mode_val}")
        if recurrence_val:
            ctx_lines.append(f"- Ricorrenza: {recurrence_val}")
        if entity_val:
            ctx_lines.append(f"- Entità: {entity_val}")
        if notes_val:
            ctx_lines.append(f"- Note: {notes_val[:1200]}")
        if action_prompt_val and action_prompt_val != notes_val:
            ctx_lines.append(f"- Istruzione pianificata: {action_prompt_val[:1200]}")
        if clean_files:
            ctx_lines.append("- File collegati: " + ", ".join(clean_files[:6]))
        if item_id:
            ctx_lines.append(
                "- Gestione promemoria/incarichi: per posticipare, ripetere, aggiornare o chiudere "
                "usa tools/todo_manager.py (snooze/update/add/done) indicando questo task_id."
            )

        ctx_lines.append("")
        if mode_val == "instruction" and user_prompt:
            ctx_lines.append(
                "COMANDO RAPIDO DALL'UTENTE (esecuzione diretta in background dal Centro Back-Office):\n"
                f"{user_prompt}\n\n"
                "Istruzioni: esegui subito questa richiesta in autonomia usando il contesto sopra. "
                "Rispetta sempre Safe Drafts (non inviare email/messaggi esterni senza istruzione esplicita) "
                "e non aprire finestre pop-up."
            )
        else:
            ctx_lines.append(
                "Conferma brevemente di aver acquisito il contesto di questa attività e resta in attesa "
                "di istruzioni dall'utente."
            )

        full_prompt = "\n".join(ctx_lines).strip()
        cfg = rule_engine.load_watcher_rules(self.rules_path)
        w_cfg = cfg.get("wakeup") if isinstance(cfg.get("wakeup"), dict) else {}
        engine_root = Path(__file__).resolve().parents[2]
        target_pid, target_pname = wakeup_adapter.resolve_watcher_notification_project()
        if not target_pid:
            target_pid, target_pname = wakeup_adapter.resolve_primary_backoffice_project(
                user_root=self.user_root,
                engine_root=engine_root,
                preferred_project=str(w_cfg.get("project") or ""),
            )
        resolved_model = (
            str(data.get("model") or "").strip()
            or str(w_cfg.get("interactive_model") or "").strip()
            or str(w_cfg.get("model") or "gemini-4-neon-low").strip()
        )

        if self.dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "title": conv_title,
                "project_id": target_pid,
                "project_name": target_pname or "Back-Office",
                "message": "Simulazione comando inviato all'agente.",
            }

        res = wakeup_adapter.create_antigravity_conversation(
            prompt=full_prompt,
            title=conv_title,
            model=resolved_model,
            tags=["watcher", "scheduled_command"],
            project_id=target_pid,
            project=target_pid or str(w_cfg.get("project") or ""),
            cwd=str(engine_root),
            add_dirs=[str(self.user_root)],
        )
        if res.get("ok"):
            try:
                win_notify.ensure_antigravity_running_background()
            except Exception:
                pass
            res.setdefault("title", conv_title)
            res.setdefault("project_name", target_pname or "Back-Office")
            res.setdefault("message", "Comando inviato all'agente in background.")
        else:
            res.setdefault("message", res.get("error") or "Impossibile inviare il comando all'agente.")
        return res

    def _find_event_by_id(self, event_id: Optional[int]) -> Optional[Dict[str, Any]]:
        if not event_id:
            return None
        evs = self.store.recent_events(unread_only=False, limit=150)
        return next((item for item in evs if int(item.get("id") or 0) == int(event_id)), None)

    def _ensure_event_eml_cached(self, ev: Dict[str, Any]) -> Optional[Path]:
        """Restituisce il file .eml locale dell'evento; se IMAP, lo scarica on-demand senza marcare \\Seen."""
        payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        sig = payload.get("signal") if isinstance(payload.get("signal"), dict) else {}
        src_raw = str(sig.get("source_path") or "").strip()
        if src_raw:
            p_src = Path(src_raw)
            if p_src.is_file():
                return p_src

        cached_raw = str(payload.get("cached_eml_path") or "").strip()
        if cached_raw:
            p_cached = Path(cached_raw)
            if p_cached.is_file():
                return p_cached

        ev_id = int(ev.get("id") or 0)
        uid = str(ev.get("uid") or sig.get("uid") or "").strip()
        if not uid:
            return None
        safe_uid = re.sub(r"[^A-Za-z0-9._-]+", "_", uid)
        cache_dir = self.user_root / "runtime" / "email_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        eml_path = cache_dir / f"ev_{ev_id}_uid_{safe_uid}.eml"
        if eml_path.is_file() and eml_path.stat().st_size > 0:
            return eml_path
        if self.dry_run:
            return None

        engine_root = str(Path(__file__).resolve().parent.parent.parent)
        if engine_root not in sys.path:
            sys.path.insert(0, engine_root)
        try:
            import email_tool  # type: ignore

            cfg = rule_engine.load_watcher_rules(self.rules_path)
            folder = str((cfg.get("email") or {}).get("folder") or "INBOX")
            acc_name = str(ev.get("account") or sig.get("account") or "").strip() or None
            _resolved_uid, raw_bytes, _meta = email_tool.fetch_raw_email(
                account_name=acc_name,
                msg_id=uid,
                folder=folder,
                mark_seen=False,
            )
            if not raw_bytes:
                return None
            eml_path.write_bytes(raw_bytes)
            if ev_id:
                try:
                    self.store.update_event_payload(ev_id, {"cached_eml_path": str(eml_path)})
                except Exception:
                    pass
            return eml_path
        except Exception:
            return None

    def _is_archive_server_reachable(self, timeout: float = 0.25) -> bool:
        """Verifica rapidamente se il server anteprima documenti (es. :3016) è raggiungibile."""
        raw = str(self.archive_base_url or "").strip()
        if not raw:
            return False
        try:
            parsed = urllib.parse.urlsplit(raw)
            host = parsed.hostname or "127.0.0.1"
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            with socket.create_connection((host, int(port)), timeout=timeout):
                return True
        except Exception:
            return False

    @staticmethod
    def _render_eml_preview_html(
        eml_path: Path,
        *,
        native_open_api: str = "",
        native_open_id: Optional[int] = None,
        archive_url: str = "",
    ) -> bytes:
        """Renderizza un file .eml come pagina HTML autonoma e sicura (iframe sandboxed)."""
        try:
            msg = email.message_from_bytes(eml_path.read_bytes(), policy=email.policy.default)
        except Exception:
            msg = None

        subj = str(msg.get("Subject") or "(Senza oggetto)") if msg is not None else "(Senza oggetto)"
        frm = str(msg.get("From") or "") if msg is not None else ""
        to_v = str(msg.get("To") or "") if msg is not None else ""
        date_v = str(msg.get("Date") or "") if msg is not None else ""

        html_body = ""
        plain_body = ""
        attachments: List[str] = []
        if msg is not None:
            if msg.is_multipart():
                for part in msg.walk():
                    if part.is_multipart():
                        continue
                    disp = str(part.get_content_disposition() or "").lower()
                    ctype = str(part.get_content_type() or "").lower()
                    fname = part.get_filename()
                    if disp == "attachment" or fname:
                        attachments.append(str(fname or "allegato"))
                        continue
                    if ctype == "text/html" and not html_body:
                        try:
                            html_body = str(part.get_content())
                        except Exception:
                            raw_p = part.get_payload(decode=True) or b""
                            html_body = raw_p.decode("utf-8", errors="replace")
                    elif ctype == "text/plain" and not plain_body:
                        try:
                            plain_body = str(part.get_content())
                        except Exception:
                            raw_p = part.get_payload(decode=True) or b""
                            plain_body = raw_p.decode("utf-8", errors="replace")
            else:
                ctype = str(msg.get_content_type() or "").lower()
                try:
                    content = str(msg.get_content())
                except Exception:
                    raw_p = msg.get_payload(decode=True) or b""
                    content = raw_p.decode("utf-8", errors="replace")
                if ctype == "text/html":
                    html_body = content
                else:
                    plain_body = content

        e_subj = _html_mod.escape(subj)
        e_frm = _html_mod.escape(frm)
        e_to = _html_mod.escape(to_v)
        e_date = _html_mod.escape(date_v)
        att_html = ""
        if attachments:
            att_list = ", ".join(_html_mod.escape(a) for a in attachments[:10])
            att_html = f"<div class='meta-row'><strong>Allegati:</strong> {att_list}</div>"

        native_btn = ""
        if native_open_api and native_open_id:
            rel_api = native_open_api.lstrip("/")
            native_btn = (
                f"<button type='button' class='btn' onclick='openNative({int(native_open_id)})'>"
                f"Apri nel client di posta</button>"
                f"<script>async function openNative(id){{"
                f"try{{const r=await fetch('/{rel_api}',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{id}})}});"
                f"const j=await r.json();if(!j.ok)alert(j.message||'Impossibile aprire il client di posta.');}}"
                f"catch(e){{alert('Connessione non disponibile.');}}}}</script>"
            )

        if html_body:
            e_srcdoc = _html_mod.escape(html_body, quote=True)
            body_html = (
                f"<iframe class='mail-frame' sandbox='' referrerpolicy='no-referrer' "
                f"srcdoc=\"{e_srcdoc}\" title='Contenuto email'></iframe>"
            )
        else:
            body_html = f"<pre class='mail-plain'>{_html_mod.escape(plain_body or '(Nessun contenuto testuale)')}</pre>"

        page = (
            "<!doctype html><html lang='it'><head><meta charset='utf-8'>"
            f"<title>{e_subj}</title>"
            "<style>"
            ":root{color-scheme:light dark;}"
            "body{margin:0;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:#f5f5f7;color:#1d1d1f;display:flex;flex-direction:column;height:100vh;}"
            ".hdr{padding:14px 18px;background:#ffffff;border-bottom:1px solid rgba(0,0,0,0.12);}"
            ".hdr-top{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;}"
            "h1{margin:0 0 8px 0;font-size:1.08rem;line-height:1.35;}"
            ".meta-row{font-size:0.84rem;color:#48484a;margin:2px 0;word-break:break-word;}"
            ".btn{padding:6px 12px;border-radius:8px;border:1px solid rgba(0,0,0,0.18);background:#f5f5f7;color:#1d1d1f;cursor:pointer;font-size:0.82rem;font-weight:500;}"
            ".btn:hover{background:#e8e8ed;}"
            ".mail-frame{flex:1;width:100%;border:0;background:#ffffff;}"
            ".mail-plain{flex:1;margin:0;padding:18px;white-space:pre-wrap;word-break:break-word;font-family:inherit;font-size:0.92rem;line-height:1.5;overflow:auto;background:#ffffff;}"
            "@media (prefers-color-scheme: dark){body{background:#1c1c1e;color:#f5f5f7;}.hdr{background:#2c2c2e;border-color:rgba(255,255,255,0.14);}.meta-row{color:#c7c7cc;}.btn{background:#3a3a3c;color:#f5f5f7;border-color:rgba(255,255,255,0.2);}.mail-plain{background:#1c1c1e;color:#f5f5f7;}}"
            "</style></head><body>"
            "<div class='hdr'><div class='hdr-top'>"
            f"<div><h1>{e_subj}</h1>"
            f"<div class='meta-row'><strong>Da:</strong> {e_frm}</div>"
            f"<div class='meta-row'><strong>A:</strong> {e_to}</div>"
            f"<div class='meta-row'><strong>Data:</strong> {e_date}</div>"
            f"{att_html}</div>"
            f"<div>{native_btn}</div>"
            "</div></div>"
            f"{body_html}"
            "</body></html>"
        )
        return page.encode("utf-8")

    def _ensure_mailing_list_eml_cached(self, list_id: int) -> Optional[Path]:
        """Recupera e mette in cache l'ultima email .eml di una mailing list senza marcare \\Seen."""
        if not list_id or int(list_id) <= 0:
            return None
        try:
            self._ensure_tools_path()
            import mailing_list_manager as _mlm  # type: ignore
            import workspace_paths as _wp  # type: ignore

            ml_store = _mlm.MailingListStore(_wp.get_mailing_lists_db(user_root=self.user_root))
            item = ml_store.get_by_id(int(list_id))
        except Exception:
            return None
        if not item:
            return None

        uid = str(item.get("last_uid") or "").strip()
        if not uid:
            return None
        acc_name = str(item.get("account") or "").strip() or None
        safe_uid = re.sub(r"[^A-Za-z0-9._-]+", "_", uid)
        cache_dir = self.user_root / "runtime" / "email_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        eml_path = cache_dir / f"ml_{int(list_id)}_uid_{safe_uid}.eml"
        if eml_path.is_file() and eml_path.stat().st_size > 0:
            return eml_path
        if self.dry_run:
            return None

        engine_root = str(Path(__file__).resolve().parent.parent.parent)
        if engine_root not in sys.path:
            sys.path.insert(0, engine_root)
        try:
            import email_tool  # type: ignore

            cfg = rule_engine.load_watcher_rules(self.rules_path)
            folder = str((cfg.get("email") or {}).get("folder") or "INBOX")
            _resolved_uid, raw_bytes, _meta = email_tool.fetch_raw_email(
                account_name=acc_name,
                msg_id=uid,
                folder=folder,
                mark_seen=False,
            )
            if not raw_bytes:
                return None
            eml_path.write_bytes(raw_bytes)
            return eml_path
        except Exception:
            return None

    def _extract_event_attachment(self, ev: Dict[str, Any], att_idx: int = 0) -> Optional[Tuple[Path, str, str]]:
        """Estrae e mette in cache l'allegato `att_idx` di un'email senza marcare \\Seen."""
        eml_path = self._ensure_event_eml_cached(ev)
        if eml_path is None or not eml_path.is_file():
            return None
        try:
            msg = email.message_from_bytes(eml_path.read_bytes(), policy=email.policy.default)
        except Exception:
            return None

        att_parts = []
        for part in msg.walk():
            if part.is_multipart():
                continue
            fname = part.get_filename()
            if not fname:
                continue
            att_parts.append((part, str(fname).strip()))

        if att_idx < 0 or att_idx >= len(att_parts):
            return None
        part, orig_name = att_parts[att_idx]
        data_bytes = part.get_payload(decode=True)
        if data_bytes is None:
            return None

        ev_id = int(ev.get("id") or 0)
        safe_fn = re.sub(r"[^A-Za-z0-9._ -]+", "_", orig_name).strip() or f"allegato_{att_idx + 1}.bin"
        cache_dir = self.user_root / "runtime" / "email_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        att_path = cache_dir / f"ev_{ev_id}_att_{att_idx}_{safe_fn}"
        if not att_path.is_file() or att_path.stat().st_size != len(data_bytes):
            att_path.write_bytes(data_bytes)
        ctype = str(part.get_content_type() or "").strip()
        if not ctype or ctype == "application/octet-stream":
            guessed, _ = mimetypes.guess_type(orig_name)
            ctype = guessed or "application/octet-stream"
        return att_path, orig_name, ctype

    def _resolve_quote_pdf(self, event_id: Optional[int]) -> Optional[Path]:
        if not event_id:
            return None
        evs = self.store.recent_events(unread_only=False, limit=100)
        ev = next((item for item in evs if int(item.get("id") or 0) == int(event_id)), None)
        if not ev:
            return None
        quote = live_bridge.lookup_linked_quote(ev, self.user_root / "data" / "preventivi.sqlite")
        if not quote or not quote.get("pdf_path"):
            return None
        pdf_path = Path(str(quote["pdf_path"]))
        return pdf_path if pdf_path.is_file() else None

    def start(self) -> str:
        parent = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                return

            def _send_cors(self) -> None:
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, Cache-Control")

            def _send_json(self, code: int, payload: Dict[str, Any]) -> None:
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self._send_cors()
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _read_json_body(self) -> Dict[str, Any]:
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0:
                    return {}
                raw = self.rfile.read(length).decode("utf-8", errors="replace")
                return json.loads(raw) if raw.strip() else {}

            def do_OPTIONS(self) -> None:  # noqa: N802
                self.send_response(204)
                self._send_cors()
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                path = _normalize_path(self.path)
                if path in ("/", "/index.html"):
                    body = _HTML_PAGE.encode("utf-8")
                    self.send_response(200)
                    self._send_cors()
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if path == "/api/state":
                    self._send_json(200, parent._build_state())
                    return
                if path == "/api/memory":
                    self._send_json(200, parent._build_memory_state())
                    return
                if path == "/api/scheduled":
                    self._send_json(200, parent._build_scheduled_state())
                    return
                if path == "/api/mailing-lists/state":
                    parent._ensure_tools_path()
                    import mailing_list_manager as _mlm  # type: ignore
                    import workspace_paths as _wp  # type: ignore

                    cfg_ml = _mlm.load_config(parent.user_root)
                    ml_store = _mlm.MailingListStore(_wp.get_mailing_lists_db(user_root=parent.user_root))
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "config": cfg_ml,
                            "stats": ml_store.get_stats(),
                            "pending": ml_store.get_pending_for_digest(limit=80),
                            "persistent": ml_store.get_persistent_lists(limit=80),
                        },
                    )
                    return
                if path == "/api/mailing-lists/email-open":
                    qs = urllib.parse.parse_qs(parsed.query)
                    raw_id = (qs.get("id") or [""])[0]
                    if not raw_id.isdigit() or int(raw_id) <= 0:
                        self._send_json(400, {"ok": False, "error": "list_id_mancante"})
                        return
                    list_id = int(raw_id)
                    eml_path = parent._ensure_mailing_list_eml_cached(list_id)
                    if eml_path is None:
                        accept_hdr = str(self.headers.get("Accept") or "").lower()
                        if "text/html" in accept_hdr:
                            err_html = (
                                "<!doctype html><html lang='it'><head><meta charset='utf-8'>"
                                "<title>Email non disponibile</title>"
                                "<style>body{font-family:system-ui,-apple-system,sans-serif;padding:32px;max-width:560px;margin:0 auto;color:#1d1d1f;line-height:1.5;}"
                                ".box{border:1px solid #d2d2d7;border-radius:12px;padding:20px;background:#f5f5f7;}</style></head>"
                                "<body><div class='box'><h2 style='margin-top:0;'>Impossibile aprire l'email</h2>"
                                "<p>Il messaggio originale di questa newsletter non è stato trovato nella casella "
                                "(potrebbe essere stato spostato o eliminato).</p></div></body></html>"
                            ).encode("utf-8")
                            self.send_response(404)
                            self._send_cors()
                            self.send_header("Content-Type", "text/html; charset=utf-8")
                            self.send_header("Cache-Control", "no-store")
                            self.send_header("Content-Length", str(len(err_html)))
                            self.end_headers()
                            self.wfile.write(err_html)
                            return
                        self._send_json(
                            404,
                            {
                                "ok": False,
                                "error": "email_non_disponibile",
                                "message": "Impossibile recuperare l'email originale di questa newsletter.",
                            },
                        )
                        return
                    inline_mode = (qs.get("inline") or ["0"])[0] == "1"
                    target_url = live_bridge._build_archive_file_url(str(eml_path), parent.archive_base_url)
                    if not inline_mode and target_url and parent._is_archive_server_reachable():
                        self.send_response(302)
                        self._send_cors()
                        self.send_header("Location", target_url)
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    preview_bytes = parent._render_eml_preview_html(
                        eml_path,
                        native_open_api="/api/mailing-lists/email-open-native",
                        native_open_id=list_id,
                        archive_url=target_url or "",
                    )
                    self.send_response(200)
                    self._send_cors()
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(preview_bytes)))
                    self.end_headers()
                    self.wfile.write(preview_bytes)
                    return
                if path == "/api/toast-snooze":
                    qs = urllib.parse.parse_qs(parsed.query)
                    raw_id = (qs.get("event") or qs.get("event_id") or qs.get("id") or [""])[0]
                    raw_min = (qs.get("minutes") or [""])[0]
                    if not raw_id.isdigit():
                        self._send_json(400, {"ok": False, "error": "event_id_mancante"})
                        return
                    ev_id = int(raw_id)
                    mins_val = int(raw_min) if raw_min.isdigit() else None
                    if parent.on_snooze_toast:
                        res = parent.on_snooze_toast(ev_id, mins_val)
                        if res.get("ok") and parent.on_badge_changed:
                            parent.on_badge_changed(int(res.get("unread_count", parent.store.unread_count())))
                        self._send_json(200 if res.get("ok") else 400, res)
                    else:
                        self._send_json(501, {"ok": False, "error": "no_handler"})
                    return
                if path == "/api/event-email-open":
                    qs = urllib.parse.parse_qs(parsed.query)
                    raw_id = (qs.get("id") or [""])[0]
                    ev_id = int(raw_id) if raw_id.isdigit() else None
                    ev = parent._find_event_by_id(ev_id)
                    eml_path = parent._ensure_event_eml_cached(ev) if ev else None
                    if eml_path is None:
                        self._send_json(404, {"ok": False, "error": "email_non_disponibile", "message": "Impossibile recuperare l'email originale."})
                        return
                    inline_mode = (qs.get("inline") or ["0"])[0] == "1"
                    target_url = live_bridge._build_archive_file_url(str(eml_path), parent.archive_base_url)
                    if not inline_mode and target_url and parent._is_archive_server_reachable():
                        self.send_response(302)
                        self._send_cors()
                        self.send_header("Location", target_url)
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    preview_bytes = parent._render_eml_preview_html(
                        eml_path,
                        native_open_api="/api/event-email-open-native",
                        native_open_id=ev_id,
                        archive_url=target_url or "",
                    )
                    self.send_response(200)
                    self._send_cors()
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(preview_bytes)))
                    self.end_headers()
                    self.wfile.write(preview_bytes)
                    return
                if path == "/api/event-attachment":
                    qs = urllib.parse.parse_qs(parsed.query)
                    raw_id = (qs.get("id") or [""])[0]
                    raw_idx = (qs.get("idx") or ["0"])[0]
                    ev_id = int(raw_id) if raw_id.isdigit() else None
                    att_idx = int(raw_idx) if raw_idx.isdigit() else 0
                    force_download = (qs.get("download") or ["0"])[0] == "1"
                    force_suite = (qs.get("suite") or ["0"])[0] == "1"
                    ev = parent._find_event_by_id(ev_id)
                    extracted = parent._extract_event_attachment(ev, att_idx) if ev else None
                    if extracted is None:
                        self._send_json(404, {"ok": False, "error": "allegato_non_trovato", "message": "Impossibile recuperare l'allegato richiesto."})
                        return
                    att_path, orig_name, ctype = extracted
                    suite_exts = {".docx", ".xlsx", ".csv", ".xml", ".p7m", ".eml", ".ics", ".vcf"}
                    if (force_suite or att_path.suffix.lower() in suite_exts or orig_name.lower().endswith(".xml.p7m")) and not force_download:
                        target_url = live_bridge._build_archive_file_url(str(att_path), parent.archive_base_url)
                        if target_url:
                            self.send_response(302)
                            self._send_cors()
                            self.send_header("Location", target_url)
                            self.send_header("Cache-Control", "no-store")
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return
                    raw_bytes = att_path.read_bytes()
                    safe_disp = re.sub(r'[^A-Za-z0-9._ -]+', '_', orig_name)
                    disp_mode = "attachment" if force_download else "inline"
                    self.send_response(200)
                    self._send_cors()
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Disposition", f'{disp_mode}; filename="{safe_disp}"')
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(raw_bytes)))
                    self.end_headers()
                    self.wfile.write(raw_bytes)
                    return
                if path == "/api/quote-pdf":
                    qs = urllib.parse.parse_qs(parsed.query)
                    raw_id = (qs.get("id") or [""])[0]
                    ev_id = int(raw_id) if raw_id.isdigit() else None
                    pdf_path = parent._resolve_quote_pdf(ev_id)
                    if pdf_path is None:
                        self._send_json(404, {"ok": False, "error": "pdf_not_found"})
                        return
                    pdf_bytes = pdf_path.read_bytes()
                    safe_name = re.sub(r'[^A-Za-z0-9._ -]+', '_', pdf_path.name)
                    self.send_response(200)
                    self._send_cors()
                    self.send_header("Content-Type", "application/pdf")
                    self.send_header("Content-Disposition", f'inline; filename="{safe_name}"')
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(pdf_bytes)))
                    self.end_headers()
                    self.wfile.write(pdf_bytes)
                    return
                self._send_json(404, {"ok": False, "error": "not_found"})

            def do_POST(self) -> None:
                path = _normalize_path(self.path)
                try:
                    data = self._read_json_body()
                    if path == "/api/poll":
                        res = parent.on_poll_now() if parent.on_poll_now else {"ok": True}
                        self._send_json(200, {"ok": True, "poll": res, **parent._build_state()})
                        return
                    if path == "/api/agy-login":
                        try:
                            from tools import agy_login_gate as _alg

                            lres = _alg.launch_login_flow()
                        except Exception as exc:
                            lres = {"ok": False, "error": str(exc)[:240]}
                        self._send_json(200 if lres.get("ok") else 500, lres)
                        return
                    if path == "/api/agy-check":
                        try:
                            from tools import agy_login_gate as _alg

                            vres = _alg.verify_and_sync(parent.user_root)
                        except Exception as exc:
                            vres = {"ok": False, "authenticated": False, "error": str(exc)[:240]}
                        unread = parent.store.unread_count()
                        if parent.on_badge_changed:
                            parent.on_badge_changed(unread)
                        self._send_json(200, {**vres, "unread_count": unread})
                        return
                    if path == "/api/ack":
                        source = str(data.get("source") or "ui").strip() or "ui"
                        gate_required = False
                        gate_ev_id = None
                        try:
                            from tools import agy_login_gate as _alg

                            gr = _alg.is_gate_required(parent.user_root, force_refresh=False)
                            gate_required = bool(gr.get("required"))
                            gate_ev_id = gr.get("last_event_id")
                        except Exception:
                            pass
                        if data.get("all"):
                            parent.store.mark_all_read()
                            if gate_required and gate_ev_id:
                                try:
                                    parent.store.update_event(int(gate_ev_id), status="unread")
                                except Exception:
                                    pass
                            event_id_log: Any = "all"
                        elif data.get("id") is not None:
                            ev_id = int(data["id"])
                            if gate_required and gate_ev_id and ev_id == int(gate_ev_id):
                                unread = parent.store.unread_count()
                                self._send_json(200, {"ok": False, "blocked": True, "reason": "agy_login_required", "unread_count": unread})
                                return
                            parent.store.mark_read(ev_id)
                            event_id_log = ev_id
                        else:
                            event_id_log = None
                        unread = parent.store.unread_count()
                        logger.info(
                            "POST /api/ack: event_id=%s source=%s unread_count=%s",
                            event_id_log,
                            source,
                            unread,
                        )
                        if parent.on_badge_changed:
                            parent.on_badge_changed(unread)
                        self._send_json(200, {"ok": True, "unread_count": unread})
                        return
                    if path == "/api/wakeup":
                        ev_id = int(data.get("id") or 0)
                        custom_prompt = str(data.get("prompt") or data.get("message") or "").strip() or None
                        if parent.on_wakeup_event:
                            try:
                                res = parent.on_wakeup_event(ev_id, custom_prompt=custom_prompt)
                            except TypeError:
                                res = parent.on_wakeup_event(ev_id)
                        else:
                            res = {"ok": False, "error": "no_handler"}
                        self._send_json(200, res)
                        return
                    if path == "/api/followup":
                        ev_id = int(data.get("id") or 0)
                        prompt_txt = str(data.get("prompt") or data.get("message") or "")
                        res = parent.on_followup_event(ev_id, prompt_txt) if parent.on_followup_event else {"ok": False, "error": "no_handler"}
                        self._send_json(200, res)
                        return
                    if path == "/api/event-action":
                        ev_id = int(data.get("id") or 0)
                        act_name = str(data.get("action") or "")
                        if parent.on_deterministic_action:
                            try:
                                res = parent.on_deterministic_action(ev_id, act_name, data)
                            except TypeError:
                                res = parent.on_deterministic_action(ev_id, act_name)
                        else:
                            res = {"ok": False, "fallback_ai": True, "error": "no_handler"}
                        self._send_json(200, res)
                        return
                    if path == "/api/toast-snooze":
                        raw_id = data.get("event_id") if data.get("event_id") is not None else (data.get("event") if data.get("event") is not None else data.get("id"))
                        if raw_id is None or not str(raw_id).isdigit():
                            self._send_json(400, {"ok": False, "error": "event_id_mancante"})
                            return
                        ev_id = int(str(raw_id))
                        raw_min = data.get("minutes")
                        mins_val = int(raw_min) if raw_min is not None and str(raw_min).isdigit() else None
                        if parent.on_snooze_toast:
                            res = parent.on_snooze_toast(ev_id, mins_val)
                            if res.get("ok") and parent.on_badge_changed:
                                parent.on_badge_changed(int(res.get("unread_count", parent.store.unread_count())))
                            self._send_json(200 if res.get("ok") else 400, res)
                        else:
                            self._send_json(501, {"ok": False, "error": "no_handler"})
                        return
                    if path == "/api/scheduled/action":
                        try:
                            item_id = str(data.get("id") or "").strip()
                            act = str(data.get("action") or "").strip().lower()
                            if not item_id or act not in ("done", "cancel", "snooze", "run_now"):
                                self._send_json(400, {"ok": False, "error": "parametri_non_validi", "message": "Parametri non validi."})
                                return
                            parent._ensure_tools_path()
                            import todo_manager  # type: ignore

                            provider = todo_manager.get_provider(user_root=parent.user_root)
                            cfg_now = rule_engine.load_watcher_rules(parent.rules_path)
                            t_slots = (cfg_now.get("proactive") or {}).get("time_slots") or {}
                            msg = "Attività aggiornata."
                            if act == "done":
                                provider.mark_done(item_id, async_sync=True)
                                msg = "Attività segnata come completata."
                            elif act == "cancel":
                                provider.cancel_schedule(item_id)
                                msg = "Programmazione annullata."
                            elif act == "snooze":
                                preset_val = str(data.get("preset") or data.get("until") or "+1h")
                                provider.snooze(item_id, preset_val, time_slots=t_slots)
                                msg = "Attività posticipata."
                            elif act == "run_now":
                                provider.update_item(item_id, {"trigger_at": todo_manager.now_iso(), "execution_state": "scheduled"})
                                run_cb = parent.on_run_scheduled_now or parent.on_poll_now
                                if run_cb:
                                    threading.Thread(target=run_cb, daemon=True).start()
                                msg = "Esecuzione immediata avviata."
                            self._send_json(200, {"ok": True, "message": msg, "scheduled": parent._build_scheduled_state()})
                        except Exception as exc:
                            logger.warning("Errore /api/scheduled/action: %s", exc)
                            self._send_json(500, {"ok": False, "error": str(exc), "message": "Impossibile aggiornare l'attività."})
                        return
                    if path == "/api/scheduled/create":
                        try:
                            title_val = str(data.get("title") or "").strip()
                            if not title_val:
                                self._send_json(400, {"ok": False, "error": "titolo_mancante", "message": "Inserisci un titolo per l'attività."})
                                return
                            parent._ensure_tools_path()
                            import todo_manager  # type: ignore

                            cfg_now = rule_engine.load_watcher_rules(parent.rules_path)
                            t_slots = (cfg_now.get("proactive") or {}).get("time_slots") or {}
                            raw_mode = str(data.get("action_mode") or "remind_only").strip().lower()
                            if raw_mode not in ("remind_only", "agent_task"):
                                raw_mode = "remind_only"
                            raw_trig = str(data.get("trigger_at") or "").strip()
                            raw_slot = str(data.get("slot") or "").strip()
                            if not raw_trig and not raw_slot:
                                raw_trig = "tomorrow_morning"
                            raw_prompt = str(data.get("action_prompt") or "").strip()
                            if raw_mode == "agent_task" and not raw_prompt:
                                raw_prompt = title_val
                            provider = todo_manager.get_provider(user_root=parent.user_root)
                            created = provider.add(
                                title=title_val,
                                trigger_at=raw_trig,
                                slot=raw_slot,
                                action_mode=raw_mode,
                                action_prompt=raw_prompt,
                                expected_output=str(data.get("expected_output") or "reminder").strip() or "reminder",
                                recurrence=str(data.get("recurrence") or "").strip(),
                                entity=str(data.get("entity") or "").strip(),
                                time_slots=t_slots,
                                async_sync=True,
                            )
                            self._send_json(200, {"ok": True, "item": created, "scheduled": parent._build_scheduled_state()})
                        except Exception as exc:
                            logger.warning("Errore /api/scheduled/create: %s", exc)
                            self._send_json(500, {"ok": False, "error": str(exc), "message": "Impossibile aggiungere l'attività in programma."})
                        return
                    if path == "/api/scheduled/command":
                        try:
                            if parent.on_scheduled_command:
                                res = parent.on_scheduled_command(data)
                            else:
                                res = parent._default_scheduled_command(data)
                            code = int(res.get("http_status") or (200 if res.get("ok") else 400))
                            self._send_json(code, res)
                        except Exception as exc:
                            logger.warning("Errore /api/scheduled/command: %s", exc)
                            self._send_json(500, {"ok": False, "error": str(exc), "message": "Impossibile inviare il comando all'agente."})
                        return
                    if path == "/api/mailing-lists/email-open-native":
                        list_id = int(data.get("id") or 0)
                        eml_path = parent._ensure_mailing_list_eml_cached(list_id) if list_id > 0 else None
                        if eml_path is None:
                            self._send_json(404, {"ok": False, "error": "email_non_disponibile", "message": "Impossibile recuperare l'email da aprire."})
                            return
                        if not parent.dry_run:
                            try:
                                if sys.platform == "win32":
                                    os.startfile(str(eml_path))
                                elif sys.platform == "darwin":
                                    subprocess.Popen(["open", str(eml_path)], close_fds=True)
                                else:
                                    subprocess.Popen(["xdg-open", str(eml_path)], close_fds=True)
                            except Exception as exc:
                                self._send_json(500, {"ok": False, "error": str(exc), "message": "Impossibile aprire il programma di posta predefinito."})
                                return
                        self._send_json(200, {"ok": True, "path": str(eml_path), "message": "Email aperta nel tuo programma di posta."})
                        return
                    if path == "/api/event-email-open-native":
                        ev_id = int(data.get("id") or 0)
                        ev = parent._find_event_by_id(ev_id)
                        eml_path = parent._ensure_event_eml_cached(ev) if ev else None
                        if eml_path is None:
                            self._send_json(404, {"ok": False, "error": "email_non_disponibile", "message": "Impossibile recuperare l'email da aprire."})
                            return
                        if not parent.dry_run:
                            try:
                                if sys.platform == "win32":
                                    os.startfile(str(eml_path))
                                elif sys.platform == "darwin":
                                    subprocess.Popen(["open", str(eml_path)], close_fds=True)
                                else:
                                    subprocess.Popen(["xdg-open", str(eml_path)], close_fds=True)
                            except Exception as exc:
                                self._send_json(500, {"ok": False, "error": str(exc), "message": "Impossibile aprire il programma di posta predefinito."})
                                return
                        self._send_json(200, {"ok": True, "path": str(eml_path), "message": "Email aperta nel tuo programma di posta."})
                        return
                    if path == "/api/manual-reply":
                        ev_id = int(data.get("id") or 0)
                        res = (
                            parent.on_manual_reply(
                                ev_id,
                                str(data.get("to") or ""),
                                str(data.get("subject") or ""),
                                str(data.get("body") or ""),
                                str(data.get("mode") or "draft"),
                            )
                            if parent.on_manual_reply
                            else {"ok": False, "error": "no_handler"}
                        )
                        self._send_json(200, res)
                        return
                    if path == "/api/update-settings":
                        res = rule_engine.update_watcher_settings(parent.rules_path, data)
                        self._send_json(200, res)
                        return
                    if path == "/api/open-in-antigravity":
                        raw_id = data.get("id")
                        ev_id = int(raw_id) if raw_id is not None and str(raw_id).isdigit() else None
                        raw_idx = data.get("anomaly_idx")
                        anom_idx = int(raw_idx) if raw_idx is not None and str(raw_idx).lstrip("-").isdigit() else None
                        mode_val = str(data.get("mode") or "standby")
                        prompt_val = str(data.get("prompt") or "")
                        title_val = str(data.get("title") or "")
                        focus_val = bool(data.get("focus", False))
                        model_val = str(data.get("model") or "").strip()
                        if parent.on_open_in_antigravity:
                            try:
                                res = parent.on_open_in_antigravity(
                                    event_id=ev_id,
                                    anomaly_idx=anom_idx,
                                    mode=mode_val,
                                    prompt=prompt_val,
                                    title=title_val,
                                    focus=focus_val,
                                    model=model_val,
                                )
                            except TypeError:
                                res = parent.on_open_in_antigravity(
                                    event_id=ev_id,
                                    anomaly_idx=anom_idx,
                                    mode=mode_val,
                                    prompt=prompt_val,
                                    title=title_val,
                                    focus=focus_val,
                                )
                        else:
                            res = {"ok": False, "error": "no_handler"}
                        self._send_json(200, res)
                        return
                    if path == "/api/launch-antigravity":
                        if parent.on_launch_antigravity:
                            res = parent.on_launch_antigravity()
                        else:
                            res = win_notify.launch_or_focus_antigravity()
                        self._send_json(200, res)
                        return
                    if path == "/api/run-triage":
                        res = parent.on_run_triage() if parent.on_run_triage else {"ok": False, "error": "no_handler"}
                        self._send_json(200, res)
                        return
                    if path == "/api/focus-terminal":
                        ev_id = int(data.get("id") or 0)
                        res = parent.on_focus_terminal(ev_id) if parent.on_focus_terminal else {"ok": False, "error": "no_handler"}
                        self._send_json(200, res)
                        return
                    if path == "/api/open-app":
                        raw_id = data.get("id")
                        ev_id = int(raw_id) if raw_id is not None and str(raw_id).isdigit() else None
                        if parent.on_open_app:
                            res = parent.on_open_app(ev_id)
                        else:
                            target = f"{parent.url.rstrip('/')}/?event={ev_id}" if ev_id else parent.url
                            res = win_notify.open_in_app_window(target)
                        self._send_json(200, res)
                        return
                    if path == "/api/open-chrome-backoffice":
                        res = parent._handle_open_chrome_backoffice(data)
                        status_code = 200 if res.get("ok") else int(res.get("http_status") or 400)
                        self._send_json(status_code, res)
                        return
                    if path == "/api/toggle-rule":
                        rule_id = str(data.get("rule_id") or "")
                        enabled = bool(data.get("enabled"))
                        res = rule_engine.toggle_user_rule(parent.rules_path, rule_id, enabled)
                        self._send_json(200, res)
                        return
                    if path == "/api/delete-rule":
                        rule_id = str(data.get("rule_id") or "")
                        res = rule_engine.remove_user_rule(parent.rules_path, rule_id)
                        self._send_json(200, res)
                        return
                    if path == "/api/sync-remote":
                        show_login = bool(data.get("show_login"))
                        if parent.on_sync_remote:
                            res = parent.on_sync_remote(show_login)
                        else:
                            tools_dir = str(Path(__file__).resolve().parent.parent)
                            if tools_dir not in sys.path:
                                sys.path.insert(0, tools_dir)
                            import todo_manager  # type: ignore
                            res = todo_manager.consume_remote_queue(user_root=parent.user_root, sync_keep=False)
                        self._send_json(200, res)
                        return
                    if path == "/api/clear-remote-notifications":
                        if parent.on_clear_remote_notifications:
                            res = parent.on_clear_remote_notifications()
                        else:
                            tools_dir = str(Path(__file__).resolve().parent.parent)
                            if tools_dir not in sys.path:
                                sys.path.insert(0, tools_dir)
                            import bacheca_manager  # type: ignore
                            res = bacheca_manager.clear_notifications(parent.user_root, target="locale", git_commit=False)
                        self._send_json(200, res)
                        return
                    if path == "/api/presence/handoff":
                        paused = bool(data.get("paused"))
                        if parent.on_toggle_presence:
                            res = parent.on_toggle_presence(paused)
                        else:
                            res = rule_engine.update_presence_settings(parent.rules_path, local_email_paused=paused)
                            res["handoff_active"] = bool(paused)
                            res["message"] = (
                                "Monitoraggio email passato a Telegram."
                                if paused
                                else "Monitoraggio email ripreso su questo PC."
                            )
                        self._send_json(200, res)
                        return
                    if path == "/api/memory/resume-chat":
                        if parent.on_resume_memory_chat:
                            res = parent.on_resume_memory_chat(data)
                        else:
                            res = parent._default_resume_memory_chat(data)
                        self._send_json(200, res)
                        return
                    if path == "/api/memory/forget":
                        parent._ensure_tools_path()
                        import memory_manager  # type: ignore

                        item_id = str(data.get("id") or "").strip()
                        if not item_id:
                            self._send_json(400, {"ok": False, "error": "id_mancante", "message": "Elemento non specificato."})
                            return
                        f_res = memory_manager.forget_items(parent.user_root, item_id=item_id)
                        removed_cnt = int(f_res.get("deleted_count") or 0)
                        try:
                            memory_manager.rebuild_index(parent.user_root, use_vectors=False)
                        except Exception:
                            pass
                        self._send_json(
                            200,
                            {
                                "ok": bool(f_res.get("ok")),
                                "removed": removed_cnt,
                                "message": "Elemento dimenticato." if removed_cnt else "Elemento non trovato.",
                                "memory": parent._build_memory_state(),
                            },
                        )
                        return
                    if path == "/api/memory/confirm":
                        parent._ensure_tools_path()
                        import memory_manager  # type: ignore

                        item_id = str(data.get("id") or "").strip()
                        if not item_id:
                            self._send_json(400, {"ok": False, "error": "id_mancante", "message": "Elemento non specificato."})
                            return
                        c_res = memory_manager.confirm_knowledge_item(parent.user_root, item_id=item_id)
                        try:
                            memory_manager.rebuild_index(parent.user_root, use_vectors=False)
                        except Exception:
                            pass
                        self._send_json(
                            200,
                            {
                                "ok": bool(c_res.get("ok")),
                                "item": c_res.get("item"),
                                "message": "Preferenza confermata." if c_res.get("ok") else "Preferenza non trovata.",
                                "memory": parent._build_memory_state(),
                            },
                        )
                        return
                    if path == "/api/memory/remember":
                        parent._ensure_tools_path()
                        import memory_manager  # type: ignore

                        text = str(data.get("text") or "").strip()
                        if not text:
                            self._send_json(400, {"ok": False, "error": "testo_vuoto", "message": "Inserisci il testo da ricordare."})
                            return
                        kind = str(data.get("kind") or "preference").strip().lower()
                        if kind not in memory_manager.VALID_KINDS:
                            kind = "preference"
                        scope = str(data.get("scope") or "global").strip().lower()
                        if scope not in memory_manager.VALID_SCOPES:
                            scope = "global"
                        entity = str(data.get("entity") or "").strip()
                        key = str(data.get("key") or "").strip()
                        r_res = memory_manager.remember_item(
                            parent.user_root,
                            value=text,
                            kind=kind,
                            scope=scope,
                            entity=entity,
                            key=key,
                            source="explicit",
                        )
                        try:
                            memory_manager.rebuild_index(parent.user_root, use_vectors=False)
                        except Exception:
                            pass
                        self._send_json(
                            200,
                            {
                                "ok": bool(r_res.get("ok")),
                                "item": r_res.get("item"),
                                "message": "Preferenza salvata.",
                                "memory": parent._build_memory_state(),
                            },
                        )
                        return
                    if path == "/api/memory/todo-action":
                        parent._ensure_tools_path()
                        import memory_manager  # type: ignore
                        import todo_manager  # type: ignore

                        item_id = str(data.get("id") or "").strip()
                        action = str(data.get("action") or "").strip().lower()
                        if action not in ("done", "promote_keep", "reopen", "archive_stale"):
                            self._send_json(400, {"ok": False, "error": "parametri_non_validi", "message": "Azione non valida."})
                            return
                        if action != "archive_stale" and not item_id:
                            self._send_json(400, {"ok": False, "error": "parametri_non_validi", "message": "Azione non valida."})
                            return
                        provider = todo_manager.get_provider(user_root=parent.user_root)
                        extra_resp: Dict[str, Any] = {}
                        if action == "archive_stale":
                            archived_n = 0
                            today_d = datetime.date.today()
                            for it in list(provider.list_items(status_filter="open")):
                                if not isinstance(it, dict):
                                    continue
                                _dd, _do, _ov, is_stale_ov = _classify_todo_due(it, today_date=today_d)
                                if not is_stale_ov:
                                    continue
                                tid = str(it.get("id") or "").strip()
                                if not tid:
                                    continue
                                try:
                                    provider.mark_done(tid, async_sync=False)
                                    archived_n += 1
                                except Exception:
                                    pass
                            ok_flag = True
                            extra_resp["archived_count"] = archived_n
                            msg = (
                                "Nessun elemento scaduto da archiviare."
                                if archived_n == 0
                                else (
                                    "1 elemento scaduto archiviato."
                                    if archived_n == 1
                                    else f"{archived_n} elementi scaduti archiviati."
                                )
                            )
                        elif action == "reopen":
                            try:
                                res_act = provider.update_item(
                                    item_id,
                                    {"status": "open", "execution_state": "none", "done_at": None},
                                )
                                ok_flag = bool(res_act.get("ok", True)) if isinstance(res_act, dict) else bool(res_act)
                                msg = "Promemoria riaperto." if ok_flag else "Promemoria non trovato."
                            except KeyError:
                                ok_flag = False
                                msg = "Promemoria non trovato."
                        elif action == "done":
                            try:
                                try:
                                    res_act = provider.mark_done(item_id, async_sync=True)
                                except TypeError:
                                    res_act = provider.mark_done(item_id)
                                ok_flag = bool(res_act.get("ok", True)) if isinstance(res_act, dict) else bool(res_act)
                                msg = "Pratica segnata come completata." if ok_flag else "Pratica non trovata."
                            except KeyError:
                                ok_flag = False
                                msg = "Pratica non trovata."
                        else:
                            try:
                                res_act = provider.promote_to_keep(item_id, async_sync=False)
                                ok_flag = bool(res_act.get("ok")) if isinstance(res_act, dict) else False
                                msg = "Promemoria salvato nell'archivio locale." if ok_flag else "Impossibile aggiornare il promemoria."
                            except KeyError:
                                ok_flag = False
                                msg = "Promemoria non trovato."
                        try:
                            memory_manager.rebuild_index(parent.user_root, use_vectors=False)
                        except Exception:
                            pass
                        self._send_json(
                            200,
                            {
                                "ok": ok_flag,
                                "action": action,
                                "message": msg,
                                **extra_resp,
                                "memory": parent._build_memory_state(),
                            },
                        )
                        return
                    if path == "/api/memory/episode-action":
                        parent._ensure_tools_path()
                        import memory_manager  # type: ignore

                        action = str(data.get("action") or "resolve").strip().lower()
                        if action not in ("resolve", "archive", "done"):
                            self._send_json(400, {"ok": False, "error": "parametri_non_validi", "message": "Azione non valida."})
                            return
                        res_ep = memory_manager.resolve_timeline_episode(
                            parent.user_root,
                            conv_id=str(data.get("conv_id") or ""),
                            date=str(data.get("date") or ""),
                            title=str(data.get("title") or ""),
                            status="DONE",
                        )
                        ok_flag = bool(res_ep.get("ok"))
                        if ok_flag:
                            try:
                                memory_manager.rebuild_index(parent.user_root, use_vectors=False)
                            except Exception:
                                pass
                        self._send_json(
                            200,
                            {
                                "ok": ok_flag,
                                "action": action,
                                "mode": str(res_ep.get("mode") or ""),
                                "message": "Attività segnata come risolta e archiviata." if ok_flag else "Attività non trovata.",
                                "memory": parent._build_memory_state(),
                            },
                        )
                        return
                    if path == "/api/memory/run-digest":
                        if parent.on_run_memory_digest:
                            res = parent.on_run_memory_digest()
                        else:
                            res = {
                                "ok": False,
                                "message": "Aggiornamento memoria disponibile quando il servizio in background è attivo.",
                            }
                        self._send_json(200, res)
                        return
                    if path == "/api/mailing-lists/confirm-digest":
                        if parent.on_mailing_list_confirm_digest:
                            res = parent.on_mailing_list_confirm_digest(data)
                        else:
                            res = {"ok": False, "error": "no_handler", "message": "Servizio non attivo."}
                        self._send_json(200, res)
                        return
                    if path == "/api/mailing-lists/trigger-digest":
                        if parent.on_mailing_list_trigger_digest:
                            res = parent.on_mailing_list_trigger_digest()
                        else:
                            res = {"ok": False, "error": "no_handler", "message": "Servizio non attivo."}
                        self._send_json(200, res)
                        return
                    if path == "/api/mailing-lists/open-unsubscribe":
                        list_id = int(data.get("id") or 0)
                        if list_id <= 0:
                            self._send_json(400, {"ok": False, "error": "list_id_mancante", "message": "ID newsletter non valido."})
                            return
                        parent._ensure_tools_path()
                        import mailing_list_manager as _mlm  # type: ignore
                        import workspace_paths as _wp  # type: ignore

                        ml_store = _mlm.MailingListStore(_wp.get_mailing_lists_db(user_root=parent.user_root))
                        rec = ml_store.get_by_id(list_id)
                        if rec is None:
                            self._send_json(404, {"ok": False, "error": "not_found", "message": "Newsletter non trovata."})
                            return
                        ok_u, target_url, err_msg = _mlm.resolve_safe_unsubscribe_url(rec)
                        if not ok_u:
                            if str(rec.get("safety_level") or "").lower() == "suspicious":
                                self._send_json(403, {"ok": False, "error": "suspicious_blocked", "message": err_msg})
                            else:
                                self._send_json(400, {"ok": False, "error": "invalid_url", "message": err_msg})
                            return
                        if not parent.dry_run:
                            webbrowser.open(target_url)
                        self._send_json(
                            200,
                            {
                                "ok": True,
                                "id": list_id,
                                "url": target_url,
                                "message": "Pagina di disiscrizione aperta nel browser.",
                            },
                        )
                        return
                    if path == "/api/mailing-lists/manual-resolve":
                        list_id = int(data.get("id") or 0)
                        ev_id = int(data.get("event_id") or 0)
                        target_status = str(data.get("status") or "unsubscribed_grace").strip().lower()
                        if list_id <= 0 or target_status not in ("unsubscribed_grace", "whitelisted", "ignored_suspicious"):
                            self._send_json(400, {"ok": False, "error": "parametri_non_validi", "message": "Parametri non validi."})
                            return
                        parent._ensure_tools_path()
                        import mailing_list_manager as _mlm  # type: ignore
                        import workspace_paths as _wp  # type: ignore

                        ml_store = _mlm.MailingListStore(_wp.get_mailing_lists_db(user_root=parent.user_root))
                        cfg_ml = _mlm.load_config(parent.user_root)
                        rec = ml_store.get_by_id(list_id)
                        if rec is None:
                            self._send_json(404, {"ok": False, "error": "not_found", "message": "Newsletter non trovata."})
                            return
                        if target_status == "unsubscribed_grace":
                            primary_em = str(rec.get("primary_email") or "").strip()
                            alt_ems = [str(a).strip() for a in (rec.get("associated_alt_emails") or []) if str(a).strip()]
                            emails_used = list(dict.fromkeys([e for e in [primary_em, *alt_ems] if e]))
                            ml_store.record_attempt(
                                list_id,
                                method="manual_browser",
                                outcome="success",
                                emails_used=emails_used,
                                target_url=str(rec.get("unsubscribe_url") or ""),
                                detail="Disiscrizione completata manualmente dall'utente.",
                                grace_period_days=int(cfg_ml.get("grace_period_days") or 4),
                                max_attempts=int(cfg_ml.get("max_attempts") or 3),
                            )
                            resp_msg = "Newsletter segnata come disiscritta."
                        else:
                            ml_store.set_status(
                                list_id,
                                target_status,
                                auto_spam_move=(True if target_status == "ignored_suspicious" else None),
                                result_note="Stato aggiornato manualmente dall'utente.",
                            )
                            resp_msg = "Stato newsletter aggiornato."
                        if ev_id > 0:
                            ev = None
                            if hasattr(parent.store, "get_event"):
                                try:
                                    ev = parent.store.get_event(ev_id)
                                except Exception:
                                    ev = None
                            if ev is None:
                                ev = parent._find_event_by_id(ev_id)
                            payload_ev = (ev.get("payload") if isinstance(ev, dict) and isinstance(ev.get("payload"), dict) else {})
                            raw_exec = payload_ev.get("ml_execution")
                            if isinstance(raw_exec, dict):
                                ml_exec = dict(raw_exec)
                                decs = dict(ml_exec.get("decisions") or {})
                                res_list = [dict(r) for r in (ml_exec.get("results") or []) if isinstance(r, dict)]
                                if target_status == "unsubscribed_grace":
                                    updated_row = {
                                        "id": list_id,
                                        "sender": rec.get("sender_email"),
                                        "method": "manual_browser",
                                        "outcome": "success",
                                        "detail": "Disiscrizione completata manualmente dall'utente.",
                                        "url": str(rec.get("unsubscribe_url") or ""),
                                    }
                                    matched = False
                                    for idx, r_item in enumerate(res_list):
                                        if int(r_item.get("id") or 0) == list_id:
                                            res_list[idx] = updated_row
                                            matched = True
                                            break
                                    if not matched:
                                        res_list.append(updated_row)
                                    decs[str(list_id)] = "unsubscribe"
                                else:
                                    decs[str(list_id)] = "whitelist" if target_status == "whitelisted" else "ignore_spam"
                                    res_list = [r_item for r_item in res_list if int(r_item.get("id") or 0) != list_id]
                                whitelisted_cnt = sum(1 for v in decs.values() if v == "whitelist")
                                ignored_cnt = sum(1 for v in decs.values() if v == "ignore_spam")
                                deferred_cnt = sum(1 for v in decs.values() if v == "defer")
                                ok_n = sum(1 for r_item in res_list if r_item.get("outcome") == "success")
                                tot_n = len(res_list)
                                failed_n = max(0, tot_n - ok_n)
                                extra_parts: List[str] = []
                                if whitelisted_cnt:
                                    extra_parts.append(f"{whitelisted_cnt} approvata" if whitelisted_cnt == 1 else f"{whitelisted_cnt} approvate")
                                if ignored_cnt:
                                    extra_parts.append(f"{ignored_cnt} ignorata" if ignored_cnt == 1 else f"{ignored_cnt} ignorate")
                                if deferred_cnt:
                                    extra_parts.append(f"{deferred_cnt} rimandata" if deferred_cnt == 1 else f"{deferred_cnt} rimandate")
                                extra_suffix = f" ({', '.join(extra_parts)})" if extra_parts else ""
                                cleaned_n = int(ml_exec.get("cleaned_old_emails") or 0)
                                done_msg = f"Completato: disiscrizione riuscita su {ok_n} di {tot_n} newsletter{extra_suffix}."
                                if cleaned_n > 0:
                                    done_msg += f" {cleaned_n} vecchie email spostate nel Cestino."
                                ml_exec.update({
                                    "updated_at": _mlm._now_iso(),
                                    "decisions": decs,
                                    "whitelisted_count": whitelisted_cnt,
                                    "ignored_count": ignored_cnt,
                                    "deferred_count": deferred_cnt,
                                    "processed": tot_n,
                                    "succeeded": ok_n,
                                    "failed": failed_n,
                                    "results": res_list,
                                    "message": done_msg,
                                })
                                parent.store.update_event_payload(ev_id, {"ml_execution": ml_exec})
                        self._send_json(
                            200,
                            {
                                "ok": True,
                                "id": list_id,
                                "status": target_status,
                                "message": resp_msg,
                            },
                        )
                        return
                    if path == "/api/optimizer/decision":
                        if parent.on_optimizer_decision:
                            res = parent.on_optimizer_decision(data)
                        else:
                            res = {"ok": False, "error": "no_handler", "message": "Servizio non attivo."}
                        self._send_json(200, res)
                        return
                    self._send_json(404, {"ok": False, "error": "not_found"})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})

        self._httpd = ThreadingHTTPServer(("127.0.0.1", self.port), _Handler)
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self.url

    def stop(self) -> None:
        if self._httpd:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None
