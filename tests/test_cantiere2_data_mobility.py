#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tests/test_cantiere2_data_mobility.py
======================================
Test suite integrata per la certificazione del Cantiere L2-2 (Data Mobility & Integrazione Applicativa).

Copre e valida in modo deterministico e rigoroso tutti i moduli realizzati dagli operai 2A, 2B e 2C:

1. Specifica 2A - SQLite Engine (tools/sqlite_engine.py):
   - Ispezione schema ('inspect') su archivio_backoffice.sqlite (allievi_chitarra, pagamenti_lezioni,
     scadenziario_fornitori, commesse_lavori).
   - Esecuzione query SELECT con parametri binding (dizionario :chiave e posizionale ?).
   - Validazione keyword di sicurezza read-only (blocco INSERT/UPDATE/DROP/DELETE in query).
   - Blocco Salvavita Anti-Svuotamento:
     * Tentativo save_table_rows con 0 righe su tabella popolata (bloccato senza --force-destructive).
     * Tentativo DELETE FROM o DROP TABLE privo di WHERE (bloccato senza --force-destructive).
     * Mutazione valida (INSERT/UPDATE): creazione .bak e commit transazionale corretto.
     * Ripristino automatico e rollback da .bak in caso di eccezione a runtime.
   - Verifica interfaccia CLI (inspect, query, mutate).

2. Specifica 2B - Templates & Vision Prep (tools/template_filler.py, tools/pdf_vision_prep.py):
   - template_filler.py su .docx:
     * Sostituzione segnaposto {{TAG}} con ricombinazione 'broken runs'.
     * Tabella dinamica 1-a-N con clonazione XML profonda (copy.deepcopy(template_row._tr)).
   - template_filler.py su .xlsx:
     * Sostituzione segnaposto scalari e righe dinamiche con preservazione stili (font, fill, bordi).
   - Modalità batch con pattern di denominazione file (es. Contratto_{{CLIENTE}}_{{ID}}.docx).
   - pdf_vision_prep.py:
     * inspect: analisi metadati, numero pagine e ratio testo/scansione.
     * export-vision: rasterizzazione PNG nitida a 150 DPI in cartella temporanea.
     * split: estrazione pagine singole.
     * rotate: rotazione 90° e aggiornamento orientamento pagina.
   - Verifica CLI per template_filler e pdf_vision_prep.

3. Specifica 2C - Telegram, M365 & NAS (tools/telegram_inbox.py, tools/m365_contacts_connector.py, tools/nas_search.py):
   - telegram_inbox.py:
     * Algoritmo Smart Grouping temporale (finestra mobile 180s).
     * Creazione e simulazione pacchetto PKG_* con manifest.json e file allegati.
     * Ispezione (inspect) e archiviazione (mark-done --archive).
     * Verifica CLI simulate-package e list.
   - m365_contacts_connector.py:
     * Parsing vCard .vcf ed esportazione/conversione in CSV/XLSX.
     * Ricerca contatti con fuzzy matching e calcolo rilevanza.
     * Creazione bozza .eml con header RFC 822 'X-Unsent: 1'.
     * Creazione e parsing eventi iCalendar .ics RFC 5545.
   - nas_search.py:
     * Indicizzazione FTS5 (index) di directory multi-formato (.txt, .md, .csv, .json, .docx, .pdf, .eml).
     * Indicizzazione incrementale (salto file invariati).
     * Query full-text (search) con ranking BM25 e snippet contestuale.
     * Statistiche dell'indice FTS5 (stats) e verifica CLI.

