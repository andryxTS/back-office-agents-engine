---
name: playwright-headless
description: Linee guida ed esecuzione di script Playwright headless ad-hoc per collaudi browser, flussi multi-step, form e verifiche silenziose in background senza aprire finestre desktop.
---

# Playwright Headless — Flussi Programmatici in Background

Usa questa skill quando devi testare flussi interattivi programmati (clic multipli, compilazione form, drawer modali, verifiche token/cookie o screenshot ad alta fedeltà) che richiedono logica procedurale senza aprire finestre sul monitor dell'utente.

---

## 1. 🛡️ Regole Fondamentali & Isolamento

1. **Mai installare pacchetti nel progetto**: Non aggiungere mai playwright a package.json o lockfile. Usa il modulo globale preinstallato:
   `const { chromium, devices } = require('C:/Users/info/.antigravity-tools/node_modules/playwright');`
   - I binari browser risiedono nella cache globale di sistema (`AppData/Local/ms-playwright`): non scaricarli né installarli nel repository utente.
2. **Script Temporanei & Comandi Inline (`node -e` su Windows PowerShell)**:
   - Per flussi multi-step strutturati (login + compilazione + modali + screenshot), salva lo script in `<appDataDir>/brain/<conversation-id>/scratch/<nome_test>.cjs`.
   - Su Windows PowerShell usa `node -e "..."` **solo** per one-liner puliti privi di HTML, apici annidati o backslash; per qualsiasi snippet con markup o JS multilinea usa `write_file` in `scratch/<tmp>.cjs`, esegui `node <path>` e rimuovilo a fine test.
3. **Modalità Silenziosa Obbligatoria**: Avvia sempre con `{ headless: true }`. Nessuna finestra grafica deve aprirsi o rubare il focus all'utente.
4. **Isolamento Porte**:
   - Porte `3000`, `3001`, `3002`, `8000`, `8080` riservate ESCLUSIVAMENTE all'utente.
   - I test dell'agente usano sempre porte libere nel range `3005-3020` *(escludendo sidecar persistenti di progetto es. `:3016`)*.
