/**
 * cdp_helper.cjs — Helper canonico Playwright CDP (:9223) per automazioni background invisibili.
 *
 * Garantisce:
 *  - Avvio invisibile di ChromeBackOffice (`start --hidden`) se non già attivo.
 *  - Acquisizione tab senza portare mai Chrome in primo piano:
 *      1) riuso tab già aperta che matcha `urlMatch` / hostname;
 *      2) riuso tab vuota (`about:blank` / `chrome://newtab*`);
 *      3) apertura nuova tab via CDP `Target.createTarget({ url, background: true })`
 *         (MAI `context.newPage()` diretto e MAI `page.bringToFront()`).
 *  - Rilascio pulito (`release()`) che disconnette solo il client CDP e richiama
 *    `chrome_backoffice.py hide --if-offscreen --idle-stop <min>`.
 */

"use strict";

const fs = require("fs");
const http = require("http");
const os = require("os");
const path = require("path");
const { spawnSync } = require("child_process");

const DEFAULT_PORT = 9223;
const CHROME_TOOL_PY = path.join(__dirname, "chrome_backoffice.py");

function _isRealPythonFile(candidate) {
  if (!candidate) return false;
  const low = String(candidate).toLowerCase();
  if (low.includes("\\microsoft\\windowsapps")) return false;
  try {
    const st = fs.statSync(candidate);
    return st.isFile() && st.size > 0;
  } catch (_) {
    return false;
  }
}

function resolvePythonExe() {
  const envPy = (process.env.BACKOFFICE_PYTHON || "").trim();
  if (envPy && _isRealPythonFile(envPy)) return envPy;
  if (process.platform === "win32") {
    const localApp = process.env.LOCALAPPDATA || path.join(os.homedir(), "AppData", "Local");
    const progFiles = process.env.ProgramFiles || "C:\\Program Files";
    const versions = ["Python312", "Python313", "Python311", "Python310"];
    for (const v of versions) {
      const c1 = path.join(localApp, "Programs", "Python", v, "python.exe");
      if (_isRealPythonFile(c1)) return c1;
      const c2 = path.join(progFiles, v, "python.exe");
      if (_isRealPythonFile(c2)) return c2;
    }
  }
  return "python";
}

function loadPlaywright() {
  const candidates = [
    path.join(os.homedir(), ".antigravity-tools", "node_modules", "playwright"),
  ];
  if (process.env.USERPROFILE) {
    candidates.push(path.join(process.env.USERPROFILE, ".antigravity-tools", "node_modules", "playwright"));
  }
  for (const p of candidates) {
    try {
      return require(p);
    } catch (_) {}
  }
  return require("playwright");
}

function isCdpReachable(port = DEFAULT_PORT, timeoutMs = 1500) {
  return new Promise((resolve) => {
    const req = http.get(
      { host: "127.0.0.1", port: Number(port), path: "/json/version", timeout: timeoutMs },
      (res) => {
        res.resume();
        resolve(res.statusCode >= 200 && res.statusCode < 300);
      }
    );
    req.on("timeout", () => {
      req.destroy();
      resolve(false);
    });
    req.on("error", () => resolve(false));
  });
}

function ensureChromeHidden({ port = DEFAULT_PORT, url = null, muteAudio = null } = {}) {
  const args = [CHROME_TOOL_PY, "start", "--hidden", "--port", String(port)];
  if (muteAudio === false) args.push("--no-mute-audio");
  else if (muteAudio === true) args.push("--mute-audio");
  if (url) args.push("--url", String(url));
  const res = spawnSync(resolvePythonExe(), args, {
    encoding: "utf-8",
    timeout: 20000,
    windowsHide: true,
  });
  return { ok: res.status === 0, status: res.status, stdout: res.stdout, stderr: res.stderr };
}

function stopChrome({ port = DEFAULT_PORT } = {}) {
  const res = spawnSync(resolvePythonExe(), [CHROME_TOOL_PY, "stop", "--port", String(port)], {
    encoding: "utf-8",
    timeout: 15000,
    windowsHide: true,
  });
  return { ok: res.status === 0, status: res.status, stdout: res.stdout, stderr: res.stderr };
}

