#!/usr/bin/env node
'use strict';

/**
 * tools/cloud_automations_refresh_browser.cjs
 * -------------------------------------------
 * Worker Playwright CDP (:9223) a 0 token per rinnovare automaticamente
 * le credenziali delle Cloud Automations su Antigravity Web
 * (`https://antigravity.google.com/remote/sidecars`).
 *
 * Caratteristiche:
 *  - Usa `tools/cdp_helper.cjs` (`connectHiddenPage`, zero focus, zero bringToFront).
 *  - Non chiude mai tab preesistenti dell'utente; chiude solo eventuali tab create dal worker.
 *  - Rileva login wall, account errato, 0 automazioni, automazioni tutte in pausa,
 *    popup OAuth e conferma reale via toast DOM / HTTP 200.
 *  - Stampa sempre un unico oggetto JSON UTF-8 su stdout e termina con process.exit(0).
 */

const {
  DEFAULT_PORT,
  connectHiddenPage,
  isCdpReachable,
  loadPlaywright,
} = require('./cdp_helper.cjs');

const DEFAULT_URL = 'https://antigravity.google.com/remote/sidecars';
const URL_MATCH = 'antigravity.google.com/remote/sidecars';

const LOGIN_HOST_RE = /(?:^|\.)accounts\.google\.com$/i;
const LOGIN_PATH_RE = /\/(?:signin|ServiceLogin|v3\/signin|oauth2?\/authorize)/i;
const REFRESH_BTN_RE = /refresh.*credential|aggiorna.*credenzial/i;
const CONFIRM_TOAST_RE =
  /refreshed credentials|credenziali aggiornate|credentials(?:\s+\w+){0,3}\s+refreshed/i;
const ERROR_TOAST_RE =
  /failed to refresh|error refreshing|errore.*credenzial|could not refresh|unable to refresh/i;
const EMAIL_PAREN_RE = /\(([^()\s]+@[^()\s]+)\)/;
const EMAIL_ANY_RE = /([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})/;

function parseArgs(argv) {
  const out = {
    url: DEFAULT_URL,
    port: DEFAULT_PORT,
    dryRun: false,
    expectedEmail: '',
    timeoutMs: 25000,
  };
  for (let i = 2; i < argv.length; i += 1) {
    const a = argv[i];
    if (a === '--url' && argv[i + 1]) {
      out.url = String(argv[++i]).trim();
    } else if (a === '--port' && argv[i + 1]) {
      out.port = parseInt(argv[++i], 10) || DEFAULT_PORT;
    } else if (a === '--dry-run') {
      out.dryRun = true;
    } else if (a === '--expected-email' && argv[i + 1]) {
      out.expectedEmail = String(argv[++i]).trim();
    } else if (a === '--timeout-ms' && argv[i + 1]) {
      out.timeoutMs = parseInt(argv[++i], 10) || 25000;
    }
  }
  return out;
}

function emit(payload) {
  process.stdout.write(JSON.stringify(payload, null, 2) + '\n');
}

function isLoginUrl(rawUrl) {
  try {
    const u = new URL(String(rawUrl || ''));
    if (LOGIN_HOST_RE.test(u.hostname || '')) return true;
    if (LOGIN_PATH_RE.test(u.pathname || '')) return true;
    return false;
  } catch (_) {
    return false;
  }
}

async function hasExistingSidecarsTab(port) {
  const up = await isCdpReachable(port, 1500);
  if (!up) return false;
  let browser = null;
  try {
    const { chromium } = loadPlaywright();
    browser = await chromium.connectOverCDP(`http://127.0.0.1:${port}`, { timeout: 5000 });
    for (const ctx of browser.contexts()) {
      for (const p of ctx.pages()) {
        if ((p.url() || '').toLowerCase().includes(URL_MATCH)) {
          return true;
        }
      }
    }
  } catch (_) {
    return false;
  } finally {
    if (browser) {
      await browser.close().catch(() => {});
    }
  }
  return false;
}

