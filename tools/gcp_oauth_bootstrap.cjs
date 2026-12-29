#!/usr/bin/env node
/**
 * gcp_oauth_bootstrap.cjs — Automazione deterministica Playwright CDP (:9223) per:
 *   1) Creazione/selezione progetto GCP ("Back-Office Agents")
 *   2) Abilitazione 5 API (Docs, Sheets, Drive, Slides, Calendar)
 *   3) Configurazione Branding + Audience -> "In produzione" (token permanenti)
 *   4) Creazione client OAuth Web App + salvataggio diretto di client_secret.json
 *      (zero dipendenza da %USERPROFILE%\Downloads)
 *   5) Opzionale --run-oauth / --oauth-only: esecuzione auth_gdocs.py + auth_gcalendar.py
 *      con intercettazione streaming AUTH_URL: e consenso automatico su :9223
 *
 * Non usa mai context.newPage() né page.bringToFront(); passa da tools/cdp_helper.cjs.
 * Non stampa mai client_secret o token su stdout/stderr.
 */

"use strict";

const fs = require("fs");
const path = require("path");
const { spawn, spawnSync } = require("child_process");
const {
  DEFAULT_PORT,
  connectHiddenPage,
  isCdpReachable,
  resolvePythonExe,
} = require("./cdp_helper.cjs");

const ENGINE_ROOT = path.resolve(__dirname, "..");
const CHROME_TOOL_PY = path.join(__dirname, "chrome_backoffice.py");

const REQUIRED_APIS = [
  { id: "docs.googleapis.com", label: "Google Docs API" },
  { id: "sheets.googleapis.com", label: "Google Sheets API" },
  { id: "drive.googleapis.com", label: "Google Drive API" },
  { id: "slides.googleapis.com", label: "Google Slides API" },
  { id: "calendar-json.googleapis.com", label: "Google Calendar API" },
];

function defaultClientSecretPath() {
  if (process.platform === "win32") {
    const appData = process.env.APPDATA || path.join(require("os").homedir(), "AppData", "Roaming");
    return path.join(appData, "backoffice", "oauth", "client_secret.json");
  }
  return path.join(require("os").homedir(), ".config", "backoffice", "oauth", "client_secret.json");
}

function logErr(msg) {
  process.stderr.write(`[gcp-bootstrap] ${msg}\n`);
}

function printHelp() {
  console.log(`Uso: node tools/gcp_oauth_bootstrap.cjs [opzioni]

Opzioni:
  --port <N>               Porta CDP ChromeBackOffice (default: ${DEFAULT_PORT})
  --project-name <nome>    Nome progetto GCP da creare (default: "Back-Office Agents")
  --project-id <id>        ID progetto GCP esistente da riusare (opzionale)
  --app-name <nome>        Nome app schermata consenso OAuth (default: "Back-Office Agents")
  --support-email <email>  Email supporto/contatto (auto-rilevata se omessa)
  --redirect-uri <url>     Redirect URI OAuth (default: http://localhost:8085/oauth/callback)
  --out-path <path>        Destinazione client_secret.json (default: %APPDATA%\\backoffice\\oauth\\client_secret.json)
  --run-oauth              Dopo client_secret.json esegue auth_gdocs.py + auth_gcalendar.py
  --oauth-only             Esegue solo auth_gdocs.py + auth_gcalendar.py usando client_secret.json esistente
  --check-only             Verifica solo stato CDP :9223 e presenza client_secret.json
  --dry-run                Alias di --check-only (nessuna modifica remota)
  --json                   Output JSON strutturato su stdout
  --help, -h               Mostra questo aiuto
`);
}

function parseArgs(argv) {
  const opts = {
    port: DEFAULT_PORT,
    projectName: "Back-Office Agents",
    projectId: "",
    appName: "Back-Office Agents",
    supportEmail: "",
    redirectUri: "http://localhost:8085/oauth/callback",
    outPath: defaultClientSecretPath(),
    runOauth: false,
    oauthOnly: false,
    checkOnly: false,
    asJson: false,
    help: false,
  };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--help" || a === "-h") opts.help = true;
    else if (a === "--json") opts.asJson = true;
    else if (a === "--run-oauth") opts.runOauth = true;
    else if (a === "--oauth-only") opts.oauthOnly = true;
    else if (a === "--check-only" || a === "--dry-run") opts.checkOnly = true;
    else if (a === "--port" && argv[i + 1]) opts.port = Number(argv[++i]) || DEFAULT_PORT;
    else if (a === "--project-name" && argv[i + 1]) opts.projectName = argv[++i];
    else if (a === "--project-id" && argv[i + 1]) opts.projectId = argv[++i];
    else if (a === "--app-name" && argv[i + 1]) opts.appName = argv[++i];
    else if (a === "--support-email" && argv[i + 1]) opts.supportEmail = argv[++i];
    else if (a === "--redirect-uri" && argv[i + 1]) opts.redirectUri = argv[++i];
    else if (a === "--out-path" && argv[i + 1]) opts.outPath = argv[++i];
  }
  return opts;
}

function outputAndExit(payload, asJson, exitCode = 0) {
  if (asJson) {
    process.stdout.write(JSON.stringify(payload, null, 2) + "\n");
  } else if (payload.ok) {
    process.stdout.write(`[OK] GCP Bootstrap completato (project_id=${payload.project_id || "n/a"}, client_secret=${payload.client_secret_saved ? "SI" : "NO"})\n`);
  } else {
    process.stderr.write(`[ERRORE] ${payload.message || payload.error || "Bootstrap fallito"}\n`);
  }
  process.exit(exitCode);
}

function showChromeForUser(port, url = null) {
  const args = [CHROME_TOOL_PY, "show", "--port", String(port)];
  if (url) args.push("--url", url);
  spawnSync(resolvePythonExe(), args, { encoding: "utf-8", timeout: 15000, windowsHide: true });
}