async function safeGoto(page, url, navTimeout = 20000) {
  try {
    await page.goto(url, { waitUntil: "domcontentloaded", timeout: navTimeout });
  } catch (err) {
    const msg = String((err && err.message) || err || "");
    if (msg.includes("is interrupted by another navigation")) {
      await page.waitForLoadState("domcontentloaded", { timeout: navTimeout }).catch(() => {});
      return;
    }
    throw err;
  }
}

function hideChromeIfOffscreen({ port = DEFAULT_PORT, idleStopMinutes = 10, armedBy = "cdp_helper" } = {}) {
  const args = [CHROME_TOOL_PY, "hide", "--port", String(port), "--if-offscreen"];
  if (idleStopMinutes && Number(idleStopMinutes) > 0) {
    args.push("--idle-stop", String(idleStopMinutes), "--armed-by", String(armedBy || "cdp_helper"));
  }
  const res = spawnSync(resolvePythonExe(), args, {
    encoding: "utf-8",
    timeout: 15000,
    windowsHide: true,
  });
  return { ok: res.status === 0, status: res.status, stdout: res.stdout, stderr: res.stderr };
}

/**
 * De-escalation pulita: nasconde completamente ChromeBackOffice (SW_HIDE) solo se NON
 * è attualmente in primo piano, così operazioni Playwright background (es. click/screenshot)
 * non risvegliano una finestra rimasta minimizzata in taskbar.
 */
function deescalateChromeIfNotForeground({ port = DEFAULT_PORT, idleStopMinutes = 0, armedBy = "cdp_helper" } = {}) {
  const args = [CHROME_TOOL_PY, "hide", "--port", String(port), "--if-not-foreground"];
  if (idleStopMinutes && Number(idleStopMinutes) > 0) {
    args.push("--idle-stop", String(idleStopMinutes), "--armed-by", String(armedBy || "cdp_helper"));
  }
  const res = spawnSync(resolvePythonExe(), args, {
    encoding: "utf-8",
    timeout: 15000,
    windowsHide: true,
  });
  return { ok: res.status === 0, status: res.status, stdout: res.stdout, stderr: res.stderr };
}

function _isBlankOrNewTab(u) {
  const low = String(u || "").trim().toLowerCase();
  return (
    !low ||
    low === "about:blank" ||
    low.startsWith("chrome://newtab") ||
    low.startsWith("chrome://new-tab-page")
  );
}

function _matchesUrl(pageUrl, targetUrl, urlMatch) {
  const cur = String(pageUrl || "");
  if (!cur) return false;
  if (urlMatch instanceof RegExp) return urlMatch.test(cur);
  if (typeof urlMatch === "string" && urlMatch) return cur.toLowerCase().includes(urlMatch.toLowerCase());
  try {
    const uCur = new URL(cur);
    const uTgt = new URL(targetUrl);
    return uCur.hostname.toLowerCase() === uTgt.hostname.toLowerCase();
  } catch (_) {
    return cur.toLowerCase().includes(String(targetUrl || "").toLowerCase());
  }
}

