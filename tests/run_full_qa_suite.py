#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tests/run_full_qa_suite.py
================================================================================
🏛️  ORCHESTRATORE E RUNNER DELLA SUITE DI COLLAUDO QA COMPLETA (CANTIERI 1..5)
================================================================================

Esegue in sequenza controllata tutti i banchi di prova unitari, di integrazione
e di simulazione end-to-end definiti nel Masterplan Esecutivo:

  1. tests/test_cantiere1_fisco_pec_sepa.py        (Livello A: Fisco, PEC, SEPA, BI)
  2. tests/test_cantiere2_data_mobility.py         (Livello A: SQLite, Templates, Telegram, M365, NAS)
  3. tests/test_cantiere3_server3016.py            (Livello B: Viewers HTML, Router :3016, API, SSE)
  4. tests/test_cantiere4_onboarding_manutentore.py(Livello A: SYS-000, Profilo, Telemetria, Costi)
  5. tests/test_cantiere5_demo_ab.py               (Livello D: Sandbox A/B, PROC-003, Playbook 20min)
  + Autodiscovery di tutti i moduli `tests/test_*.py` (Watcher, Memoria, Telegram, Vault, ecc.)

Caratteristiche:
- Misurazione esatta dei tempi di esecuzione per singolo cantiere e globale
- Cattura granulare di: eseguiti, superati, falliti, errori, saltati
- Tabella di riepilogo terminale ad alta leggibilità con emoji e metriche chiare
- Compatibilità sia standalone (CLI avanzata) sia via `python -m unittest`
- Modalità di esecuzione: In-Process (veloce e dettagliata) o Subprocess (isolamento totale)
- Restituisce exit code 0 se il 100% dei test passa, 1 in caso contrario
"""

import sys
import os
import time
import argparse
import unittest
import importlib
import subprocess
from pathlib import Path

# Configurazione UTF-8 per console Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

# Percorsi radice del progetto
WORKSPACE_DIR = Path(__file__).resolve().parent.parent
TESTS_DIR = WORKSPACE_DIR / "tests"

if str(WORKSPACE_DIR) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_DIR))

# Metadati completi dei banchi di prova dei 5 Cantieri
CANTIERI_SPEC = [
    {
        "id": "CANTIERE-1",
        "number": 1,
        "name": "Fisco, PEC, SEPA & Pubblica Utilità",
        "level": "Livello A",
        "module_name": "tests.test_cantiere1_fisco_pec_sepa",
        "file_name": "test_cantiere1_fisco_pec_sepa.py",
        "description": "FatturaPA .p7m, quadratura IVA, PEC daticert/postacert, IBAN/CF, SEPA pain.001, Banca d'Italia",
    },
    {
        "id": "CANTIERE-2",
        "number": 2,
        "name": "Data Mobility, Templates & Connettori PMI",
        "level": "Livello A",
        "module_name": "tests.test_cantiere2_data_mobility",
        "file_name": "test_cantiere2_data_mobility.py",
        "description": "SQLite engine, salvavita anti-svuotamento, Word/Excel template, PDF Vision prep, Telegram, M365, NAS search",
    },
    {
        "id": "CANTIERE-3",
        "number": 3,
        "name": "Suite Documenti :3016, Router, Viewers & SSE",
        "level": "Livello B",
        "module_name": "tests.test_cantiere3_server3016",
        "file_name": "test_cantiere3_server3016.py",
        "description": "FatturaPA viewer, SEPA viewer, SQLite live grid, Split-view, router server.mjs, API REST, SSE live reload",
    },
    {
        "id": "CANTIERE-4",
        "number": 4,
        "name": "Onboarding SYS-000, Profilo & Manutentore",
        "level": "Livello A",
        "module_name": "tests.test_cantiere4_onboarding_manutentore",
        "file_name": "test_cantiere4_onboarding_manutentore.py",
        "description": "Quickboot azienda, schema profilo JSON, lazy-discovery, telemetria manutentore, casi studio, ROI report",
    },
    {
        "id": "CANTIERE-5",
        "number": 5,
        "name": "Demo Sandbox A/B Termoidraulica Rossi & PROC-003",
        "level": "Livello D",
        "module_name": "tests.test_cantiere5_demo_ab",
        "file_name": "test_cantiere5_demo_ab.py",
        "description": "Atto 1 Telegram + DDT/fattura reconcile, Atto 2 controllo PMI 12 regole, distinta pain.001, bozze EML, playbook",
    },
]


def discover_all_specs(only_cantieri=False, cantieri_filter=None, name_filter=""):
    """Restituisce i 5 cantieri storici + tutti i restanti tests/test_*.py in ordine deterministico."""
    specs = list(CANTIERI_SPEC)
    if not only_cantieri and not cantieri_filter:
        known_files = {c["file_name"] for c in CANTIERI_SPEC}
        extra_idx = 1
        for p in sorted(TESTS_DIR.glob("test_*.py")):
            if p.name in known_files:
                continue
            stem = p.stem
            specs.append(
                {
                    "id": f"MOD-{extra_idx:02d}",
                    "number": 100 + extra_idx,
                    "name": stem.replace("test_", "").replace("_", " ").title(),
                    "level": "Unit/Int",
                    "module_name": f"tests.{stem}",
                    "file_name": p.name,
                    "description": f"Suite modulo {p.name}",
                }
            )
            extra_idx += 1
    if cantieri_filter:
        specs = [c for c in specs if c["number"] in cantieri_filter]
    if name_filter:
        nf = name_filter.strip().lower()
        specs = [c for c in specs if nf in c["file_name"].lower() or nf in c["name"].lower() or nf in c["id"].lower()]
    return specs


def build_full_suite(cantieri_filter=None):
    """Costruisce un TestSuite aggregato compatibile con unittest standard."""
    loader = unittest.TestLoader()
    master_suite = unittest.TestSuite()

    for item in discover_all_specs(cantieri_filter=cantieri_filter):
        try:
            mod = importlib.import_module(item["module_name"])
            suite = loader.loadTestsFromModule(mod)
            master_suite.addTest(suite)
        except Exception as e:
            print(f"⚠️ Errore durante il caricamento del modulo {item['module_name']}: {e}", file=sys.stderr)

    return master_suite


def load_tests(loader, tests, pattern):
    """Hook standard per l'integrazione con `python -m unittest tests/run_full_qa_suite.py`."""
    return build_full_suite()


