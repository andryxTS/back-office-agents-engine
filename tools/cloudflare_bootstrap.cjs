#!/usr/bin/env node
/**
 * cloudflare_bootstrap.cjs — Automazione deterministica Playwright CDP (:9223) per Cloudflare:
 *   1) approve-oauth --url "<oauth_url>" [--port 9223] [--json]
 *      Apre l'URL OAuth di `wrangler login --browser=false` e clicca Allow/Consenti.
 *   2) ensure-subdomain --subdomain "<nome>" [--port 9223] [--json]
 *      Attiva il sottodominio gratuito <nome>.workers.dev se non ancora attivo.
 *
 * Non usa mai context.newPage() né page.bringToFront(); passa da tools/cdp_helper.cjs.
 */

"use strict";

const path = require("path");
const { spawnSync } = require("child_process");
const {
  DEFAULT_PORT,
  connectHiddenPage,
  resolvePythonExe,
} = require("./cdp_helper.cjs");

const CHROME_TOOL_PY = path.join(__dirname, "chrome_backoffice.py");

function printHelp() {
  console.log(`Uso:
  node tools/cloudflare_bootstrap.cjs approve-oauth --url "<oauth_url>" [--port ${DEFAULT_PORT}] [--json]
  node tools/cloudflare_bootstrap.cjs ensure-subdomain --subdomain "<nome>" [--port ${DEFAULT_PORT}] [--json]
`);
}

function parseArgs(argv) {
  const opts = {
    cmd: argv[0] || "",
    url: "",
    subdomain: "",
    port: DEFAULT_PORT,
    asJson: false,
    help: false,
  };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--help" || a === "-h") opts.help = true;
    else if (a === "--json") opts.asJson = true;
    else if (a === "--url" && argv[i + 1]) opts.url = argv[++i];
    else if (a === "--subdomain" && argv[i + 1]) opts.subdomain = argv[++i];
    else if (a === "--port" && argv[i + 1]) opts.port = Number(argv[++i]) || DEFAULT_PORT;
  }
  return opts;
}

function outExit(payload, asJson, code = 0) {
  if (asJson) {
    process.stdout.write(JSON.stringify(payload, null, 2) + "\n");
  } else if (payload.ok) {
    process.stdout.write(`[OK] Cloudflare bootstrap (${payload.action || "done"})\n`);
  } else {
    process.stderr.write(`[ERRORE] ${payload.message || payload.error || "Operazione fallita"}\n`);
  }
  process.exit(code);
}

function showChromeForUser(port, url = null) {
  const args = [CHROME_TOOL_PY, "show", "--port", String(port)];
  if (url) args.push("--url", url);
  spawnSync(resolvePythonExe(), args, { encoding: "utf-8", timeout: 15000, windowsHide: true });
}

function isCloudflareLoginPage(url, bodyText) {
  const lowUrl = String(url || "").toLowerCase();
  const lowTxt = String(bodyText || "").toLowerCase();
  if (lowUrl.includes("/login") || lowUrl.includes("/sign-up")) return true;
  return lowTxt.includes("log in to cloudflare") || lowTxt.includes("sign in to cloudflare");
}

async function handleApproveOauth(opts) {
  if (!opts.url || !opts.url.startsWith("https://dash.cloudflare.com/oauth2/auth")) {
    outExit({
      ok: false,
      action: "approve-oauth",
      error: "invalid_oauth_url",
      message: "Specifica --url con un URL valido https://dash.cloudflare.com/oauth2/auth...",
    }, opts.asJson, 1);
  }

  let conn = null;
  let keepVisible = false;
  try {
    conn = await connectHiddenPage(opts.url, {
      port: opts.port,
      urlMatch: "dash.cloudflare.com",
      navTimeout: 45000,
      autoStart: true,
      navigateIfDifferent: true,
    });
    const { page } = conn;
    await page.waitForTimeout(2000);

    const deadline = Date.now() + 45000;
    let clickedAllow = false;

    while (Date.now() < deadline) {
      const curUrl = page.url();
      const bodyText = await page.evaluate(() => (document.body?.innerText || "").slice(0, 2000)).catch(() => "");
      const lowTxt = bodyText.toLowerCase();

      if (
        curUrl.includes("localhost:8976/oauth/callback") ||
        curUrl.includes("127.0.0.1:8976/oauth/callback") ||
        lowTxt.includes("you have granted authorization") ||
        lowTxt.includes("successfully logged in") ||
        lowTxt.includes("you may now close this window")
      ) {
        outExit({
          ok: true,
          action: "approve-oauth",
          approved: true,
          clicked_allow: clickedAllow,
        }, opts.asJson, 0);
      }

      if (isCloudflareLoginPage(curUrl, bodyText)) {
        keepVisible = true;
        showChromeForUser(opts.port, opts.url);
        outExit({
          ok: false,
          action: "approve-oauth",
          needs_user_action: "cloudflare_login",
          message: "Accedi a Cloudflare nella finestra ChromeBackOffice aperta, poi rilancia il comando.",
        }, opts.asJson, 2);
      }

      if (!clickedAllow) {
        const res = await page.evaluate(() => {
          const btns = Array.from(document.querySelectorAll("button, [role='button']"));
          const allowBtn = btns.find((b) => {
            const t = (b.innerText || "").trim();
            return /^(allow|consenti|autorizza|authorize)$/i.test(t) && !b.disabled;
          });
          if (allowBtn) {
            allowBtn.click();
            return true;
          }
          return false;
        }).catch(() => false);
        if (res) {
          clickedAllow = true;
          await page.waitForTimeout(2500);
          continue;
        }
      }
      await page.waitForTimeout(1500);
    }

    outExit({
      ok: clickedAllow,
      action: "approve-oauth",
      approved: clickedAllow,
      clicked_allow: clickedAllow,
      message: clickedAllow ? "Allow cliccato; verifica stato wrangler login." : "Pulsante Allow non trovato entro 45s.",
    }, opts.asJson, clickedAllow ? 0 : 1);
  } catch (err) {
    outExit({
      ok: false,
      action: "approve-oauth",
      error: "cdp_error",
      message: err && err.message ? err.message : String(err),
    }, opts.asJson, 1);
  } finally {
    if (conn) {
      await conn.release({ skipHide: keepVisible, armedBy: "cloudflare_bootstrap" }).catch(() => {});
    }
  }
}

