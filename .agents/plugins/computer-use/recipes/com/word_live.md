# Ricetta COM: Word Live (`Word.Application`)

## Quando usarla
- **Solo** quando il documento Word è **già aperto davanti all'utente** (lavoro a 4 mani).
- Se il `.docx` è chiuso su disco → usa **Livello 0A** (Python `python-docx` o Sidecar `:3016`).

## Via Rapida Built-in (`cu_script` mode `office_live`)
1. Informazioni documento attivo, segnalibri e testo selezionato dall'utente:

    {"mode":"office_live","app":"word","op":"info"}

2. Leggi il testo a blocchi (paginabile con `start_para` e `max_paras`):

    {"mode":"office_live","app":"word","op":"read_text","start_para":1,"max_paras":60,"max_bytes":10000}

3. Inserisci testo esattamente al cursore dell'utente (4 mani!):

    {"mode":"office_live","app":"word","op":"insert_at_selection","text":"Condizioni di pagamento: 30 gg d.f.f.m."}

4. Sostituzione mirata o compilazione segnalibro:

    {"mode":"office_live","app":"word","op":"replace_text","find":"{{CLIENTE}}","replace":"Rossi S.r.l.","replace_all":true}

    {"mode":"office_live","app":"word","op":"set_bookmark","bookmark":"TotaleOfferta","text":"€ 2.450,00 + IVA"}

5. Accoda un nuovo paragrafo a fine documento:

    {"mode":"office_live","app":"word","op":"append_paragraph","text":"Restiamo a disposizione per chiarimenti."}

## Operazioni Avanzate via `com_eval` (Tabelle / Export PDF / Revisioni)
Usa `com_eval` per leggere tabelle o esportare in PDF senza sovrascrivere il `.docx`:

    $wd = $null; $doc = $null
    try {
      $wd = [Runtime.InteropServices.Marshal]::GetActiveObject("Word.Application")
      $doc = $wd.ActiveDocument
      # 17 = wdExportFormatPDF
      $doc.ExportAsFixedFormat("C:\Temp\contratto.pdf", 17)
      Write-Output ("OK:" + $doc.Name + " tables=" + $doc.Tables.Count)
    } finally {
      if ($doc) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($doc) }
      if ($wd) { [void][Runtime.InteropServices.Marshal]::ReleaseComObject($wd) }
    }

## Sicurezza & Buone Pratiche
- **Attiva Revisioni (Track Changes)** se l'utente vuole vedere le modifiche evidenziate su un contratto: `$doc.TrackRevisions = $true` prima delle modifiche.
- **Mai sovrascrivere** il file originale (`$doc.Save()`) senza conferma: lascia che l'utente controlli e salvi con `Ctrl+S` (oppure `Ctrl+Z` per annullare).
