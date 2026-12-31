---
name: android-media-galleria
description: Trasferimento rapido video/foto tra smartphone Android e PC (Camera, WhatsApp, Download), indicizzazione immediata in Galleria (MediaStore) e ponte verso Video & Audio Studio.
---

# SOTTO-SKILL: Media & Galleria Android (`Skills/android/01_MEDIA_E_GALLERIA.md`)

> **Hub principale**: [`Skills/SKILL_ANDROID_COWORKING.md`](../SKILL_ANDROID_COWORKING.md) *(prerequisiti: solo Android, cavo USB per prima connessione / `enable-tcpip`).*

---

## 1. Flusso Video/Foto PC ↔ Galleria (Zero Cloud, Zero Ricompressione)
1. **Elenca i file recenti sul telefono**:
   ```powershell
   python tools/android_bridge.py list-media --source camera --ext mp4 --limit 10 --json
   # Altre sorgenti: --source whatsapp | downloads | backoffice | all
   ```
2. **Scarica l'ultimo video (o un file specifico) sul PC** *(mai dentro una cartella cloud/Drive!)*:
   - Per i **video**, verifica prima `python tools/storage_guard.py video-dir status --json`: usa la `video_dir` locale non-cloud configurata (se `configured: false`, chiedi all'utente quale cartella Video locale usare proponendo `suggestions[]` e salvala con `video-dir set --path ... --create --json`).
   ```powershell
   python tools/android_bridge.py pull-latest --source camera --ext mp4 --dest-dir "<video_dir_locale_no_cloud>" --json
   python tools/android_bridge.py pull --remote "/sdcard/DCIM/Camera/<file.mp4>" --local "<video_dir_locale_no_cloud>\<file.mp4>" --json
   ```
3. **Editing su PC** *(opzionale)*: apri il file scaricato con **Video & Audio Studio** (`vs_open_studio`) e segui [`Skills/SKILL_VIDEO_COWORKING.md`](../SKILL_VIDEO_COWORKING.md).
4. **Ricarica il file modificato direttamente nella Galleria del telefono**:
   ```powershell
   python tools/android_bridge.py push-gallery --local "<file_editato.mp4>" --album BackOffice --json
   ```
   - Salva in `/sdcard/DCIM/BackOffice/<nome>`, avvia automaticamente la scansione **MediaStore** e restituisce `mediastore_indexed: true|false`.
   - Il video/foto compare subito nell'album **BackOffice** e in **Recenti**, pronto per Instagram o WhatsApp.
5. **Apertura condivisione rapida sul telefono** *(opzionale, solo su richiesta)*:
   ```powershell
   python tools/android_bridge.py share-media --remote "/sdcard/DCIM/BackOffice/<file_editato.mp4>" --mime video/mp4 --json
   ```
   *(Apre il foglio di condivisione Android; lascia sempre il tap finale di pubblicazione all'utente.)*
