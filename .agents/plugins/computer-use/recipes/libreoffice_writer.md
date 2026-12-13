# Ricetta COM/UNO: LibreOffice Writer Live (`com.sun.star.ServiceManager`)

- **ProgID**: `com.sun.star.ServiceManager` (ponte UNO/COM nativo di LibreOffice su Windows)
- **Requisiti**: LibreOffice installato su Windows con documento Writer aperto (`soffice.bin`). Per file `.odt`/`.docx` chiusi su disco usare **Livello 0A** (Python `odfpy`/`python-docx` o Sidecar `:3016`).
- **Safe Drafts Policy**: Mai sovrascrivere il file originale (`store()`) senza conferma; eseguire modifiche in memoria (annullabili con `Ctrl+Z`) oppure esportare PDF su nuova copia (`storeToURL`).
- **Senza istanza aperta**: `$desktop.getCurrentComponent()` restituisce `$null` oppure un documento Calc/Impress; verificare sempre `$doc.supportsService("com.sun.star.text.TextDocument")` prima di operare.

## 1. Aggancio a Writer Attivo e Lettura Testo (`com_eval`)
Chiama `cu_script(mode:"com_eval", prog_id:"com.sun.star.ServiceManager", script:"...")`:

```powershell
$desktop = $app.CreateInstance("com.sun.star.frame.Desktop")
$doc = $desktop.getCurrentComponent()
if ($null -eq $doc -or -not $doc.supportsService("com.sun.star.text.TextDocument")) {
  Write-Output "NO_ACTIVE_WRITER"; return
}
Write-Output ("URL: " + $doc.getURL())
$fullText = $doc.getText().getString()
Write-Output ("CHARS: " + $fullText.Length)
Write-Output $fullText.Substring(0, [Math]::Min(1500, $fullText.Length))
```

## 2. Ricerca e Sostituzione (`createReplaceDescriptor` / `replaceAll`)

```powershell
$doc = $app.CreateInstance("com.sun.star.frame.Desktop").getCurrentComponent()
if ($null -eq $doc -or -not $doc.supportsService("com.sun.star.text.TextDocument")) { Write-Output "NO_ACTIVE_WRITER"; return }
$rd = $doc.createReplaceDescriptor()
$rd.setSearchString("{{CLIENTE}}")
$rd.setReplaceString("Bianchi Impianti S.r.l.")
$rd.SearchCaseSensitive = $false
$count = $doc.replaceAll($rd)
Write-Output ("REPLACED_COUNT: " + $count)
```

## 3. Lettura e Scrittura Tabelle (`getTextTables`)

```powershell
$doc = $app.CreateInstance("com.sun.star.frame.Desktop").getCurrentComponent()
if ($null -eq $doc -or -not $doc.supportsService("com.sun.star.text.TextDocument")) { Write-Output "NO_ACTIVE_WRITER"; return }
$tables = $doc.getTextTables()
Write-Output ("TABLES: " + $tables.getCount())
if ($tables.getCount() -gt 0) {
  $tbl = $tables.getByIndex(0)
  foreach ($cellName in ($tbl.getCellNames() | Select-Object -First 20)) {
    $val = $tbl.getCellByName($cellName).getString().Trim()
    Write-Output ($cellName + " = " + $val)
  }
  # Scrittura cella (es. B2) zero-focus:
  # $tbl.getCellByName("B2").setString("EUR 890,00")
}
```

## 4. Export PDF (`storeToURL` + Conversione Path Windows ➔ `file:///`)
LibreOffice richiede URI `file:///...`: convertire sempre i path Windows con `[System.Uri]::new($winPath).AbsoluteUri`.

```powershell
$doc = $app.CreateInstance("com.sun.star.frame.Desktop").getCurrentComponent()
if ($null -eq $doc -or -not $doc.supportsService("com.sun.star.text.TextDocument")) { Write-Output "NO_ACTIVE_WRITER"; return }
$winPdf = "C:\Temp\writer_export.pdf"
$fileUrl = ([System.Uri]::new($winPdf)).AbsoluteUri # es. file:///C:/Temp/writer_export.pdf
$prop = $app.Bridge_GetStruct("com.sun.star.beans.PropertyValue")
$prop.Name = "FilterName"
$prop.Value = "writer_pdf_Export"
$args = [object[]]@($prop)
$doc.storeToURL($fileUrl, $args)
Write-Output ("PDF_OK: " + $winPdf)
```