Tutti i test operano in directory temporanee isolate e garantiscono il 100% di pulizia al termine.
"""

import os
import sys
import json
import shutil
import tempfile
import unittest
import subprocess
import datetime
from pathlib import Path
from unittest.mock import patch

# Configurazione encoding console Windows
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

# Definizione percorsi del repository
WORKSPACE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WORKSPACE_DIR))

# Import moduli Cantiere 2A
from tools.sqlite_engine import (
    inspect_db,
    execute_query,
    execute_mutate_sql,
    save_table_rows_from_grid,
    execute_mutate_payload,
    init_dogfood_db,
    create_db_backup,
    restore_db_backup,
    get_default_db_path
)

# Import moduli Cantiere 2B
from tools.template_filler import (
    fill_docx_template,
    fill_xlsx_template,
    fill_template,
    extract_tags,
    inspect_template,
    batch_fill_template
)
from tools.pdf_vision_prep import (
    inspect_pdf,
    export_vision_pages,
    split_pdf,
    rotate_pdf
)

# Import moduli Cantiere 2C
from tools.telegram_inbox import TelegramInboxManager
from tools.m365_contacts_connector import (
    parse_vcf_content,
    parse_vcf_file,
    generate_vcf,
    contacts_to_csv,
    parse_csv_contacts,
    search_contacts,
    create_m365_draft,
    create_ics,
    parse_ics_file,
    parse_ics_content
)
from tools.nas_search import NasSearchIndex, extract_text_from_file
from tools.workspace_paths import (
    collect_resolved_paths,
    get_archivio_backoffice_db,
    get_engine_root,
    get_indice_utente_md,
    get_memo_md,
    get_nas_search_index_db,
    get_profilo_azienda_json,
    get_profilo_azienda_md,
    get_segnalazioni_pendenti_json,
    get_user_backups_dir,
    get_user_config_dir,
    get_user_data_dir,
    get_user_manutentore_dir,
    get_user_procedure_dir,
    get_user_root,
    is_external_user_repo,
    resolve_engine_root_from_script,
)

# Dipendenze terze per generazione fixture di test
import docx
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
import pymupdf  # fitz
import email
from email import policy


# ==============================================================================
# 1. SPECIFICA 2A - TEST SUITE SQLITE ENGINE (tools/sqlite_engine.py)
# ==============================================================================

class TestCantiere2A_SqliteEngine(unittest.TestCase):
    """Test unitari ed integrati per tools/sqlite_engine.py."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_cantiere2a_sqlite_")
        self.temp_db_path = Path(self.temp_dir) / "archivio_test.sqlite"
        # Inizializza un database isolato con le 4 tabelle di dogfooding
        init_dogfood_db(str(self.temp_db_path))

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_01_inspect_tables_and_schema(self):
        """Verifica che inspect_db rilevi correttamente le 4 tabelle con schema e conteggi."""
        res = inspect_db(str(self.temp_db_path))
        self.assertTrue(res["success"])
        self.assertEqual(res["tables_count"], 4)
        tables = res["tables"]

        expected_tables = ["allievi_chitarra", "pagamenti_lezioni", "scadenziario_fornitori", "commesse_lavori"]
        for tbl in expected_tables:
            self.assertIn(tbl, tables)
            self.assertGreater(tables[tbl]["count"], 0)
            self.assertGreater(len(tables[tbl]["columns"]), 0)

        # Controllo specifico su colonne allievi_chitarra
        col_names = [c["name"] for c in tables["allievi_chitarra"]["columns"]]
        for expected_col in ["id", "nome_allievo", "livello", "tariffa_oraria", "email"]:
            self.assertIn(expected_col, col_names)

        # Test filtro singola tabella
        res_filter = inspect_db(str(self.temp_db_path), table_filter="scadenziario_fornitori")
        self.assertEqual(res_filter["tables_count"], 1)
        self.assertIn("scadenziario_fornitori", res_filter["tables"])

    def test_02_query_binding_positional_and_dictionary(self):
        """Verifica query SELECT sicura con binding posizionale e dizionario."""
        # 1. Binding posizionale (?)
        sql_pos = "SELECT * FROM allievi_chitarra WHERE tariffa_oraria >= ? ORDER BY id"
        res_pos = execute_query(str(self.temp_db_path), sql_pos, params=[35.0])
        self.assertTrue(res_pos["success"])
        self.assertGreater(res_pos["row_count"], 0)
        for r in res_pos["rows"]:
            self.assertGreaterEqual(r["tariffa_oraria"], 35.0)

        # 2. Binding dizionario (:chiave)
        sql_dict = "SELECT * FROM allievi_chitarra WHERE livello = :livello ORDER BY id"
        res_dict = execute_query(str(self.temp_db_path), sql_dict, params={"livello": "Avanzato"})
        self.assertTrue(res_dict["success"])
        self.assertEqual(res_dict["row_count"], 2)
        nomi = [r["nome_allievo"] for r in res_dict["rows"]]
        self.assertIn("Marco Rossi", nomi)
        self.assertIn("Matteo Ferrari", nomi)

    def test_03_query_forbidden_keywords_blocked(self):
        """Verifica che tentativi di mutazione nel comando read-only 'query' siano tassativamente bloccati."""
        dangerous_queries = [
            "INSERT INTO allievi_chitarra (nome_allievo) VALUES ('Infiltrato')",
            "UPDATE allievi_chitarra SET livello = 'Esperto'",
            "DELETE FROM pagamenti_lezioni WHERE id = 1",
            "DROP TABLE commesse_lavori",
            "ALTER TABLE allievi_chitarra ADD COLUMN hacker TEXT"
        ]
        for dq in dangerous_queries:
            with self.assertRaises(PermissionError):
                execute_query(str(self.temp_db_path), dq)

    def test_04_save_table_rows_empty_safety_blocked(self):
        """Verifica che il Blocco Salvavita Anti-Svuotamento rifiuti payload da 0 righe su tabelle popolate."""
        # Tentativo di salvare 0 righe su allievi_chitarra che contiene 8 record
        with self.assertRaises(ValueError) as ctx:
            save_table_rows_from_grid(str(self.temp_db_path), "allievi_chitarra", rows=[], force_destructive=False)
        self.assertIn("BLOCCO SALVAVITA ANTI-SVUOTAMENTO", str(ctx.exception))

        # Con force_destructive=True deve essere consentito
        res_force = save_table_rows_from_grid(str(self.temp_db_path), "allievi_chitarra", rows=[], force_destructive=True)
        self.assertTrue(res_force["success"])
        self.assertEqual(res_force["new_count"], 0)

    def test_05_mutate_destructive_safety_rules(self):
        """Verifica blocco query distruttive prive di WHERE o DROP TABLE non autorizzate."""
        # DROP TABLE non autorizzato
        with self.assertRaises(ValueError) as ctx1:
            execute_mutate_sql(str(self.temp_db_path), "DROP TABLE commesse_lavori", force_destructive=False)
        self.assertIn("BLOCCO SALVAVITA SQLITE", str(ctx1.exception))

        # DELETE FROM senza WHERE
        with self.assertRaises(ValueError) as ctx2:
            execute_mutate_sql(str(self.temp_db_path), "DELETE FROM scadenziario_fornitori;", force_destructive=False)
        self.assertIn("priva di clausola WHERE", str(ctx2.exception))

        # UPDATE senza WHERE
        with self.assertRaises(ValueError) as ctx3:
            execute_mutate_sql(str(self.temp_db_path), "UPDATE scadenziario_fornitori SET pagato = 1", force_destructive=False)
        self.assertIn("priva di clausola WHERE", str(ctx3.exception))

        # Esecuzione valida con WHERE
        res_valid = execute_mutate_sql(
            str(self.temp_db_path),
            "UPDATE scadenziario_fornitori SET pagato = 1 WHERE id = 1",
            force_destructive=False
        )
        self.assertTrue(res_valid["success"])
        self.assertEqual(res_valid["rows_affected"], 1)

    def test_06_mutate_valid_insert_update_and_backup(self):
        """Verifica mutazione valida, creazione .bak e commit transazionale."""
        backup_expected = str(self.temp_db_path) + ".bak"
        if os.path.exists(backup_expected):
            os.remove(backup_expected)

        sql_insert = """
        INSERT INTO allievi_chitarra (nome_allievo, livello, tariffa_oraria, email)
        VALUES (:nome, :livello, :tariffa, :email)
        """
        res_ins = execute_mutate_sql(
            str(self.temp_db_path),
            sql_insert,
            params={"nome": "Claudio Abbado", "livello": "Maestro", "tariffa": 60.0, "email": "abbado@musica.it"}
        )
        self.assertTrue(res_ins["success"])
        self.assertTrue(os.path.exists(backup_expected), "Il file .bak di backup preventivo deve esistere.")

        # Verifica che il dato sia stato inserito
        chk = execute_query(str(self.temp_db_path), "SELECT * FROM allievi_chitarra WHERE nome_allievo = 'Claudio Abbado'")
        self.assertEqual(chk["row_count"], 1)
        self.assertEqual(chk["rows"][0]["livello"], "Maestro")

    def test_07_mutate_rollback_and_restore_on_error(self):
        """Verifica rollback atomico e ripristino automatico dal backup .bak se la mutazione fallisce."""
        initial_count = execute_query(str(self.temp_db_path), "SELECT COUNT(*) as c FROM allievi_chitarra")["rows"][0]["c"]

        # Esegue istruzione errata che fallisce dopo eventuale BEGIN
        bad_sql = "INSERT INTO allievi_chitarra (id, nome_allievo) VALUES (1, 'Duplicato PK');"
        with self.assertRaises(RuntimeError) as ctx:
            execute_mutate_sql(str(self.temp_db_path), bad_sql)
        self.assertIn("BLOCCO SALVAVITA", str(ctx.exception))

        # Verifica integrità DB post-fallimento
        post_count = execute_query(str(self.temp_db_path), "SELECT COUNT(*) as c FROM allievi_chitarra")["rows"][0]["c"]
        self.assertEqual(initial_count, post_count)

    def test_08_cli_sqlite_engine(self):
        """Verifica esecuzione tramite interfaccia a riga di comando (CLI)."""
        cli_script = WORKSPACE_DIR / "tools" / "sqlite_engine.py"

        # 1. CLI inspect --pretty
        cmd_inspect = [sys.executable, str(cli_script), "inspect", str(self.temp_db_path), "--pretty"]
        out_insp = subprocess.run(cmd_inspect, capture_output=True, text=True, cwd=str(WORKSPACE_DIR))
        self.assertEqual(out_insp.returncode, 0)
        data_insp = json.loads(out_insp.stdout)
        self.assertTrue(data_insp["success"])
        self.assertEqual(data_insp["tables_count"], 4)

        # 2. CLI query con params JSON
        cmd_query = [
            sys.executable, str(cli_script), "query", str(self.temp_db_path),
            "--sql", "SELECT nome_allievo FROM allievi_chitarra WHERE livello = :liv",
            "--params", '{"liv": "Principiante"}',
            "--pretty"
        ]
        out_query = subprocess.run(cmd_query, capture_output=True, text=True, cwd=str(WORKSPACE_DIR))
        self.assertEqual(out_query.returncode, 0)
        data_query = json.loads(out_query.stdout)
        self.assertTrue(data_query["success"])
        self.assertGreater(data_query["row_count"], 0)

        # 3. CLI mutate distruttiva senza flag (deve fallire con returncode != 0)
        cmd_mutate_bad = [
            sys.executable, str(cli_script), "mutate", str(self.temp_db_path),
            "--sql", "DELETE FROM allievi_chitarra;"
        ]
        out_mutate_bad = subprocess.run(cmd_mutate_bad, capture_output=True, text=True, cwd=str(WORKSPACE_DIR))
        self.assertNotEqual(out_mutate_bad.returncode, 0)


# ==============================================================================
# 2. SPECIFICA 2B - TEMPLATES & VISION PREP (tools/template_filler.py, pdf_vision_prep.py)
# ==============================================================================