function validateClientSecretFile(filePath, expectedRedirectUri = "") {
  try {
    if (!fs.existsSync(filePath)) return false;
    const raw = JSON.parse(fs.readFileSync(filePath, "utf-8"));
    const block = raw.web || raw.installed || raw;
    const hasCreds = Boolean(
      block &&
      typeof block.client_id === "string" &&
      block.client_id.trim().length > 10 &&
      typeof block.client_secret === "string" &&
      block.client_secret.trim().length > 6
    );
    if (!hasCreds) return false;
    if (expectedRedirectUri) {
      if (!raw.web || !Array.isArray(raw.web.redirect_uris)) return false;
      if (!raw.web.redirect_uris.includes(expectedRedirectUri)) return false;
    }
    return true;
  } catch (_) {
    return false;
  }
}

async function waitForAngularBody(page, timeoutMs = 20000) {
  await page.waitForFunction(
    () => document.body && (document.body.innerText || "").trim().length > 20,
    { timeout: timeoutMs }
  ).catch(() => {});
}

function isGoogleLoginUrl(u) {
  const low = String(u || "").toLowerCase();
  return low.includes("accounts.google.com/v3/signin") ||
         low.includes("accounts.google.com/servicelogin") ||
         low.includes("accounts.google.com/signin") ||
         low.includes("/enable-mfa") ||
         low.includes("myaccount.google.com/signinoptions/twosv");
}

function isGoogleMfaUrl(u) {
  const low = String(u || "").toLowerCase();
  return low.includes("/enable-mfa") ||
         low.includes("myaccount.google.com/signinoptions/twosv");
}

async function acceptGcpTosIfPresent(page) {
  try {
    const agreed = await page.evaluate(() => {
      const txt = (document.body?.innerText || "").toLowerCase();
      if (!txt.includes("termini di servizio") && !txt.includes("terms of service")) return false;
      const btns = Array.from(document.querySelectorAll("button"));
      const agreeBtn = btns.find((b) => /accetta e continua|agree and continue/i.test((b.innerText || "").trim()));
      if (!agreeBtn) return false;
      const cbs = Array.from(document.querySelectorAll('input[type="checkbox"], [role="checkbox"]'));
      for (const cb of cbs) {
        const checked = cb.checked === true || cb.getAttribute("aria-checked") === "true";
        if (!checked) {
          try { cb.click(); } catch (_) {}
        }
      }
      agreeBtn.click();
      return true;
    });
    if (agreed) {
      logErr("Accettati termini di servizio iniziali GCP.");
      await page.waitForTimeout(2000);
    }
  } catch (_) {}
}

async function detectLoggedInEmail(page) {
  try {
    const email = await page.evaluate(() => {
      const cleanEmail = (raw) => {
        const s = String(raw || "").trim().replace(/^(?:x22|u0022)+/i, "");
        const m = s.match(/[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}/);
        return m ? m[0].replace(/^(?:x22|u0022)+/i, "") : "";
      };
      const els = Array.from(document.querySelectorAll("[aria-label], [data-email], button, a"));
      for (const el of els) {
        const de = el.getAttribute("data-email");
        if (de && de.includes("@")) return cleanEmail(de);
        const al = el.getAttribute("aria-label") || "";
        const m = al.match(/[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}/);
        if (m) return cleanEmail(m[0]);
      }
      const txt = document.body?.innerText || "";
      const mTxt = txt.match(/[a-zA-Z0-9._%+-]+@(?:gmail\.com|googlemail\.com)/i);
      if (mTxt) return cleanEmail(mTxt[0]);
      const rawHtml = document.body?.innerHTML || "";
      const decodedHtml = rawHtml
        .replace(/\\x([0-9a-fA-F]{2})/g, (_, h) => String.fromCharCode(parseInt(h, 16)))
        .replace(/\\u([0-9a-fA-F]{4})/g, (_, h) => String.fromCharCode(parseInt(h, 16)));
      const m2 = decodedHtml.match(/[a-zA-Z0-9._%+-]+@(?:gmail\.com|googlemail\.com)/i);
      return m2 ? cleanEmail(m2[0]) : "";
    });
    return String(email || "").replace(/^(?:x22|u0022)+/i, "");
  } catch (_) {
    return "";
  }
}

