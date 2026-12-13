<!-- RECIPE_META
STATO: VERIFICATA
INTERFACCIA: COM (Visio.Application)
PROCESSI: visio
ENGINE_REV: 1
-->

# Ricetta COM: Microsoft Visio Live (`Visio.Application`)

- **ProgID**: `Visio.Application` (diagrammi/impianti `.vsdx`).
- **Requisiti**: Microsoft Visio desktop già aperto con documento attivo. Verificare prima con `cu_observe` / `com_discover` (`VISIO`) per non avviare istanze vuote.
- **Safe Drafts Policy**: Operare in **sola lettura** ed **export PDF su nuovi percorsi**; **MAI** sovrascrivere i file `.vsdx` originali senza conferma umana.

## 1. Elencare Pagine, Forme e Testi (`com_eval`)
Chiama `cu_script(mode:"com_eval", prog_id:"Visio.Application", script:"...")`:

```powershell
$doc = $app.ActiveDocument
if ($null -eq $doc) { Write-Output "NO_ACTIVE_VISIO"; return }
Write-Output ("VISIO_DOC: " + $doc.Name + " | PAGES: " + $doc.Pages.Count)
foreach ($pg in $doc.Pages) {
  Write-Output ("=== PAGE: " + $pg.Name + " (SHAPES=" + $pg.Shapes.Count + ") ===")
  $shown = 0
  foreach ($sh in $pg.Shapes) {
    $txt = ($sh.Text -replace "`r|`n", " ").Trim()
    if ($txt.Length -gt 0) {
      Write-Output ("  [" + $sh.Name + "] " + $txt)
      $shown++
      if ($shown -ge 60) { Write-Output "  TRUNCATED_60"; break }
    }
  }
}
```

## 2. Export PDF Sicuro (`ExportAsFixedFormat`)

```powershell
$doc = $app.ActiveDocument
if ($null -eq $doc) { Write-Output "NO_ACTIVE_VISIO"; return }
$pdfPath = "C:\Temp\schema_visio.pdf"
# 1 = visFixedFormatPDF, 1 = visDocExIntentScreen, 0 = visPrintAll
$doc.ExportAsFixedFormat(1, $pdfPath, 1, 0)
Write-Output ("VISIO_PDF_OK: " + $pdfPath)
```