async function connectHiddenPage(
  targetUrl,
  options = {}
) {
  let resolvedUrl = targetUrl;
  let opts = options || {};
  if (targetUrl && typeof targetUrl === "object" && !Array.isArray(targetUrl)) {
    opts = targetUrl;
    resolvedUrl = opts.url || opts.targetUrl || "";
  }
  if (!resolvedUrl || typeof resolvedUrl !== "string") {
    throw new Error("connectHiddenPage richiede una URL stringa valida (targetUrl oppure { url }).");
  }
  const {
    port = DEFAULT_PORT,
    urlMatch = null,
    navTimeout = 20000,
    autoStart = true,
    navigateIfDifferent = false,
    muteAudio = null,
    deescalate = false,
    retryOnCdpTimeout = true,
    cdpTimeoutMs = 20000,
  } = opts;
  const numPort = Number(port || DEFAULT_PORT);
  if (deescalate) {
    deescalateChromeIfNotForeground({ port: numPort, idleStopMinutes: 0, armedBy: "cdp_helper_deescalate" });
  }
  if (autoStart) {
    const up = await isCdpReachable(numPort);
    if (!up || muteAudio === false) {
      const started = ensureChromeHidden({ port: numPort, url: resolvedUrl, muteAudio });
      if (!started.ok) {
        throw new Error(`Impossibile avviare ChromeBackOffice --hidden su :${numPort}: ${started.stderr || started.stdout}`);
      }
    }
  }

  const { chromium } = loadPlaywright();
  let browser;
  try {
    browser = await chromium.connectOverCDP(`http://127.0.0.1:${numPort}`, { timeout: cdpTimeoutMs });
  } catch (err) {
    const msg = String((err && err.message) || err || "");
    const isRetryable = /timeout|ECONNREFUSED|socket hang up/i.test(msg);
    if (!retryOnCdpTimeout || !autoStart || !isRetryable) {
      throw err;
    }
    stopChrome({ port: numPort });
    await new Promise((r) => setTimeout(r, 1500));
    const restarted = ensureChromeHidden({ port: numPort, url: resolvedUrl, muteAudio });
    if (!restarted.ok) {
      throw new Error(`Auto-recovery ChromeBackOffice fallito su :${numPort}: ${restarted.stderr || restarted.stdout}`);
    }
    browser = await chromium.connectOverCDP(`http://127.0.0.1:${numPort}`, { timeout: cdpTimeoutMs });
  }
  const contexts = browser.contexts();
  const context = contexts[0] || (await browser.newContext());

  let page = context.pages().find((p) => _matchesUrl(p.url(), resolvedUrl, urlMatch));
  if (page) {
    if (navigateIfDifferent && resolvedUrl && !page.url().startsWith(resolvedUrl)) {
      await safeGoto(page, resolvedUrl, navTimeout);
    }
  } else {
    const blankPage = context.pages().find((p) => _isBlankOrNewTab(p.url()));
    if (blankPage) {
      page = blankPage;
      await safeGoto(page, resolvedUrl, navTimeout);
    } else {
      const cdp = await browser.newBrowserCDPSession();
      try {
        await cdp.send("Target.createTarget", {
          url: resolvedUrl,
          background: true,
        });
      } finally {
        await cdp.detach().catch(() => {});
      }

      const deadline = Date.now() + 8000;
      while (Date.now() < deadline) {
        page = context.pages().find((p) => _matchesUrl(p.url(), resolvedUrl, urlMatch));
        if (page) break;
        await new Promise((r) => setTimeout(r, 150));
      }
      if (!page) {
        throw new Error(`Tab background non trovata dopo Target.createTarget per ${resolvedUrl}`);
      }
      await page.waitForLoadState("domcontentloaded", { timeout: navTimeout }).catch(() => {});
    }
  }

  const release = async ({ idleStopMinutes = 10, armedBy = "cdp_helper", skipHide = false } = {}) => {
    try {
      await browser.close();
    } catch (_) {}
    if (!skipHide) {
      hideChromeIfOffscreen({ port: numPort, idleStopMinutes, armedBy });
    }
  };

  return { browser, context, page, release };
}

/**
 * Allega file locali >50 MB su <input type="file"> bypassando il limite CDP di Playwright
 * `locator.setInputFiles` senza serializzare l'intero Shadow DOM (evita blocchi su YouTube Studio).
 */
async function setFileInputFilesLarge(page, selector, files) {
  const fileList = (Array.isArray(files) ? files : [files]).map((f) => String(f));
  const sel = String(selector || 'input[type="file"]');
  const cdp = await page.context().newCDPSession(page);
  try {
    const res = await cdp.send("Runtime.evaluate", {
      expression: `document.querySelector(${JSON.stringify(sel)}) || document.querySelector('input[type="file"]')`,
      returnByValue: false,
    });
    if (!res || !res.result || !res.result.objectId) {
      throw new Error(`Input file non trovato per selettore: ${sel}`);
    }
    await cdp.send("DOM.setFileInputFiles", {
      objectId: res.result.objectId,
      files: fileList,
    });
    return { ok: true, files: fileList };
  } finally {
    await cdp.detach().catch(() => {});
  }
}

module.exports = {
  DEFAULT_PORT,
  loadPlaywright,
  resolvePythonExe,
  isCdpReachable,
  ensureChromeHidden,
  stopChrome,
  safeGoto,
  hideChromeIfOffscreen,
  deescalateChromeIfNotForeground,
  connectHiddenPage,
  setFileInputFilesLarge,
};