async function waitForPageReady(page, maxWaitMs = 12000) {
  const deadline = Date.now() + maxWaitMs;
  while (Date.now() < deadline) {
    const curUrl = page.url() || '';
    if (isLoginUrl(curUrl)) {
      return { state: 'login_url', url: curUrl };
    }
    const snap = await page.evaluate(() => {
      const hasPwd = Boolean(document.querySelector('input[type="password"]:not([disabled])'));
      const btnTexts = Array.from(document.querySelectorAll('button, [role="button"]')).map((b) => ({
        text: (b.innerText || '').trim(),
        aria: (b.getAttribute('aria-label') || '').trim(),
      }));
      const hasRefreshBtn = btnTexts.some(
        (b) =>
          /refresh.*credential|aggiorna.*credenzial/i.test(b.text) ||
          /refresh.*credential|aggiorna.*credenzial/i.test(b.aria)
      );
      const hasAddAutomation = btnTexts.some(
        (b) =>
          /add automation|aggiungi automazione/i.test(b.aria) ||
          /^\+?\s*(?:new|nuova)$/i.test(b.text)
      );
      const bodyText = (document.body && document.body.innerText) || '';
      const hasHeading = /\bautomations\b|\bautomazioni\b/i.test(bodyText);
      const hasSwitches = document.querySelectorAll('button[role="switch"]').length > 0;
      return { hasPwd, hasRefreshBtn, hasAddAutomation, hasHeading, hasSwitches };
    }).catch(() => null);

    if (snap) {
      if (snap.hasPwd) {
        return { state: 'login_form', url: curUrl };
      }
      if (snap.hasRefreshBtn || snap.hasSwitches || (snap.hasAddAutomation && snap.hasHeading)) {
        return { state: 'ready', url: curUrl };
      }
    }
    await page.waitForTimeout(400);
  }
  return { state: 'timeout', url: page.url() || '' };
}

async function inspectAutomationsPage(page) {
  return page.evaluate(() => {
    const accountEls = Array.from(
      document.querySelectorAll('a[aria-label*="Google Account" i], a[aria-label*="Account Google" i], button[aria-label*="Google Account" i], button[aria-label*="Account Google" i]')
    );
    let accountAria = '';
    for (const el of accountEls) {
      const a = (el.getAttribute('aria-label') || '').trim();
      if (a) {
        accountAria = a;
        break;
      }
    }

    const switches = Array.from(document.querySelectorAll('button[role="switch"]')).map((s) => {
      const checkedAttr = String(s.getAttribute('aria-checked') || '').toLowerCase();
      const active = checkedAttr === 'true';
      const aria = (s.getAttribute('aria-label') || '').trim();
      let rowEl = s.closest('tr, li, [role="row"]');
      if (!rowEl) {
        let cur = s.parentElement;
        for (let depth = 0; depth < 6 && cur; depth += 1) {
          if (((cur.innerText || '').trim()).length > 0) {
            rowEl = cur;
            break;
          }
          cur = cur.parentElement;
        }
      }
      const rowText = ((rowEl && rowEl.innerText) || '').replace(/\s+/g, ' ').trim().slice(0, 180);
      const isRemote = /\bremote\b|\bremoto\b/i.test(rowText);
      return { label: aria, active, is_remote: isRemote, text: rowText };
    });

    const buttons = Array.from(document.querySelectorAll('button')).map((b) => ({
      text: (b.innerText || '').trim(),
      aria: (b.getAttribute('aria-label') || '').trim(),
      visible: Boolean(b.offsetParent !== null || b.getClientRects().length > 0),
    }));

    const refreshBtnInfo =
      buttons.find(
        (b) =>
          b.visible &&
          (/refresh all credentials|aggiorna tutte le credenziali/i.test(b.aria) ||
            /refresh all credentials|aggiorna tutte le credenziali/i.test(b.text))
      ) ||
      buttons.find(
        (b) =>
          b.visible &&
          (/refresh.*credential|aggiorna.*credenzial/i.test(b.aria) ||
            /refresh.*credential|aggiorna.*credenzial/i.test(b.text))
      ) ||
      null;

    const bodyText = ((document.body && document.body.innerText) || '').slice(0, 3000);
    const hasHeading = /\bautomations\b|\bautomazioni\b/i.test(bodyText);
    const hasAddBtn = Array.from(document.querySelectorAll('button')).some((b) =>
      /add automation|aggiungi automazione/i.test(b.getAttribute('aria-label') || '')
    );

    return {
      url: location.href,
      title: document.title || '',
      accountAria,
      switches,
      refreshBtnInfo,
      hasHeading,
      hasAddBtn,
    };
  });
}

function extractEmail(ariaLabel) {
  const txt = String(ariaLabel || '');
  if (!txt) return null;
  const mParen = txt.match(EMAIL_PAREN_RE);
  if (mParen && mParen[1]) return mParen[1].trim();
  const mAny = txt.match(EMAIL_ANY_RE);
  if (mAny && mAny[1]) return mAny[1].trim();
  return null;
}

