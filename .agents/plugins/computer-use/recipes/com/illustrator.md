# Ricetta COM: Adobe Illustrator (`Illustrator.Application` via ExtendScript JSX)

## Regole Base
- Usa `cu_script` con `mode: "adobe_jsx"`, `app: "illustrator"` (ES3 puro: solo `var`, `function`, `for` — niente `let`/`const`/`=>`).
- Lavora sull'istanza **già aperta** davanti all'utente senza rubare mouse/tastiera.
- In Illustrator le unità interne sono **punti tipografici (`pt`)**: `1 mm = 2.834645 pt`, `1 px = 1 pt` a 72 dpi. L'asse Y cresce verso l'alto (negativo scendendo dall'origine della tavola).

## 1. Ispezionare Tavole (Artboards), Livelli e Testi

    {
      "mode": "adobe_jsx",
      "app": "illustrator",
      "code": "var d=app.activeDocument, out=[d.name, 'artboards:'+d.artboards.length, 'layers:'+d.layers.length]; for(var i=0;i<d.artboards.length;i++){ out.push('AB'+i+':'+d.artboards[i].name+' '+d.artboards[i].artboardRect.join(',')); } for(var t=0;t<d.textFrames.length && t<25;t++){ out.push('TXT'+t+':'+d.textFrames[t].contents.replace(/\\r/g,' ')); } out.join('\\n');"
    }

## 2. Sostituire Testo su Tutte le Tavole (Es. Prezzi, Date, Indirizzi)

    {
      "mode": "adobe_jsx",
      "app": "illustrator",
      "code": "var d=app.activeDocument, n=0; for(var i=0;i<d.textFrames.length;i++){ var tf=d.textFrames[i]; if(tf.contents.indexOf('2025')!==-1){ tf.contents=tf.contents.replace(/2025/g,'2026'); n++; } } 'Sostituiti '+n+' blocchi testo';"
    }

## 3. Esportare Anteprima PNG della Tavola Attiva (per verifica visiva `read_file`)

    {
      "mode": "adobe_jsx",
      "app": "illustrator",
      "code": "var d=app.activeDocument, f=new File('C:/Temp/ai_preview.png'), opt=new ExportOptionsPNG24(); opt.artBoardClipping=true; opt.antiAliasing=true; opt.transparency=true; d.exportFile(f, ExportType.PNG24, opt); 'OK: C:/Temp/ai_preview.png';"
    }

## 4. Esportare PDF di Stampa senza Sovrascrivere l'`.ai`

    var d = app.activeDocument;
    var pdfOpts = new PDFSaveOptions();
    pdfOpts.preserveEditability = false;
    d.saveAs(new File("C:/Temp/esecutivo.pdf"), pdfOpts);

## Sicurezza
- Prima di modificare tracciati complessi o ridimensionare tavole, chiedi o fai una copia del file `.ai` (comandi errati sulle artboard possono chiudere Illustrator).
