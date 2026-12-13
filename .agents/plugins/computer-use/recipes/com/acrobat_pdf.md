# Ricetta COM: PDF & Adobe Acrobat (`AcroExch.App`)

## Decision Ladder PDF (Fondamentale!)
1. **95% dei casi (estrazione testo, tabelle, merge, split, compilazione moduli, estrazione dati fatture)**: usa **Livello 0A** (Python `pypdf`, `pdfplumber`, `pymupdf` o Sidecar `:3016`). È 50x più veloce, zero focus steal e funziona anche se l'utente ha solo Adobe Reader gratuito o Edge!
2. **Solo se Adobe Acrobat Pro/Standard è aperto** (`AcroExch.App` rilevato da `com_discover`) e l'utente vuole sapere quale PDF/pagina sta guardando a 4 mani, usa questa ricetta.

## 1. Leggere Path e Pagina del PDF Aperto in Adobe Acrobat (`com_eval`)

    $app = $null; $avDoc = $null; $pdDoc = $null; $view = $null
    try {
      $app = New-Object -ComObject AcroExch.App
      $avDoc = $app.GetActiveDoc()
      if ($avDoc) {
        $pdDoc = $avDoc.GetPDDoc()
        $view = $avDoc.GetAVPageView()
        Write-Output ("TITLE:" + $avDoc.GetTitle(0))
        Write-Output ("FILE:" + $pdDoc.GetFileName())
        Write-Output ("PAGES:" + $pdDoc.GetNumPages())
        Write-Output ("CURRENT_PAGE:" + ($view.GetPageNum() + 1))
      } else {
        Write-Output "NO_ACTIVE_DOC"
      }
    } finally {
      if ($view) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($view) }
      if ($pdDoc) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($pdDoc) }
      if ($avDoc) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($avDoc) }
      if ($app) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($app) }
    }

## Note Importanti
- **Adobe Acrobat Reader gratuito** NON espone `AcroExch.App` (solo Acrobat Pro/Standard). Se il PDF è aperto in Reader o Chrome/Edge, leggi il titolo della finestra via `cu_observe`, individua il file sul disco (o tramite `explorer_shell` / percorsi recenti) e processalo in Python!
- Per PDF scansionati (solo immagini senza testo selezionabile): usa `cu_inspect(mode:'ocr')` sulla finestra aperta oppure OCR locale sul file.