async function createOrResolveProject(page, opts) {
  if (opts.projectId) {
    logErr(`Uso project_id fornito: ${opts.projectId}`);
    return opts.projectId;
  }

  logErr("Apertura pagina creazione progetto GCP...");
  await page.goto("https://console.cloud.google.com/projectcreate", {
    waitUntil: "domcontentloaded",
    timeout: 45000,
  });
  await waitForAngularBody(page, 25000);
  if (isGoogleLoginUrl(page.url())) return { needsLogin: true };
  await acceptGcpTosIfPresent(page);
  await page.waitForTimeout(1500);

  // Tenta di inserire il nome progetto nel campo input
  const nameFilled = await page.evaluate((projName) => {
    const input =
      document.getElementById("p6ntest-name-input") ||
      document.querySelector('input[aria-label*="Nome progetto" i]') ||
      document.querySelector('input[aria-label*="Project name" i]') ||
      document.querySelector('input[id*="name-input" i]');
    if (!input) return { ok: false, reason: "no_input" };
    input.focus();
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set;
    if (setter) setter.call(input, projName);
    else input.value = projName;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
    return { ok: true, value: input.value };
  }, opts.projectName);

  if (!nameFilled.ok) {
    throw new Error("Campo nome progetto non trovato su console.cloud.google.com/projectcreate");
  }

  await page.waitForTimeout(1200);
  // Estrae l'ID progetto proposto se visibile
  let proposedId = await page.evaluate(() => {
    const txt = document.body?.innerText || "";
    const m = txt.match(/(?:ID progetto|Project ID)[:\s]+([a-z][a-z0-9-]{4,29})/i);
    if (m) return m[1];
    const m2 = txt.match(/\b(back-office-agents-[0-9]{4,10})\b/i);
    return m2 ? m2[1] : "";
  });

  const clickedCreate = await page.evaluate(() => {
    const btns = Array.from(document.querySelectorAll('button, [role="button"]'));
    const target = btns.find((b) => {
      const t = (b.innerText || "").trim();
      return /^(crea|create)$/i.test(t) && !b.disabled;
    });
    if (!target) return false;
    target.click();
    return true;
  });
  if (!clickedCreate) {
    throw new Error("Pulsante 'Crea' non trovato o disabilitato nella pagina creazione progetto.");
  }

  // Attende redirect o comparsa ?project= nella URL (max 45s)
  const deadline = Date.now() + 45000;
  let resolvedId = proposedId;
  while (Date.now() < deadline) {
    await page.waitForTimeout(2000);
    const curUrl = page.url();
    const m = curUrl.match(/[?&]project=([a-z0-9-]+)/i);
    if (m && m[1] && !m[1].startsWith("sys-")) {
      resolvedId = m[1];
      break;
    }
    const domId = await page.evaluate(() => {
      const txt = document.body?.innerText || "";
      const m1 = txt.match(/\b(back-office-agents-[a-z0-9-]+)\b/i);
      return m1 ? m1[1] : "";
    });
    if (domId && !resolvedId) resolvedId = domId;
    if (resolvedId && !curUrl.includes("projectcreate")) break;
  }

  if (!resolvedId) {
    throw new Error("Progetto avviato ma impossibile determinare il project_id finale.");
  }
  logErr(`Progetto GCP pronto: ${resolvedId}`);
  return resolvedId;
}

async function enableRequiredApis(page, projectId) {
  const results = [];
  for (const api of REQUIRED_APIS) {
    const url = `https://console.cloud.google.com/apis/library/${api.id}?project=${encodeURIComponent(projectId)}`;
    logErr(`Verifica/abilitazione ${api.label} (${api.id})...`);
    await page.goto(url, { waitUntil: "domcontentloaded", timeout: 45000 });
    await waitForAngularBody(page, 20000);
    if (isGoogleLoginUrl(page.url())) return { needsLogin: true, results };

    let status = "unknown";
    const deadline = Date.now() + 30000;
    let clickedEnable = false;

    while (Date.now() < deadline) {
      const state = await page.evaluate(() => {
        const txt = (document.body?.innerText || "").toLowerCase();
        const btns = Array.from(document.querySelectorAll("button, a[role='button']"));
        const manageBtn = btns.find((b) => /^(gestisci|manage)$/i.test((b.innerText || "").trim()));
        const enableBtn = btns.find((b) => /^(abilita|enable)$/i.test((b.innerText || "").trim()) && !b.disabled);
        const already = Boolean(manageBtn) || txt.includes("api abilitata") || txt.includes("api enabled");
        if (already) return { state: "enabled" };
        if (enableBtn) {
          enableBtn.click();
          return { state: "clicked_enable" };
        }
        return { state: "waiting" };
      }).catch(() => ({ state: "waiting" }));
      if (state.state === "enabled") {
        status = clickedEnable ? "enabled_now" : "already_enabled";
        break;
      }
      if (state.state === "clicked_enable") {
        clickedEnable = true;
        await page.waitForTimeout(3000);
        continue;
      }
      await page.waitForTimeout(1500);
    }

    if (status === "unknown" && clickedEnable) status = "enable_requested";
    results.push({ api: api.id, status });
    logErr(`  -> ${api.id}: ${status}`);
  }
  return { needsLogin: false, results };
}

