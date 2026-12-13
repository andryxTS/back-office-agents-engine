# Ricetta COM: Adobe Acrobat Pro Live (`AcroExch.App` / `AcroExch.PDDoc`)

- **ProgID**: `AcroExch.App` (finestra Acrobat attiva) e `AcroExch.PDDoc` (apertura/manipolazione PDF su disco).
- **Requisiti**: **Adobe Acrobat Pro o Standard** (versione completa a pagamento). **Adobe Acrobat Reader gratuito NON espone COM**! Nel 95% dei casi su PDF chiusi usare prima **Livello 0A** (Python `pypdf` / `pymupdf` / `universal_pdf_engine.py` o Sidecar `:3016`).
- **Safe Drafts Policy**: Salvare sempre eventuali compilazioni su **nuova copia** (`$pdDoc.Save(1, $outPdf)`) con nome distinto; **mai** sovrascrivere il PDF originale senza backup preventivo.
- **Senza istanza aperta**: `AcroExch.PDDoc` funziona in background senza aprire finestre visibili (`cu_script(mode:"com_eval", prog_id:"AcroExch.PDDoc", ...)`). `AcroExch.App` invece aggancia l'istanza attiva e restituisce `$null` da `GetActiveDoc()` se nessun PDF è aperto a schermo.

## 1. Ispezionare PDF e Pagina Attualmente Aperti (`prog_id: "AcroExch.App"`)
Chiama `cu_script(mode:"com_eval", prog_id:"AcroExch.App", script:"...")`:

```powershell
$avDoc = $app.GetActiveDoc()
if ($null -eq $avDoc) { Write-Output "NO_ACTIVE_PDF"; return }
$pdDoc = $avDoc.GetPDDoc()
$view = $avDoc.GetAVPageView()
Write-Output ("TITLE: " + $avDoc.GetTitle(0))
Write-Output ("FILE: " + $pdDoc.GetFileName())
Write-Output ("PAGES: " + $pdDoc.GetNumPages())
Write-Output ("CURRENT_PAGE: " + ($view.GetPageNum() + 1)) # 0-based -> 1-based
```

## 2. Aprire `PDDoc` su Disco, Contare Pagine e Leggere Metadati (`prog_id: "AcroExch.PDDoc"`)
Chiama `cu_script(mode:"com_eval", prog_id:"AcroExch.PDDoc", script:"...")` (`$app` è già il `PDDoc`; senza `prog_id` usare `New-Object -ComObject AcroExch.PDDoc`):

```powershell
$inPdf = "C:\Temp\modulo.pdf"
if (-not $app.Open($inPdf)) { Write-Output "OPEN_FAILED"; return }
try {
  Write-Output ("PAGES: " + $app.GetNumPages())
  Write-Output ("TITLE: " + $app.GetInfo("Title"))
  Write-Output ("AUTHOR: " + $app.GetInfo("Author"))
} finally {
  [void]$app.Close()
}
```

## 3. Estrarre Testo e Campi Modulo AcroForm via `GetJSObject()` (`prog_id: "AcroExch.PDDoc"`)

```powershell
$inPdf = "C:\Temp\modulo.pdf"
if (-not $app.Open($inPdf)) { Write-Output "OPEN_FAILED"; return }
try {
  $jso = $app.GetJSObject()
  $nf = [int]$jso.numFields
  Write-Output ("FIELDS_COUNT: " + $nf)
  for ($i = 0; $i -lt [Math]::Min(50, $nf); $i++) {
    $name = $jso.getNthFieldName($i)
    $fld = $jso.getField($name)
    Write-Output ("FIELD|" + $name + "|" + $fld.type + "=" + $fld.value)
  }
  # Estrazione prime 80 parole di pagina 1 (indice 0):
  $nw = [Math]::Min(80, [int]$jso.getPageNumWords(0))
  $words = for ($w = 0; $w -lt $nw; $w++) { $jso.getPageNthWord(0, $w, $false) }
  Write-Output ("PAGE1_TEXT: " + ($words -join " "))
} finally {
  [void]$app.Close()
}
```

## 4. Compilare Campi Modulo e Salvare su Nuova Copia (Safe Draft)

```powershell
$inPdf  = "C:\Temp\modulo.pdf"
$outPdf = "C:\Temp\modulo_compilato_bozza.pdf"
if ($inPdf -eq $outPdf) { Write-Output "BLOCKED_OVERWRITE"; return }
if (-not $app.Open($inPdf)) { Write-Output "OPEN_FAILED"; return }
try {
  $jso = $app.GetJSObject()
  $f = $jso.getField("RagioneSociale")
  if ($null -ne $f) { $f.value = "Rossi Termoidraulica S.r.l." }
  # 1 = PDSaveFull (salva su copia nuova, mai sull'originale!)
  $saved = $app.Save(1, $outPdf)
  Write-Output ("SAVED_COPY: " + $saved + " -> " + $outPdf)
} finally {
  [void]$app.Close()
}
```
