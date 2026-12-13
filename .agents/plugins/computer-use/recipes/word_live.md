# Ricetta COM: Word Live (`Word.Application`)

- **ProgID**: `Word.Application` | **Requisiti**: Word desktop aperto con documento attivo (lavoro a 4 mani). Per `.docx` chiusi usare **Livello 0A** (`python-docx` / `universal_docx_engine.py` / Sidecar `:3016`).
- **Safe Drafts Policy**: Mai sovrascrivere l'originale (`$doc.Save()`) senza conferma; attivare `$doc.TrackRevisions = $true` sui contratti oppure salvare copia (`SaveAs2`) / esportare PDF (`ExportAsFixedFormat`).
- **Senza istanza aperta**: Chiamare prima `com_discover` o `office_live(app:"word", op:"info")`. Se `$app.Documents.Count -eq 0`, uscire subito (`$app.Quit()` solo se `$app.Visible -eq $false`).

## 0. Via Rapida Built-in (`office_live`)
Per testo, cursore e segnalibri preferire `cu_script(mode:"office_live", app:"word", op:"info"|"read_text"|"insert_at_selection"|"replace_text"|"set_bookmark"|"append_paragraph")`. Usare `com_eval` per tabelle, PDF e copie.

## 1. Ispezionare Documento Attivo e Paragrafi (`com_eval`)
Chiama `cu_script(mode:"com_eval", prog_id:"Word.Application", script:"...")`:
```powershell
if ($app.Documents.Count -eq 0) { Write-Output "NO_ACTIVE_DOC"; return }
$doc = $app.ActiveDocument
Write-Output ("NAME: " + $doc.Name + " | PATH: " + $doc.FullName)
Write-Output ("SAVED: " + $doc.Saved + " | PARAS: " + $doc.Paragraphs.Count + " | TABLES: " + $doc.Tables.Count)
for ($i = 1; $i -le [Math]::Min(15, $doc.Paragraphs.Count); $i++) {
  $txt = $doc.Paragraphs.Item($i).Range.Text.Trim()
  if ($txt.Length -gt 0) { Write-Output ("P" + $i + ": " + $txt) }
}
```

## 2. Ricerca e Sostituzione (`Content.Find.Execute`) + Revisioni
```powershell
if ($app.Documents.Count -eq 0) { Write-Output "NO_ACTIVE_DOC"; return }
$doc = $app.ActiveDocument
$doc.TrackRevisions = $true # Opzionale: revisioni visibili
$find = $doc.Content.Find; $find.ClearFormatting(); $find.Replacement.ClearFormatting()
# Wrap: 1=wdFindContinue | Replace: 2=wdReplaceAll
$ok = $find.Execute("{{CLIENTE}}", $false, $false, $false, $false, $false, $true, 1, $false, "Rossi S.r.l.", 2)
Write-Output ("REPLACED: " + $ok)
```

## 3. Lettura e Scrittura Tabelle (`Tables.Item(1).Cell(r,c)`)
```powershell
if ($app.Documents.Count -eq 0) { Write-Output "NO_ACTIVE_DOC"; return }
$doc = $app.ActiveDocument
if ($doc.Tables.Count -eq 0) { Write-Output "NO_TABLES"; return }
$tbl = $doc.Tables.Item(1)
for ($r = 1; $r -le [Math]::Min(10, $tbl.Rows.Count); $r++) {
  $vals = @()
  for ($c = 1; $c -le $tbl.Columns.Count; $c++) {
    $vals += ($tbl.Cell($r, $c).Range.Text -replace "[\r\a]+$", "").Trim()
  }
  Write-Output ("ROW " + $r + ": " + ($vals -join " | "))
}
# Scrittura zero-focus: $tbl.Cell(2, 3).Range.Text = "EUR 1.250,00"
```

## 4. Export PDF (`ExportAsFixedFormat`) e Copia Sicura (`SaveAs2`)
```powershell
if ($app.Documents.Count -eq 0) { Write-Output "NO_ACTIVE_DOC"; return }
$doc = $app.ActiveDocument
$pdfPath = "C:\Temp\documento_export.pdf"; $copyPath = "C:\Temp\documento_bozza.docx"
$doc.ExportAsFixedFormat($pdfPath, 17) # 17 = wdExportFormatPDF
Write-Output ("PDF_OK: " + $pdfPath)
if ($copyPath -ne $doc.FullName) { $doc.SaveAs2($copyPath); Write-Output ("COPY_OK: " + $copyPath) }
```