class CustomStreamCollector:
    """Collettore trasparente di output stdout/stderr per esecuzioni silenziose o verbosi."""
    def __init__(self, forward=False):
        self.forward = forward
        self.buffer = []

    def write(self, s):
        self.buffer.append(s)
        if self.forward:
            sys.stdout.write(s)
            sys.stdout.flush()

    def flush(self):
        if self.forward:
            sys.stdout.flush()

    def get_output(self):
        return "".join(self.buffer)


def run_suite_in_process(spec, verbosity=1):
    """Esegue un singolo cantiere in-process con TestRunner e cattura metriche."""
    loader = unittest.TestLoader()
    try:
        mod = importlib.import_module(spec["module_name"])
        suite = loader.loadTestsFromModule(mod)
    except Exception as e:
        return {
            "success": False,
            "tests_run": 0,
            "passed": 0,
            "failures": 1,
            "errors": 1,
            "skipped": 0,
            "elapsed": 0.0,
            "details": f"Import error: {e}",
        }

    stream = CustomStreamCollector(forward=(verbosity >= 2))
    runner = unittest.TextTestRunner(stream=stream, verbosity=verbosity)

    t0 = time.perf_counter()
    result = runner.run(suite)
    elapsed = time.perf_counter() - t0

    failures = len(result.failures)
    errors = len(result.errors)
    skipped = len(result.skipped)
    tests_run = result.testsRun
    passed = tests_run - failures - errors

    success = result.wasSuccessful()
    output_text = stream.get_output()

    return {
        "success": success,
        "tests_run": tests_run,
        "passed": passed,
        "failures": failures,
        "errors": errors,
        "skipped": skipped,
        "elapsed": elapsed,
        "details": output_text,
    }


