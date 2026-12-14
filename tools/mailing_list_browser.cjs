#!/usr/bin/env node
'use strict';

/**
 * tools/mailing_list_browser.cjs
 * ------------------------------
 * Worker Playwright isolato su ChromeBackOffice CDP (:9223) per disiscrizione
 * automatica in background:
 * - Usa contesto incognito isolato (zero cookie/sessioni utente, download bloccati)
 * - Guardia anti-SSRF lato rete (blocca localhost/IP privati)
 * - Stop immediato su CAPTCHA/bot-check o login wall (mai bypassare)
 * - Compila automaticamente email principale + eventuali email inoltranti associate
 * - Termina sempre con process.exit(0)
 */

const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

function loadPlaywright() {
  const candidates = [];
  if (process.env.BACKOFFICE_PLAYWRIGHT_PATH) {
    candidates.push(process.env.BACKOFFICE_PLAYWRIGHT_PATH);
  }
  candidates.push(path.join(os.homedir(), '.antigravity-tools', 'node_modules', 'playwright'));
  candidates.push('playwright');
  for (const cand of candidates) {
    try {
      return require(cand);
    } catch (_) {}
  }
  throw new Error('Modulo playwright non trovato. Imposta BACKOFFICE_PLAYWRIGHT_PATH o installa in ~/.antigravity-tools/node_modules/playwright');
}

const CAPTCHA_RE =
  /g-recaptcha|h-captcha|cf-turnstile|challenges\.cloudflare\.com|verify you are human|non sono un robot|i am not a robot|captcha/i;

