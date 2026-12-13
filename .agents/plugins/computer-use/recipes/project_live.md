<!-- RECIPE_META
STATO: VERIFICATA
INTERFACCIA: COM (MSProject.Application)
PROCESSI: winproj
ENGINE_REV: 1
-->

# Ricetta COM: Microsoft Project Live (`MSProject.Application`)

- **ProgID**: `MSProject.Application` (cronoprogrammi/Gantt `.mpp`).
- **Requisiti**: Microsoft Project desktop già aperto con progetto attivo. Verificare prima con `cu_observe` / `com_discover` (`WINPROJ`) per non avviare istanze vuote.
- **Safe Drafts Policy**: Operare in **sola lettura** ed **export PDF su nuovi percorsi**; **MAI** sovrascrivere i file `.mpp` originali senza conferma umana.

## 1. Leggere Task del Cronoprogramma (`ActiveProject.Tasks`)
Chiama `cu_script(mode:"com_eval", prog_id:"MSProject.Application", script:"...")`:

```powershell
$proj = $app.ActiveProject
if ($null -eq $proj) { Write-Output "NO_ACTIVE_PROJECT"; return }
Write-Output ("PROJECT: " + $proj.Name + " | TASKS: " + $proj.Tasks.Count)
$shown = 0
foreach ($t in $proj.Tasks) {
  if ($null -eq $t) { continue } # Project inserisce righe vuote come $null!
  if ($shown -ge 80) { Write-Output "TRUNCATED_80"; break }
  Write-Output ("T{0} | {1} | {2:yyyy-MM-dd}->{3:yyyy-MM-dd} | {4}% | Res:{5}" -f $t.ID, $t.Name, $t.Start, $t.Finish, $t.PercentComplete, $t.ResourceNames)
  $shown++
}
```

## 2. Export PDF Sicuro (`DocumentExport` / Copia Sicura)

```powershell
$proj = $app.ActiveProject
if ($null -eq $proj) { Write-Output "NO_ACTIVE_PROJECT"; return }
$pdfPath = "C:\Temp\cronoprogramma.pdf"
# Esporta la vista corrente in PDF senza modificare il .mpp originale:
$app.DocumentExport($pdfPath)
Write-Output ("PROJECT_PDF_OK: " + $pdfPath)
# Alternativa per copia .mpp sicura (mai sul percorso originale $proj.FullName):
# $app.FileSaveAs("C:\Temp\cronoprogramma_bozza.mpp")
```
