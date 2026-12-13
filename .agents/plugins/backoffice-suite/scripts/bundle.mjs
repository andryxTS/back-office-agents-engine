import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import * as esbuild from "esbuild";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const rootDir = path.resolve(__dirname, "..");

const MAX_BYTES = 1024 * 1024; // 1 MiB (1048576 bytes)

const TARGETS = [
  {
    name: "draft_card",
    template: "src/draft-card.template.html",
    css: "src/styles.css",
    entry: "src/draft-card.js",
    out: "dist/draft-card.html",
  },
  {
    name: "file_card",
    template: "src/file-card.template.html",
    css: "src/file-card.css",
    entry: "src/file-card.js",
    out: "dist/file-card.html",
    skipPaddingBottomGuard: true,
  },
  {
    name: "settings",
    template: "src/settings.template.html",
    css: "src/settings.css",
    entry: "src/settings.js",
    out: "dist/settings.html",
  },
  {
    name: "explorer",
    template: "src/explorer.template.html",
    css: "src/explorer.css",
    entry: "src/explorer.js",
    out: "dist/explorer.html",
  },
];

async function buildTarget(target) {
  const templatePath = path.join(rootDir, target.template);
  const stylesPath = path.join(rootDir, target.css);
  const entryPath = path.join(rootDir, target.entry);
  const outPath = path.join(rootDir, target.out);

  const appSource = fs.readFileSync(entryPath, "utf8");
  const forbiddenSource = [
    { label: `localStorage in ${target.entry}`, re: /\blocalStorage\b/ },
    { label: `sessionStorage in ${target.entry}`, re: /\bsessionStorage\b/ },
    { label: `indexedDB in ${target.entry}`, re: /\bindexedDB\b/i },
    { label: `onteardown in ${target.entry}`, re: /\bonteardown\b/ },
    { label: `ui/resource-teardown in ${target.entry}`, re: /ui\/resource-teardown/ },
  ];
  const srcViolations = forbiddenSource.filter((item) => item.re.test(appSource));
  if (srcViolations.length > 0) {
    throw new Error(
      `[${target.name}] Source guard violation: ${srcViolations.map((v) => v.label).join(", ")}`
    );
  }

  const templateHtml = fs.readFileSync(templatePath, "utf8");
  const tokensPath = path.join(rootDir, "src", "design-tokens.css");
  const tokensCss = fs.existsSync(tokensPath) ? fs.readFileSync(tokensPath, "utf8") : "";
  const stylesCss = `${tokensCss}\n\n${fs.readFileSync(stylesPath, "utf8")}`;

  if (!templateHtml.includes("<!-- INLINE_STYLE -->")) {
    throw new Error(`[${target.name}] Missing <!-- INLINE_STYLE --> placeholder in ${target.template}`);
  }
  if (!templateHtml.includes("<!-- INLINE_SCRIPT -->")) {
    throw new Error(`[${target.name}] Missing <!-- INLINE_SCRIPT --> placeholder in ${target.template}`);
  }

  const result = await esbuild.build({
    entryPoints: [entryPath],
    bundle: true,
    format: "esm",
    platform: "browser",
    target: ["es2020"],
    minify: true,
    legalComments: "none",
    write: false,
  });

  if (!result.outputFiles || result.outputFiles.length === 0) {
    throw new Error(`[${target.name}] esbuild did not produce any output.`);
  }

  const jsCode = result.outputFiles[0].text.replace(/<\/script>/gi, "<\\/script>");
  const cssCode = stylesCss.replace(/<\/style>/gi, "<\\/style>");

  const finalHtml = templateHtml
    .replace("<!-- INLINE_STYLE -->", () => `<style>\n${cssCode}\n</style>`)
    .replace("<!-- INLINE_SCRIPT -->", () => `<script type="module">\n${jsCode}\n</script>`);

  const sizeBytes = Buffer.byteLength(finalHtml, "utf8");
  if (sizeBytes <= 0 || sizeBytes >= MAX_BYTES) {
    throw new Error(
      `[${target.name}] ${target.out} exceeds 1 MiB limit (${sizeBytes} bytes >= ${MAX_BYTES} bytes).`
    );
  }

  const forbiddenBundle = [
    { label: "external script", re: /<script\b[^>]*\bsrc\s*=\s*["']https?:/i },
    { label: "external stylesheet/link", re: /<link\b[^>]*\bhref\s*=\s*["']https?:/i },
    { label: "CSS @import", re: /@import\s+(?:url\(|["'])/i },
    { label: "localStorage", re: /\blocalStorage\b/ },
    { label: "sessionStorage", re: /\bsessionStorage\b/ },
    { label: "indexedDB", re: /\bindexedDB\b/i },
  ];
  const bundleViolations = forbiddenBundle.filter((item) => item.re.test(finalHtml));
  if (bundleViolations.length > 0) {
    throw new Error(
      `[${target.name}] CSP/sandbox guard violation in ${target.out}: ${bundleViolations.map((v) => v.label).join(", ")}`
    );
  }

  const requiredDesign = [
    ...(target.skipPaddingBottomGuard ? [] : [{ label: "padding-bottom: 72px", re: /padding-bottom:\s*72px/i }]),
    { label: "--color-background-inverse", re: /--color-background-inverse/ },
    { label: "--color-text-inverse", re: /--color-text-inverse/ },
  ];
  const missingDesign = requiredDesign.filter((item) => !item.re.test(finalHtml));
  if (missingDesign.length > 0) {
    throw new Error(
      `[${target.name}] Design guard violation in ${target.out}: missing ${missingDesign.map((v) => v.label).join(", ")}`
    );
  }

  fs.mkdirSync(path.dirname(outPath), { recursive: true });
  fs.writeFileSync(outPath, finalHtml, "utf8");

  const sizeKb = (sizeBytes / 1024).toFixed(2);
  console.log(`[backoffice-suite] Built ${target.name} (${target.out}): ${sizeBytes} bytes (${sizeKb} KiB)`);
  return { name: target.name, out: target.out, sizeBytes, sizeKb };
}

async function main() {
  const results = [];
  for (const target of TARGETS) {
    results.push(await buildTarget(target));
  }
  console.log(
    `[backoffice-suite] All ${results.length} bundle(s) built and validated: ` +
      results.map((r) => `${r.name}=${r.sizeKb} KiB`).join(", ")
  );
}

main().catch((err) => {
  console.error(err?.stack || String(err));
  process.exit(1);
});
