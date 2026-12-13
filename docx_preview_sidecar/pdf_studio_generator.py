#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
========================================================================================
PDF STUDIO STANDALONE GENERATOR - BACK-OFFICE DOCUMENT SUITE
========================================================================================
Genera un'applicazione HTML autonoma (zero configurazione) con interfaccia Acrobat Red,
layer di navigazione A4, campi AcroForm interattivi, modifica testo in-place e zoom.
========================================================================================
"""

import sys
import os
import json
import argparse
from universal_pdf_engine import inspect_pdf

if sys.stdout.encoding and sys.stdout.encoding.lower() != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass


def generate_pdf_studio_artifact(pdf_path: str, output_path: str = None, dpi: int = 150) -> str:
    script_dir = os.path.dirname(os.path.abspath(__file__))
    html_template_path = os.path.join(script_dir, "pdf_editor.html")

    if not os.path.exists(html_template_path):
        raise FileNotFoundError(f"Template HTML non trovato: {html_template_path}")

    with open(html_template_path, "r", encoding="utf-8") as f:
        template = f.read()

    # Ispezione completa del PDF con rendering Base64 ad alta fedeltà
    pdf_info = inspect_pdf(pdf_path, dpi=dpi, include_images=True, include_svg=False)
    doc_filename = os.path.basename(pdf_path)

    # Iniezione dati JSON inlined
    json_data_str = json.dumps(pdf_info, ensure_ascii=False)
    inline_script = (
        f'window.INITIAL_PDF_FILENAME = "{doc_filename}";\n'
        f'window.INITIAL_PDF_DATA = {json_data_str};\n'
    )

    final_html = template.replace("/*__PDF_INLINE_DATA__*/", inline_script)

    if not output_path:
        base = os.path.splitext(doc_filename)[0]
        output_path = os.path.join(script_dir, f"{base}_PDF_Studio.html")

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(final_html)

    print(f"[OK] Generato PDF Studio Standalone: {output_path} ({len(final_html):,} bytes)")
    return output_path


def main():
    parser = argparse.ArgumentParser(description="Universal PDF Studio Standalone Generator")
    parser.add_argument("pdf", nargs="?", default="Contratto_Consulenza_2026.pdf", help="Percorso del file PDF")
    parser.add_argument("--out", "-o", default=None, help="File HTML di destinazione")
    parser.add_argument("--dpi", type=int, default=150, help="Risoluzione rendering pagine in DPI (default: 150)")

    args = parser.parse_args()

    pdf_path = os.path.abspath(args.pdf)
    if not os.path.exists(pdf_path):
        alt = os.path.abspath(os.path.join("..", args.pdf))
        if os.path.exists(alt):
            pdf_path = alt
        else:
            print(f"[ERRORE] File PDF non trovato: {pdf_path}")
            sys.exit(1)

    generate_pdf_studio_artifact(pdf_path, args.out, dpi=args.dpi)


if __name__ == "__main__":
    main()
