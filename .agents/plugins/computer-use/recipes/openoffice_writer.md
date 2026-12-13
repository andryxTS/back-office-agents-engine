<!-- RECIPE_META
STATO: BOZZA
INTERFACCIA: COM/UNO (com.sun.star.ServiceManager)
PROCESSI: openoffice, swriter
ENGINE_REV: 1
ULTIMO_UTILIZZO: Mai utilizzato
CHAT_ID: nessuno
-->

# Ricetta COM/UNO: OpenOffice Writer Live (`com.sun.star.ServiceManager`)

- **ProgID**: `com.sun.star.ServiceManager` (Apache OpenOffice usa lo stesso ponte UNO/COM di LibreOffice; vedi anche ricetta `libreoffice_writer`).
- **Livello 0A per file chiusi**: per `.odt`/`.doc`/`.docx` chiusi su disco usare Python o Sidecar `:3016` (mai GUI).
- **Safe Drafts Policy**: mai sovrascrivere l'originale (`store()`) senza conferma; preferire modifiche reversibili (`Ctrl+Z`) o export su nuova copia (`storeToURL`).

## 1. Aggancio a Writer Attivo e Lettura Testo (`com_eval`)
Chiama `cu_script(mode:"com_eval", prog_id:"com.sun.star.ServiceManager", script:"...")`:

```powershell
$desktop = $app.CreateInstance("com.sun.star.frame.Desktop")
$doc = $desktop.getCurrentComponent()
if ($null -eq $doc -or -not $doc.supportsService("com.sun.star.text.TextDocument")) {
  Write-Output "NO_ACTIVE_WRITER"; return
}
Write-Output ("URL: " + $doc.getURL())
$txt = $doc.getText().getString()
Write-Output ("CHARS: " + $txt.Length)
Write-Output $txt.Substring(0, [Math]::Min(1500, $txt.Length))
```

## 2. Ricerca e Sostituzione (`createReplaceDescriptor`)

```powershell
$doc = $app.CreateInstance("com.sun.star.frame.Desktop").getCurrentComponent()
if ($null -eq $doc -or -not $doc.supportsService("com.sun.star.text.TextDocument")) { Write-Output "NO_ACTIVE_WRITER"; return }
$rd = $doc.createReplaceDescriptor()
$rd.setSearchString("{{CLIENTE}}")
$rd.setReplaceString("Mario Rossi")
$rd.SearchCaseSensitive = $false
Write-Output ("REPLACED: " + $doc.replaceAll($rd))
```

## 3. Export PDF su Copia (`storeToURL`)

```powershell
$doc = $app.CreateInstance("com.sun.star.frame.Desktop").getCurrentComponent()
if ($null -eq $doc -or -not $doc.supportsService("com.sun.star.text.TextDocument")) { Write-Output "NO_ACTIVE_WRITER"; return }
$winPdf = "C:\Temp\openoffice_export.pdf"
$fileUrl = ([System.Uri]::new($winPdf)).AbsoluteUri
$prop = $app.Bridge_GetStruct("com.sun.star.beans.PropertyValue")
$prop.Name = "FilterName"; $prop.Value = "writer_pdf_Export"
$doc.storeToURL($fileUrl, [object[]]@($prop))
Write-Output ("PDF_OK: " + $winPdf)
```
