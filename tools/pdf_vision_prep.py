#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tools/pdf_vision_prep.py
========================
Pre-processore e Manipolatore PDF Ultraleggero per la Visione Multimodale di Gemini.

Caratteristiche principali:
---------------------------
- Utilizza esclusivamente `pymupdf` (fitz).
- ZERO dipendenze pesanti o esterne (niente Poppler, niente Tesseract OCR, zero setup esterno).
- Progettato specificamente per alimentare il modello di visione nativo di Gemini (tramite
  estrazione di PNG nitidi a 150/200 DPI pronti per il tool `read_file`).
- Funzionalità integrate:
  1. `export-vision`: rasterizza le pagine in immagini PNG/JPG ad alta definizione e produce
     un manifesto JSON con percorsi assoluti, dimensioni in pixel e metadati di pagina.
  2. `split`: divide plichi PDF scansionati in singole pagine o range personalizzati.
  3. `rotate`: ruota pagine storte o orientate in orizzontale (90°, 180°, 270°).
  4. `inspect`: analizza metadati, conta caratteri e calcola il ratio di scansione vs testo nativo
     fornendo raccomandazioni operative immediate (estrazione testo diretta vs visione Gemini).

Uso CLI:
--------
  # Esportazione pagine per visione multimodale Gemini (default 150 DPI in scratch/vision_pages/)
  python tools/pdf_vision_prep.py export-vision fattura_scansionata.pdf --dpi 200 --json
  python tools/pdf_vision_prep.py export-vision plico.pdf --pages "1-2" --out-dir scratch/mie_pagine/

  # Ispezione metadati e rilevamento scansione / testo
  python tools/pdf_vision_prep.py inspect documento.pdf
  python tools/pdf_vision_prep.py inspect documento.pdf --json

  # Rotazione pagine
  python tools/pdf_vision_prep.py rotate documento.pdf --angle 90 --pages "1,3" --out ruotato.pdf

  # Divisione PDF (split)
  python tools/pdf_vision_prep.py split plico.pdf --pages "1-3" --out estratto_p1_3.pdf
  python tools/pdf_vision_prep.py split plico.pdf --each --out-dir singole_pagine/
