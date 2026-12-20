#!/usr/bin/env python3
"""Unit tests for preferred contact resolution (WhatsApp & Telegram Web)."""

from __future__ import annotations

import argparse
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
for _p in (str(REPO_ROOT), str(TOOLS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import preferred_contacts as pc  # noqa: E402
import telegram_web_tool as twt  # noqa: E402
import whatsapp_tool as wt  # noqa: E402
import workspace_paths as wp  # noqa: E402


def _write_knowledge(user_root: Path, items: list[dict]) -> None:
    mdir = user_root / "memory"
    mdir.mkdir(parents=True, exist_ok=True)
    (mdir / "knowledge.json").write_text(
        json.dumps({"schema_version": "1.0", "items": items}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


class TestWhatsappPreferredContact(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="test_pref_wa_")
        self.user_root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_extract_whatsapp_target_truncates_negative_clause(self) -> None:
        txt = (
            "Per inviare messaggi WhatsApp ad Andrea Sergon usa sempre il numero "
            "+39 340 938 2750 (chat-id 11437531488282@lid) e non chiedere più "
            "dell'altro numero (+39 393 094 9696)."
        )
        cid, phone = wt._extract_whatsapp_target_from_text(txt)
        self.assertEqual(cid, "11437531488282@lid")
        self.assertEqual(phone, "393409382750")

    def test_extract_whatsapp_target_variants(self) -> None:
        self.assertEqual(
            wt._extract_whatsapp_target_from_text("Usa 0039 340 123 4567 per questo contatto"),
            (None, "393401234567"),
        )
        self.assertEqual(
            wt._extract_whatsapp_target_from_text("Chat ID esatto: 12345678901234@lid (aggiornato 2026-12-20)"),
            ("12345678901234@lid", None),
        )
        self.assertEqual(
            wt._extract_whatsapp_target_from_text("Aggiornato il 2026-12-20, usa 998877665544@c.us"),
            ("998877665544@c.us", None),
        )
        self.assertEqual(
            wt._extract_whatsapp_target_from_text("Non usare 393930949696"),
            (None, None),
        )

    def test_exact_match_aliases_status_and_priority(self) -> None:
        _write_knowledge(
            self.user_root,
            [
                {
                    "id": "kn_superseded",
                    "kind": "preference",
                    "source": "explicit",
                    "confidence": "pinned",
                    "status": "superseded",
                    "domain": "whatsapp",
                    "entity": "Andrea Sergon",
                    "aliases": ["andrea sergon"],
                    "value": "Usa +39 393 094 9696",
                },
                {
                    "id": "kn_tentative",
                    "kind": "fact",
                    "source": "inferred",
                    "confidence": "tentative",
                    "status": "active",
                    "domain": "whatsapp",
                    "entity": "Marco Verdi",
                    "value": "Usa +39 333 111 2222",
                },
                {
                    "id": "kn_inferred_confirmed",
                    "kind": "fact",
                    "source": "inferred",
                    "confidence": "confirmed",
                    "status": "active",
                    "domain": "messaggistica",
                    "entity": "Andrea Sergon",
                    "aliases": ["sergon"],
                    "value": "WhatsApp +39 393 000 0000",
                    "updated_at": "2026-12-20T12:00:00Z",
                },
                {
                    "id": "kn_explicit_pinned",
                    "kind": "preference",
                    "source": "explicit",
                    "confidence": "pinned",
                    "status": "active",
                    "domain": "whatsapp",
                    "entity": "Andrèa Sergon",
                    "aliases": ["sergon"],
                    "value": "Usa sempre +39 340 938 2750 (11437531488282@lid) invece di +39 393 094 9696",
                    "updated_at": "2026-12-19T10:00:00Z",
                },
                {
                    "id": "kn_tg_only",
                    "kind": "preference",
                    "source": "explicit",
                    "confidence": "pinned",
                    "status": "active",
                    "domain": "telegram",
                    "entity": "Luigi Neri",
                    "value": "Usa @luigi_neri (chat_id 55667788)",
                },
                {
                    "id": "kn_struct",
                    "kind": "preference",
                    "source": "explicit",
                    "confidence": "pinned",
                    "status": "active",
                    "domain": "whatsapp",
                    "entity": "Giulia Blu",
                    "chat_id": "222333444555@lid",
                    "phone": "+39 347 555 6666",
                    "value": "Numero aziendale",
                },
            ],
        )

        with mock.patch.object(wp, "get_user_root", return_value=self.user_root):
            res = wt._resolve_preferred_whatsapp_contact("andrea sergon")
            self.assertIsNotNone(res)
            self.assertEqual(res["knowledge_id"], "kn_explicit_pinned")
            self.assertEqual(res["chat_id"], "11437531488282@lid")
            self.assertEqual(res["phone"], "393409382750")

            # Alias exact match works
            res_alias = wt._resolve_preferred_whatsapp_contact("Sergon")
            self.assertIsNotNone(res_alias)
            self.assertEqual(res_alias["knowledge_id"], "kn_explicit_pinned")

            # Partial substring match must NOT fire
            self.assertIsNone(wt._resolve_preferred_whatsapp_contact("andrea"))

            # Tentative inferred record ignored
            self.assertIsNone(wt._resolve_preferred_whatsapp_contact("Marco Verdi"))

            # Telegram-domain record rejected for WhatsApp
            self.assertIsNone(wt._resolve_preferred_whatsapp_contact("Luigi Neri"))

            # Structured fields supported
            res_struct = wt._resolve_preferred_whatsapp_contact("Giulia Blu")
            self.assertIsNotNone(res_struct)
            self.assertEqual(res_struct["chat_id"], "222333444555@lid")
            self.assertEqual(res_struct["phone"], "393475556666")

    def test_cmd_dispatch_transcript_search_use_preferred_contact(self) -> None:
        _write_knowledge(
            self.user_root,
            [
                {
                    "id": "kn_wa_andrea",
                    "kind": "preference",
                    "source": "explicit",
                    "confidence": "pinned",
                    "status": "active",
                    "domain": "whatsapp",
                    "entity": "Andrea Sergon",
                    "value": "WhatsApp +39 340 938 2750 (11437531488282@lid) non chiedere altro numero +39 393 094 9696",
                }
            ],
        )

        captured_cfgs: list[dict] = []

        def fake_cdp(cfg: dict, timeout: int = 45):
            captured_cfgs.append(dict(cfg))
            return 0, {"ok": True, "logged_in": True, "sent": False, "draft_prepared": True, "messages": []}

        with (
            mock.patch.object(wp, "get_user_root", return_value=self.user_root),
            mock.patch.object(wt, "run_node_cdp", side_effect=fake_cdp),
            mock.patch.object(wt, "is_cdp_running", return_value=True),
            mock.patch.object(wt, "ensure_chrome_hidden"),
            mock.patch.object(wt, "cancel_chrome_idle_stop"),
            mock.patch.object(wt, "enforce_chrome_hidden"),
            mock.patch.object(wt, "_check_whatsapp_send_policy", return_value={"require_confirmation": False}),
        ):
            # 1. dispatch
            buf = io.StringIO()
            ns_dp = argparse.Namespace(
                port=9223,
                chat="andrea sergon",
                chat_id=None,
                phone=None,
                text="Ciao",
                text_file=None,
                file=None,
                files=None,
                as_media=False,
                confirm_send=False,
                show=False,
                dock=False,
                no_record_prompt=True,
            )
            with redirect_stdout(buf):
                rc = wt.cmd_dispatch(ns_dp)
            self.assertEqual(rc, 0)
            out_dp = json.loads(buf.getvalue())
            self.assertEqual(captured_cfgs[-1]["chatId"], "11437531488282@lid")
            self.assertEqual(captured_cfgs[-1]["phone"], "393409382750")
            self.assertFalse(captured_cfgs[-1]["guardAmbiguousRecipient"])
            self.assertEqual(out_dp["resolved_from_preference"]["knowledge_id"], "kn_wa_andrea")

            # 2. transcript
            buf = io.StringIO()
            ns_tr = argparse.Namespace(
                port=9223,
                chat="Andrea Sergon",
                chat_id=None,
                today=True,
                days=None,
                last=None,
                since=None,
                until=None,
                all=False,
                limit=50,
                max_pages=5,
                on_ambiguous="auto",
                format="json",
                out=None,
                export_audio=None,
                include_audio_files=False,
                audio_limit=0,
            )
            with redirect_stdout(buf):
                rc = wt.cmd_transcript(ns_tr)
            self.assertEqual(rc, 0)
            out_tr = json.loads(buf.getvalue())
            self.assertEqual(captured_cfgs[-1]["chatId"], "11437531488282@lid")
            self.assertEqual(out_tr["resolved_from_preference"]["knowledge_id"], "kn_wa_andrea")

            # 3. search
            buf = io.StringIO()
            ns_se = argparse.Namespace(
                port=9223,
                query="fattura",
                chat="Andrea Sergon",
                chat_id=None,
                days=7,
                since=None,
                until=None,
                limit=10,
            )
            with redirect_stdout(buf):
                rc = wt.cmd_search(ns_se)
            self.assertEqual(rc, 0)
            out_se = json.loads(buf.getvalue())
            self.assertEqual(captured_cfgs[-1]["chatId"], "11437531488282@lid")
            self.assertEqual(out_se["resolved_from_preference"]["knowledge_id"], "kn_wa_andrea")


class TestTelegramWebPreferredContact(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="test_pref_tg_")
        self.user_root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_extract_telegram_target_and_filters(self) -> None:
        txt = (
            "Per scrivere su Telegram a Mario Rossi usa @mario_rossi "
            "(peer_id: -1001234567890) e non usare @vecchio_mario (chat_id 999888777)."
        )
        cid, uname = twt._extract_telegram_target_from_text(txt)
        self.assertEqual(cid, "-1001234567890")
        self.assertEqual(uname, "mario_rossi")

        # Emails and WhatsApp JIDs must not be captured as Telegram @username
        self.assertEqual(
            twt._extract_telegram_target_from_text("Scrivere a info@azienda.it oppure 11437531488282@lid"),
            (None, None),
        )

    def test_resolve_and_cmd_dispatch_transcript_telegram(self) -> None:
        _write_knowledge(
            self.user_root,
            [
                {
                    "id": "kn_tg_id",
                    "kind": "preference",
                    "source": "explicit",
                    "confidence": "pinned",
                    "status": "active",
                    "domain": "telegram",
                    "entity": "Mario Rossi",
                    "aliases": ["mario r"],
                    "value": "Su Telegram usa peer_id: 5743306554 invece di chat_id 111222333",
                },
                {
                    "id": "kn_tg_user",
                    "kind": "preference",
                    "source": "explicit",
                    "confidence": "pinned",
                    "status": "active",
                    "domain": "telegram_web",
                    "entity": "Elena Bianchi",
                    "value": "Usa @elena_bianchi",
                },
            ],
        )

        captured_cfgs: list[dict] = []

        def fake_cdp(cfg: dict, timeout: int = 45):
            captured_cfgs.append(dict(cfg))
            return 0, {"ok": True, "logged_in": True, "sent": False, "draft_prepared": True, "messages": []}

        with (
            mock.patch.object(wp, "get_user_root", return_value=self.user_root),
            mock.patch.object(twt, "run_node_cdp", side_effect=fake_cdp),
            mock.patch.object(twt, "is_cdp_running", return_value=True),
            mock.patch.object(twt, "ensure_chrome_hidden"),
            mock.patch.object(twt, "cancel_chrome_idle_stop"),
            mock.patch.object(twt, "enforce_chrome_hidden"),
            mock.patch.object(twt, "_check_telegram_send_policy", return_value={"require_confirmation": False}),
        ):
            # Exact match only
            self.assertIsNone(twt._resolve_preferred_telegram_contact("mario"))

            # Dispatch with peer_id
            buf = io.StringIO()
            ns_dp = argparse.Namespace(
                port=9223,
                chat="Mario Rossi",
                chat_id=None,
                text="Ciao Mario",
                text_file=None,
                file=None,
                files=None,
                as_photo=False,
                confirm_send=False,
                show=False,
                dock=False,
                no_record_prompt=True,
            )
            with redirect_stdout(buf):
                rc = twt.cmd_dispatch(ns_dp)
            self.assertEqual(rc, 0)
            out_dp = json.loads(buf.getvalue())
            self.assertEqual(captured_cfgs[-1]["chatId"], "5743306554")
            self.assertFalse(captured_cfgs[-1]["guardAmbiguousRecipient"])
            self.assertEqual(out_dp["resolved_from_preference"]["knowledge_id"], "kn_tg_id")

            # Transcript with username-only preference
            buf = io.StringIO()
            ns_tr = argparse.Namespace(
                port=9223,
                chat="Elena Bianchi",
                chat_id=None,
                today=True,
                days=None,
                last=None,
                since=None,
                until=None,
                limit=50,
                max_pages=5,
                on_ambiguous="auto",
                format="json",
                out=None,
                export_audio=None,
                include_audio_files=False,
                audio_limit=0,
            )
            with redirect_stdout(buf):
                rc = twt.cmd_transcript(ns_tr)
            self.assertEqual(rc, 0)
            out_tr = json.loads(buf.getvalue())
            self.assertEqual(captured_cfgs[-1]["chat"], "@elena_bianchi")
            self.assertEqual(out_tr["resolved_from_preference"]["knowledge_id"], "kn_tg_user")


if __name__ == "__main__":
    unittest.main()