class TestCantiere2B_TemplatesAndVisionPrep(unittest.TestCase):
    """Test unitari per template_filler.py e pdf_vision_prep.py."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_cantiere2b_")
        self.temp_path = Path(self.temp_dir)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_01_docx_template_filling_broken_runs(self):
        """Verifica compilazione DOCX con broken runs ricombinati e segnaposto scalari."""
        doc = docx.Document()
        p1 = doc.add_paragraph()
        # Simula broken runs tipici generati da Word
        p1.add_run("Gentile Sig. ")
        r_part1 = p1.add_run("{{")
        r_part2 = p1.add_run("CLIENTE_NOME")
        r_part3 = p1.add_run("}}")
        r_part2.font.bold = True

        p2 = doc.add_paragraph()
        p2.add_run("Comunichiamo che il contratto n. ")
        p2.add_run("{{CONTRATTO_NUM}}")
        p2.add_run(" è approvato per l'importo di ")
        p2.add_run("{{IMPORTO_EUR}}")
        p2.add_run(" €.")

        template_file = self.temp_path / "modello_contratto.docx"
        doc.save(str(template_file))

        # Dati per il riempimento
        data = {
            "CLIENTE_NOME": "Mario Bianchi",
            "CONTRATTO_NUM": "CTR-2026/99",
            "IMPORTO_EUR": "1.250,00"
        }

        output_file = self.temp_path / "contratto_compilato.docx"
        out_res = fill_docx_template(template_file, data, output_file)
        self.assertTrue(Path(out_res).exists())

        # Ispezione del file generato
        res_doc = docx.Document(out_res)
        full_text = "\n".join(p.text for p in res_doc.paragraphs)
        self.assertIn("Mario Bianchi", full_text)
        self.assertIn("CTR-2026/99", full_text)
        self.assertIn("1.250,00 €", full_text)
        self.assertNotIn("{{CLIENTE_NOME}}", full_text)
        self.assertNotIn("{{", full_text)

    def test_02_docx_table_1_to_n_deep_xml_cloning(self):
        """Verifica espansione tabella 1-a-N con clonazione XML profonda (copy.deepcopy)."""
        doc = docx.Document()
        doc.add_paragraph("Fattura Dettagliata per il Cliente {{CLIENTE}}:")

        table = doc.add_table(rows=2, cols=4)
        # Riga 0: Intestazione
        hdr_cells = table.rows[0].cells
        hdr_cells[0].text = "Descrizione"
        hdr_cells[1].text = "Q.tà"
        hdr_cells[2].text = "Prezzo Unitario"
        hdr_cells[3].text = "Totale Riga"

        # Riga 1: Riga Template con segnaposto
        tpl_cells = table.rows[1].cells
        tpl_cells[0].text = "{{item.descrizione}}"
        tpl_cells[1].text = "{{item.qta}}"
        tpl_cells[2].text = "{{item.prezzo}}"
        tpl_cells[3].text = "{{item.totale}}"

        template_file = self.temp_path / "modello_tabella.docx"
        doc.save(str(template_file))

        data = {
            "CLIENTE": "Studio Legale Avv. Ghedini",
            "righe_tabella": [
                {"descrizione": "Lezione Chitarra Elettrica 1h", "qta": 4, "prezzo": "35,00 €", "totale": "140,00 €"},
                {"descrizione": "Manuale Teoria Musicale Vol. 1", "qta": 1, "prezzo": "22,50 €", "totale": "22,50 €"},
                {"descrizione": "Set Corde D'Addario EXL110", "qta": 2, "prezzo": "8,50 €", "totale": "17,00 €"}
            ]
        }

        output_file = self.temp_path / "tabella_compilata.docx"
        fill_docx_template(template_file, data, output_file)

        res_doc = docx.Document(str(output_file))
        self.assertEqual(len(res_doc.tables), 1)
        res_table = res_doc.tables[0]
        # 1 intestazione + 3 righe espanse = 4 righe totali
        self.assertEqual(len(res_table.rows), 4)

        # Controllo riga 1 generata
        row1_texts = [c.text for c in res_table.rows[1].cells]
        self.assertEqual(row1_texts[0], "Lezione Chitarra Elettrica 1h")
        self.assertEqual(row1_texts[1], "4")
        self.assertEqual(row1_texts[2], "35,00 €")
        self.assertEqual(row1_texts[3], "140,00 €")

        # Controllo riga 3 generata
        row3_texts = [c.text for c in res_table.rows[3].cells]
        self.assertEqual(row3_texts[0], "Set Corde D'Addario EXL110")
        self.assertEqual(row3_texts[3], "17,00 €")

    def test_03_xlsx_template_filling_and_styles(self):
        """Verifica compilazione template Excel con preservazione stili e ricalcolo valori."""
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Preventivo"

        ws["A1"] = "Cliente:"
        ws["B1"] = "{{CLIENTE}}"
        ws["B1"].font = Font(name="Calibri", size=14, bold=True, color="FF0000")
        ws["B1"].fill = PatternFill(start_color="FFFF99", end_color="FFFF99", fill_type="solid")

        ws["A2"] = "Sconto %:"
        ws["B2"] = "{{SCONTO}}"

        # Riga template tabella
        ws["A4"] = "Descrizione"
        ws["B4"] = "Importo"
        ws["A5"] = "{{item.voce}}"
        ws["B5"] = "{{item.costo}}"
        ws["B5"].number_format = "#,##0.00 €"

        template_xlsx = self.temp_path / "modello_preventivo.xlsx"
        wb.save(str(template_xlsx))

        data = {
            "CLIENTE": "Officine Meccaniche Srl",
            "SCONTO": 10,
            "righe": [
                {"voce": "Sostituzione Guarnizione Testata", "costo": 450.0},
                {"voce": "Rettifica Cilindro", "costo": 280.0},
                {"voce": "Manodopera Specializzata (ore 6)", "costo": 300.0}
            ]
        }

        output_xlsx = self.temp_path / "preventivo_compilato.xlsx"
        fill_xlsx_template(template_xlsx, data, output_xlsx)

        res_wb = openpyxl.load_workbook(str(output_xlsx))
        res_ws = res_wb["Preventivo"]

        self.assertEqual(res_ws["B1"].value, "Officine Meccaniche Srl")
        self.assertTrue(res_ws["B1"].font.bold)
        self.assertEqual(res_ws["B2"].value, 10)

        # Verifica espansione righe collezione
        self.assertEqual(res_ws["A5"].value, "Sostituzione Guarnizione Testata")
        self.assertEqual(res_ws["B5"].value, 450.0)
        self.assertEqual(res_ws["A6"].value, "Rettifica Cilindro")
        self.assertEqual(res_ws["B6"].value, 280.0)
        self.assertEqual(res_ws["A7"].value, "Manodopera Specializzata (ore 6)")
        self.assertEqual(res_ws["B7"].value, 300.0)

    def test_04_batch_fill_with_naming_pattern(self):
        """Verifica compilazione in serie (batch) con pattern di denominazione file."""
        doc = docx.Document()
        doc.add_paragraph("Attestato di frequenza per {{ALLIEVO}}, corso di {{CORSO}}.")
        tpl_path = self.temp_path / "attestato_tpl.docx"
        doc.save(str(tpl_path))

        records = [
            {"ALLIEVO": "Alessandro Volta", "ID": "101", "CORSO": "Elettromagnetismo"},
            {"ALLIEVO": "Guglielmo Marconi", "ID": "102", "CORSO": "Radiotelegrafia"},
            {"ALLIEVO": "Enrico Fermi", "ID": "103", "CORSO": "Fisica Nucleare"}
        ]

        batch_out_dir = self.temp_path / "attestati_generati"
        pattern = "Attestato_{{ALLIEVO}}_{{ID}}.docx"

        created_files = batch_fill_template(
            template_path=tpl_path,
            records_source=records,
            out_dir=batch_out_dir,
            filename_pattern=pattern
        )

        self.assertEqual(len(created_files), 3)
        expected_names = [
            "Attestato_Alessandro Volta_101.docx",
            "Attestato_Guglielmo Marconi_102.docx",
            "Attestato_Enrico Fermi_103.docx"
        ]
        for exp_name in expected_names:
            expected_file = batch_out_dir / exp_name
            self.assertTrue(expected_file.exists(), f"File atteso non trovato: {expected_file}")

    def test_05_pdf_inspect_and_metrics(self):
        """Verifica inspect_pdf su PDF sintetico generato a runtime."""
        pdf_path = self.temp_path / "documento_test.pdf"
        doc = pymupdf.open()
        p1 = doc.new_page(width=595, height=842)
        p1.insert_text((50, 100), "Relazione Tecnica di Progetto Cantiere 2", fontsize=16)
        p1.insert_text((50, 140), "Testo estraibile sufficiente per validare il ratio testo/scansione.", fontsize=11)
        doc.save(str(pdf_path))
        doc.close()

        res_insp = inspect_pdf(pdf_path)
        self.assertEqual(res_insp["total_pages"], 1)
        self.assertEqual(res_insp["summary"]["category"], "native")
        self.assertGreater(res_insp["summary"]["total_characters"], 0)
        self.assertEqual(res_insp["summary"]["scanned_pages_ratio"], 0.0)

    def test_06_pdf_export_vision_png_150dpi(self):
        """Verifica rasterizzazione export_vision_pages a 150 DPI in directory temporanea."""
        pdf_path = self.temp_path / "vision_source.pdf"
        doc = pymupdf.open()
        p1 = doc.new_page(width=595, height=842)
        p1.insert_text((50, 100), "Pagina 1 Vision Check", fontsize=20)
        p2 = doc.new_page(width=595, height=842)
        p2.insert_text((50, 100), "Pagina 2 Vision Check", fontsize=20)
        doc.save(str(pdf_path))
        doc.close()

        vision_out = self.temp_path / "vision_png"
        res_vis = export_vision_pages(pdf_path, out_dir=vision_out, dpi=150)

        self.assertEqual(res_vis["status"], "success")
        self.assertEqual(res_vis["exported_count"], 2)
        self.assertEqual(res_vis["dpi"], 150)

        for page_info in res_vis["pages"]:
            img_p = Path(page_info["image_path"])
            self.assertTrue(img_p.is_file())
            self.assertTrue(img_p.is_absolute())
            self.assertGreater(page_info["file_size_bytes"], 1000)
            self.assertGreater(page_info["width"], 1000)

    def test_07_pdf_split_and_rotate(self):
        """Verifica split_pdf e rotate_pdf su file PDF multi-pagina."""
        pdf_path = self.temp_path / "multi_pagine.pdf"
        doc = pymupdf.open()
        p1 = doc.new_page(width=595, height=842)
        p1.insert_text((50, 100), "PAGINA 1", fontsize=18)
        p2 = doc.new_page(width=595, height=842)
        p2.insert_text((50, 100), "PAGINA 2", fontsize=18)
        doc.save(str(pdf_path))
        doc.close()

        # Split: estrai solo pagina 2
        split_out = self.temp_path / "estratto_p2.pdf"
        res_split = split_pdf(pdf_path, pages_expr="2", output_path=split_out)
        self.assertEqual(res_split["status"], "success")
        self.assertTrue(split_out.exists())
        doc_sp = pymupdf.open(str(split_out))
        self.assertEqual(len(doc_sp), 1)
        doc_sp.close()

        # Rotate: ruota di 90 gradi
        rotate_out = self.temp_path / "ruotato_90.pdf"
        res_rot = rotate_pdf(pdf_path, angle=90, output_path=rotate_out)
        self.assertEqual(res_rot["status"], "success")
        self.assertTrue(rotate_out.exists())
        doc_rot = pymupdf.open(str(rotate_out))
        self.assertEqual(doc_rot[0].rotation, 90)
        doc_rot.close()

    def test_08_cli_template_filler_and_pdf_vision(self):
        """Verifica interfaccia CLI per template_filler e pdf_vision_prep."""
        # 1. CLI template_filler inspect
        doc = docx.Document()
        doc.add_paragraph("Tag di prova: {{NOME}}, {{COGNOME}}, {{RUOLO}}")
        doc_p = self.temp_path / "cli_tpl.docx"
        doc.save(str(doc_p))

        cli_tf = WORKSPACE_DIR / "tools" / "template_filler.py"
        cmd_tf = [sys.executable, str(cli_tf), "inspect", str(doc_p), "--json"]
        out_tf = subprocess.run(cmd_tf, capture_output=True, text=True, cwd=str(WORKSPACE_DIR))
        self.assertEqual(out_tf.returncode, 0)
        data_tf = json.loads(out_tf.stdout)
        self.assertIn("NOME", data_tf["tags"])
        self.assertIn("COGNOME", data_tf["tags"])

        # 2. CLI pdf_vision_prep inspect
        pdf_p = self.temp_path / "cli_pdf.pdf"
        d = pymupdf.open()
        p = d.new_page()
        p.insert_text((50, 50), "Test CLI PDF")
        d.save(str(pdf_p))
        d.close()

        cli_pdf = WORKSPACE_DIR / "tools" / "pdf_vision_prep.py"
        cmd_pdf = [sys.executable, str(cli_pdf), "inspect", str(pdf_p), "--json"]
        out_pdf = subprocess.run(cmd_pdf, capture_output=True, text=True, cwd=str(WORKSPACE_DIR))
        self.assertEqual(out_pdf.returncode, 0)
        data_pdf = json.loads(out_pdf.stdout)
        self.assertEqual(data_pdf["total_pages"], 1)
        self.assertEqual(data_pdf["summary"]["category"], "native")


# ==============================================================================
# 3. SPECIFICA 2C - TELEGRAM, M365 & NAS (telegram_inbox, m365_contacts, nas_search)
# ==============================================================================

class TestCantiere2C_TelegramM365Nas(unittest.TestCase):
    """Test unitari per telegram_inbox.py, m365_contacts_connector.py e nas_search.py."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_cantiere2c_")
        self.temp_path = Path(self.temp_dir)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_01_telegram_smart_grouping_window(self):
        """Verifica l'algoritmo di Smart Grouping temporale (finestra mobile 180s per sender)."""
        base_t = 1700000000
        raw_msgs = [
            {"sender_id": "111", "from": {"id": "111"}, "text": "Ciao Andrea", "date": base_t},
            {"sender_id": "111", "from": {"id": "111"}, "text": "Ti invio la foto del cantiere", "date": base_t + 45},
            {"sender_id": "222", "from": {"id": "222"}, "text": "Domanda orario lezione", "date": base_t + 50},
            {"sender_id": "111", "from": {"id": "111"}, "text": "Ecco anche il documento", "date": base_t + 110},
            # Messaggio dello stesso sender 111 dopo 400 secondi (> 180s dalla fine del gruppo precedente)
            {"sender_id": "111", "from": {"id": "111"}, "text": "Nuova richiesta separata", "date": base_t + 520}
        ]

        groups = TelegramInboxManager.group_raw_messages(raw_msgs, window_seconds=180)
        # Devono essere creati 3 gruppi:
        # Gruppo 1: Sender 111 (3 messaggi: base_t, +45, +110)
        # Gruppo 2: Sender 222 (1 messaggio: +50)
        # Gruppo 3: Sender 111 (1 messaggio: +520)
        self.assertEqual(len(groups), 3)
        self.assertEqual(len(groups[0]), 3)
        self.assertEqual(groups[1][0]["sender_id"], "222")
        self.assertEqual(len(groups[2]), 1)
        self.assertEqual(groups[2][0]["text"], "Nuova richiesta separata")

    def test_02_telegram_create_package_manifest_and_files(self):
        """Verifica creazione pacchetto atomico PKG_* con manifest.json e file allegati."""
        inbox_dir = self.temp_path / "Inbox_Telegram"
        mgr = TelegramInboxManager(inbox_dir)

        manifest = mgr.create_package(
            sender_name="Paolo Banchieri",
            sender_id="987654",
            sender_username="paolo_b",
            messages=["Buongiorno, invio preventivo firmato.", "Attendo conferma ricezione."],
            files_data=[
                {"filename": "preventivo_firmato.pdf", "content": b"%PDF-1.4 simulato", "type": "document"},
                {"filename": "foto_lavori.jpg", "content": b"JPEG DATA BINARY", "type": "photo"}
            ],
            notes="Richiesta urgente di presa in carico"
        )

        pkg_id = manifest["package_id"]
        self.assertTrue(pkg_id.startswith("PKG_"))
        self.assertIn("paolo_b", pkg_id)

        pkg_path = inbox_dir / pkg_id
        self.assertTrue(pkg_path.is_dir())
        self.assertTrue((pkg_path / "manifest.json").is_file())
        self.assertTrue((pkg_path / "preventivo_firmato.pdf").is_file())
        self.assertTrue((pkg_path / "foto_lavori.jpg").is_file())

        self.assertEqual(manifest["status"], "pending")
        self.assertEqual(manifest["messages_count"], 2)
        self.assertEqual(len(manifest["files"]), 2)

    def test_03_telegram_inspect_and_mark_done_archive(self):
        """Verifica inspect e archiviazione (mark-done --archive) di un package Telegram."""
        inbox_dir = self.temp_path / "Inbox_Telegram"
        mgr = TelegramInboxManager(inbox_dir)

        manifest = mgr.create_package(
            sender_name="Sara Neri",
            sender_id="555123",
            messages=["Invio quietanza F24"],
            files_data=[{"filename": "quietanza_f24.pdf", "content": b"PDF F24"}]
        )
        pkg_id = manifest["package_id"]

        # Inspect
        insp_data = mgr.inspect_package(pkg_id)
        self.assertIsNotNone(insp_data)
        self.assertEqual(insp_data["sender_name"], "Sara Neri")

        # Mark done con spostamento in Archivio
        updated = mgr.mark_done(pkg_id, note="Registrato in contabilità", archive=True)
        self.assertEqual(updated["status"], "archived")

        # Verifica che la cartella sia stata spostata in Archivio
        archived_pkg = inbox_dir / "Archivio" / pkg_id
        self.assertTrue(archived_pkg.is_dir())
        self.assertFalse((inbox_dir / pkg_id).exists())

    def test_04_telegram_cli_simulation_and_list(self):
        """Verifica comandi CLI simulate-package e list per telegram_inbox.py."""
        inbox_dir = self.temp_path / "Inbox_CLI"
        cli_tg = WORKSPACE_DIR / "tools" / "telegram_inbox.py"

        # Simula creazione package da CLI
        cmd_sim = [
            sys.executable, str(cli_tg), "simulate-package",
            "--sender", "Mario Ingegnere",
            "--username", "mario_ing",
            "--text", "Messaggio 1 dal cantiere",
            "--text", "Messaggio 2 dettagli armature",
            "--files", "disegno.dxf",
            "--inbox-dir", str(inbox_dir),
            "--json"
        ]
        out_sim = subprocess.run(cmd_sim, capture_output=True, text=True, cwd=str(WORKSPACE_DIR))
        self.assertEqual(out_sim.returncode, 0)
        data_sim = json.loads(out_sim.stdout)
        self.assertEqual(data_sim["sender_name"], "Mario Ingegnere")

        # Elenca package via CLI
        cmd_list = [sys.executable, str(cli_tg), "list", "--inbox-dir", str(inbox_dir), "--json"]
        out_list = subprocess.run(cmd_list, capture_output=True, text=True, cwd=str(WORKSPACE_DIR))
        self.assertEqual(out_list.returncode, 0)
        data_list = json.loads(out_list.stdout)
        self.assertEqual(len(data_list), 1)
        self.assertEqual(data_list[0]["sender_username"], "mario_ing")

    def test_05_m365_vcard_parse_generate_and_csv(self):
        """Verifica parsing vCard .vcf, generazione e conversione CSV."""
        vcf_content = """BEGIN:VCARD
VERSION:3.0
FN:Dott. Roberto Bianchi
N:Bianchi;Roberto;;Dott.;
ORG:Consulenze Finanziarie Srl
TITLE:Dottore Commercialista
EMAIL;TYPE=INTERNET,PREF:roberto.bianchi@studiob.it
EMAIL;TYPE=PEC:studiob@pec.it
TEL;TYPE=WORK,VOICE:+39 0422 123456
TEL;TYPE=CELL:+39 348 9988776
ADR;TYPE=WORK:;;Via Roma 10;Treviso;TV;31100;Italia
NOTE:P.IVA: 01928374650 - Codice Fiscale: BNCRBT75A01L407A
END:VCARD
"""
        contacts = parse_vcf_content(vcf_content)
        self.assertEqual(len(contacts), 1)
        c = contacts[0]
        self.assertEqual(c["fn"], "Dott. Roberto Bianchi")
        self.assertEqual(c["org"], "Consulenze Finanziarie Srl")
        self.assertEqual(c["primary_email"], "roberto.bianchi@studiob.it")
        self.assertEqual(c["pec"], "studiob@pec.it")
        self.assertEqual(c["piva"], "01928374650")
        self.assertEqual(c["cf"], "BNCRBT75A01L407A")

        # Conversione in CSV
        csv_file = self.temp_path / "contatti.csv"
        contacts_to_csv(contacts, csv_file)
        self.assertTrue(csv_file.exists())

        # Rilettura da CSV
        reloaded = parse_csv_contacts(csv_file)
        self.assertEqual(len(reloaded), 1)
        self.assertEqual(reloaded[0]["fn"], "Dott. Roberto Bianchi")
        self.assertEqual(reloaded[0]["primary_email"], "roberto.bianchi@studiob.it")

    def test_06_m365_search_contacts_fuzzy(self):
        """Verifica ricerca contatti con matching fuzzy multi-parametro."""
        sample_contacts = [
            {"fn": "Andrea Sergon", "family_name": "Sergon", "primary_email": "sergon.andrea@gmail.com", "primary_phone": "+39 340 111111", "org": "Studio Musicale", "piva": "IT12345678901", "note": "Chitarra e produzione"},
            {"fn": "Marco Rossi", "family_name": "Rossi", "primary_email": "marco.rossi@email.it", "primary_phone": "+39 340 1234567", "org": "Accademia Pop", "piva": "", "note": "Allievo conservatorio"},
            {"fn": "Sofia Bianchi", "family_name": "Bianchi", "primary_email": "sofia.b@gmail.com", "primary_phone": "+39 338 9876543", "org": "Acoustic Duo", "piva": "IT98765432109", "note": "Fingerpicking"}
        ]

        # Ricerca per email parziale
        res_email = search_contacts("sergon", sample_contacts)
        self.assertEqual(len(res_email), 1)
        self.assertEqual(res_email[0]["fn"], "Andrea Sergon")

        # Ricerca per P.IVA
        res_piva = search_contacts("98765432109", sample_contacts)
        self.assertEqual(len(res_piva), 1)
        self.assertEqual(res_piva[0]["fn"], "Sofia Bianchi")

        # Ricerca per parola chiave nelle note
        res_note = search_contacts("conservatorio", sample_contacts)
        self.assertEqual(len(res_note), 1)
        self.assertEqual(res_note[0]["fn"], "Marco Rossi")

    def test_07_m365_create_eml_draft_x_unsent(self):
        """Verifica generazione bozza .eml RFC 822 con header critico 'X-Unsent: 1'."""
        eml_out = self.temp_path / "bozza_preventivo.eml"
        allegato_dummy = self.temp_path / "allegato_test.txt"
        allegato_dummy.write_text("Contenuto file allegato per bozza email", encoding="utf-8")

        res_draft = create_m365_draft(
            subject="Preventivo Ristrutturazione Bagno",
            body="<p>Gentile Cliente,<br>in allegato il preventivo dettagliato.</p>",
            to_recipients=["cliente@example.com"],
            cc_recipients=["amministrazione@example.com"],
            attachments=[str(allegato_dummy)],
            out_eml_fallback=eml_out
        )

        self.assertEqual(res_draft["status"], "draft_created")
        self.assertTrue(res_draft["x_unsent"])
        self.assertTrue(eml_out.is_file())

        # Ispezione con il parser email standard di Python
        with open(eml_out, "rb") as f:
            msg = email.message_from_binary_file(f, policy=policy.default)

        self.assertEqual(msg["Subject"], "Preventivo Ristrutturazione Bagno")
        self.assertEqual(msg["To"], "cliente@example.com")
        self.assertEqual(msg["Cc"], "amministrazione@example.com")
        self.assertEqual(msg["X-Unsent"], "1", "Header X-Unsent: 1 tassativo per Outlook Desktop.")

        # Verifica presenza allegato
        attachments_found = [part.get_filename() for part in msg.iter_attachments()]
        self.assertIn("allegato_test.txt", attachments_found)

    def test_08_m365_create_and_parse_ics_calendar(self):
        """Verifica generazione e parsing eventi iCalendar (.ics RFC 5545)."""
        ics_out = self.temp_path / "lezione_chitarra.ics"
        ics_text = create_ics(
            summary="Lezione Chitarra: Tecnica Solista",
            dtstart="2026-11-20 17:30",
            dtend="2026-11-20 18:20",
            description="Lezione individuale con ripasso scale pentatoniche e sweep picking.",
            location="Studio Chitarra Treviso",
            organizer="andrea@sergon.it",
            attendees=["allievo@gmail.com"],
            output_path=ics_out
        )

        self.assertTrue(ics_out.is_file())
        self.assertIn("BEGIN:VCALENDAR", ics_text)
        self.assertIn("BEGIN:VEVENT", ics_text)
        self.assertIn("SUMMARY:Lezione Chitarra: Tecnica Solista", ics_text)
        self.assertIn("LOCATION:Studio Chitarra Treviso", ics_text)

        # Parsing dell'evento generato
        events = parse_ics_file(ics_out)
        self.assertEqual(len(events), 1)
        ev = events[0]
        self.assertEqual(ev["summary"], "Lezione Chitarra: Tecnica Solista")
        self.assertEqual(ev["location"], "Studio Chitarra Treviso")

    def test_09_nas_search_index_directory_and_incremental(self):
        """Verifica indicizzazione directory con vari formati di file e modalità incrementale."""
        nas_db = self.temp_path / "nas_test.sqlite"
        docs_dir = self.temp_path / "archivio_documenti"
        docs_dir.mkdir(parents=True, exist_ok=True)

        # Creazione file multi-formato
        (docs_dir / "nota_servizio.txt").write_text("Intervento manutenzione caldaia eseguito a regola d'arte.", encoding="utf-8")
        (docs_dir / "relazione.md").write_text("# Relazione Tecnica\nProgetto isolamento termico cappotto.", encoding="utf-8")
        (docs_dir / "prezzi.csv").write_text("Codice,Descrizione,Prezzo\nA01,Tubo Rame 14mm,12.50\nB02,Raccordo Ottone,4.20", encoding="utf-8")

        # Documento Word
        doc_w = docx.Document()
        doc_w.add_paragraph("Contratto d'appalto per ristrutturazione condominiale.")
        doc_w.save(str(docs_dir / "contratto_appalto.docx"))

        # Inizializza indicizzatore
        nas_idx = NasSearchIndex(nas_db)
        res_idx1 = nas_idx.index_directory(docs_dir, incremental=True, verbose=False)

        self.assertEqual(res_idx1["scanned"], 4)
        self.assertEqual(res_idx1["indexed"], 4)
        self.assertEqual(res_idx1["skipped_incremental"], 0)

        # Seconda indicizzazione immediata: tutti i file devono essere saltati
        res_idx2 = nas_idx.index_directory(docs_dir, incremental=True, verbose=False)
        self.assertEqual(res_idx2["scanned"], 4)
        self.assertEqual(res_idx2["indexed"], 0)
        self.assertEqual(res_idx2["skipped_incremental"], 4)

    def test_10_nas_search_fts5_bm25_and_snippets(self):
        """Verifica ricerca full-text FTS5 con calcolo score BM25 e snippet contestuale."""
        nas_db = self.temp_path / "nas_fts_test.sqlite"
        docs_dir = self.temp_path / "archivio_fts"
        docs_dir.mkdir(parents=True, exist_ok=True)

        (docs_dir / "fattura_termoidraulica.txt").write_text(
            "Fattura n. 441 per fornitura e installazione caldaia a condensazione ad alta efficienza energetica.",
            encoding="utf-8"
        )
        (docs_dir / "preventivo_infissi.txt").write_text(
            "Preventivo n. 88 per fornitura serramenti in PVC a doppio vetro con detrazione fiscale.",
            encoding="utf-8"
        )

        nas_idx = NasSearchIndex(nas_db)
        nas_idx.index_directory(docs_dir, incremental=False, verbose=False)

        # Ricerca per 'caldaia condensazione'
        results = nas_idx.search("caldaia condensazione")
        self.assertGreaterEqual(len(results), 1)
        top = results[0]
        self.assertEqual(top["filename"], "fattura_termoidraulica.txt")
        self.assertIn("«caldaia»", top["snippet"])
        self.assertIn("«condensazione»", top["snippet"])
        self.assertIsInstance(top["rank"], float)

        # Ricerca con filtro estensione
        res_txt = nas_idx.search("detrazione", ext_filter=[".txt"])
        self.assertEqual(len(res_txt), 1)
        self.assertEqual(res_txt[0]["filename"], "preventivo_infissi.txt")

    def test_11_nas_search_stats_and_cli(self):
        """Verifica stats dell'indice FTS5 e comandi CLI index, search e stats."""
        nas_db = self.temp_path / "nas_cli.sqlite"
        docs_dir = self.temp_path / "archivio_cli"
        docs_dir.mkdir(parents=True, exist_ok=True)
        (docs_dir / "report.txt").write_text("Report vendite autunno 2026", encoding="utf-8")

        cli_nas = WORKSPACE_DIR / "tools" / "nas_search.py"

        # 1. CLI index
        cmd_idx = [sys.executable, str(cli_nas), "index", str(docs_dir), "--db", str(nas_db), "--json"]
        out_idx = subprocess.run(cmd_idx, capture_output=True, text=True, cwd=str(WORKSPACE_DIR))
        self.assertEqual(out_idx.returncode, 0)
        data_idx = json.loads(out_idx.stdout)
        self.assertEqual(data_idx["indexed"], 1)

        # 2. CLI search
        cmd_srch = [sys.executable, str(cli_nas), "search", "vendite autunno", "--db", str(nas_db), "--json"]
        out_srch = subprocess.run(cmd_srch, capture_output=True, text=True, cwd=str(WORKSPACE_DIR))
        self.assertEqual(out_srch.returncode, 0)
        data_srch = json.loads(out_srch.stdout)
        self.assertEqual(len(data_srch), 1)
        self.assertEqual(data_srch[0]["filename"], "report.txt")

        # 3. CLI stats
        cmd_stats = [sys.executable, str(cli_nas), "stats", "--db", str(nas_db), "--json"]
        out_stats = subprocess.run(cmd_stats, capture_output=True, text=True, cwd=str(WORKSPACE_DIR))
        self.assertEqual(out_stats.returncode, 0)
        data_stats = json.loads(out_stats.stdout)
        self.assertEqual(data_stats["total_documents"], 1)
        self.assertIn(".txt", data_stats["by_extension"])