async function configureBrandingAndPublish(page, projectId, appName, supportEmail) {
  let email = supportEmail;
  if (!email) {
    email = await detectLoggedInEmail(page);
  }
  logErr(`Configurazione OAuth Branding & Audience (email supporto: ${email || "auto"})...`);

  // Step 1: Overview / Get started se il brand non è ancora configurato
  await page.goto(`https://console.cloud.google.com/auth/overview?project=${encodeURIComponent(projectId)}`, {
    waitUntil: "domcontentloaded",
    timeout: 45000,
  });
  await waitForAngularBody(page, 25000);
  if (isGoogleLoginUrl(page.url())) return { needsLogin: true };
  await page.waitForTimeout(1500);

  // Clicca "Inizia" / "Get started" se presente
  const startedWizard = await page.evaluate(() => {
    const btns = Array.from(document.querySelectorAll("button, a[role='button']"));
    const b = btns.find((el) => /^(inizia|get started)$/i.test((el.innerText || "").trim()));
    if (b) { b.click(); return true; }
    return false;
  });

  if (startedWizard) {
    await page.waitForTimeout(2000);
    // Step 1a: App Information (nome app + email supporto)
    await page.evaluate(({ app, em }) => {
      const setVal = (el, val) => {
        if (!el || !val) return;
        const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set;
        if (setter) setter.call(el, val); else el.value = val;
        el.dispatchEvent(new Event("input", { bubbles: true }));
        el.dispatchEvent(new Event("change", { bubbles: true }));
      };
      const inputs = Array.from(document.querySelectorAll("input"));
      const nameInput = inputs.find((i) => /app name|nome app/i.test(i.getAttribute("aria-label") || i.placeholder || ""));
      setVal(nameInput, app);
      const emailInput = inputs.find((i) => i.type === "email" || /support email|email.*assistenza/i.test(i.getAttribute("aria-label") || ""));
      if (emailInput && !emailInput.value) setVal(emailInput, em);
    }, { app: appName, em: email }).catch(() => {});

    // Selezione dropdown email supporto se presente
    if (email) {
      const supSelect = page.locator('cfc-select:visible, mat-select:visible, [role="combobox"][aria-label*="email" i]:visible, [role="combobox"][aria-label*="assistenza" i]:visible').first();
      if (await supSelect.count() > 0) {
        await supSelect.click({ timeout: 8000 }).catch(() => {});
        await page.waitForTimeout(500);
        const opt = page.getByRole("option", { name: new RegExp(email.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "i") }).first();
        if (await opt.count() > 0) {
          await opt.click({ timeout: 8000 }).catch(() => {});
          await page.waitForTimeout(400);
        }
      }
    }

    const clickWizardNext = async () => {
      await page.evaluate(() => {
        const nextBtn = Array.from(document.querySelectorAll("button")).find((b) => /^(avanti|next)$/i.test((b.innerText || "").trim()) && !b.disabled);
        if (nextBtn) nextBtn.click();
      }).catch(() => {});
      await page.waitForTimeout(1500);
    };

    await clickWizardNext();

    // Step 1b: Audience -> seleziona "Esterno" / "Esterni" / "External"
    await page.evaluate(() => {
      const radios = Array.from(document.querySelectorAll('mat-radio-button, [role="radio"], label'));
      const ext = radios.find((el) => /^estern[oi]$|^external$/i.test((el.innerText || "").trim()));
      if (ext) { ext.click(); return; }
      const extPartial = radios.find((el) => /\b(estern[oi]|external)\b/i.test((el.innerText || "").trim()));
      if (extPartial) extPartial.click();
    }).catch(() => {});
    await page.waitForTimeout(500);
    await clickWizardNext();

    // Step 1c: Contact info -> email sviluppatore
    await page.evaluate((em) => {
      if (!em) return;
      const setVal = (el, val) => {
        const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set;
        if (setter) setter.call(el, val); else el.value = val;
        el.dispatchEvent(new Event("input", { bubbles: true }));
        el.dispatchEvent(new Event("change", { bubbles: true }));
      };
      const inputs = Array.from(document.querySelectorAll("input"));
      const emInput = inputs.find((i) => i.type === "email" || /email|contatt/i.test(i.getAttribute("aria-label") || i.placeholder || ""));
      if (emInput) setVal(emInput, em);
    }, email).catch(() => {});
    await page.waitForTimeout(400);
    await clickWizardNext();

    // Step 1d: Finish -> spunta checkbox consenso + Continua / Crea
    await page.evaluate(() => {
      const cbs = Array.from(document.querySelectorAll('input[type="checkbox"], [role="checkbox"]'));
      for (const cb of cbs) {
        const checked = cb.checked === true || cb.getAttribute("aria-checked") === "true";
        if (!checked) { try { cb.click(); } catch (_) {} }
      }
      const btns = Array.from(document.querySelectorAll("button"));
      const contBtn = btns.find((b) => /^(continua|continue)$/i.test((b.innerText || "").trim()) && !b.disabled);
      if (contBtn) contBtn.click();
    }).catch(() => {});
    await page.waitForTimeout(800);
    await page.evaluate(() => {
      const btns = Array.from(document.querySelectorAll("button"));
      const createBtn = btns.find((b) => /^(crea|create)$/i.test((b.innerText || "").trim()) && !b.disabled);
      if (createBtn) createBtn.click();
    }).catch(() => {});
    await page.waitForTimeout(2500);
  }

  // Step 1.5: Branding -> compila e salva URL obbligatori prima di Pubblica app
  await page.goto(`https://console.cloud.google.com/auth/branding?project=${encodeURIComponent(projectId)}`, {
    waitUntil: "domcontentloaded",
    timeout: 45000,
  });
  await waitForAngularBody(page, 25000);
  if (isGoogleLoginUrl(page.url())) return { needsLogin: true };
  await page.waitForTimeout(1500);

  const brandingChanged = await page.evaluate(({ em }) => {
    let changed = false;
    const setVal = (el, val) => {
      if (!el || !val || (el.value || "").trim()) return false;
      el.focus();
      const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set;
      if (setter) setter.call(el, val); else el.value = val;
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
      el.dispatchEvent(new Event("blur", { bubbles: true }));
      return true;
    };
    const inputs = Array.from(document.querySelectorAll("input"));
    for (const inp of inputs) {
      const meta = `${inp.getAttribute("aria-label") || ""} ${inp.placeholder || ""} ${inp.name || ""} ${inp.id || ""}`.toLowerCase();
      if (/home\s*page|pagina\s*iniziale|home/i.test(meta)) {
        if (setVal(inp, "https://antigravity.google")) changed = true;
      } else if (/privacy|riservatezza/i.test(meta)) {
        if (setVal(inp, "https://antigravity.google/privacy")) changed = true;
      } else if (/terms|termini/i.test(meta)) {
        if (setVal(inp, "https://antigravity.google/terms")) changed = true;
      } else if (em && /developer|sviluppatore|contatt/i.test(meta) && inp.type === "email") {
        if (setVal(inp, em)) changed = true;
      }
    }
    const bodyTxt = (document.body?.innerText || "").toLowerCase();
    if (!bodyTxt.includes("antigravity.google")) {
      const addDomBtn = Array.from(document.querySelectorAll("button")).find((b) => /aggiungi dominio|add domain/i.test((b.innerText || "").trim()) && !b.disabled);
      if (addDomBtn) {
        addDomBtn.click();
        changed = true;
      }
    }
    return changed;
  }, { em: email }).catch(() => false);

  // Step 1.5: Branding -> compila URL obbligatori (input bare tra File selezionati e domain), dominio ed email sviluppatore
  const bareUrlIndices = await page.evaluate(() => {
    const inputs = Array.from(document.querySelectorAll("input"));
    const idxs = [];
    for (let i = 0; i < inputs.length; i++) {
      const el = inputs[i];
      const rect = el.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) continue;
      const fcn = (el.getAttribute("formcontrolname") || "").trim();
      const ph = (el.getAttribute("placeholder") || "").trim();
      const aria = (el.getAttribute("aria-label") || "").trim();
      const type = (el.getAttribute("type") || "").toLowerCase();
      if (!fcn && !ph && !aria && type !== "file" && type !== "checkbox" && type !== "radio") {
        idxs.push(i);
      }
    }
    return idxs;
  }).catch(() => []);

  let brandingFieldsFilled = false;
  const requiredBrandingUrls = [
    "https://antigravity.google",
    "https://antigravity.google/privacy",
    "https://antigravity.google/terms",
  ];
  for (let k = 0; k < Math.min(bareUrlIndices.length, requiredBrandingUrls.length); k++) {
    const loc = page.locator("input").nth(bareUrlIndices[k]);
    const cur = (await loc.inputValue().catch(() => "")).trim();
    if (!cur) {
      await loc.fill(requiredBrandingUrls[k]).catch(() => {});
      brandingFieldsFilled = true;
    }
  }

  if (email) {
    const devInput = page.locator('input[aria-label="Campo di testo per le email"], input[aria-label="Email text field"]').first();
    if (await devInput.count() > 0) {
      const hasEmail = await devInput.evaluate((el, em) => {
        let p = el.parentElement;
        for (let i = 0; i < 4 && p; i++) {
          if ((p.innerText || "").toLowerCase().includes(em.toLowerCase())) return true;
          p = p.parentElement;
        }
        return false;
      }, email).catch(() => false);
      if (!hasEmail) {
        await devInput.fill(email).catch(() => {});
        await devInput.press("Enter").catch(() => {});
        await page.waitForTimeout(400);
        brandingFieldsFilled = true;
      }
    }
  }

  if (brandingChanged || brandingFieldsFilled) {
    await page.waitForTimeout(600);
    await page.evaluate(() => {
      const inputs = Array.from(document.querySelectorAll("input"));
      for (const inp of inputs) {
        const meta = `${inp.getAttribute("aria-label") || ""} ${inp.placeholder || ""}`.toLowerCase();
        if (/example\.com|dominio|domain/i.test(meta) && !(inp.value || "").trim()) {
          const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set;
          if (setter) setter.call(inp, "antigravity.google"); else inp.value = "antigravity.google";
          inp.dispatchEvent(new Event("input", { bubbles: true }));
          inp.dispatchEvent(new Event("change", { bubbles: true }));
        }
      }
      const saveBtn = Array.from(document.querySelectorAll("button")).find((b) => /^(salva|save|salva e continua|save and continue)$/i.test((b.innerText || "").trim()) && !b.disabled);
      if (saveBtn) saveBtn.click();
    }).catch(() => {});
    await page.waitForTimeout(2500);
  }

  // Step 2: Audience -> Pubblica app ("In produzione")
  await page.goto(`https://console.cloud.google.com/auth/audience?project=${encodeURIComponent(projectId)}`, {
    waitUntil: "domcontentloaded",
    timeout: 45000,
  });
  await waitForAngularBody(page, 25000);
  if (isGoogleLoginUrl(page.url())) return { needsLogin: true };
  await page.waitForTimeout(1500);

  let publishStatus = "unknown";
  for (let i = 0; i < 6; i++) {
    const res = await page.evaluate(() => {
      const txt = (document.body?.innerText || "").toLowerCase();
      if (txt.includes("in produzione") || txt.includes("in production")) {
        return { state: "in_production" };
      }
      // Prima controlla se c'è già un modale di conferma aperto
      for (const sel of ['mat-dialog-container button', '[role="dialog"] button', 'button']) {
        const confBtn = Array.from(document.querySelectorAll(sel)).find(
          (b) => /^(conferma|confirm)$/i.test((b.innerText || "").trim()) && !b.disabled
        );
        if (confBtn) {
          confBtn.click();
          return { state: "clicked_confirm" };
        }
      }
      const btns = Array.from(document.querySelectorAll("button"));
      const pubBtn = btns.find((b) => /pubblica app|publish app/i.test((b.innerText || "").trim()) && !b.disabled);
      if (pubBtn) {
        pubBtn.click();
        return { state: "clicked_publish" };
      }
      return { state: "waiting" };
    }).catch(() => ({ state: "waiting" }));
    if (res.state === "in_production") {
      publishStatus = "in_production";
      break;
    }
    if (res.state === "clicked_publish" || res.state === "clicked_confirm") {
      publishStatus = res.state;
      await page.waitForTimeout(2000);
      continue;
    }
    await page.waitForTimeout(1500);
  }

  logErr(`Stato pubblicazione Audience: ${publishStatus}`);
  return { needsLogin: false, publishStatus, supportEmail: email };
}

