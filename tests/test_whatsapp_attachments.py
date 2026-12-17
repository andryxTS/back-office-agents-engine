#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Test unitari isolati per supporto allegati WhatsApp Web in tools/whatsapp_tool.py."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest import mock

ENGINE_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ENGINE_ROOT / "tools"
for _p in (str(ENGINE_ROOT), str(TOOLS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import whatsapp_tool as wt  # noqa: E402
import workspace_paths as wp  # noqa: E402


def _sample_policy(
    *,
    require_confirmation: bool = True,
    should_offer_auto_send: bool = False,
    prompt_count: int = 0,
    suggested_hint: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "channel": "whatsapp",
        "label": "WhatsApp",
        "require_confirmation": require_confirmation,
        "auto_send_allowed": not require_confirmation,
        "prompt_count": prompt_count,
        "max_prompts": 5,
        "should_offer_auto_send": should_offer_auto_send,
        "suggested_hint": suggested_hint,
    }


class TestWhatsAppAttachments(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self.tmp.name)
        self.parser = wt.build_parser()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _make_file(self, rel_name: str, content: bytes = b"dummy") -> Path:
        path = self.tmp_dir / rel_name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def _run_cli_with_mocks(
        self,
        argv: List[str],
        *,
        policy: Optional[Dict[str, Any]] = None,
        cdp_return: Tuple[int, Dict[str, Any]] = (0, {"ok": True, "logged_in": True}),
        chrome_return: Tuple[int, Dict[str, Any]] = (0, {"ok": True}),
        is_running: bool = True,
        record_prompt_return: Optional[Dict[str, Any]] = None,
    ) -> Tuple[int, Dict[str, Any], Dict[str, mock.MagicMock]]:
        args = self.parser.parse_args(argv)
        buf = io.StringIO()
        mocks: Dict[str, mock.MagicMock] = {}
        with ExitStack() as stack:
            mocks["is_cdp_running"] = stack.enter_context(
                mock.patch.object(wt, "is_cdp_running", return_value=is_running)
            )
            mocks["ensure_chrome_hidden"] = stack.enter_context(
                mock.patch.object(wt, "ensure_chrome_hidden", return_value=None)
            )
            mocks["cancel_chrome_idle_stop"] = stack.enter_context(
                mock.patch.object(wt, "cancel_chrome_idle_stop", return_value=None)
            )
            mocks["enforce_chrome_hidden"] = stack.enter_context(
                mock.patch.object(wt, "enforce_chrome_hidden")
            )
            mocks["run_chrome_tool"] = stack.enter_context(
                mock.patch.object(wt, "run_chrome_tool", return_value=chrome_return)
            )
            mocks["run_node_cdp"] = stack.enter_context(
                mock.patch.object(wt, "run_node_cdp", return_value=cdp_return)
            )
            mocks["policy"] = stack.enter_context(
                mock.patch.object(
                    wt,
                    "_check_whatsapp_send_policy",
                    return_value=policy or _sample_policy(),
                )
            )
            mocks["record_prompt"] = stack.enter_context(
                mock.patch(
                    "send_policy_manager.record_auto_send_prompt",
                    return_value=record_prompt_return or {"prompt_count": 1},
                )
            )
            stack.enter_context(redirect_stdout(buf))
            rc = int(args.func(args))
        payload = json.loads(buf.getvalue())
        return rc, payload, mocks

    def test_collect_files_single_repeated_multiple_and_combined(self) -> None:
        f1 = self._make_file("doc1.pdf", b"%PDF-1.4-one")
        f2 = self._make_file("doc2.pdf", b"%PDF-1.4-two")
        f3 = self._make_file("sub/img3.jpg", b"\xff\xd8\xff\xe0")

        # Singolo --file
        args_single = self.parser.parse_args(["draft", "--chat", "Mario", "--file", str(f1)])
        files_single, err_single = wt._collect_files(args_single)
        self.assertIsNone(err_single)
        self.assertEqual(files_single, [str(f1.resolve())])

        # --file ripetuto
        args_rep = self.parser.parse_args(
            ["send", "--chat", "Mario", "--file", str(f1), "--file", str(f2)]
        )
        files_rep, err_rep = wt._collect_files(args_rep)
        self.assertIsNone(err_rep)
        self.assertEqual(files_rep, [str(f1.resolve()), str(f2.resolve())])

        # --files multiplo
        args_multi = self.parser.parse_args(
            ["dispatch", "--chat", "Mario", "--files", str(f1), str(f2), str(f3)]
        )
        files_multi, err_multi = wt._collect_files(args_multi)
        self.assertIsNone(err_multi)
        self.assertEqual(files_multi, [str(f1.resolve()), str(f2.resolve()), str(f3.resolve())])

        # Combinazione --file + --files + voci vuote ignorate
        ns_combo = mock.Mock(file=[str(f1), "   "], files=[str(f2), "", str(f3)])
        files_combo, err_combo = wt._collect_files(ns_combo)
        self.assertIsNone(err_combo)
        self.assertEqual(files_combo, [str(f1.resolve()), str(f2.resolve()), str(f3.resolve())])

    def test_collect_files_work_uri_and_error_cases(self) -> None:
        work_file = self._make_file("contratti/offerta.pdf", b"offerta-pdf")

        # Risoluzione URI work://
        args_uri = self.parser.parse_args(
            ["dispatch", "--chat", "Mario", "--file", "work://contratti/offerta.pdf"]
        )
        with mock.patch.object(wp, "resolve_uri", return_value=work_file) as m_resolve:
            files_uri, err_uri = wt._collect_files(args_uri)
        m_resolve.assert_called_once_with("work://contratti/offerta.pdf")
        self.assertIsNone(err_uri)
        self.assertEqual(files_uri, [str(work_file.resolve())])

        # Errore LocalMountUnavailableError
        with mock.patch.object(
            wp,
            "resolve_uri",
            side_effect=wp.LocalMountUnavailableError("work", "work://contratti/offerta.pdf"),
        ):
            files_unavail, err_unavail = wt._collect_files(args_uri)
        self.assertEqual(files_unavail, [])
        self.assertIsNotNone(err_unavail)
        self.assertIn("unavailable_on_remote", err_unavail or "")

        # Errore ValueError (es. path traversal / URI assoluto non consentito)
        args_trav = self.parser.parse_args(
            ["draft", "--chat", "Mario", "--file", "work://../segreto.txt"]
        )
        with mock.patch.object(
            wp,
            "resolve_uri",
            side_effect=ValueError("Path traversal non consentito fuori da work://"),
        ):
            files_val, err_val = wt._collect_files(args_trav)
        self.assertEqual(files_val, [])
        self.assertIn("Path traversal non consentito", err_val or "")

        # File mancante
        missing_path = self.tmp_dir / "inesistente.pdf"
        args_missing = self.parser.parse_args(
            ["send", "--chat", "Mario", "--file", str(missing_path)]
        )
        files_missing, err_missing = wt._collect_files(args_missing)
        self.assertEqual(files_missing, [])
        self.assertTrue((err_missing or "").startswith("File allegato non trovato:"))

        # Directory al posto di un file
        sub_dir = self.tmp_dir / "solo_cartella"
        sub_dir.mkdir(parents=True, exist_ok=True)
        args_dir = self.parser.parse_args(["send", "--chat", "Mario", "--file", str(sub_dir)])
        files_dir, err_dir = wt._collect_files(args_dir)
        self.assertEqual(files_dir, [])
        self.assertTrue((err_dir or "").startswith("File allegato non trovato:"))

    def test_build_files_meta(self) -> None:
        empty_f = self._make_file("vuoto.txt", b"")
        data_f = self._make_file("fattura_01.pdf", b"0123456789ABCDEF\n")
        missing_f = self.tmp_dir / "scomparso.bin"

        meta = wt._build_files_meta([str(empty_f), str(data_f), str(missing_f)])
        self.assertEqual(
            meta,
            [
                {"name": "vuoto.txt", "path": str(empty_f), "size": 0},
                {"name": "fattura_01.pdf", "path": str(data_f), "size": 17},
                {"name": "scomparso.bin", "path": str(missing_f), "size": 0},
            ],
        )

    def test_build_parser_outbound_flags_with_and_without_text(self) -> None:
        for cmd in ("draft", "send", "dispatch"):
            # Solo --file ripetuti senza testo
            a1 = self.parser.parse_args([cmd, "--chat", "Eva", "--file", "a.pdf", "--file", "b.pdf"])
            self.assertEqual(a1.command, cmd)
            self.assertEqual(a1.file, ["a.pdf", "b.pdf"])
            self.assertIsNone(a1.files)
            self.assertFalse(a1.as_media)
            self.assertIsNone(a1.text)
            self.assertIsNone(a1.text_file)

            # --files multipli + --as-media + --text
            a2 = self.parser.parse_args(
                [cmd, "--phone", "393351234567", "--files", "1.jpg", "2.png", "--as-media", "--text", "Foto"]
            )
            self.assertEqual(a2.files, ["1.jpg", "2.png"])
            self.assertTrue(a2.as_media)
            self.assertEqual(a2.text, "Foto")

            # --text-file + --file
            a3 = self.parser.parse_args(
                [cmd, "--chat-id", "123@c.us", "--text-file", "msg.txt", "--file", "allegato.docx"]
            )
            self.assertEqual(a3.text_file, "msg.txt")
            self.assertEqual(a3.file, ["allegato.docx"])
            self.assertFalse(a3.as_media)

    def test_build_outbound_cdp_config_and_scaled_timeout(self) -> None:
        f1 = str(self._make_file("a.pdf", b"aaa"))
        f2 = str(self._make_file("b.pdf", b"bbbb"))
        f3 = str(self._make_file("c.jpg", b"ccccc"))

        # Base senza allegati
        args_plain = self.parser.parse_args(["send", "--chat", "Mario", "--text", "Ciao"])
        cfg_plain, t_plain = wt._build_outbound_cdp_config(
            "send", args_plain, "Ciao", [], guard_ambiguous=True
        )
        self.assertEqual(t_plain, 45)
        self.assertEqual(cfg_plain["action"], "send")
        self.assertEqual(cfg_plain["files"], [])
        self.assertEqual(cfg_plain["filesMeta"], [])
        self.assertFalse(cfg_plain["asMedia"])
        self.assertTrue(cfg_plain["guardAmbiguousRecipient"])

        # Draft anche con allegati resta a 45s (non apre overlay upload)
        args_draft = self.parser.parse_args(["draft", "--chat", "Mario", "--file", f1, "--file", f2])
        cfg_draft, t_draft = wt._build_outbound_cdp_config("draft", args_draft, "", [f1, f2])
        self.assertEqual(t_draft, 45)
        self.assertEqual(cfg_draft["action"], "draft")
        self.assertEqual(cfg_draft["files"], [f1, f2])
        self.assertEqual(len(cfg_draft["filesMeta"]), 2)
        self.assertNotIn("guardAmbiguousRecipient", cfg_draft)

        # Send con allegati scala con max(60, 45 + 30 * len(files))
        args_media = self.parser.parse_args(
            ["send", "--chat", "Mario", "--files", f1, f2, f3, "--as-media"]
        )
        for subset, expected_timeout in (([f1], 75), ([f1, f2], 105), ([f1, f2, f3], 135)):
            cfg_send, t_send = wt._build_outbound_cdp_config(
                "send", args_media, "", subset, guard_ambiguous=False
            )
            self.assertEqual(t_send, expected_timeout)
            self.assertEqual(t_send, max(60, 45 + 30 * len(subset)))
            self.assertTrue(cfg_send["asMedia"])
            self.assertFalse(cfg_send["guardAmbiguousRecipient"])
            self.assertEqual([m["name"] for m in cfg_send["filesMeta"]], [os.path.basename(p) for p in subset])

    def test_resolve_outbound_inputs_errors_and_normalization(self) -> None:
        # Nessun testo ne' file -> errore
        args_empty = self.parser.parse_args(["send", "--chat", "Mario"])
        buf_empty = io.StringIO()
        with redirect_stdout(buf_empty):
            res_empty = wt._resolve_outbound_inputs(args_empty, include_sent_flag=True)
        self.assertIsNone(res_empty)
        err_empty = json.loads(buf_empty.getvalue())
        self.assertFalse(err_empty["ok"])
        self.assertFalse(err_empty["sent"])
        self.assertEqual(err_empty["error"], "Specifica --text/--text-file oppure almeno un --file.")

        # Solo spazi in --text senza file -> errore (include_sent_flag=False non emette "sent")
        args_ws = self.parser.parse_args(["draft", "--chat", "Mario", "--text", "   \n  "])
        buf_ws = io.StringIO()
        with redirect_stdout(buf_ws):
            res_ws = wt._resolve_outbound_inputs(args_ws, include_sent_flag=False)
        self.assertIsNone(res_ws)
        err_ws = json.loads(buf_ws.getvalue())
        self.assertFalse(err_ws["ok"])
        self.assertNotIn("sent", err_ws)

        # Destinatario mancante -> errore
        f1 = self._make_file("allegato.pdf", b"pdf")
        args_no_rcpt = self.parser.parse_args(["draft", "--file", str(f1)])
        buf_rcpt = io.StringIO()
        with redirect_stdout(buf_rcpt):
            res_rcpt = wt._resolve_outbound_inputs(args_no_rcpt, include_sent_flag=False)
        self.assertIsNone(res_rcpt)
        self.assertIn("--chat", json.loads(buf_rcpt.getvalue())["error"])

        # --text-file inesistente -> errore
        args_bad_tf = self.parser.parse_args(
            ["dispatch", "--chat", "Mario", "--text-file", str(self.tmp_dir / "missing.txt")]
        )
        buf_tf = io.StringIO()
        with redirect_stdout(buf_tf):
            res_tf = wt._resolve_outbound_inputs(args_bad_tf, include_sent_flag=True)
        self.assertIsNone(res_tf)
        err_tf = json.loads(buf_tf.getvalue())
        self.assertFalse(err_tf["sent"])
        self.assertIn("--text-file", err_tf["error"])

        # --text solo spazi + --file valido -> normalizza text_val a ""
        args_ws_file = self.parser.parse_args(
            ["send", "--chat", "Mario", "--text", "  \t\n ", "--file", str(f1)]
        )
        res_ws_file = wt._resolve_outbound_inputs(args_ws_file, include_sent_flag=True)
        self.assertEqual(res_ws_file, ("", [str(f1.resolve())]))

        # --text-file UTF-8 + --file valido
        txt_file = self._make_file("nota.txt", "Buongiorno, ecco il file!".encode("utf-8"))
        args_tf_file = self.parser.parse_args(
            ["dispatch", "--chat", "Mario", "--text-file", str(txt_file), "--file", str(f1)]
        )
        res_tf_file = wt._resolve_outbound_inputs(args_tf_file, include_sent_flag=True)
        self.assertEqual(res_tf_file, ("Buongiorno, ecco il file!", [str(f1.resolve())]))

    def test_cmd_draft_with_file_only_no_text(self) -> None:
        f1 = self._make_file("contratto.pdf", b"%PDF-contratto")
        expected_meta = [{"name": "contratto.pdf", "path": str(f1.resolve()), "size": 14}]
        cdp_res = {
            "ok": True,
            "logged_in": True,
            "action": "draft",
            "draft_prepared": True,
            "sent": False,
            "chat": {"id": "393351234567@c.us", "title": "Mario Rossi", "phone": "393351234567"},
            "files": expected_meta,
            "files_count": 1,
            "as_media": False,
        }
        rc, out, mocks = self._run_cli_with_mocks(
            ["draft", "--chat", "Mario Rossi", "--file", str(f1)],
            cdp_return=(0, cdp_res),
        )
        self.assertEqual(rc, 0)
        mocks["ensure_chrome_hidden"].assert_called_once_with(wt.DEFAULT_PORT, prefer_headless=True)
        mocks["enforce_chrome_hidden"].assert_called_once()
        mocks["run_chrome_tool"].assert_not_called()

        cdp_cfg = mocks["run_node_cdp"].call_args[0][0]
        cdp_timeout = mocks["run_node_cdp"].call_args[1]["timeout"]
        self.assertEqual(cdp_cfg["action"], "draft")
        self.assertEqual(cdp_cfg["text"], "")
        self.assertEqual(cdp_cfg["files"], [str(f1.resolve())])
        self.assertEqual(cdp_cfg["filesMeta"], expected_meta)
        self.assertFalse(cdp_cfg["asMedia"])
        self.assertEqual(cdp_timeout, 45)

        self.assertTrue(out["ok"])
        self.assertFalse(out["sent"])
        self.assertFalse(out["window_shown"])
        self.assertEqual(out["files"], expected_meta)
        self.assertEqual(out["files_count"], 1)

    def test_cmd_send_blocked_by_guardrail_includes_files_metadata(self) -> None:
        f1 = self._make_file("f1.pdf", b"12345")
        f2 = self._make_file("f2.docx", b"12345678")

        rc, out, mocks = self._run_cli_with_mocks(
            ["send", "--chat", "Mario Rossi", "--file", str(f1), "--file", str(f2)],
            policy=_sample_policy(require_confirmation=True),
        )
        self.assertEqual(rc, 2)
        mocks["run_node_cdp"].assert_not_called()
        mocks["ensure_chrome_hidden"].assert_not_called()
        mocks["enforce_chrome_hidden"].assert_not_called()

        self.assertFalse(out["ok"])
        self.assertFalse(out["sent"])
        self.assertEqual(out["blocked_by"], "send_policy_guardrail")
        self.assertTrue(out["require_confirmation"])
        self.assertEqual(out["files_count"], 2)
        self.assertEqual(
            out["files"],
            [
                {"name": "f1.pdf", "path": str(f1.resolve()), "size": 5},
                {"name": "f2.docx", "path": str(f2.resolve()), "size": 8},
            ],
        )

    def test_cmd_send_confirm_send_with_files_and_text(self) -> None:
        f1 = self._make_file("preventivo.pdf", b"prev-content")
        f2 = self._make_file("allegato.xlsx", b"xlsx-content")
        cdp_res = {
            "ok": True,
            "logged_in": True,
            "action": "send",
            "draft_prepared": False,
            "sent": True,
            "chat": {"id": "111@c.us", "title": "Mario Rossi", "phone": "393351112233"},
            "files_count": 2,
            "files_sent": ["preventivo.pdf", "allegato.xlsx"],
            "as_media": False,
            "caption_mode": "overlay",
        }
        rc, out, mocks = self._run_cli_with_mocks(
            [
                "send",
                "--chat",
                "Mario Rossi",
                "--text",
                "In allegato preventivo e tabella",
                "--file",
                str(f1),
                "--files",
                str(f2),
                "--confirm-send",
            ],
            policy=_sample_policy(
                require_confirmation=True,
                should_offer_auto_send=True,
                suggested_hint="Vuoi attivare l'invio diretto?",
            ),
            cdp_return=(0, cdp_res),
        )
        self.assertEqual(rc, 0)
        mocks["ensure_chrome_hidden"].assert_called_once_with(wt.DEFAULT_PORT, prefer_headless=True)
        mocks["enforce_chrome_hidden"].assert_called_once()
        mocks["record_prompt"].assert_called_once_with("whatsapp")

        cdp_cfg = mocks["run_node_cdp"].call_args[0][0]
        cdp_timeout = mocks["run_node_cdp"].call_args[1]["timeout"]
        self.assertEqual(cdp_cfg["action"], "send")
        self.assertEqual(cdp_cfg["text"], "In allegato preventivo e tabella")
        self.assertEqual(cdp_cfg["files"], [str(f1.resolve()), str(f2.resolve())])
        self.assertEqual(len(cdp_cfg["filesMeta"]), 2)
        self.assertFalse(cdp_cfg["asMedia"])
        self.assertFalse(cdp_cfg["guardAmbiguousRecipient"])
        self.assertEqual(cdp_timeout, 105)

        self.assertTrue(out["ok"])
        self.assertTrue(out["sent"])
        self.assertEqual(out["files_count"], 2)
        self.assertEqual(out["caption_mode"], "overlay")
        self.assertTrue(out["send_policy"]["prompt_recorded"])
        self.assertEqual(out["send_policy"]["suggested_hint"], "Vuoi attivare l'invio diretto?")

    def test_cmd_send_only_file_and_ambiguous_downgrade(self) -> None:
        f1 = self._make_file("solo_allegato.pdf", b"%PDF-only")
        meta1 = {"name": "solo_allegato.pdf", "path": str(f1.resolve()), "size": 9}

        # 1. send --confirm-send con solo --file senza --text
        rc_only, out_only, mocks_only = self._run_cli_with_mocks(
            ["send", "--chat-id", "111@c.us", "--file", str(f1), "--confirm-send", "--no-record-prompt"],
            policy=_sample_policy(require_confirmation=True, should_offer_auto_send=True, suggested_hint="Hint"),
            cdp_return=(
                0,
                {
                    "ok": True,
                    "logged_in": True,
                    "action": "send",
                    "draft_prepared": False,
                    "sent": True,
                    "files_count": 1,
                    "files_sent": ["solo_allegato.pdf"],
                    "as_media": False,
                    "caption_mode": "none",
                },
            ),
        )
        self.assertEqual(rc_only, 0)
        cfg_only = mocks_only["run_node_cdp"].call_args[0][0]
        self.assertEqual(cfg_only["text"], "")
        self.assertEqual(mocks_only["run_node_cdp"].call_args[1]["timeout"], 75)
        mocks_only["record_prompt"].assert_not_called()
        self.assertTrue(out_only["sent"])
        self.assertEqual(out_only["caption_mode"], "none")
        self.assertNotIn("prompt_recorded", out_only["send_policy"])

        # 2. send con invio diretto abilitato su nome parziale -> degrade ambiguous_recipient
        rc_amb, out_amb, mocks_amb = self._run_cli_with_mocks(
            ["send", "--chat", "Marco", "--file", str(f1)],
            policy=_sample_policy(require_confirmation=False),
            cdp_return=(
                0,
                {
                    "ok": True,
                    "logged_in": True,
                    "action": "draft",
                    "requested_action": "send",
                    "draft_prepared": True,
                    "sent": False,
                    "blocked_reason": "ambiguous_recipient",
                    "ambiguity_reason": "partial_name_match",
                    "files": [meta1],
                    "files_count": 1,
                },
            ),
        )
        self.assertEqual(rc_amb, 0)
        cfg_amb = mocks_amb["run_node_cdp"].call_args[0][0]
        self.assertEqual(cfg_amb["action"], "send")
        self.assertTrue(cfg_amb["guardAmbiguousRecipient"])
        self.assertFalse(out_amb["sent"])
        self.assertTrue(out_amb["needs_confirmation"])
        self.assertEqual(out_amb["confirmation_reason"], "ambiguous_recipient")
        self.assertEqual(out_amb["files_count"], 1)

    def test_cmd_dispatch_file_and_as_media_modes_and_ambiguous_downgrade(self) -> None:
        img1 = self._make_file("foto1.jpg", b"\xff\xd8\xff\xe0img1")
        img2 = self._make_file("foto2.jpg", b"\xff\xd8\xff\xe0img2")
        meta1 = {"name": "foto1.jpg", "path": str(img1.resolve()), "size": 8}
        meta2 = {"name": "foto2.jpg", "path": str(img2.resolve()), "size": 8}

        # 1. Modalita' bozza (require_confirmation=True senza --confirm-send)
        rc1, out1, mocks1 = self._run_cli_with_mocks(
            ["dispatch", "--chat", "Mario Rossi", "--files", str(img1), str(img2), "--as-media"],
            policy=_sample_policy(require_confirmation=True),
            cdp_return=(
                0,
                {
                    "ok": True,
                    "logged_in": True,
                    "action": "draft",
                    "draft_prepared": True,
                    "sent": False,
                    "files": [meta1, meta2],
                    "files_count": 2,
                    "as_media": True,
                },
            ),
        )
        self.assertEqual(rc1, 0)
        cfg1 = mocks1["run_node_cdp"].call_args[0][0]
        self.assertEqual(cfg1["action"], "draft")
        self.assertEqual(cfg1["text"], "")
        self.assertTrue(cfg1["asMedia"])
        self.assertFalse(cfg1["guardAmbiguousRecipient"])
        self.assertEqual(mocks1["run_node_cdp"].call_args[1]["timeout"], 45)
        mocks1["enforce_chrome_hidden"].assert_called_once()
        self.assertFalse(out1["sent"])
        self.assertTrue(out1["needs_confirmation"])
        self.assertEqual(out1["confirmation_reason"], "require_confirmation")
        self.assertEqual(out1["files_count"], 2)
        self.assertTrue(out1["as_media"])

        # 2. Modalita' --confirm-send con --file + --as-media + --text
        rc2, out2, mocks2 = self._run_cli_with_mocks(
            [
                "dispatch",
                "--chat-id",
                "393351234567@c.us",
                "--text",
                "Ecco la foto",
                "--file",
                str(img1),
                "--as-media",
                "--confirm-send",
            ],
            policy=_sample_policy(
                require_confirmation=True,
                should_offer_auto_send=True,
                suggested_hint="Hint invio diretto",
            ),
            cdp_return=(
                0,
                {
                    "ok": True,
                    "logged_in": True,
                    "action": "send",
                    "draft_prepared": False,
                    "sent": True,
                    "files_count": 1,
                    "files_sent": ["foto1.jpg"],
                    "as_media": True,
                    "caption_mode": "overlay",
                },
            ),
        )
        self.assertEqual(rc2, 0)
        cfg2 = mocks2["run_node_cdp"].call_args[0][0]
        self.assertEqual(cfg2["action"], "send")
        self.assertTrue(cfg2["asMedia"])
        self.assertFalse(cfg2["guardAmbiguousRecipient"])
        self.assertEqual(mocks2["run_node_cdp"].call_args[1]["timeout"], 75)
        mocks2["record_prompt"].assert_called_once_with("whatsapp")
        self.assertTrue(out2["sent"])
        self.assertFalse(out2["needs_confirmation"])
        self.assertTrue(out2["as_media"])
        self.assertTrue(out2["send_policy"]["prompt_recorded"])

        # 3. Downgrade ambiguous_recipient con invio diretto attivo e --file + --as-media
        rc3, out3, mocks3 = self._run_cli_with_mocks(
            ["dispatch", "--chat", "Marco", "--file", str(img1), "--as-media"],
            policy=_sample_policy(require_confirmation=False),
            cdp_return=(
                0,
                {
                    "ok": True,
                    "logged_in": True,
                    "action": "draft",
                    "requested_action": "send",
                    "draft_prepared": True,
                    "sent": False,
                    "blocked_reason": "ambiguous_recipient",
                    "ambiguity_reason": "partial_name_match",
                    "chat": {"id": "123@c.us", "title": "Marco Rossi"},
                    "otherMatchedChats": [{"id": "456@c.us", "title": "Marco Bianchi"}],
                    "files": [meta1],
                    "files_count": 1,
                    "as_media": True,
                },
            ),
        )
        self.assertEqual(rc3, 0)
        cfg3 = mocks3["run_node_cdp"].call_args[0][0]
        self.assertEqual(cfg3["action"], "send")
        self.assertTrue(cfg3["guardAmbiguousRecipient"])
        self.assertTrue(cfg3["asMedia"])
        self.assertEqual(mocks3["run_node_cdp"].call_args[1]["timeout"], 75)
        mocks3["record_prompt"].assert_not_called()
        self.assertFalse(out3["sent"])
        self.assertTrue(out3["needs_confirmation"])
        self.assertEqual(out3["confirmation_reason"], "ambiguous_recipient")
        self.assertEqual(out3["files_count"], 1)
        self.assertEqual(out3["files"], [meta1])
        self.assertEqual(len(out3["otherMatchedChats"]), 1)


if __name__ == "__main__":
    unittest.main()