const LOGIN_RE =
  /sign in to manage|log in to manage|accedi al tuo account|effettua l['’]accesso|inserisci la password|login required|sign in with your|usa il tuo account|accedi per continuare|sign in to your account/i;

const SSO_LOGIN_HOST_RE =
  /(?:^|\.)(?:login\.live\.com|login\.microsoftonline\.com|account\.live\.com|accounts\.google\.com|appleid\.apple\.com|id\.atlassian\.com|auth0\.com|okta\.com)$/i;

const LOGIN_PATH_RE =
  /\/(?:sign[-_]?in|log[-_]?in|auth(?:enticate)?|oauth2?\/authorize|sso)(?:\/|\?|$)/i;

const LOGIN_TITLE_RE = /^(?:sign\s*in|log\s*in|accedi|login|accesso)\b/i;

const UNSUB_CONTEXT_RE =
  /unsubscribe|disiscriv|preferenz|opt[- ]?out|email\s+settings|mailing\s+list/i;

const SUCCESS_RE =
  /sei stato disiscritto|disiscrizione (?:avvenuta|completata|confermata)|cancellazione (?:avvenuta|completata|confermata)|rimosso dalla (?:lista|newsletter)|non riceverai pi[uù]|you have been unsubscribed|successfully unsubscribed|unsubscribed from|you are now unsubscribed|preferences (?:have been )?saved|preferenze salvate|removed from (?:our|this) (?:list|mailing)|opt[- ]?out (?:confirmed|successful|complete)/i;

const SUBMIT_BTN_RE =
  /disiscriv|annulla\s+iscriz|cancella\s+iscriz|rimuov|conferma|salva\s+preferenz|unsubscribe|opt[- ]?out|remove\s+me|confirm|save\s+preferences|submit/i;

const RESUB_AVOID_RE =
  /re-?subscribe|iscriviti\s+di\s+nuovo|resta\s+iscritto|keep\s+me\s+subscribed|annulla$|cancel$/i;

const UNSUB_ALL_CHECK_RE =
  /disiscriv.*tutt|tutte\s+le\s+(?:liste|comunicazioni|email)|unsubscribe.*all|all\s+(?:lists|emails|communications)|opt[- ]?out\s+of\s+all/i;

function parseArgs(argv) {
  const out = { input: '', port: 9223 };
  for (let i = 2; i < argv.length; i += 1) {
    if (argv[i] === '--input' && argv[i + 1]) {
      out.input = argv[++i];
    } else if (argv[i] === '--port' && argv[i + 1]) {
      out.port = parseInt(argv[++i], 10) || 9223;
    }
  }
  return out;
}

function isBlockedHost(rawUrl) {
  try {
    const u = new URL(rawUrl);
    if (u.protocol !== 'https:' && u.protocol !== 'http:') return true;
    const h = (u.hostname || '').toLowerCase();
    if (!h || h === 'localhost' || h === '::1' || h.endsWith('.local') || h.endsWith('.internal')) {
      return true;
    }
    if (/^(127\.|10\.|192\.168\.|169\.254\.|0\.)/.test(h)) return true;
    const m172 = h.match(/^172\.(\d+)\./);
    if (m172 && Number(m172[1]) >= 16 && Number(m172[1]) <= 31) return true;
    return false;
  } catch {
    return true;
  }
}

async function detectPageGuards(page) {
  const currentUrl = page.url() || '';
  const info = await page.evaluate(() => {
    const text = (document.body && document.body.innerText) || '';
    const html = (document.documentElement && document.documentElement.innerHTML) || '';
    const title = (document.title || '').trim();
    const hasPwd = Boolean(document.querySelector('input[type="password"]:not([disabled])'));
    const hasEmailOrUserInput = Boolean(
      document.querySelector(
        'input[type="email"]:not([disabled]), input[name*="login" i]:not([disabled]), input[name*="user" i]:not([disabled]), input[name*="email" i]:not([disabled])'
      )
    );
    const hasCaptchaEl = Boolean(
      document.querySelector(
        '.g-recaptcha, .h-captcha, .cf-turnstile, iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"]'
      )
    );
    return {
      text: text.slice(0, 6000),
      htmlSnippet: html.slice(0, 12000),
      title,
      hasPwd,
      hasEmailOrUserInput,
      hasCaptchaEl,
    };
  });

  if (info.hasCaptchaEl || CAPTCHA_RE.test(info.text) || CAPTCHA_RE.test(info.htmlSnippet)) {
    return { guard: 'captcha_blocked', text: info.text };
  }
  if (info.hasPwd) {
    return { guard: 'requires_login', text: info.text };
  }
  try {
    const parsedUrl = new URL(currentUrl);
    const host = (parsedUrl.hostname || '').toLowerCase();
    const pathname = parsedUrl.pathname || '';
    if (SSO_LOGIN_HOST_RE.test(host)) {
      return { guard: 'requires_login', text: info.text };
    }
    if (LOGIN_PATH_RE.test(pathname) && (LOGIN_RE.test(info.text) || info.hasEmailOrUserInput)) {
      return { guard: 'requires_login', text: info.text };
    }
  } catch {
    // ignore malformed URL
  }
  if (LOGIN_TITLE_RE.test(info.title) && info.hasEmailOrUserInput && !UNSUB_CONTEXT_RE.test(info.title)) {
    return { guard: 'requires_login', text: info.text };
  }
  return { guard: null, text: info.text };
}

async function attemptSingleEmail(page, url, emailAddr) {
  await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 20000 });
  await page.waitForTimeout(1200);

  const g1 = await detectPageGuards(page);
  if (g1.guard) {
    return { outcome: g1.guard, excerpt: g1.text.slice(0, 300) };
  }

  // Controlla se la pagina ha già confermato la disiscrizione al solo caricamento
  if (SUCCESS_RE.test(g1.text)) {
    // Se però esiste anche un campo email esplicito vuoto, potremmo dover inviare l'email
    const hasEmailInput = await page.locator('input[type="email"], input[name*="email" i]').count();
    if (!hasEmailInput) {
      return { outcome: 'success', detail: 'Disiscrizione confermata al caricamento pagina.' };
    }
  }

  // 1. Seleziona eventuale checkbox/radio "disiscrivimi da tutto"
  try {
    const labels = page.locator('label');
    const lCount = Math.min(await labels.count(), 25);
    for (let i = 0; i < lCount; i += 1) {
      const lbl = labels.nth(i);
      const txt = (await lbl.innerText().catch(() => '')) || '';
      if (UNSUB_ALL_CHECK_RE.test(txt) && !RESUB_AVOID_RE.test(txt)) {
        await lbl.click({ timeout: 2000 }).catch(() => {});
        break;
      }
    }
  } catch {
    // ignore
  }

  // 2. Compila campo email se presente e modificabile
  let filledEmail = false;
  if (emailAddr) {
    const emailSelectors = [
      'input[type="email"]:visible',
      'input[name*="email" i]:visible',
      'input[id*="email" i]:visible',
      'input[placeholder*="email" i]:visible',
    ];
    for (const sel of emailSelectors) {
      const loc = page.locator(sel).first();
      if ((await loc.count().catch(() => 0)) > 0) {
        const isEditable = await loc.isEditable().catch(() => false);
        if (isEditable) {
          await loc.fill(emailAddr, { timeout: 3000 }).catch(() => {});
          filledEmail = true;
          break;
        }
      }
    }
  }

  // 3. Clicca il pulsante di conferma disiscrizione
  let clicked = false;
  const btnLoc = page.locator('button, input[type="submit"], input[type="button"], a[role="button"]');
  const bCount = Math.min(await btnLoc.count().catch(() => 0), 30);
  for (let i = 0; i < bCount; i += 1) {
    const el = btnLoc.nth(i);
    const vis = await el.isVisible().catch(() => false);
    if (!vis) continue;
    const labelTxt =
      ((await el.innerText().catch(() => '')) || (await el.getAttribute('value').catch(() => '')) || '').trim();
    if (labelTxt && SUBMIT_BTN_RE.test(labelTxt) && !RESUB_AVOID_RE.test(labelTxt)) {
      await el.click({ timeout: 4000 }).catch(() => {});
      clicked = true;
      break;
    }
  }

  if (clicked) {
    await page.waitForTimeout(2000);
    const g2 = await detectPageGuards(page);
    if (g2.guard) {
      return { outcome: g2.guard, excerpt: g2.text.slice(0, 300) };
    }
    if (SUCCESS_RE.test(g2.text)) {
      return {
        outcome: 'success',
        filledEmail,
        detail: filledEmail
          ? `Disiscrizione confermata per ${emailAddr}.`
          : 'Disiscrizione confermata tramite pagina web.',
      };
    }
    return {
      outcome: 'ambiguous_needs_ai',
      filledEmail,
      detail: 'Pulsante cliccato ma conferma non riconosciuta con certezza.',
      excerpt: g2.text.slice(0, 300),
    };
  }

  if (SUCCESS_RE.test(g1.text)) {
    return { outcome: 'success', detail: 'Disiscrizione confermata.' };
  }

  return {
    outcome: 'ambiguous_needs_ai',
    detail: 'Pagina non riconosciuta automaticamente.',
    excerpt: g1.text.slice(0, 300),
  };
}