async function createOauthClientAndSaveSecret(page, projectId, opts) {
  logErr("Creazione client OAuth Web App e download client_secret.json...");
  await page.goto(`https://console.cloud.google.com/auth/clients/create?project=${encodeURIComponent(projectId)}`, {
    waitUntil: "domcontentloaded",
    timeout: 45000,
  });
  await waitForAngularBody(page, 25000);
  if (isGoogleLoginUrl(page.url())) return { needsLogin: true };
  await page.waitForTimeout(2000);

  // Seleziona "Applicazione web" / "Web application" evitando la barra di ricerca nascosta
  let dropdown = page.locator('cfc-select:visible, mat-select:visible, [role="combobox"][aria-label*="Tipo" i]:visible, [role="combobox"][aria-label*="Application type" i]:visible').first();
  if (await dropdown.count() === 0) {
    dropdown = page.locator('mat-select, [role="combobox"]:visible').first();
  }
  if (await dropdown.count() > 0) {
    await dropdown.click({ timeout: 10000 }).catch(() => {});
    await page.waitForTimeout(600);
    const webOpt = page.getByRole("option", { name: /applicazione web|web application/i }).first();
    if (await webOpt.count() > 0) {
      await webOpt.click({ timeout: 10000 }).catch(() => {});
      await page.waitForTimeout(1000);
    }
  }

  // Imposta nome client
  const nameInput = page.locator('input[aria-label*="Nome" i], input[aria-label*="Name" i], input[id*="name" i]').first();
  if (await nameInput.count() > 0) {
    await nameInput.fill("Back-Office Agents Local").catch(() => {});
  }

  // Aggiunge Authorized redirect URI
  const addUriBtn = page.getByRole("button", { name: /aggiungi uri|add uri/i }).last();
  if (await addUriBtn.count() > 0) {
    await addUriBtn.click({ timeout: 10000 }).catch(() => {});
    await page.waitForTimeout(500);
    const uriInput = page.locator('input[type="url"], input[placeholder*="example.com" i], input[aria-label*="URI" i]').last();
    if (await uriInput.count() > 0) {
      await uriInput.fill(opts.redirectUri).catch(() => {});
    }
  }

  // Chiudi eventuali banner cookie / prova gratuita che intercettano il click su "Crea"
  await page.evaluate(() => {
    const bar = document.getElementById("glue-cookie-notification-bar-1");
    if (bar) {
      const okBtn = Array.from(bar.querySelectorAll("button")).find((b) =>
        /^(ok|accetta|accept|chiudi|close|ho capito|got it)$/i.test((b.innerText || "").trim())
      ) || bar.querySelector("button");
      if (okBtn) okBtn.click();
    }
    const dismissBtn = Array.from(document.querySelectorAll("button")).find((b) =>
      /^(ignora|dismiss)$/i.test((b.innerText || "").trim())
    );
    if (dismissBtn) dismissBtn.click();
  }).catch(() => {});
  await page.waitForTimeout(400);

  // Clicca Crea / Create
  const createBtn = page.getByRole("button", { name: /^(crea|create)$/i }).last();
  await createBtn.click({ timeout: 15000 });
  await page.waitForTimeout(3000);

  fs.mkdirSync(path.dirname(opts.outPath), { recursive: true });

  // Tentativo 1: download nativo intercettato da Playwright (bypassa Downloads rediretta)
  const dlBtn = page.getByRole("button", { name: /scarica json|download json/i }).first();
  if (await dlBtn.count() > 0) {
    try {
      const [download] = await Promise.all([
        page.waitForEvent("download", { timeout: 25000 }),
        dlBtn.click(),
      ]);
      await download.saveAs(opts.outPath);
      if (validateClientSecretFile(opts.outPath)) {
        logErr(`Salvato client_secret.json via download diretto: ${opts.outPath}`);
        return { needsLogin: false, saved: true, method: "playwright_download" };
      }
    } catch (e) {
      logErr(`Download diretto non intercettato (${e.message}), provo fallback DOM...`);
    }
  }

  // Tentativo 2: estrazione Client ID + Client Secret dal modale (senza mai stamparli)
  const creds = await page.evaluate(() => {
    const txt = document.body?.innerText || "";
    const mId = txt.match(/([0-9]+-[a-z0-9]+\.apps\.googleusercontent\.com)/i);
    const mSec = txt.match(/(GOCSPX-[A-Za-z0-9_-]+)/);
    return {
      client_id: mId ? mId[1] : "",
      client_secret: mSec ? mSec[1] : "",
    };
  });
  if (creds.client_id && creds.client_secret) {
    const jsonPayload = {
      web: {
        client_id: creds.client_id,
        project_id: projectId,
        auth_uri: "https://accounts.google.com/o/oauth2/auth",
        token_uri: "https://oauth2.googleapis.com/token",
        auth_provider_x509_cert_url: "https://www.googleapis.com/oauth2/v1/certs",
        client_secret: creds.client_secret,
        redirect_uris: [opts.redirectUri],
      },
    };
    fs.writeFileSync(opts.outPath, JSON.stringify(jsonPayload, null, 2), "utf-8");
    logErr(`Salvato client_secret.json via DOM fallback: ${opts.outPath}`);
    return { needsLogin: false, saved: true, method: "dom_modal_fallback" };
  }

  return { needsLogin: false, saved: false, method: "failed" };
}

