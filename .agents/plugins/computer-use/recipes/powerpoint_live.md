# Ricetta COM: PowerPoint Live (`PowerPoint.Application`)

- **ProgID**: `PowerPoint.Application`
- **Requisiti**: Microsoft PowerPoint desktop aperto con una presentazione attiva. Per file `.pptx` chiusi su disco preferire **Livello 0A** (Python `python-pptx`).
- **Safe Drafts Policy**: Non sovrascrivere il `.pptx` originale (`$pres.Save()`) e non chiudere la presentazione senza conferma esplicita; l'utente può sempre fare `Ctrl+Z` o esportare in PDF su percorso separato.
- **Senza istanza aperta**: Controllare prima con `com_discover` o `office_live(app:"powerpoint", op:"info")`. In `com_eval` con `prog_id:"PowerPoint.Application"`, verificare sempre `$app.Presentations.Count -gt 0` prima di accedere a `$app.ActivePresentation`.

## 0. Via Rapida Built-in (`office_live`)
Per indice slide e lettura rapida usare `cu_script(mode:"office_live", app:"powerpoint", op:"info"|"read_slide", slide_index:1)`. Usare `com_eval` sotto per modifiche segnaposto, note relatore ed export PDF.

## 1. Leggere Tutte le Slide, Segnaposto e Testi (`com_eval`)
Chiama `cu_script(mode:"com_eval", prog_id:"PowerPoint.Application", script:"...")`:

```powershell
if ($app.Presentations.Count -eq 0) { Write-Output "NO_ACTIVE_PRESENTATION"; return }
$pres = $app.ActivePresentation
Write-Output ("PRES: " + $pres.Name + " | SLIDES: " + $pres.Slides.Count)
foreach ($sl in $pres.Slides) {
  Write-Output ("--- SLIDE " + $sl.SlideIndex + " ---")
  foreach ($sh in $sl.Shapes) {
    if ($sh.HasTextFrame -eq -1 -and $sh.TextFrame.HasText -eq -1) {
      $txt = ($sh.TextFrame.TextRange.Text -replace "`r", " / ").Trim()
      Write-Output ("  [" + $sh.Name + "] " + $txt)
    }
  }
}
```

## 2. Modificare Testo in Segnaposto o Aggiungere Nuova Slide

```powershell
if ($app.Presentations.Count -eq 0) { Write-Output "NO_ACTIVE_PRESENTATION"; return }
$pres = $app.ActivePresentation
# Aggiungi slide Titolo + Contenuto (2 = ppLayoutText) in coda
$idx = $pres.Slides.Count + 1
$sl = $pres.Slides.Add($idx, 2)
$sl.Shapes.Title.TextFrame.TextRange.Text = "Riepilogo Commerciale Q4"
$sl.Shapes.Item(2).TextFrame.TextRange.Text = "- Fatturato consolidato`r- Nuovi clienti PMI`r- Prossime scadenze"
Write-Output ("ADDED_SLIDE: " + $idx)
# Per sostituire testo in una slide esistente:
# $pres.Slides.Item(1).Shapes.Title.TextFrame.TextRange.Text = "Nuovo Titolo"
```

## 3. Leggere e Inserire Note Relatore (`NotesPage`)

```powershell
if ($app.Presentations.Count -eq 0) { Write-Output "NO_ACTIVE_PRESENTATION"; return }
$pres = $app.ActivePresentation
$sl = $pres.Slides.Item(1)
$notesShape = $sl.NotesPage.Shapes.Placeholders.Item(2)
$curNotes = $notesShape.TextFrame.TextRange.Text
Write-Output ("CURRENT_NOTES: " + $curNotes)
$notesShape.TextFrame.TextRange.Text = "Ricordare sconto 5% per pagamento anticipato."
Write-Output "NOTES_UPDATED"
```

## 4. Export PDF (`ExportAsFixedFormat`) e Anteprima PNG

```powershell
if ($app.Presentations.Count -eq 0) { Write-Output "NO_ACTIVE_PRESENTATION"; return }
$pres = $app.ActivePresentation
$pdfPath = "C:\Temp\presentazione_export.pdf"
# 2 = ppFixedFormatTypePDF, 1 = ppFixedFormatIntentScreen
$pres.ExportAsFixedFormat($pdfPath, 2, 1)
Write-Output ("PDF_OK: " + $pdfPath)
# Anteprima singola slide in PNG per ispezione visiva (es. slide 1):
# $pres.Slides.Item(1).Export("C:\Temp\slide_1.png", "PNG", 1280, 720)
```