5. **Divieto Registrazione Video (`recording.webm`)**: Nei collaudi headless non abilitare la registrazione video (`recordVideo`) né salvare file `recording.webm` (se generati temporaneamente per necessità tecniche, eliminarli subito a fine test).
6. **Verifica Incrociata Log Server (`pnpm dev` / Console Backend)**: Al termine di una sessione di test headless contro un ambiente locale, controllare sempre anche i log live del terminale del server di sviluppo (`pnpm dev` / console backend) per escludere errori a runtime (HTTP 500, eccezioni non gestite, stack trace) e verificare che tutte le rotte rispondano con `200 OK`.
7. **Pattern 1-Turno per Screenshot (`run_command` + `read_file` nello stesso turno)**: Quando uno script Playwright `.cjs` in `scratch/` (o `headless-runner.cjs`) salva uno screenshot su un path deterministico noto (es. `<appDataDir>/brain/<conversation-id>/scratch/latest_pw.png`), accoda `read_file("<path>/latest_pw.png")` **nello stesso turno** subito dopo `run_command`: i tool emessi nello stesso turno vengono eseguiti sequenzialmente nell'ordine di emissione, eliminando il turno extra di lettura (~4–5s risparmiati per screenshot).
8. **Diagnostica Fail-Fast nei `catch` Playwright**: In ogni `catch` di timeout/assertion stampa sempre **`document.body.innerText`** (mai `innerHTML.slice`, che tronca sull'header), gli errori `console`/`pageerror` e gli ultimi log `postMessage`/RPC, così l'errore reale emerge al 1° run.
9. **Mock Host MCP App (`@modelcontextprotocol/ext-apps`)**: Nei test headless di MCP App (`ext-apps`), la risposta mock a `ui/initialize` deve rispettare lo schema Zod stretto: ometti `hostContext.displayMode` oppure usa solo `'inline' | 'fullscreen' | 'pip'` (mai `'panel'` o valori inventati); limita `hostCapabilities` a `{ serverTools: {}, openLinks: {} }`.

---

## 2. 📱 Standard Viewport & Device Presets

```javascript
const VIEWPORTS = {
  mobile: {
    viewport: { width: 390, height: 844 },
    userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1',
    isMobile: true,
    hasTouch: true
  },
  tablet: {
    viewport: { width: 820, height: 900 },
    isMobile: false,
    hasTouch: true
  },
  desktop: {
    viewport: { width: 1280, height: 800 },
    isMobile: false,
    hasTouch: false
  }
};
```

---

## 3. 📋 Template Boilerplate Collaudato (CommonJS)

Salva in `scratch/<nome>.cjs` ed esegui con `node <percorso_script>`:

```javascript
const { chromium } = require('C:/Users/info/.antigravity-tools/node_modules/playwright');
const path = require('path');
const fs = require('fs');

const outDir = path.join(__dirname, 'output');
if (!fs.existsSync(outDir)) fs.mkdirSync(outDir, { recursive: true });

async function run() {
  const browser = await chromium.launch({ headless: true });
  
  const context = await browser.newContext({
    viewport: { width: 1280, height: 800 }
  });
  const page = await context.newPage();

  const errors = [];
  page.on('pageerror', err => errors.push(err.message));
  page.on('console', msg => {
    if (msg.type() === 'error') errors.push(msg.text());
  });

  try {
    // 1. Eventuale login / auth
    // await page.goto('http://localhost:3005/api/dev-login?role=coach', { waitUntil: 'networkidle' });

    // 2. Navigazione rotta target
    await page.goto('http://localhost:3005/dashboard', { waitUntil: 'networkidle', timeout: 30000 });

    // 3. Interazioni mirate (clic, input, attese modali)
    // await page.locator('text=LEVER').first().click();
    // await page.waitForSelector('.modal', { state: 'visible', timeout: 5000 });

    // 4. Screenshot di verifica
    const screenshotPath = path.join(outDir, 'test_result.png');
    await page.screenshot({ path: screenshotPath, fullPage: false });
    console.log('[OK] Screenshot salvato:', screenshotPath);

    console.log('[RISULTATO]: SUCCESSO, Errori:', errors.length);
  } catch (err) {
    console.error('[ERRORE PLAYWRIGHT]:', err);
    process.exitCode = 1;
  } finally {
    await browser.close();
  }
}

run();
```

---

## 4. 🧭 Albero Decisionale Browser (3 Livelli)

1. **Livello 1: Runner Headless Globale (Flash / Smoke Check / Multi-Device)**
   - **Scopo**: Verifiche rapide a riga di comando, controllo HTTP 200/500, screenshot immediati (1 riga, zero codice JS generato).
   - **Pattern "Session & Route Chaining"**:
     Se la pagina da testare richiede uno stato previo (cookie, login o mock di sessione), passare la rotta di setup come primo elemento di `--routes`. Tutte le rotte condividono lo stesso browser context:
     `node C:\Users\info\.antigravity-tools\headless-runner.cjs --url=http://localhost:<porta> --routes="/api/auth-bypass,/dashboard" --skip-screenshots="/api/auth-bypass" --devices=mobile,desktop --outDir="<path>"`
   - **Help Rapido**: Eseguire `node C:\Users\info\.antigravity-tools\headless-runner.cjs --help` per la sinossi completa dei flag e gli esempi d'uso.

2. **Livello 2: Script Playwright Headless (Flussi Programmati Multi-Step — Questa SKILL)**
   - **Quando usarlo**: Flussi procedurali con sequenze di azioni mirate (login + clic su elementi + attesa modali/drawer + compilazione form + screenshot specifico) dove non serve esplorazione visiva in tempo reale ma serve logica procedurale completa.
   - **Caratteristiche**: 100% headless (zero finestre o scompiglio su desktop utente). Script salvato in `scratch/<nome>.cjs`.

3. **Livello 3: Subagent 'browser' & MCP Chrome DevTools (Interattivo / Chrome Esistente — SKILL `chrome-browser`)**
   - **Quando usarlo**: Interazione a vista, esplorazione interfacce dinamiche, sessioni autenticate dell'utente in Google Chrome desktop, o quando l'utente richiede espressamente il controllo a video del proprio browser (o comando `/browser`).
   - **Come invocarlo**: Invocare `invoke_subagent` con `TypeName: "browser"` (MAI `self`, MAI `browser_subagent`).
   - **Tool a disposizione**: Riceve automaticamente i tool MCP `mcp_chrome_devtools_*` collegati alla sessione Chrome attiva. Divieto categorico di comandi shell/PowerShell/curl o script di avvio. Per tutti i dettagli operativi, consultare la skill dedicata **`chrome-browser`**.