async function runSingleOauthScript(page, scriptName) {
  const scriptPath = path.join(ENGINE_ROOT, scriptName);
  if (!fs.existsSync(scriptPath)) {
    return { script: scriptName, ok: false, error: `Script mancante: ${scriptPath}` };
  }
  logErr(`Avvio flusso OAuth: ${scriptName}...`);
  const pyExe = resolvePythonExe();

  return await new Promise((resolve) => {
    const child = spawn(pyExe, ["-u", scriptPath, "--timeout", "180"], {
      cwd: ENGINE_ROOT,
      windowsHide: true,
    });
    let authHandled = false;
    let saved = false;
    let settled = false;
    let graceTimer = null;
    let buf = "";
    let lastErr = "";

    const finish = (payload) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (graceTimer) clearTimeout(graceTimer);
      resolve(payload);
    };

    const timer = setTimeout(() => {
      try { child.kill(); } catch (_) {}
      finish({ script: scriptName, ok: saved, saved, error: saved ? null : "timeout_180s" });
    }, 190000);

    const handleChunk = async (chunk) => {
      const txt = String(chunk || "");
      buf += txt;
      const lines = buf.split(/\r?\n/);
      buf = lines.pop() || "";
      for (const line of lines) {
        if (line.includes("TOKEN_SAVED_SUCCESS")) {
          saved = true;
          if (!graceTimer) {
            graceTimer = setTimeout(() => {
              try { child.kill(); } catch (_) {}
              finish({ script: scriptName, ok: true, saved: true, exitCode: 0, error: null });
            }, 3500);
          }
        } else if (line.includes("AUTH_ERROR") || line.includes("TOKEN_EXCHANGE_ERROR") || line.includes("SERVER_TIMEOUT_EXPIRED")) {
          lastErr = line.trim();
          logErr(`[${scriptName}] ${lastErr}`);
        } else if (line.startsWith("AUTH_URL:") && !authHandled) {
          authHandled = true;
          const authUrl = line.slice("AUTH_URL:".length).trim();
          completeGoogleConsent(page, authUrl).catch((e) => {
            lastErr = e.message;
          });
        }
      }
    };

    child.stdout.on("data", handleChunk);
    child.stderr.on("data", (c) => {
      const s = String(c || "").trim();
      if (s) lastErr = s.slice(0, 200);
    });
    child.on("close", (code) => {
      finish({
        script: scriptName,
        ok: Boolean(saved),
        saved,
        exitCode: code,
        error: saved ? null : (lastErr || null),
      });
    });
  });
}