async function handleEnsureSubdomain(opts) {
  const cleanSub = String(opts.subdomain || "").trim().toLowerCase().replace(/[^a-z0-9-]+/g, "-").replace(/^-+|-+$/g, "");
  if (!cleanSub) {
    outExit({
      ok: false,
      action: "ensure-subdomain",
      error: "invalid_subdomain",
      message: "Specifica --subdomain <nome-valido>.",
    }, opts.asJson, 1);
  }

  let conn = null;
  let keepVisible = false;
  try {
    const onboardingUrl = "https://dash.cloudflare.com/?to=/:account/workers/onboarding";
    conn = await connectHiddenPage(onboardingUrl, {
      port: opts.port,
      urlMatch: "dash.cloudflare.com",
      navTimeout: 45000,
      autoStart: true,
      navigateIfDifferent: true,
    });
    const { page } = conn;
    await page.waitForTimeout(3000);

    const initialText = await page.evaluate(() => (document.body?.innerText || "").slice(0, 3000)).catch(() => "");
    if (isCloudflareLoginPage(page.url(), initialText)) {
      keepVisible = true;
      showChromeForUser(opts.port, onboardingUrl);
      outExit({
        ok: false,
        action: "ensure-subdomain",
        needs_user_action: "cloudflare_login",
        message: "Accedi a Cloudflare nella finestra ChromeBackOffice aperta, poi rilancia il comando.",
      }, opts.asJson, 2);
    }

    // Se esiste già un sottodominio workers.dev nella pagina, non sovrascrive
    const existingMatch = initialText.match(/\b([a-z0-9-]+)\.workers\.dev\b/i);
    const hasInput = await page.locator('input[name*="subdomain" i], input[placeholder*="subdomain" i], input[type="text"]').count();
    if (existingMatch && !/set up|scegli|choose|claim|onboarding/i.test(initialText) && hasInput === 0) {
      outExit({
        ok: true,
        action: "ensure-subdomain",
        already_active: true,
        subdomain: existingMatch[1].toLowerCase(),
      }, opts.asJson, 0);
    }

    // Prova ad attivare il sottodominio se compare il form
    const filled = await page.evaluate((sub) => {
      const inputs = Array.from(document.querySelectorAll('input[type="text"], input:not([type])'));
      const inp = inputs.find((i) => {
        const meta = `${i.name || ""} ${i.id || ""} ${i.placeholder || ""} ${i.getAttribute("aria-label") || ""}`.toLowerCase();
        return meta.includes("subdomain") || meta.includes("sottodominio") || meta.includes("workers");
      }) || inputs[0];
      if (!inp) return false;
      const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set;
      if (setter) setter.call(inp, sub); else inp.value = sub;
      inp.dispatchEvent(new Event("input", { bubbles: true }));
      inp.dispatchEvent(new Event("change", { bubbles: true }));
      return true;
    }, cleanSub);

    if (filled) {
      await page.waitForTimeout(1000);
      await page.evaluate(() => {
        const btns = Array.from(document.querySelectorAll("button"));
        const confirmBtn = btns.find((b) =>
          /^(set up|register|claim|save|continue|confirm|salva|conferma|attiva|avanti)$/i.test((b.innerText || "").trim()) && !b.disabled
        );
        if (confirmBtn) confirmBtn.click();
      }).catch(() => {});
      await page.waitForTimeout(3000);
      outExit({
        ok: true,
        action: "ensure-subdomain",
        already_active: false,
        subdomain: cleanSub,
      }, opts.asJson, 0);
    }

    outExit({
      ok: true,
      action: "ensure-subdomain",
      already_active: Boolean(existingMatch),
      subdomain: existingMatch ? existingMatch[1].toLowerCase() : cleanSub,
      note: existingMatch ? "Sottodominio gia attivo." : "Form sottodominio non rilevato (possibilmente gia configurato).",
    }, opts.asJson, 0);
  } catch (err) {
    outExit({
      ok: false,
      action: "ensure-subdomain",
      error: "cdp_error",
      message: err && err.message ? err.message : String(err),
    }, opts.asJson, 1);
  } finally {
    if (conn) {
      await conn.release({ skipHide: keepVisible, armedBy: "cloudflare_bootstrap" }).catch(() => {});
    }
  }
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (opts.help || !opts.cmd || opts.cmd === "--help" || opts.cmd === "-h") {
    printHelp();
    process.exit(0);
  }
  if (opts.cmd === "approve-oauth") {
    await handleApproveOauth(opts);
  } else if (opts.cmd === "ensure-subdomain") {
    await handleEnsureSubdomain(opts);
  } else {
    printHelp();
    process.exit(1);
  }
}

main();
