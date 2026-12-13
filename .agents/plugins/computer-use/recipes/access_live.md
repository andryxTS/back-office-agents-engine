# Ricetta COM: Microsoft Access Live (`Access.Application`)

- **ProgID**: `Access.Application`
- **Requisiti**: Microsoft Access desktop aperto su un database `.accdb` / `.mdb` (molto diffuso in gestionali artigiani e PMI italiane).
- **Safe Drafts Policy**: Operare in **sola lettura** (SELECT / elenco oggetti) ed **export su nuovi file** (`.xlsx` / `.pdf`). **DIVIETO** di eseguire query `DELETE`, `DROP`, `UPDATE` o modifiche strutturali senza backup esplicito del `.accdb` e conferma umana.
- **Senza istanza aperta**: Verificare con `com_discover` o `cu_observe` che `MSACCESS.EXE` sia aperto. In `com_eval` con `prog_id:"Access.Application"`, controllare sempre `$null -ne $app.CurrentDb()`: se nullo, uscire senza aprire/creare DB (e chiudere `$app.Quit()` se istanziato invisibile).

## 1. Elencare Tabelle, Query e Report del DB Aperto (`com_eval`)
Chiama `cu_script(mode:"com_eval", prog_id:"Access.Application", script:"...")`:

```powershell
$db = $app.CurrentDb()
if ($null -eq $db) { Write-Output "NO_OPEN_DB"; return }
Write-Output ("DB: " + $db.Name)
Write-Output "=== TABELLE ==="
foreach ($t in $app.CurrentData.AllTables) {
  if (-not $t.Name.StartsWith("MSys")) { Write-Output ("  T: " + $t.Name) }
}
Write-Output "=== QUERY ==="
foreach ($q in $app.CurrentData.AllQueries) { Write-Output ("  Q: " + $q.Name) }
Write-Output "=== REPORT ==="
foreach ($r in $app.CurrentProject.AllReports) { Write-Output ("  R: " + $r.Name) }
```

## 2. Leggere Record via DAO (`CurrentDb().OpenRecordset`)

```powershell
$db = $app.CurrentDb()
if ($null -eq $db) { Write-Output "NO_OPEN_DB"; return }
$sql = "SELECT TOP 20 * FROM Clienti"
$rs = $db.OpenRecordset($sql, 4) # 4 = dbOpenSnapshot (sola lettura veloce)
try {
  $cols = @()
  for ($i = 0; $i -lt $rs.Fields.Count; $i++) { $cols += $rs.Fields.Item($i).Name }
  Write-Output ($cols -join " | ")
  while (-not $rs.EOF) {
    $row = @()
    for ($i = 0; $i -lt $rs.Fields.Count; $i++) { $row += [string]$rs.Fields.Item($i).Value }
    Write-Output ($row -join " | ")
    $rs.MoveNext()
  }
} finally {
  if ($rs) { $rs.Close() }
}
```

## 3. Esportare Tabella o Query in Excel `.xlsx` (`DoCmd.TransferSpreadsheet`)

```powershell
if ($null -eq $app.CurrentDb()) { Write-Output "NO_OPEN_DB"; return }
$tableOrQuery = "Fatture_Scadute"
$xlsxPath = "C:\Temp\export_access.xlsx"
# 1 = acExport, 10 = acSpreadsheetTypeExcel12Xml (.xlsx), $true = HasFieldNames
$app.DoCmd.TransferSpreadsheet(1, 10, $tableOrQuery, $xlsxPath, $true)
Write-Output ("XLSX_OK: " + $xlsxPath)
```

## 4. Esportare un Report in PDF (`DoCmd.OutputTo`)

```powershell
if ($null -eq $app.CurrentDb()) { Write-Output "NO_OPEN_DB"; return }
$reportName = "Riepilogo_Ordini"
$pdfPath = "C:\Temp\report_access.pdf"
# 3 = acOutputReport; $false = non aprire subito il lettore PDF (zero-focus)
$app.DoCmd.OutputTo(3, $reportName, "PDF Format (*.pdf)", $pdfPath, $false)
Write-Output ("PDF_OK: " + $pdfPath)
```

## Note Operative
- Se il database è aperto in modalità esclusiva o ha una form modale aperta, `DoCmd.OutputTo` può andare in timeout: aumentare `timeout_ms` fino a `25000` o verificare con `cu_observe`.
- Evitare `TransferSpreadsheet` con `acImport` (0) senza validazione preventiva dei tipi colonna.