# ==============================================================================
# 4. SPECIFICA 2D - WORKSPACE PATHS & MOBILITÀ DATI DUAL-REPO FRATELLI
# ==============================================================================

class TestCantiere2D_WorkspacePathsDualRepo(unittest.TestCase):
    """Test unitari e di integrazione per tools/workspace_paths.py e Dual-Repo Fratelli."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_cantiere2d_dualrepo_")
        self.temp_path = Path(self.temp_dir)
        self._clean_env = {
            k: v for k, v in os.environ.items()
            if k not in ("BACKOFFICE_USER_DIR", "BACKOFFICE_ENGINE_DIR")
        }

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _create_engine_dir(self, parent: Path, name: str = "back-office-agents-suite") -> Path:
        engine_dir = parent / name
        (engine_dir / "Procedure" / "_sistema").mkdir(parents=True, exist_ok=True)
        return engine_dir

    def test_01_sibling_discovery_markers_and_deterministic_order(self):
        """Verifica discovery sorelle back-office-utente-*, marker multipli, ordine e pin."""
        with patch.dict(os.environ, self._clean_env, clear=True):
            # 1a. Ordinamento deterministico lowercase + ignore cartella senza marker
            group_a = self.temp_path / "group_a"
            engine_a = self._create_engine_dir(group_a)

            empty_sib = group_a / "back-office-utente-00-empty"
            empty_sib.mkdir(parents=True)

            zeta_sib = group_a / "back-office-utente-zeta"
            zeta_sib.mkdir(parents=True)
            (zeta_sib / ".backoffice-user.json").write_text('{"client": "zeta"}', encoding="utf-8")

            alpha_sib = group_a / "back-office-utente-alpha"
            (alpha_sib / "procedure").mkdir(parents=True)
            (alpha_sib / "procedure" / "INDICE_UTENTE.md").write_text("# INDICE\n", encoding="utf-8")

            resolved = get_user_root(engine_root=engine_a)
            self.assertEqual(resolved, alpha_sib.resolve())
            self.assertTrue(is_external_user_repo(engine_root=engine_a))

            # 1b. Verifica singolo marker config/profilo_azienda.json
            group_b = self.temp_path / "group_b"
            engine_b = self._create_engine_dir(group_b)
            prof_sib = group_b / "back-office-utente-rossi"
            (prof_sib / "config").mkdir(parents=True)
            (prof_sib / "config" / "profilo_azienda.json").write_text("{}", encoding="utf-8")
            self.assertEqual(get_user_root(engine_root=engine_b), prof_sib.resolve())

            # 1c. Verifica singolo marker .backoffice-user.json
            group_c = self.temp_path / "group_c"
            engine_c = self._create_engine_dir(group_c)
            marker_sib = group_c / "back-office-utente-bianchi"
            marker_sib.mkdir(parents=True)
            (marker_sib / ".backoffice-user.json").write_text("{}", encoding="utf-8")
            self.assertEqual(get_user_root(engine_root=engine_c), marker_sib.resolve())

            # 1d. Pin opzionale .backoffice_workspace.json (relativo e assoluto) ha precedenza sulle sorelle
            pinned_rel = group_a / "utente-pinned-rel"
            pinned_rel.mkdir(parents=True)
            pin_file = engine_a / ".backoffice_workspace.json"
            pin_file.write_text(json.dumps({"user_root": "../utente-pinned-rel"}), encoding="utf-8")
            self.assertEqual(get_user_root(engine_root=engine_a), pinned_rel.resolve())

            pinned_abs = self.temp_path / "utente-pinned-abs"
            pinned_abs.mkdir(parents=True)
            pin_file.write_text(json.dumps({"user_dir": str(pinned_abs)}), encoding="utf-8")
            self.assertEqual(get_user_root(engine_root=engine_a), pinned_abs.resolve())

    def test_02_generic_sibling_with_backoffice_user_json(self):
        """Verifica discovery in seconda passa di una cartella sorella generica con .backoffice-user.json."""
        with patch.dict(os.environ, self._clean_env, clear=True):
            group_dir = self.temp_path / "generic_group"
            engine_dir = self._create_engine_dir(group_dir)

            generic_sib = group_dir / "azienda-dati-clienti"
            generic_sib.mkdir(parents=True)
            (generic_sib / ".backoffice-user.json").write_text('{"schema": 1}', encoding="utf-8")

            self.assertEqual(get_user_root(engine_root=engine_dir), generic_sib.resolve())
            self.assertTrue(is_external_user_repo(engine_root=engine_dir))

            # Se appare una sorella standard back-office-utente-* con marker, ha la precedenza (prima passa)
            pref_sib = group_dir / "back-office-utente-zeta"
            (pref_sib / "config").mkdir(parents=True)
            (pref_sib / "config" / "profilo_azienda.json").write_text("{}", encoding="utf-8")
            self.assertEqual(get_user_root(engine_root=engine_dir), pref_sib.resolve())

    def test_03_env_overrides_user_and_engine_dir(self):
        """Verifica override tramite BACKOFFICE_USER_DIR e BACKOFFICE_ENGINE_DIR."""
        group_dir = self.temp_path / "env_group"
        engine_dir = self._create_engine_dir(group_dir)
        sibling_dir = group_dir / "back-office-utente-sergon"
        (sibling_dir / "procedure" / "PROC-001").mkdir(parents=True)
        (sibling_dir / ".backoffice-user.json").write_text("{}", encoding="utf-8")
        dummy_script = sibling_dir / "procedure" / "PROC-001" / "engine.py"
        dummy_script.write_text("# dummy", encoding="utf-8")

        # Pin presente nell'engine ma sovrascritto da BACKOFFICE_USER_DIR
        pinned_dir = group_dir / "utente-pinned"
        pinned_dir.mkdir(parents=True)
        (engine_dir / ".backoffice_workspace.json").write_text(
            json.dumps({"user_root": "../utente-pinned"}), encoding="utf-8"
        )

        env_user = self.temp_path / "override_user_repo"
        env_user.mkdir(parents=True)
        env_engine = self._create_engine_dir(self.temp_path, name="override_engine_repo")

        # Senza env var: resolve_engine_root_from_script trova engine_dir dalla sorella
        with patch.dict(os.environ, self._clean_env, clear=True):
            self.assertEqual(resolve_engine_root_from_script(dummy_script), engine_dir.resolve())

        # Con BACKOFFICE_USER_DIR e BACKOFFICE_ENGINE_DIR
        env_override = dict(self._clean_env)
        env_override["BACKOFFICE_USER_DIR"] = str(env_user)
        env_override["BACKOFFICE_ENGINE_DIR"] = str(env_engine)
        with patch.dict(os.environ, env_override, clear=True):
            self.assertEqual(get_engine_root(), env_engine.resolve())
            self.assertEqual(resolve_engine_root_from_script(dummy_script), env_engine.resolve())
            self.assertEqual(get_user_root(engine_root=engine_dir), env_user.resolve())
            self.assertTrue(is_external_user_repo(engine_root=engine_dir))

    def test_04_fallback_to_local_utente_when_no_siblings_or_env(self):
        """Verifica fallback su engine_root / 'utente' in assenza di sorelle, pin o env var."""
        group_dir = self.temp_path / "fallback_group"
        engine_dir = self._create_engine_dir(group_dir)
        # Cartella sorella priva di qualsiasi marker valido (non deve essere scelta)
        (group_dir / "back-office-utente-senza-marker").mkdir(parents=True)
        (group_dir / "altra-cartella").mkdir(parents=True)

        with patch.dict(os.environ, self._clean_env, clear=True):
            resolved = get_user_root(engine_root=engine_dir)
            self.assertEqual(resolved, (engine_dir / "utente").resolve())
            self.assertFalse(is_external_user_repo(engine_root=engine_dir))

            paths_map = collect_resolved_paths(engine_root=engine_dir)
            self.assertFalse(paths_map["is_external_user_repo"])
            self.assertEqual(Path(paths_map["user_root"]), (engine_dir / "utente").resolve())

    def test_05_tools_resolve_paths_in_sibling_repo(self):
        """Verifica risoluzione path su repo fratello per workspace_paths, sqlite_engine, nas_search e telegram_inbox."""
        group_dir = self.temp_path / "tools_group"
        engine_dir = self._create_engine_dir(group_dir)
        sibling_dir = group_dir / "back-office-utente-acme"
        (sibling_dir / "config").mkdir(parents=True)
        (sibling_dir / "data" / "indices").mkdir(parents=True)
        (sibling_dir / "procedure").mkdir(parents=True)
        (sibling_dir / "manutentore").mkdir(parents=True)
        (sibling_dir / "backups").mkdir(parents=True)
        (sibling_dir / "runtime" / "inbox_telegram").mkdir(parents=True)

        (sibling_dir / ".backoffice-user.json").write_text('{"name": "acme"}', encoding="utf-8")

        nas_db_file = sibling_dir / "data" / "indices" / "nas_search_index.sqlite"
        archivio_db_file = sibling_dir / "data" / "archivio_backoffice.sqlite"
        archivio_db_file.write_bytes(b"")
        nas_db_file.write_bytes(b"")

        profilo_file = sibling_dir / "config" / "profilo_azienda.json"
        profilo_payload = {
            "azienda": {"ragione_sociale": "ACME Srl"},
            "fonti_dati_percorsi": {
                "telegram_cassetto": {
                    "bot_token": "999888:SIBLING_DUAL_REPO_TOKEN"
                }
            },
        }
        profilo_file.write_text(json.dumps(profilo_payload), encoding="utf-8")

        with patch.dict(os.environ, self._clean_env, clear=True):
            self.assertEqual(get_nas_search_index_db(engine_root=engine_dir), nas_db_file.resolve())
            self.assertEqual(get_archivio_backoffice_db(engine_root=engine_dir), archivio_db_file.resolve())
            self.assertEqual(get_profilo_azienda_json(engine_root=engine_dir), profilo_file.resolve())
            self.assertEqual(get_profilo_azienda_md(engine_root=engine_dir), (sibling_dir / "config" / "PROFILO_AZIENDA.md").resolve())
            self.assertEqual(get_memo_md(engine_root=engine_dir), (sibling_dir / "config" / "MEMO.md").resolve())
            self.assertEqual(get_indice_utente_md(engine_root=engine_dir), (sibling_dir / "procedure" / "INDICE_UTENTE.md").resolve())
            self.assertEqual(
                get_segnalazioni_pendenti_json(engine_root=engine_dir),
                (sibling_dir / "manutentore" / "SEGNALAZIONI_PENDENTI.json").resolve(),
            )
            self.assertEqual(get_user_config_dir(engine_root=engine_dir), (sibling_dir / "config").resolve())
            self.assertEqual(get_user_procedure_dir(engine_root=engine_dir), (sibling_dir / "procedure").resolve())
            self.assertEqual(get_user_manutentore_dir(engine_root=engine_dir), (sibling_dir / "manutentore").resolve())
            self.assertEqual(get_user_data_dir(engine_root=engine_dir), (sibling_dir / "data").resolve())
            self.assertEqual(get_user_backups_dir(engine_root=engine_dir), (sibling_dir / "backups").resolve())

        # Verifica in-process su sqlite_engine.get_default_db_path() e subprocess pulito per moduli con binding a import-time
        sub_env = dict(self._clean_env)
        sub_env["BACKOFFICE_ENGINE_DIR"] = str(engine_dir)
        sub_env["PYTHONPATH"] = str(WORKSPACE_DIR)

        with patch.dict(os.environ, sub_env, clear=True):
            old_cwd = os.getcwd()
            try:
                os.chdir(str(engine_dir))
                self.assertEqual(Path(get_default_db_path()).resolve(), archivio_db_file.resolve())
            finally:
                os.chdir(old_cwd)

        probe_code = (
            "import json; "
            "from tools import telegram_inbox, sqlite_engine, nas_search; "
            "print(json.dumps({"
            "'inbox': str(telegram_inbox.DEFAULT_INBOX_DIR.resolve()), "
            "'profile': str(telegram_inbox._resolve_profile_file().resolve()), "
            "'token': telegram_inbox.get_telegram_token(), "
            "'sqlite_default': str(sqlite_engine.get_default_db_path()), "
            "'nas_default': str(nas_search.DEFAULT_INDEX_DB.resolve())"
            "}))"
        )
        proc = subprocess.run(
            [sys.executable, "-c", probe_code],
            capture_output=True,
            text=True,
            cwd=str(engine_dir),
            env=sub_env,
            encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, f"Subprocess dual-repo probe fallito: {proc.stderr}")
        probed = json.loads(proc.stdout)
        self.assertEqual(Path(probed["inbox"]).resolve(), (sibling_dir / "runtime" / "inbox_telegram").resolve())
        self.assertEqual(Path(probed["profile"]).resolve(), profilo_file.resolve())
        self.assertEqual(probed["token"], "999888:SIBLING_DUAL_REPO_TOKEN")
        self.assertEqual(Path(probed["sqlite_default"]).resolve(), archivio_db_file.resolve())
        self.assertEqual(Path(probed["nas_default"]).resolve(), nas_db_file.resolve())

        # Verifica risoluzione dinamica a runtime su cambio BACKOFFICE_USER_DIR per telegram_inbox e m365_contacts_connector
        dynamic_user = self.temp_path / "dynamic_user_runtime"
        (dynamic_user / "config").mkdir(parents=True)
        env_dyn = dict(self._clean_env)
        env_dyn["BACKOFFICE_USER_DIR"] = str(dynamic_user)
        with patch.dict(os.environ, env_dyn, clear=True):
            mgr_dyn = TelegramInboxManager()
            self.assertEqual(
                mgr_dyn.inbox_dir.resolve(),
                (dynamic_user / "runtime" / "inbox_telegram").resolve(),
            )
            # Verifica percorso_inbox con URI runtime:// in profilo_azienda.json
            (dynamic_user / "config" / "profilo_azienda.json").write_text(
                json.dumps({"canali_comunicazione": {"telegram": {"percorso_inbox": "runtime://custom_tg"}}}),
                encoding="utf-8",
            )
            mgr_uri = TelegramInboxManager()
            self.assertEqual(
                mgr_uri.inbox_dir.resolve(),
                (dynamic_user / "runtime" / "custom_tg").resolve(),
            )
            # Verifica m365_contacts_connector default su runtime/bozze_email
            res_bozza = create_m365_draft(
                subject="Test Runtime Bozze",
                body="Contenuto test",
                to_recipients=["dest@example.com"],
            )
            bozza_path = Path(res_bozza["eml_path"]).resolve()
            self.assertTrue(bozza_path.is_file())
            self.assertEqual(bozza_path.parent, (dynamic_user / "runtime" / "bozze_email").resolve())


# ==============================================================================
# MAIN TEST RUNNER
# ==============================================================================

if __name__ == "__main__":
    suite = unittest.TestSuite()
    suite.addTest(unittest.defaultTestLoader.loadTestsFromTestCase(TestCantiere2A_SqliteEngine))
    suite.addTest(unittest.defaultTestLoader.loadTestsFromTestCase(TestCantiere2B_TemplatesAndVisionPrep))
    suite.addTest(unittest.defaultTestLoader.loadTestsFromTestCase(TestCantiere2C_TelegramM365Nas))
    suite.addTest(unittest.defaultTestLoader.loadTestsFromTestCase(TestCantiere2D_WorkspacePathsDualRepo))

    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