"""

import os
import sys
import json
import argparse
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union

# Configura encoding UTF-8 su console Windows
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

# Import PyMuPDF con fallback compatibile
try:
    import pymupdf
except ImportError:
    try:
        import fitz as pymupdf
    except ImportError:
        pymupdf = None


# ==============================================================================
# 1. PARSING RANGE DI PAGINE (1-INDEXED UTENTE -> 0-INDEXED PYMUPDF)
# ==============================================================================

def parse_page_ranges(pages_expr: Optional[str], total_pages: int) -> List[int]:
    """
    Interpreta un'espressione di pagine (1-based) come '1-3,5,7-9' o 'all'
    e restituisce una lista ordinata di indici 0-based validi senza duplicati.
    """
    if not pages_expr or pages_expr.strip().lower() in ("all", "*", ""):
        return list(range(total_pages))

    selected_indices: Set[int] = set()
    tokens = [t.strip() for t in pages_expr.split(",") if t.strip()]

    for token in tokens:
        if "-" in token:
            parts = token.split("-")
            if len(parts) == 2:
                start_str, end_str = parts[0].strip(), parts[1].strip()
                start = int(start_str) if start_str else 1
                end = int(end_str) if end_str else total_pages

                # Clamp ai confini effettivi del PDF
                start = max(1, min(start, total_pages))
                end = max(1, min(end, total_pages))

                if start <= end:
                    for p in range(start, end + 1):
                        selected_indices.add(p - 1)
                else:
                    # Range inverso
                    for p in range(start, end - 1, -1):
                        selected_indices.add(p - 1)
        else:
            p_val = int(token)
            if 1 <= p_val <= total_pages:
                selected_indices.add(p_val - 1)

    return sorted(list(selected_indices))


# ==============================================================================
# 2. ISPEZIONE PDF E RILEVAMENTO SCANSIONI (INSPECT)
# ==============================================================================

def inspect_pdf(pdf_path: Union[str, Path]) -> Dict[str, Any]:
    """
    Analizza la struttura del PDF: metadati, conteggio caratteri, immagini incorporate
    e stima se il documento sia nativo digitale o una scansione cartacea.
    """
    if pymupdf is None:
        raise RuntimeError("Modulo 'pymupdf' non installato. Esegui: pip install pymupdf")

    path = Path(pdf_path).resolve()
    if not path.exists():
        raise FileNotFoundError(f"File PDF non trovato: {path}")

    doc = pymupdf.open(str(path))
    total_pages = len(doc)
    total_characters = 0
    total_images = 0
    scanned_pages_count = 0
    pages_detail = []

    for idx, page in enumerate(doc):
        text = page.get_text() or ""
        char_count = len(text.strip())
        total_characters += char_count

        images = page.get_images(full=True)
        img_count = len(images)
        total_images += img_count

        # Criterio euristico scansione: pochissimo testo (< 60 caratteri) E almeno 1 immagine grande presente
        is_scanned = (char_count < 60 and img_count >= 1) or (char_count == 0)
        if is_scanned:
            scanned_pages_count += 1

        rect = page.rect
        pages_detail.append({
            "page_number": idx + 1,
            "width_pt": round(rect.width, 2),
            "height_pt": round(rect.height, 2),
            "rotation": page.rotation,
            "character_count": char_count,
            "image_count": img_count,
            "is_scanned_likely": is_scanned,
            "text_sample": (text.strip()[:100] + "...") if char_count > 100 else text.strip(),
        })

    scanned_ratio = round(scanned_pages_count / total_pages, 2) if total_pages > 0 else 0.0

    if scanned_ratio >= 0.7:
        recommendation = "DOCUMENTO SCANSIONATO: Pochissimo testo nativo estraibile. Si raccomanda l'uso di 'export-vision' e l'analisi con Gemini Multimodal."
        category = "scanned"
    elif scanned_ratio >= 0.3:
        recommendation = "DOCUMENTO IBRIDO: Contiene sia pagine native che scansioni grafiche."
        category = "hybrid"
    else:
        recommendation = "DOCUMENTO NATIVO DIGITALE: Testo vettoriale estraibile direttamente ad alta velocità."
        category = "native"

    result = {
        "file_name": path.name,
        "file_path": str(path),
        "file_size_bytes": path.stat().st_size,
        "total_pages": total_pages,
        "is_encrypted": doc.is_encrypted,
        "metadata": {
            "title": doc.metadata.get("title", ""),
            "author": doc.metadata.get("author", ""),
            "subject": doc.metadata.get("subject", ""),
            "creator": doc.metadata.get("creator", ""),
            "producer": doc.metadata.get("producer", ""),
            "creation_date": doc.metadata.get("creationDate", ""),
            "mod_date": doc.metadata.get("modDate", ""),
        },
        "summary": {
            "total_characters": total_characters,
            "total_images": total_images,
            "scanned_pages_count": scanned_pages_count,
            "scanned_pages_ratio": scanned_ratio,
            "category": category,
            "recommendation": recommendation,
        },
        "pages": pages_detail,
    }

    doc.close()
    return result


# ==============================================================================
# 3. ESPORTAZIONE IMMAGINI PER VISIONE GEMINI (EXPORT-VISION)
# ==============================================================================

def export_vision_pages(
    pdf_path: Union[str, Path],
    out_dir: Optional[Union[str, Path]] = None,
    dpi: int = 150,
    pages_expr: Optional[str] = None,
    img_format: str = "png",
) -> Dict[str, Any]:
    """
    Rasterizza le pagine del PDF ad alta definizione (default 150 o 200 DPI)
    e salva i file PNG nella cartella specificata (default scratch/vision_pages/).
    Restituisce un manifesto JSON con percorsi assoluti, dimensioni e metadati.
    """
    if pymupdf is None:
        raise RuntimeError("Modulo 'pymupdf' non installato. Esegui: pip install pymupdf")

    path = Path(pdf_path).resolve()
    if not path.exists():
        raise FileNotFoundError(f"File PDF non trovato: {path}")

    # Cartella di output di default (fuori dall'Engine)
    if out_dir is None:
        out_dir_path = Path(tempfile.gettempdir()) / "backoffice_vision_pages"
    else:
        out_dir_path = Path(out_dir)

    out_dir_path.mkdir(parents=True, exist_ok=True)
    out_dir_path = out_dir_path.resolve()

    doc = pymupdf.open(str(path))
    total_pages = len(doc)
    selected_indices = parse_page_ranges(pages_expr, total_pages)

    exported_pages = []
    pdf_stem = path.stem

    for page_idx in selected_indices:
        page = doc[page_idx]
        page_num = page_idx + 1

        # Genera il pixmap con il DPI specificato
        pix = page.get_pixmap(dpi=dpi)
        clean_ext = img_format.lower().lstrip(".")
        img_filename = f"{pdf_stem}_p{page_num:03d}.{clean_ext}"
        img_full_path = out_dir_path / img_filename

        pix.save(str(img_full_path))

        exported_pages.append({
            "page_number": page_num,
            "image_filename": img_filename,
            "image_path": str(img_full_path),
            "width": pix.width,
            "height": pix.height,
            "dpi": dpi,
            "file_size_bytes": img_full_path.stat().st_size,
        })

    doc.close()

    return {
        "status": "success",
        "source_pdf": str(path),
        "total_pdf_pages": total_pages,
        "exported_count": len(exported_pages),
        "dpi": dpi,
        "output_directory": str(out_dir_path),
        "pages": exported_pages,
    }


# ==============================================================================
# 4. DIVISIONE PDF (SPLIT)
# ==============================================================================

def split_pdf(
    pdf_path: Union[str, Path],
    pages_expr: Optional[str] = None,
    output_path: Optional[Union[str, Path]] = None,
    out_dir: Optional[Union[str, Path]] = None,
    split_each: bool = False,
) -> Dict[str, Any]:
    """
    Divide un PDF estraendo le pagine indicate in un nuovo file oppure
    spezza ogni singola pagina in un PDF autonomo se split_each=True.
    """
    if pymupdf is None:
        raise RuntimeError("Modulo 'pymupdf' non installato. Esegui: pip install pymupdf")

    path = Path(pdf_path).resolve()
    if not path.exists():
        raise FileNotFoundError(f"File PDF non trovato: {path}")

    doc = pymupdf.open(str(path))
    total_pages = len(doc)
    selected_indices = parse_page_ranges(pages_expr, total_pages)

    created_files = []

    if split_each:
        target_dir = Path(out_dir or path.parent).resolve()
        target_dir.mkdir(parents=True, exist_ok=True)

        for p_idx in selected_indices:
            single_doc = pymupdf.open()
            single_doc.insert_pdf(doc, from_page=p_idx, to_page=p_idx)
            out_name = f"{path.stem}_p{p_idx + 1:03d}.pdf"
            out_file = target_dir / out_name
            single_doc.save(str(out_file))
            single_doc.close()
            created_files.append(str(out_file))

    else:
        if not output_path:
            out_name = f"{path.stem}_split.pdf"
            output_path = (Path(out_dir) if out_dir else path.parent) / out_name

        out_path = Path(output_path).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)

        new_doc = pymupdf.open()
        for p_idx in selected_indices:
            new_doc.insert_pdf(doc, from_page=p_idx, to_page=p_idx)

        new_doc.save(str(out_path))
        new_doc.close()
        created_files.append(str(out_path))

    doc.close()

    return {
        "status": "success",
        "source_pdf": str(path),
        "pages_extracted": [idx + 1 for idx in selected_indices],
        "created_files": created_files,
    }


# ==============================================================================
# 5. ROTAZIONE PAGINE (ROTATE)
# ==============================================================================

def rotate_pdf(
    pdf_path: Union[str, Path],
    angle: int,
    pages_expr: Optional[str] = None,
    output_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """
    Ruota le pagine specificate di 90, 180 o 270 gradi in senso orario.
    Se output_path non è fornito, genera un file '<stem>_rotated.pdf'.
    """
    if pymupdf is None:
        raise RuntimeError("Modulo 'pymupdf' non installato. Esegui: pip install pymupdf")

    path = Path(pdf_path).resolve()
    if not path.exists():
        raise FileNotFoundError(f"File PDF non trovato: {path}")

    angle = int(angle)
    if angle not in (90, 180, 270, 360):
        raise ValueError("L'angolo di rotazione deve essere uno tra: 90, 180, 270, 360.")

    doc = pymupdf.open(str(path))
    total_pages = len(doc)
    selected_indices = parse_page_ranges(pages_expr, total_pages)

    for p_idx in selected_indices:
        page = doc[p_idx]
        new_rotation = (page.rotation + angle) % 360
        page.set_rotation(new_rotation)

    if not output_path:
        output_path = path.parent / f"{path.stem}_rotated.pdf"

    out_file = Path(output_path).resolve()
    out_file.parent.mkdir(parents=True, exist_ok=True)

    doc.save(str(out_file))
    doc.close()

    return {
        "status": "success",
        "source_pdf": str(path),
        "output_pdf": str(out_file),
        "rotation_angle": angle,
        "rotated_pages": [idx + 1 for idx in selected_indices],
    }


# ==============================================================================
# 6. INTERFACCIA A RIGA DI COMANDO (CLI)
# ==============================================================================

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Pre-processore PDF per la Visione Multimodale Gemini e Utilità di Manipolazione.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subparsers = parser.add_subparsers(dest="command", required=True, help="Comando da eseguire")

    # Comando: export-vision (alias: render-pages)
    p_exp = subparsers.add_parser(
        "export-vision",
        aliases=["render-pages"],
        help="Esporta pagine PDF in immagini PNG ad alta risoluzione",
    )
    p_exp.add_argument("pdf", help="Percorso del file PDF sorgente")
    p_exp.add_argument("--out-dir", default=None, help="Cartella di destinazione (default: scratch/vision_pages/)")
    p_exp.add_argument("--dpi", type=int, default=150, help="Risoluzione DPI delle immagini (default: 150)")
    p_exp.add_argument("--pages", default=None, help="Pagine da esportare (es. '1-3,5' o 'all', default: tutte)")
    p_exp.add_argument("--format", default="png", choices=["png", "jpg", "jpeg"], help="Formato immagine (default: png)")
    p_exp.add_argument("--json", action="store_true", help="Formatta l'output come JSON")

    # Comando: inspect (alias: extract-text-layout)
    p_ins = subparsers.add_parser(
        "inspect",
        aliases=["extract-text-layout"],
        help="Ispeziona metadati, testo nativo e ratio scansioni",
    )
    p_ins.add_argument("pdf", help="Percorso del file PDF sorgente")
    p_ins.add_argument("--json", action="store_true", help="Formatta l'output come JSON")

    # Comando: split
    p_split = subparsers.add_parser("split", help="Divide o estrae pagine da un file PDF")
    p_split.add_argument("pdf", help="Percorso del file PDF sorgente")
    p_split.add_argument("--pages", default=None, help="Pagine da estrarre (es. '1-3,5')")
    p_split.add_argument("--out", default=None, help="Percorso del file PDF estratto di destinazione")
    p_split.add_argument("--out-dir", default=None, help="Cartella di output")
    p_split.add_argument("--each", action="store_true", help="Spezza ogni singola pagina in un file PDF autonomo")
    p_split.add_argument("--json", action="store_true", help="Formatta l'output come JSON")

    # Comando: rotate
    p_rot = subparsers.add_parser("rotate", help="Ruota pagine di 90, 180 o 270 gradi")
    p_rot.add_argument("pdf", help="Percorso del file PDF sorgente")
    p_rot.add_argument("--angle", type=int, required=True, choices=[90, 180, 270], help="Angolo di rotazione in gradi")
    p_rot.add_argument("--pages", default=None, help="Pagine da ruotare (es. '1,3' o 'all', default: tutte)")
    p_rot.add_argument("--out", default=None, help="Percorso del file PDF ruotato di destinazione")
    p_rot.add_argument("--json", action="store_true", help="Formatta l'output come JSON")

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()

    try:
        if args.command in ("inspect", "extract-text-layout"):
            data = inspect_pdf(args.pdf)
            if args.json:
                print(json.dumps(data, ensure_ascii=False, indent=2))
            else:
                s = data["summary"]
                print(f"\n🔍 ISPEZIONE PDF: {data['file_name']}")
                print(f"   Pagine Totali:     {data['total_pages']}")
                print(f"   Dimensione:        {data['file_size_bytes'] / 1024:.1f} KB")
                print(f"   Caratteri Totali:  {s['total_characters']}")
                print(f"   Immagini Totali:   {s['total_images']}")
                print(f"   Pagine Scansione:  {s['scanned_pages_count']} / {data['total_pages']} ({s['scanned_pages_ratio'] * 100:.0f}%)")
                print(f"   Tipologia:         {s['category'].upper()}")
                print(f"   Raccomandazione:   {s['recommendation']}\n")
                if data["metadata"].get("title"):
                    print(f"   Titolo Metadati:   {data['metadata']['title']}")
                if data["metadata"].get("author"):
                    print(f"   Autore Metadati:   {data['metadata']['author']}")
                print()

        elif args.command in ("export-vision", "render-pages"):
            res = export_vision_pages(
                args.pdf,
                out_dir=args.out_dir,
                dpi=args.dpi,
                pages_expr=args.pages,
                img_format=args.format,
            )
            if args.json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                print(f"\n📸 ESPORTAZIONE VISIONE COMPLETATA: {res['exported_count']} pagine rasterizzate a {args.dpi} DPI")
                print(f"   Cartella di output: {res['output_directory']}")
                for p in res["pages"]:
                    print(f"   - Pagina {p['page_number']}: {p['image_filename']} ({p['width']}x{p['height']} px)")
                print()

        elif args.command == "split":
            res = split_pdf(
                args.pdf,
                pages_expr=args.pages,
                output_path=args.out,
                out_dir=args.out_dir,
                split_each=args.each,
            )
            if args.json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                print(f"\n✂️ DIVISIONE PDF COMPLETATA")
                print(f"   File generati ({len(res['created_files'])}):")
                for f in res["created_files"]:
                    print(f"   - {Path(f).name} ({f})")
                print()

        elif args.command == "rotate":
            res = rotate_pdf(
                args.pdf,
                angle=args.angle,
                pages_expr=args.pages,
                output_path=args.out,
            )
            if args.json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                print(f"\n🔄 ROTAZIONE PDF COMPLETATA ({args.angle}°)")
                print(f"   File di destinazione: {res['output_pdf']}")
                print(f"   Pagine ruotate:       {res['rotated_pages']}\n")

    except Exception as exc:
        if getattr(args, "json", False):
            err_res = {"status": "error", "error": str(exc), "type": exc.__class__.__name__}
            print(json.dumps(err_res, ensure_ascii=False, indent=2))
        else:
            sys.stderr.write(f"\n❌ ERRORE: {exc}\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