async function completeGoogleConsent(page, authUrl) {
  await page.goto(authUrl, { waitUntil: "domcontentloaded", timeout: 45000 });
  const deadline = Date.now() + 90000;
  while (Date.now() < deadline) {
    const cur = page.url();
    if (cur.startsWith("http://localhost:8085/oauth/callback") || cur.startsWith("http://127.0.0.1:8085/oauth/callback")) {
      return;
    }
    // 1. Se è aperto il modale "Non hai consentito alcun accesso", clicca "Torna indietro" e mai "Continua"
    const dialogAction = await page.evaluate(() => {
      const dialogs = Array.from(document.querySelectorAll('[role="dialog"], [role="alertdialog"], [aria-modal="true"]'));
      for (const d of dialogs) {
        const txt = (d.innerText || "").toLowerCase();
        if (txt.includes("non hai consentito") || txt.includes("senza consentire") || txt.includes("haven't granted") || txt.includes("without granting")) {
          const backBtn = Array.from(d.querySelectorAll("button, a[role='button'], div[role='button']")).find((el) =>
            /^(torna indietro|go back|indietro|back)$/i.test((el.innerText || "").trim())
          );
          if (backBtn) {
            backBtn.click();
            return "clicked_go_back";
          }
          return "dialog_open_no_back";
        }
      }
      return "none";
    }).catch(() => "none");

    if (dialogAction !== "none") {
      logErr(`Dialogo consenso vuoto intercettato (${dialogAction}), attendo chiusura...`);
      await page.waitForTimeout(1200);
      continue;
    }

    // 2. Schermata "Google non ha verificato questa app"
    const unverifiedAction = await page.evaluate(() => {
      const links = Array.from(document.querySelectorAll("a, button, div[role='button']"));
      const unsafe = links.find((el) => {
        if (el.closest('[role="dialog"], [role="alertdialog"], [aria-modal="true"]')) return false;
        return /(vai a|apri|go to).*\((non sicur[oa]|unsafe)\)/i.test((el.innerText || "").trim());
      });
      if (unsafe) { unsafe.click(); return "clicked_unsafe"; }
      const adv = links.find((el) => {
        if (el.closest('[role="dialog"], [role="alertdialog"], [aria-modal="true"]')) return false;
        return /^(avanzate|advanced)$/i.test((el.innerText || "").trim());
      });
      if (adv) { adv.click(); return "clicked_advanced"; }
      return "none";
    }).catch(() => "none");

    if (unverifiedAction !== "none") {
      await page.waitForTimeout(1500);
      continue;
    }

    // 3. Account chooser: clicca [data-identifier] SOLO fuori dalla schermata /signin/oauth/v3/consent
    const isConsentPage = cur.includes("/signin/oauth/v3/consent") || cur.includes("/signin/oauth/consent");
    if (!isConsentPage) {
      const acctClicked = await page.evaluate(() => {
        const hasConsentControls = document.querySelectorAll('input[type="checkbox"], [role="checkbox"]').length > 0;
        if (hasConsentControls) return false;
        const acct = document.querySelector("[data-identifier]");
        if (acct) { acct.click(); return true; }
        return false;
      }).catch(() => false);
      if (acctClicked) {
        await page.waitForTimeout(1800);
        continue;
      }
    }

    // 4. Checkbox granulari dei permessi: usa click reali Playwright e NON cliccare Continua nello stesso giro
    const cbLocator = page.locator('input[type="checkbox"]:visible, [role="checkbox"]:visible');
    const cbCount = await cbLocator.count().catch(() => 0);
    if (cbCount > 0) {
      let uncheckedIndices = [];
      for (let i = 0; i < cbCount; i++) {
        const el = cbLocator.nth(i);
        const isChecked = await el.evaluate((node) => {
          if (node.tagName === "INPUT") return node.checked === true;
          return node.getAttribute("aria-checked") === "true";
        }).catch(() => true);
        if (!isChecked) uncheckedIndices.push(i);
      }

      if (uncheckedIndices.length > 0) {
        // Prova prima a spuntare la prima checkbox ("Seleziona tutto" se presente), poi al giro successivo verifica le restanti
        const firstUnchecked = cbLocator.nth(uncheckedIndices[0]);
        await firstUnchecked.scrollIntoViewIfNeeded().catch(() => {});
        await firstUnchecked.click({ force: true, timeout: 5000 }).catch(() => {});
        await page.waitForTimeout(1200);
        continue;
      }
    }

    // 5. Solo quando 0 checkbox risultano non spuntate, clicca Continua / Consenti (mai dentro dialoghi di avviso)
    const contClicked = await page.evaluate(() => {
      const btns = Array.from(document.querySelectorAll("button, a[role='button'], div[role='button']"));
      const cont = btns.find((el) => {
        if (el.disabled) return false;
        if (el.closest('[role="dialog"], [role="alertdialog"], [aria-modal="true"]')) return false;
        const rect = el.getBoundingClientRect();
        if (rect.width === 0 || rect.height === 0) return false;
        return /^(continua|continue|consenti|allow)$/i.test((el.innerText || "").trim());
      });
      if (cont) {
        cont.scrollIntoView({ block: "center" });
        cont.click();
        return true;
      }
      return false;
    }).catch(() => false);

    if (contClicked) {
      await page.waitForTimeout(2000);
      continue;
    }

    await page.waitForTimeout(1200);
  }
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (opts.help) {
    printHelp();
    process.exit(0);
  }

  const cdpUp = await isCdpReachable(opts.port);
  const csValid = validateClientSecretFile(opts.outPath, opts.redirectUri);

  if (opts.checkOnly) {
    outputAndExit({
      ok: true,
      mode: "check_only",
      cdp_port: opts.port,
      cdp_reachable: cdpUp,
      out_path: opts.outPath,
      client_secret_valid: csValid,
      required_apis: REQUIRED_APIS.map((a) => a.id),
    }, opts.asJson, 0);
  }

  let conn = null;
  let keepVisibleForUser = false;
  try {
    conn = await connectHiddenPage("https://console.cloud.google.com/", {
      port: opts.port,
      urlMatch: "console.cloud.google.com",
      navTimeout: 45000,
      autoStart: true,
    });
    const { page } = conn;

    if (opts.oauthOnly) {
      if (!csValid) {
        outputAndExit({
          ok: false,
          error: "client_secret_missing",
          message: `File client_secret.json non trovato o non valido in ${opts.outPath}`,
        }, opts.asJson, 1);
      }
      const gdocsRes = await runSingleOauthScript(page, "auth_gdocs.py");
      const gcalRes = await runSingleOauthScript(page, "auth_gcalendar.py");
      const allOk = Boolean(gdocsRes.ok && gcalRes.ok);
      outputAndExit({
        ok: allOk,
        mode: "oauth_only",
        out_path: opts.outPath,
        oauth: { gdocs: gdocsRes, gcalendar: gcalRes },
      }, opts.asJson, allOk ? 0 : 1);
    }

    const projRes = await createOrResolveProject(page, opts);
    if (projRes && typeof projRes === "object" && projRes.needsLogin) {
      keepVisibleForUser = true;
      const curUrl = page.url();
      const needsMfa = isGoogleMfaUrl(curUrl);
      showChromeForUser(opts.port, needsMfa ? curUrl : "https://console.cloud.google.com/");
      outputAndExit({
        ok: false,
        needs_user_action: needsMfa ? "google_mfa" : "google_login",
        message: needsMfa
          ? "Completa la verifica in 2 passaggi (MFA) nella finestra ChromeBackOffice aperta, poi rilancia lo stesso comando."
          : "Accedi all'account Google nella finestra ChromeBackOffice aperta, poi rilancia lo stesso comando.",
      }, opts.asJson, 2);
    }
    const projectId = String(projRes);

    const apiRes = await enableRequiredApis(page, projectId);
    if (apiRes.needsLogin) {
      keepVisibleForUser = true;
      showChromeForUser(opts.port, "https://console.cloud.google.com/");
      outputAndExit({
        ok: false,
        needs_user_action: "google_login",
        message: "Sessione Google scaduta durante abilitazione API: accedi su ChromeBackOffice e rilancia.",
      }, opts.asJson, 2);
    }

    const brandRes = await configureBrandingAndPublish(page, projectId, opts.appName, opts.supportEmail);
    if (brandRes.needsLogin) {
      keepVisibleForUser = true;
      showChromeForUser(opts.port, "https://console.cloud.google.com/");
      outputAndExit({
        ok: false,
        needs_user_action: "google_login",
        message: "Sessione Google richiesta su schermata consenso OAuth.",
      }, opts.asJson, 2);
    }

    let secretSaved = csValid;
    let secretMethod = csValid ? "existing" : "none";
    if (!secretSaved) {
      const secRes = await createOauthClientAndSaveSecret(page, projectId, opts);
      if (secRes.needsLogin) {
        keepVisibleForUser = true;
        showChromeForUser(opts.port, "https://console.cloud.google.com/");
        outputAndExit({
          ok: false,
          needs_user_action: "google_login",
          message: "Sessione Google richiesta per creare credenziali OAuth.",
        }, opts.asJson, 2);
      }
      secretSaved = Boolean(secRes.saved);
      secretMethod = secRes.method || "unknown";
    }

    let oauthResults = null;
    if (opts.runOauth && secretSaved) {
      const gdocsRes = await runSingleOauthScript(page, "auth_gdocs.py");
      const gcalRes = await runSingleOauthScript(page, "auth_gcalendar.py");
      oauthResults = { gdocs: gdocsRes, gcalendar: gcalRes };
    }

    const ok = Boolean(secretSaved && (!oauthResults || (oauthResults.gdocs.ok && oauthResults.gcalendar.ok)));
    outputAndExit({
      ok,
      project_id: projectId,
      apis: apiRes.results,
      publish_status: brandRes.publishStatus,
      support_email: brandRes.supportEmail || opts.supportEmail || "",
      out_path: opts.outPath,
      client_secret_saved: secretSaved,
      client_secret_method: secretMethod,
      oauth: oauthResults,
    }, opts.asJson, ok ? 0 : 1);
  } catch (err) {
    outputAndExit({
      ok: false,
      error: "bootstrap_exception",
      message: err && err.message ? err.message : String(err),
    }, opts.asJson, 1);
  } finally {
    if (conn) {
      await conn.release({ skipHide: keepVisibleForUser, armedBy: "gcp_oauth_bootstrap" }).catch(() => {});
    }
  }
}

main();