def run_suite_in_subprocess(spec, verbosity=1):
    """Esegue un singolo cantiere in un sottoprocesso Python dedicato (isolamento completo)."""
    script_path = str(TESTS_DIR / spec["file_name"])
    cmd = [sys.executable, script_path]

    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(WORKSPACE_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        elapsed = time.perf_counter() - t0
        output_text = proc.stdout or ""
        success = (proc.returncode == 0)

        # Parsing euristico dell'output standard di unittest
        tests_run = 0
        failures = 0
        errors = 0
        skipped = 0

        for line in output_text.splitlines():
            line_str = line.strip()
            if line_str.startswith("Ran ") and " tests in " in line_str:
                parts = line_str.split()
                try:
                    tests_run = int(parts[1])
                except (IndexError, ValueError):
                    pass
            elif "FAILED (" in line_str:
                # Esempio: FAILED (failures=1, errors=2)
                sub = line_str[line_str.find("(") + 1 : line_str.find(")")]
                for token in sub.split(","):
                    token = token.strip()
                    if token.startswith("failures="):
                        failures = int(token.split("=")[1])
                    elif token.startswith("errors="):
                        errors = int(token.split("=")[1])
                    elif token.startswith("skipped="):
                        skipped = int(token.split("=")[1])

        if tests_run == 0 and success:
            # Fallback loader count
            try:
                mod = importlib.import_module(spec["module_name"])
                tests_run = unittest.TestLoader().loadTestsFromModule(mod).countTestCases()
            except Exception:
                tests_run = 1

        passed = tests_run - failures - errors

        return {
            "success": success,
            "tests_run": tests_run,
            "passed": passed,
            "failures": failures,
            "errors": errors,
            "skipped": skipped,
            "elapsed": elapsed,
            "details": output_text,
        }
    except Exception as e:
        elapsed = time.perf_counter() - t0
        return {
            "success": False,
            "tests_run": 0,
            "passed": 0,
            "failures": 1,
            "errors": 1,
            "skipped": 0,
            "elapsed": elapsed,
            "details": f"Subprocess execution error: {e}",
        }


def print_banner():
    banner = """
================================================================================
🏛️   SUITE DI COLLAUDO & CERTIFICAZIONE QA COMPLETA (CANTIERI 1..5)
     Antigravity 2.0 Back-Office Suite — Harness Universale per PMI
================================================================================
Target: Livelli A, B e D (Unit, Engine, Server :3016, Telemetria e Demo A/B)
Directory: {workspace}
Python: {python_ver}
================================================================================
""".format(
        workspace=WORKSPACE_DIR,
        python_ver=sys.version.split()[0],
    )
    print(banner.strip())
    print()


def print_table(results, total_elapsed):
    """Stampa la tabella riepilogativa formattata con bordi eleganti e allineamento perfetto."""
    print()
    print("=" * 105)
    print("📊 TABELLA RIEPILOGATIVA E METRICHE DI COLLAUDO QA")
    print("=" * 105)

    headers = f"| {'ID CANTIERE':<12} | {'LIVELLO':<9} | {'AMBITO DI TEST':<36} | {'TEST':>5} | {'OK':>4} | {'ERR':>4} | {'TEMPO':>7} | {'STATO':<6} |"
    sep = "+" + "-" * 14 + "+" + "-" * 11 + "+" + "-" * 38 + "+" + "-" * 7 + "+" + "-" * 6 + "+" + "-" * 6 + "+" + "-" * 9 + "+" + "-" * 8 + "+"

    print(sep)
    print(headers)
    print(sep)

    tot_tests = 0
    tot_passed = 0
    tot_err = 0
    tot_time = 0.0
    all_ok = True

    for item in results:
        spec = item["spec"]
        res = item["res"]

        cid = spec["id"]
        lvl = spec["level"]
        name = spec["name"]
        if len(name) > 34:
            name = name[:31] + "..."

        trun = res["tests_run"]
        passed = res["passed"]
        errs = res["failures"] + res["errors"]
        elapsed_str = f"{res['elapsed']:.2f}s"
        status_str = "✅ PASS" if res["success"] else "❌ FAIL"

        tot_tests += trun
        tot_passed += passed
        tot_err += errs
        tot_time += res["elapsed"]
        if not res["success"]:
            all_ok = False

        row = f"| {cid:<12} | {lvl:<9} | {name:<36} | {trun:>5} | {passed:>4} | {errs:>4} | {elapsed_str:>7} | {status_str:<6} |"
        print(row)

    print(sep)
    tot_elapsed_str = f"{total_elapsed:.2f}s"
    final_status = "✅ PASS" if all_ok else "❌ FAIL"
    total_row = f"| {'TOTALE':<12} | {'A, B, D':<9} | {'Integrazione Completa 5 Cantieri':<36} | {tot_tests:>5} | {tot_passed:>4} | {tot_err:>4} | {tot_elapsed_str:>7} | {final_status:<6} |"
    print(total_row)
    print(sep)
    print()

    # Banner finale di certificazione
    if all_ok and tot_tests > 0:
        print("🏆 " + "=" * 76)
        print(f"🎉 CERTIFICAZIONE QA: 100% DEI TEST SUPERATI ({tot_passed}/{tot_tests} TEST OK in {tot_elapsed_str})")
        print("🟢 TUTTI I BANCHI DI PROVA (LIVELLI A, B, D) SONO CONFORMI AL MASTERPLAN ESECUTIVO!")
        print("🏆 " + "=" * 76)
    else:
        print("❌ " + "=" * 76)
        print(f"💥 COLLAUDO QA FALLITO: {tot_err} ANOMALIE RILEVATE SU {tot_tests} TEST (TEMPO: {tot_elapsed_str})")
        print("🛑 VERIFICARE I LOG E I DETTAGLI DEGLI ERRORI SOPRA RIPORTATI!")
        print("❌ " + "=" * 76)

    print()
    return all_ok


def main():
    parser = argparse.ArgumentParser(
        description="🏛️ Orchestratore e Runner della Suite di Collaudo QA Completa (Cantieri 1..5)"
    )
    parser.add_argument(
        "--mode",
        choices=["inprocess", "subprocess"],
        default="subprocess",
        help="Modalità di esecuzione: subprocess (predefinita, isolamento totale) o inprocess (veloce)",
    )
    parser.add_argument(
        "-v",
        "--verbosity",
        type=int,
        choices=[0, 1, 2],
        default=1,
        help="Livello di verbosità (0: silenzioso, 1: sintetico, 2: dettagliato)",
    )
    parser.add_argument(
        "--cantieri",
        type=str,
        default="",
        help="Filtra cantieri storici per numero (es. '1,3,5' o '2')",
    )
    parser.add_argument(
        "--only-cantieri",
        action="store_true",
        help="Esegue solo i 5 cantieri storici (esclude i moduli extra)",
    )
    parser.add_argument(
        "--filter",
        type=str,
        default="",
        help="Filtra le suite per sottostringa su nome file/ID (es. 'watcher' o 'telegram')",
    )

    args = parser.parse_args()

    cantieri_filter = None
    if args.cantieri.strip():
        try:
            cantieri_filter = [int(x.strip()) for x in args.cantieri.split(",") if x.strip()]
        except ValueError:
            print("⚠️ Formato flag --cantieri non valido. Esempio d'uso: --cantieri 1,2,3", file=sys.stderr)
            sys.exit(1)

    print_banner()

    targets = discover_all_specs(
        only_cantieri=args.only_cantieri,
        cantieri_filter=cantieri_filter,
        name_filter=args.filter,
    )

    results = []
    overall_t0 = time.perf_counter()

    for spec in targets:
        cid = spec["id"]
        cname = spec["name"]
        clvl = spec["level"]
        cfile = spec["file_name"]

        print(f"▶️  Esecuzione [{cid}] {cname} ({clvl}) — {cfile}...")

        if args.mode == "subprocess":
            res = run_suite_in_subprocess(spec, verbosity=args.verbosity)
        else:
            res = run_suite_in_process(spec, verbosity=args.verbosity)

        results.append({"spec": spec, "res": res})

        if res["success"]:
            print(f"   ✅ {res['tests_run']} test superati con successo in {res['elapsed']:.2f}s\n")
        else:
            print(f"   ❌ FALLIMENTO in {res['elapsed']:.2f}s: {res['failures']} falliti, {res['errors']} errori\n")
            if args.verbosity < 2 and res.get("details"):
                # Stampa comunque l'estratto dell'errore per diagnosticare immediatamente
                err_lines = [line for line in res["details"].splitlines() if line.strip()]
                tail_lines = err_lines[-12:]
                print("   --- Estratto Diagnostico dell'Errore ---")
                for tl in tail_lines:
                    print(f"   | {tl}")
                print("   ----------------------------------------\n")

    overall_elapsed = time.perf_counter() - overall_t0

    all_passed = print_table(results, overall_elapsed)

    sys.exit(0 if all_passed else 1)


if __name__ == "__main__":
    main()
