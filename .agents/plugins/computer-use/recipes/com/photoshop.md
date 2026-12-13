# Ricetta COM: Adobe Photoshop (ExtendScript JSX, CS5.1–CC)

Grafica **ES3** zero-focus (`focus_stolen: false`) via `cu_script(mode:"adobe_jsx", app:"photoshop", code:"...")`.

## 1. Libreria (`// @cu-include recipes/lib/ps_helpers.jsx` — NON leggere con `read_file`)
- `createDoc(w,h,dpi,name,bgR,bgG,bgB)` -> RGB 8-bit (`Units.PIXELS`/`TypeUnits.PIXELS`).
- `makeRGB(r,g,b)` -> `SolidColor` | `safeFont(pref)` -> PostScript valido (cache O(1), fallback `ArialMT`).
- `placePhoto(doc,path,x,y,w,h,mode,name,clip)` -> `app.open`->RGB/8-bit->`copy`/`copy(true)` (alpha)->`close(SaveOptions.DONOTSAVECHANGES)`->`paste()`->resize `'cover'`|`'contain'`->mask `RvlS` (`clip` default `true` su `'cover'`).
- `drawRect(doc,name,x1,y1,x2,y2,r,g,b,op)` | `drawFrame(...,strokePx,op)`.
- `drawRoundedRect(doc,name,x1,y1,x2,y2,rad,r,g,b,op,shadowOpts)` -> shape vector (`shadowOpts`: `true`|`{opacity,angle,dist,size,r,g,b}`).
- `addDropShadow(layer,op,ang,dist,size,r,g,b)` -> Layer Style `DrSh`.
- `addPointText(doc,name,txt,x,y,sz,font,r,g,b,just,trk)` / `addBoxText(doc,name,txt,x,y,w,h,sz,lead,font,r,g,b,just,trk)` -> `LayerKind.TEXT`, compensa **DPI `> 72`** (`pt`), `position` `px`, `safeFont`.
- `drawBadge(doc,name,txt,cx,cy,padX,padY,rad,bgRGB,txtRGB,sz,font,shadowOpts)` -> pillola centrata su `(cx,cy)` (centro pillola, `bounds` reali, `{bg,text}`).
- `sampleAvgColor(doc,x,y,w,h)` -> `[r,g,b]` | `fitTextToWidth(layer,maxW,minPx)` | `savePsdAndJpg(doc,psd,jpg,q)`.

## 2. `cu_script`, `wrap_history` & `// @cu-step`
- **1 solo `Ctrl+Z`**: 1 script **senza `@cu-step`** + `wrap_history: true` + `history_name` (`suspendHistory`).
- **`wrap_history: false`**: read-only o nuovo doc (`createDoc`) con altri doc aperti.
- **`// @cu-step <Label>`**: solo top-level (MAI in `try`/`finally` o `{}`).
- **UTF-8 & Preview**: accenti nativi (`"è"`,`"€"`); `export_jpg_path:"C:\\Temp\\ps_preview.jpg"` (`asCopy=true`) + `read_file`.

## 3. Template Atomico (`try / finally`, 1 `Ctrl+Z`)
```javascript
// @cu-include recipes/lib/ps_helpers.jsx
var pr=app.preferences.rulerUnits, pt=app.preferences.typeUnits, pd=app.displayDialogs;
app.preferences.rulerUnits=Units.PIXELS; app.preferences.typeUnits=TypeUnits.PIXELS; app.displayDialogs=DialogModes.NO;
try {
  var d=app.activeDocument, W=d.width.as('px'), H=d.height.as('px');
  drawRect(d,'Sfondo',0,0,W,H,18,24,38,100);
  placePhoto(d,'C:\\path\\foto.jpg',0,0,W,H,'cover','Hero');
  addPointText(d,'Titolo','TITOLO\rSOTTOTITOLO',W/2,160,64,'Arial-BoldMT',255,255,255,Justification.CENTER);
  return 'OK '+Math.round(W)+'x'+Math.round(H);
} finally {
  app.preferences.rulerUnits=pr; app.preferences.typeUnits=pt; app.displayDialogs=pd;
}
```
Ispezione (`wrap_history:false`): `l.kind===LayerKind.TEXT?l.textItem.contents.replace(/\r/g,' | '):''`.

## 4. Tipografia, Safe Drafts & ES3 Anti-Crash
- **Testo**: a-capo **SOLO `\r`** (mai `\n`); `TypeUnits.PIXELS`. Font: `Arial-BoldMT`, `Arial-Black`, `Impact`, `SegoeUI-Bold`, `Calibri-Bold`, `Verdana-Bold`, `ArialMT`, `Georgia-Bold`.
- **Z-Order & Safe Drafts**: fondo->alto; **MAI `d.flatten()`**, mai sovrascrivere `.psd` originali (`d.duplicate('copia_ai')`).
- **ES3 anti-crash**: solo `var`, `function(){}`, `+`, `for(var i=0;...)`, zero trailing commas; **MAI** `let`/`const`/`=>`/backtick/`map`/`forEach`/`includes`/`JSON.stringify`.
- **`COM_APP_NOT_RUNNING`**: `cu_run(action:"launch_app", command:"Photoshop.exe", reuse_existing:true, wait_timeout_ms:15000, snapshot_after:false)` o `psd-tools`.
