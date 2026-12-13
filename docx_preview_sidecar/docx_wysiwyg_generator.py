#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
docx_wysiwyg_generator.py - Generatore Microsoft Word Standalone per Antigravity
Crea un file HTML 100% autonomo (zero dipendenze esterne) con interfaccia Word Ribbon,
foglio A4 reale, editing diretto del testo, zoom e comandi di formattazione.
"""

import sys
import os
import base64
import argparse

if sys.stdout.encoding and sys.stdout.encoding.lower() != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass


def generate_word_artifact(docx_path: str, output_path: str, copy_artifact_dir: str = None) -> str:
    script_dir = os.path.dirname(os.path.abspath(__file__))
    index_html_path = os.path.join(script_dir, "index.html")
    jszip_path = os.path.join(script_dir, "vendor", "jszip.min.js")
    docx_preview_path = os.path.join(script_dir, "vendor", "docx-preview.min.js")

    with open(index_html_path, "r", encoding="utf-8") as f:
        html_template = f.read()

    with open(jszip_path, "r", encoding="utf-8") as f:
        jszip_code = f.read()

    with open(docx_preview_path, "r", encoding="utf-8") as f:
        docx_preview_code = f.read()

    with open(docx_path, "rb") as f:
        docx_bytes = f.read()

    docx_base64 = base64.b64encode(docx_bytes).decode("ascii")
    doc_title = os.path.basename(docx_path)

    # Inietta il codice vendor e il docx in base64
    final_html = html_template.replace("/*__JSZIP_CODE__*/", jszip_code)
    final_html = final_html.replace("/*__DOCX_PREVIEW_CODE__*/", docx_preview_code)
    final_html = final_html.replace(
        "/*__DOCX_INLINE_DATA__*/",
        f'window.INITIAL_DOCX_BASE64 = "{docx_base64}"; window.INITIAL_DOCX_FILENAME = "{doc_title}";'
    )

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(final_html)

    print(f"[OK] Generata applicazione Word autonoma: {output_path} ({len(final_html):,} bytes)")

    if copy_artifact_dir and os.path.isdir(copy_artifact_dir):
        artifact_dest = os.path.join(copy_artifact_dir, f"{os.path.splitext(doc_title)[0]}_Word_A4.html")
        with open(artifact_dest, "w", encoding="utf-8") as f:
            f.write(final_html)
        print(f"[OK] Copia sincronizzata negli Artifacts: {artifact_dest}")

    return output_path


def main():
    parser = argparse.ArgumentParser(description="Microsoft Word Standalone Generator for Antigravity")
    parser.add_argument("--docx", default="Meeting_Prep_Lez_Anthony_2026-11-04.docx", help="Percorso del file .docx")
    parser.add_argument("--out", default=None, help="File HTML di destinazione")
    parser.add_argument("--copy-artifact", default=None, help="Directory artifacts per la sincronizzazione diretta")

    args = parser.parse_args()

    docx_path = os.path.abspath(args.docx)
    if not os.path.exists(docx_path):
        alt = os.path.abspath(os.path.join("..", args.docx))
        if os.path.exists(alt):
            docx_path = alt
        else:
            print(f"[ERRORE] File non trovato: {docx_path}")
            sys.exit(1)

    out_file = args.out
    if not out_file:
        base = os.path.splitext(os.path.basename(docx_path))[0]
        script_dir = os.path.dirname(os.path.abspath(__file__))
        out_file = os.path.join(script_dir, f"{base}_RealWord_A4.html")

    generate_word_artifact(docx_path, out_file, args.copy_artifact)


if __name__ == "__main__":
    main()
