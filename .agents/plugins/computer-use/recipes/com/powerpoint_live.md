# Ricetta COM: PowerPoint Live (`PowerPoint.Application`)

## Quando usarla
- Quando una presentazione è **già aperta** su schermo e l'utente chiede revisioni testuali, nuove slide o export PDF/immagini a 4 mani.
- Per file `.pptx` chiusi → usa **Livello 0A** (Python `python-pptx`).

## Via Rapida Built-in (`cu_script` mode `office_live`)
1. Indice presentazione attiva e titoli slide:

    {"mode":"office_live","app":"powerpoint","op":"info"}

2. Leggi tutto il testo di una slide (1-based):

    {"mode":"office_live","app":"powerpoint","op":"read_slide","slide_index":2}

## Operazioni Avanzate via `com_eval` (Nuova Slide / Modifica Testo / Export PDF)

    $pp = $null; $pres = $null; $slide = $null
    try {
      $pp = [Runtime.InteropServices.Marshal]::GetActiveObject("PowerPoint.Application")
      $pres = $pp.ActivePresentation
      # Aggiungi slide titolo+contenuto (ppLayoutText = 2) alla fine
      $idx = $pres.Slides.Count + 1
      $slide = $pres.Slides.Add($idx, 2)
      $slide.Shapes.Title.TextFrame.TextRange.Text = "Prossimi Passi Q1"
      $slide.Shapes.Item(2).TextFrame.TextRange.Text = "- Revisione listini`r- Lancio campagna clienti"
      Write-Output ("OK: slide " + $idx + " aggiunta in " + $pres.Name)
    } finally {
      if ($slide) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($slide) }
      if ($pres) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($pres) }
      if ($pp) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($pp) }
    }

## Export PDF Rapido (senza sovrascrivere il `.pptx`)
- Dentro lo stesso pattern `try/finally`: `$pres.SaveAs("C:\Temp\presentazione.pdf", 32)` (`32 = ppSaveAsPDF`).
- Per esportare una singola slide come PNG per verifica visiva: `$pres.Slides.Item(1).Export("C:\Temp\slide1.png", "PNG", 1280, 720)`.

## Sicurezza
- Non chiudere la presentazione e non sovrascrivere il `.pptx` originale senza conferma esplicita.
