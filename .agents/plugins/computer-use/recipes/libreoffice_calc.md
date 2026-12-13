# Ricetta COM/UNO: LibreOffice Calc Live (`com.sun.star.ServiceManager`)

- **ProgID**: `com.sun.star.ServiceManager` (bridge UNO/COM Windows) | **Requisiti**: LibreOffice Calc aperto (`soffice.bin`). Per `.ods`/`.xlsx` chiusi usare **Livello 0A** (`odfpy`/`openpyxl` o Sidecar `:3016`).
- **Safe Drafts Policy**: Mai sovrascrivere l'originale (`store()`) senza conferma; preferire modifiche in memoria (reversibili con `Ctrl+Z`) o export PDF su copia (`storeToURL`).
- **Senza istanza aperta**: Controllare sempre `$null -ne $doc` e `$doc.supportsService("com.sun.star.sheet.SpreadsheetDocument")`.

## 1. Aggancio a Calc Attivo ed Elenco Fogli (`com_eval`)
Chiama `cu_script(mode:"com_eval", prog_id:"com.sun.star.ServiceManager", script:"...")`:
```powershell
$doc = $app.CreateInstance("com.sun.star.frame.Desktop").getCurrentComponent()
if ($null -eq $doc -or -not $doc.supportsService("com.sun.star.sheet.SpreadsheetDocument")) {
  Write-Output "NO_ACTIVE_CALC"; return
}
Write-Output ("URL: " + $doc.getURL())
Write-Output ("SHEETS: " + ($doc.getSheets().getElementNames() -join ", "))
```

## 2. Lettura Celle e Range (`getCellByPosition` / `getCellRangeByName`)
`getCellByPosition($col, $row)` è **0-based** in ordine **(colonna, riga)**.
```powershell
$doc = $app.CreateInstance("com.sun.star.frame.Desktop").getCurrentComponent()
if ($null -eq $doc -or -not $doc.supportsService("com.sun.star.sheet.SpreadsheetDocument")) { Write-Output "NO_ACTIVE_CALC"; return }
$sheet = $doc.getCurrentController().getActiveSheet()
Write-Output ("ACTIVE_SHEET: " + $sheet.getName())
$c0 = $sheet.getCellByPosition(0, 0) # A1
Write-Output ("A1 s=" + $c0.getString() + " v=" + $c0.getValue() + " f=" + $c0.getFormula())
$data = $sheet.getCellRangeByName("A1:D5").getDataArray()
for ($r = 0; $r -lt $data.Length; $r++) { Write-Output ("R" + ($r + 1) + ": " + (($data[$r]) -join " | ")) }
```

## 3. Scrittura Valori, Testi e Formule (Zero-Focus)
```powershell
$doc = $app.CreateInstance("com.sun.star.frame.Desktop").getCurrentComponent()
if ($null -eq $doc -or -not $doc.supportsService("com.sun.star.sheet.SpreadsheetDocument")) { Write-Output "NO_ACTIVE_CALC"; return }
$sheet = $doc.getSheets().getByIndex(0)
$sheet.getCellByPosition(0, 1).setString("Rossi S.r.l.") # A2 testo
$sheet.getCellByPosition(1, 1).setValue(1450.50)         # B2 numero (punto decimale)
$sheet.getCellByPosition(2, 1).setFormula("=B2*1.22")    # C2 formula EN-US
Write-Output ("C2_CALC: " + $sheet.getCellByPosition(2, 1).getValue())
```

## 4. Export PDF (`storeToURL` + URI `file:///`)
```powershell
$doc = $app.CreateInstance("com.sun.star.frame.Desktop").getCurrentComponent()
if ($null -eq $doc -or -not $doc.supportsService("com.sun.star.sheet.SpreadsheetDocument")) { Write-Output "NO_ACTIVE_CALC"; return }
$winPdf = "C:\Temp\calc_export.pdf"
$fileUrl = ([System.Uri]::new($winPdf)).AbsoluteUri
$prop = $app.Bridge_GetStruct("com.sun.star.beans.PropertyValue")
$prop.Name = "FilterName"; $prop.Value = "calc_pdf_Export"
$doc.storeToURL($fileUrl, [object[]]@($prop))
Write-Output ("PDF_OK: " + $winPdf)
```