async function locateRefreshButton(page) {
  const primary = page.locator(
    'button[aria-label*="Refresh all credentials" i], button[aria-label*="Aggiorna tutte le credenziali" i]'
  );
  const pCount = await primary.count().catch(() => 0);
  for (let i = 0; i < pCount; i += 1) {
    const loc = primary.nth(i);
    if (await loc.isVisible().catch(() => false)) {
      return loc;
    }
  }
  const allBtns = page.locator('button');
  const count = Math.min(await allBtns.count().catch(() => 0), 80);
  for (let i = 0; i < count; i += 1) {
    const loc = allBtns.nth(i);
    if (!(await loc.isVisible().catch(() => false))) continue;
    const txt = ((await loc.innerText().catch(() => '')) || '').trim();
    const aria = ((await loc.getAttribute('aria-label').catch(() => '')) || '').trim();
    if (REFRESH_BTN_RE.test(txt) || REFRESH_BTN_RE.test(aria)) {
      return loc;
    }
  }
  return null;
}

async function main() {
  const args = parseArgs(process.argv);
  const hadTabBefore = await hasExistingSidecarsTab(args.port);

  let session = null;
  try {
    session = await connectHiddenPage(args.url, {
      port: args.port,
      urlMatch: URL_MATCH,
      navigateIfDifferent: true,
      navTimeout: args.timeoutMs,
      autoStart: true,
    });
  } catch (err) {
    emit({
      ok: false,
      status: 'browser_connect_error',
      error: err && err.message ? err.message : String(err),
      url: args.url,
    });
    process.exit(0);
  }

  const { context, page, release } = session;
  const createdTabByUs = !hadTabBefore;

  try {
    const readiness = await waitForPageReady(page, 12000);
    if (readiness.state === 'login_url' || readiness.state === 'login_form') {
      emit({
        ok: false,
        status: 'login_required',
        url: readiness.url,
        account_email: null,
      });
      return;
    }

    // Piccolo assestamento UI per caricamento completo lista sidecar e account header
    await page.waitForTimeout(800);

    const info = await inspectAutomationsPage(page);
    const accountEmail = extractEmail(info.accountAria);

    if (args.expectedEmail) {
      const expLow = args.expectedEmail.toLowerCase();
      const gotLow = String(accountEmail || '').toLowerCase();
      if (!gotLow || gotLow !== expLow) {
        emit({
          ok: false,
          status: 'wrong_account',
          url: info.url,
          account_email: accountEmail,
          expected_email: args.expectedEmail,
        });
        return;
      }
    }

    const automations = Array.isArray(info.switches) ? info.switches : [];
    const totalAutomations = automations.length;
    const remoteList = automations.filter((a) => a.is_remote);
    const remoteTotal = remoteList.length > 0 ? remoteList.length : totalAutomations;
    const activeCount = automations.filter((a) => a.active).length;
    const remoteActive =
      remoteList.length > 0 ? remoteList.filter((a) => a.active).length : activeCount;
    const remotePaused = Math.max(0, remoteTotal - remoteActive);

    const baseMeta = {
      url: info.url,
      account_email: accountEmail,
      total_automations: totalAutomations,
      remote_total: remoteTotal,
      remote_active: remoteActive,
      remote_paused: remotePaused,
      automations,
      button_text: info.refreshBtnInfo ? info.refreshBtnInfo.text || info.refreshBtnInfo.aria : null,
    };

    if ((info.hasHeading || info.hasAddBtn) && totalAutomations === 0) {
      emit({
        ok: false,
        status: 'no_automations_found',
        ...baseMeta,
      });
      return;
    }

    if (totalAutomations > 0 && remoteActive === 0) {
      emit({
        ok: true,
        status: 'all_paused',
        ...baseMeta,
      });
      return;
    }

    const refreshBtn = await locateRefreshButton(page);
    if (!refreshBtn) {
      emit({
        ok: false,
        status: 'refresh_button_missing',
        ...baseMeta,
      });
      return;
    }

    if (args.dryRun) {
      emit({
        ok: true,
        status: 'dry_run_ready',
        ...baseMeta,
      });
      return;
    }

    const pagesBeforeSet = new Set(context.pages());
    const httpResponses = [];
    const onResponse = (resp) => {
      try {
        const req = resp.request();
        const method = (req.method() || '').toUpperCase();
        const rUrl = resp.url() || '';
        if (
          method === 'POST' &&
          /(?:antigravity\.google\.com|googleapis\.com)/i.test(rUrl)
        ) {
          httpResponses.push({ url: rUrl, status: resp.status() });
        }
      } catch (_) {}
    };
    page.on('response', onResponse);

    try {
      await refreshBtn.click({ timeout: 5000 });

      const deadline = Date.now() + 8000;
      let outcome = null;
      while (Date.now() < deadline) {
        const curUrl = page.url() || '';
        if (isLoginUrl(curUrl)) {
          outcome = {
            ok: false,
            status: 'oauth_prompt_required',
            redirect_url: curUrl,
            ...baseMeta,
          };
          break;
        }

        const currentPages = context.pages();
        const newPopups = currentPages.filter((p) => !pagesBeforeSet.has(p));
        let oauthPopup = null;
        for (const pop of newPopups) {
          const pUrl = pop.url() || '';
          if (isLoginUrl(pUrl) || /oauth/i.test(pUrl)) {
            oauthPopup = pUrl;
            await pop.close().catch(() => {});
          }
        }
        if (oauthPopup) {
          outcome = {
            ok: false,
            status: 'oauth_prompt_required',
            popup_url: oauthPopup,
            ...baseMeta,
          };
          break;
        }

        const toastInfo = await page.evaluate(() => {
          const liveNodes = Array.from(
            document.querySelectorAll('[role="status"], [role="alert"], [aria-live]')
          );
          const liveTexts = liveNodes
            .map((el) => (el.innerText || '').trim())
            .filter(Boolean);
          const bodyText = ((document.body && document.body.innerText) || '').slice(0, 5000);
          return { liveTexts, bodyText };
        }).catch(() => ({ liveTexts: [], bodyText: '' }));

        const matchedConfirm =
          toastInfo.liveTexts.find((t) => CONFIRM_TOAST_RE.test(t)) ||
          (CONFIRM_TOAST_RE.test(toastInfo.bodyText)
            ? (toastInfo.bodyText.match(
                /[^\n]*(?:refreshed credentials|credenziali aggiornate|credentials(?:\s+\w+){0,3}\s+refreshed)[^\n]*/i
              ) || [''])[0].trim()
            : '');
        if (matchedConfirm) {
          outcome = {
            ok: true,
            status: 'refreshed_ok',
            toast_text: matchedConfirm,
            http_statuses: httpResponses.map((r) => r.status),
            ...baseMeta,
          };
          break;
        }

        const matchedErr =
          toastInfo.liveTexts.find((t) => ERROR_TOAST_RE.test(t)) ||
          (ERROR_TOAST_RE.test(toastInfo.bodyText)
            ? (toastInfo.bodyText.match(
                /[^\n]*(?:failed to refresh|error refreshing|errore.*credenzial|could not refresh|unable to refresh)[^\n]*/i
              ) || [''])[0].trim()
            : '');
        if (matchedErr) {
          outcome = {
            ok: false,
            status: 'refresh_error_toast',
            toast_text: matchedErr,
            http_statuses: httpResponses.map((r) => r.status),
            ...baseMeta,
          };
          break;
        }

        await page.waitForTimeout(250);
      }

      if (!outcome) {
        const hasOkHttp = httpResponses.some((r) => r.status >= 200 && r.status < 300);
        const hasErrHttp = httpResponses.some((r) => r.status >= 400);
        if (hasOkHttp && !hasErrHttp) {
          outcome = {
            ok: true,
            status: 'refreshed_ok_http',
            toast_text: null,
            http_statuses: httpResponses.map((r) => r.status),
            ...baseMeta,
          };
        } else {
          outcome = {
            ok: false,
            status: 'toast_not_confirmed',
            toast_text: null,
            http_statuses: httpResponses.map((r) => r.status),
            ...baseMeta,
          };
        }
      }

      emit(outcome);
    } finally {
      page.off('response', onResponse);
    }
  } catch (err) {
    emit({
      ok: false,
      status: 'runtime_error',
      error: err && err.message ? err.message : String(err),
      url: args.url,
    });
  } finally {
    if (createdTabByUs && page) {
      await page.close().catch(() => {});
    }
    await release({ idleStopMinutes: 10, armedBy: 'cloud_automations_refresh' });
    process.exit(0);
  }
}

main();