async function processTarget(context, target) {
  const url = String(target.url || '').trim();
  const emails = Array.isArray(target.emails) && target.emails.length > 0 ? target.emails : [''];

  if (isBlockedHost(url)) {
    return {
      id: target.id,
      outcome: 'suspicious_blocked',
      detail: 'URL bloccato dalla guardia di sicurezza.',
      emails_submitted: [],
    };
  }

  const page = await context.newPage();
  const submitted = [];
  try {
    await page.route('**/*', (route) => {
      const reqUrl = route.request().url();
      const rType = route.request().resourceType();
      if (isBlockedHost(reqUrl)) {
        return route.abort('blockedbyclient');
      }
      if (rType === 'media' || rType === 'font') {
        return route.abort();
      }
      return route.continue();
    });

    let lastOutcome = 'failed';
    let lastDetail = '';
    let lastExcerpt = '';

    for (let idx = 0; idx < emails.length; idx += 1) {
      const em = emails[idx];
      const res = await attemptSingleEmail(page, url, em);
      lastOutcome = res.outcome;
      lastDetail = res.detail || '';
      lastExcerpt = res.excerpt || '';
      if (res.outcome === 'captcha_blocked' || res.outcome === 'requires_login') {
        return {
          id: target.id,
          outcome: res.outcome,
          detail:
            res.outcome === 'captcha_blocked'
              ? 'Pagina protetta da verifica anti-bot (CAPTCHA): interrotta in sicurezza.'
              : "La pagina richiede l'accesso al tuo account (login): interrotta in sicurezza.",
          emails_submitted: submitted,
          page_excerpt: lastExcerpt,
        };
      }
      if (em) submitted.push(em);
      // Se la pagina non aveva alcun campo email (es. link 1-clic con token univoco), basta 1 passaggio
      if (!res.filledEmail) {
        break;
      }
    }

    return {
      id: target.id,
      outcome: lastOutcome,
      detail: lastDetail,
      emails_submitted: submitted,
      page_excerpt: lastExcerpt,
    };
  } catch (err) {
    return {
      id: target.id,
      outcome: 'failed',
      detail: `Errore navigazione: ${err && err.message ? err.message : String(err)}`,
      emails_submitted: submitted,
    };
  } finally {
    await page.close().catch(() => {});
  }
}

async function main() {
  const args = parseArgs(process.argv);
  if (!args.input || !fs.existsSync(args.input)) {
    process.stdout.write(JSON.stringify({ ok: false, error: 'missing_input', results: [] }));
    process.exit(0);
  }

  let payload;
  try {
    payload = JSON.parse(fs.readFileSync(args.input, 'utf8'));
  } catch (err) {
    process.stdout.write(JSON.stringify({ ok: false, error: String(err), results: [] }));
    process.exit(0);
  }

  const targets = Array.isArray(payload.targets) ? payload.targets : [];
  if (targets.length === 0) {
    process.stdout.write(JSON.stringify({ ok: true, results: [] }));
    process.exit(0);
  }

  let playwright;
  try {
    playwright = loadPlaywright();
  } catch (err) {
    process.stdout.write(
      JSON.stringify({
        ok: false,
        error: err.message,
        results: targets.map((t) => ({
          id: t.id,
          outcome: 'env_error',
          detail: 'Browser automatico temporaneamente non disponibile. Riprova più tardi.',
        })),
      })
    );
    process.exit(0);
  }

  const cdpUrl = `http://127.0.0.1:${args.port}`;
  let browser = null;
  let context = null;
  const results = [];
  try {
    browser = await playwright.chromium.connectOverCDP(cdpUrl, { timeout: 15000 });
    context = await browser.newContext({
      acceptDownloads: false,
      ignoreHTTPSErrors: false,
      viewport: { width: 1280, height: 800 },
    });
    for (const target of targets) {
      const r = await processTarget(context, target);
      results.push(r);
    }
    process.stdout.write(JSON.stringify({ ok: true, results }));
  } catch (err) {
    process.stdout.write(
      JSON.stringify({
        ok: false,
        error: err && err.message ? err.message : String(err),
        results:
          results.length > 0
            ? results
            : targets.map((t) => ({
                id: t.id,
                outcome: 'env_error',
                detail: 'Impossibile avviare il browser automatico in questo momento. Riprova più tardi.',
              })),
      })
    );
  } finally {
    if (context) {
      await context.close().catch(() => {});
    }
    process.exit(0);
  }
}

main();
