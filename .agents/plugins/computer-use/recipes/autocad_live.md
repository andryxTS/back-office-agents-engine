# Ricetta COM: AutoCAD / BricsCAD Live (`AutoCAD.Application` / `BricscadApp.AcadApplication`)

- **ProgID**: `AutoCAD.Application` (AutoCAD full) oppure `BricscadApp.AcadApplication` (BricsCAD Pro/Lite). AutoCAD LT classico non espone COM. Pensata per studi tecnici, geometri e impiantisti PMI.
- **Requisiti**: Disegno `.dwg` già aperto in AutoCAD o BricsCAD.
- **Safe Drafts Policy**: Operare in **sola lettura** (layer, blocchi, attributi, layout) ed **export su nuova copia** PDF/DXF. **MAI** sovrascrivere il `.dwg` originale (`$doc.Save()`) né cancellare entità o layer senza conferma umana esplicita.
- **Senza istanza aperta**: Controllare **SEMPRE** prima con `cu_observe` / `com_discover` che `acad.exe` o `bricscad.exe` sia attivo! Se passato `prog_id` quando chiuso, `New-Object` avvierebbe il CAD intero (lento). In dubbio verificare con `Get-Process acad,bricscad -ErrorAction SilentlyContinue`.

## 1. Disegno Attivo ed Elenco/Stato Layer (`com_eval`)
Chiama `cu_script(mode:"com_eval", prog_id:"AutoCAD.Application", script:"...")` (sostituire `prog_id` con `BricscadApp.AcadApplication` su BricsCAD):

```powershell
if ($app.Documents.Count -eq 0) { Write-Output "NO_ACTIVE_DWG"; return }
$doc = $app.ActiveDocument
Write-Output ("DWG: " + $doc.FullName)
Write-Output ("LAYERS_COUNT: " + $doc.Layers.Count)
foreach ($ly in $doc.Layers) {
  Write-Output ("LAYER|{0}|On:{1}|Freeze:{2}|Lock:{3}|Color:{4}" -f $ly.Name, $ly.LayerOn, $ly.Freeze, $ly.Lock, $ly.Color)
}
```

## 2. Lettura Blocchi e Attributi nel `ModelSpace` (Cartigli, Computi, Quadri)

```powershell
if ($app.Documents.Count -eq 0) { Write-Output "NO_ACTIVE_DWG"; return }
$doc = $app.ActiveDocument
$ms = $doc.ModelSpace
$found = 0
for ($i = 0; $i -lt $ms.Count; $i++) {
  $ent = $ms.Item($i)
  if ($ent.ObjectName -eq "AcDbBlockReference") {
    $found++
    if ($ent.HasAttributes) {
      $pairs = @()
      foreach ($att in $ent.GetAttributes()) { $pairs += ($att.TagString + "=" + $att.TextString) }
      Write-Output ("BLK|" + $ent.EffectiveName + "|Layer:" + $ent.Layer + "|" + ($pairs -join "; "))
    }
    if ($found -ge 100) { Write-Output "TRUNCATED_100"; break }
  }
}
```

## 3. Elenco Layout / Fogli di Stampa (`$doc.Layouts`)

```powershell
if ($app.Documents.Count -eq 0) { Write-Output "NO_ACTIVE_DWG"; return }
$doc = $app.ActiveDocument
Write-Output ("ACTIVE_LAYOUT: " + $doc.ActiveLayout.Name)
foreach ($lo in $doc.Layouts) {
  Write-Output ("LAYOUT|{0}|Order:{1}|Plotter:{2}|Media:{3}" -f $lo.Name, $lo.TabOrder, $lo.ConfigName, $lo.CanonicalMediaName)
}
```

## 4. Export Sicuro Copia PDF / DXF (Senza Sovrascrivere il `.dwg`)

```powershell
if ($app.Documents.Count -eq 0) { Write-Output "NO_ACTIVE_DWG"; return }
$doc = $app.ActiveDocument
# A) Export PDF del layout corrente via PlotToFile (usa il plotter PDF configurato, es. "DWG To PDF.pc3"):
$pdfPath = "C:\Temp\tavola_export.pdf"
$doc.ActiveLayout.ConfigName = "DWG To PDF.pc3"
$okPdf = $doc.Plot.PlotToFile($pdfPath)
Write-Output ("PLOT_PDF: " + $okPdf + " -> " + $pdfPath)

# B) In alternativa: copia DXF in sola esportazione tramite SendCommand (terminare con spazio/newline):
# $doc.SendCommand("_.DXFOUT `"C:/Temp/tavola_export.dxf`" 16 ")
# Nota: mai usare _.QSAVE o Save() sul file originale senza consenso utente.
```
