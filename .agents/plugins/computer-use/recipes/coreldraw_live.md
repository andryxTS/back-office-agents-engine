# Ricetta COM: CorelDRAW Live (`CorelDRAW.Application`)

- **ProgID**: `CorelDRAW.Application`
- **Requisiti**: CorelDRAW desktop aperto con un documento `.cdr` attivo (tipografie, serigrafie, etichettifici, studi grafici PMI).
- **Safe Drafts Policy**: Operare in **sola lettura** (pagine, layer, testi) ed **export su nuovi file** PDF/PNG. **MAI** sovrascrivere il `.cdr` originale (`$doc.Save()`) senza conferma umana esplicita.
- **Senza istanza aperta**: Controllare prima con `cu_observe` / `Get-Process CorelDRW -ErrorAction SilentlyContinue` che CorelDRAW sia attivo per non avviarlo in background se chiuso.

## 1. Documento Attivo, Pagine e Layer (`com_eval`)
Chiama `cu_script(mode:"com_eval", prog_id:"CorelDRAW.Application", script:"...")`:

```powershell
$doc = $app.ActiveDocument
if ($null -eq $doc) { Write-Output "NO_ACTIVE_CDR"; return }
Write-Output ("DOC: " + $doc.Name + " | PATH: " + $doc.FullFileName + " | PAGES: " + $doc.Pages.Count)
foreach ($pg in $doc.Pages) {
  Write-Output ("PAGE " + $pg.Index + ": " + $pg.Name + " (" + $pg.SizeWidth + "x" + $pg.SizeHeight + ")")
  foreach ($ly in $pg.Layers) {
    Write-Output ("  LAYER|{0}|Vis:{1}|Print:{2}|Edit:{3}|Shapes:{4}" -f $ly.Name, $ly.Visible, $ly.Printable, $ly.Editable, $ly.Shapes.Count)
  }
}
```

## 2. Leggere Tutti i Testi del Documento (`Shapes.FindShapes("", 6)`)
Costante `6 = cdrTextShape`: estrae testi artistici e paragrafi per controlli bozze/etichette.

```powershell
$doc = $app.ActiveDocument
if ($null -eq $doc) { Write-Output "NO_ACTIVE_CDR"; return }
foreach ($pg in $doc.Pages) {
  $texts = $pg.Shapes.FindShapes("", 6) # 6 = cdrTextShape
  Write-Output ("=== PAGE " + $pg.Index + " (TEXT_SHAPES=" + $texts.Count + ") ===")
  foreach ($sh in $texts) {
    $t = ($sh.Text.Story.Text -replace "`r|`n", " / ").Trim()
    Write-Output ("  [" + $sh.Layer.Name + "] " + $t)
  }
}
```

## 3. Export Sicuro PDF (`PublishToPDF` su Nuovo Percorso)

```powershell
$doc = $app.ActiveDocument
if ($null -eq $doc) { Write-Output "NO_ACTIVE_CDR"; return }
$outPdf = "C:\Temp\bozza_stampa.pdf"
if ($outPdf -eq $doc.FullFileName) { Write-Output "BLOCKED_OVERWRITE"; return }
# Opzionale: $doc.PDFSettings.PublishRange = 0 (0 = pdfWholeDocument, 1 = pdfCurrentPage)
$doc.PublishToPDF($outPdf)
Write-Output ("PDF_OK: " + $outPdf)
```

## 4. Export Sicuro PNG (`ExportBitmap` su Nuovo Percorso)

```powershell
$doc = $app.ActiveDocument
if ($null -eq $doc) { Write-Output "NO_ACTIVE_CDR"; return }
$outPng = "C:\Temp\anteprima_pagina.png"
if (Test-Path $outPng) { Write-Output "TARGET_EXISTS_USE_NEW_NAME"; return }
# 802 = cdrPNG, 1 = cdrCurrentPage, 4 = cdrRGBColorImage, 150x150 DPI, 1 = cdrNormalAntiAliasing
$flt = $doc.ExportBitmap($outPng, 802, 1, 4, 0, 0, 150, 150, 1, $false, $true, $false, $false, 0)
$flt.Finish()
Write-Output ("PNG_OK: " + $outPng)
# Nota: per formati vettoriali (SVG/EPS) usare $doc.ExportEx($outFile, $filterId, 1) + .Finish().
```
