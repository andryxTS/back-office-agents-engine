import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import * as esbuild from "esbuild";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const rootDir = path.resolve(__dirname, "..");

const templatePath = path.join(rootDir, "src", "template.html");
const stylesPath = path.join(rootDir, "src", "styles.css");
const entryPath = path.join(rootDir, "src", "app.js");
const distDir = path.join(rootDir, "dist");
const outPath = path.join(distDir, "studio.html");

async function main() {
  const templateHtml = fs.readFileSync(templatePath, "utf8");
  const stylesCss = fs.readFileSync(stylesPath, "utf8");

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
    throw new Error("esbuild did not produce any output.");
  }

  const jsCode = result.outputFiles[0].text.replace(/<\/script>/gi, "<\\/script>");
  const cssCode = stylesCss.replace(/<\/style>/gi, "<\\/style>");

  const finalHtml = templateHtml
    .replace("<!-- INLINE_STYLE -->", () => `<style>\n${cssCode}\n</style>`)
    .replace("<!-- INLINE_SCRIPT -->", () => `<script type="module">\n${jsCode}\n</script>`);

  fs.mkdirSync(distDir, { recursive: true });
  fs.writeFileSync(outPath, finalHtml, "utf8");

  const sizeBytes = Buffer.byteLength(finalHtml, "utf8");
  const maxBytes = 2 * 1024 * 1024;
  if (sizeBytes >= maxBytes) {
    throw new Error(`dist/studio.html exceeds 2 MiB limit (${sizeBytes} bytes).`);
  }

  const appSource = fs.readFileSync(entryPath, "utf8");
  const forbiddenSource = [
    { label: "localStorage in src/app.js", re: /\blocalStorage\b/ },
    { label: "sessionStorage in src/app.js", re: /\bsessionStorage\b/ },
    { label: "indexedDB in src/app.js", re: /\bindexedDB\b/i },
    { label: "onteardown in src/app.js", re: /\bonteardown\b/ },
    { label: "ui/resource-teardown in src/app.js", re: /ui\/resource-teardown/ },
  ];
  const srcViolations = forbiddenSource.filter((item) => item.re.test(appSource));
  if (srcViolations.length > 0) {
    throw new Error(`Source guard violation: ${srcViolations.map((v) => v.label).join(", ")}`);
  }

  const forbiddenBundle = [
    { label: "external script", re: /<script\b[^>]*\bsrc\s*=\s*["']https?:/i },
    { label: "external stylesheet/link", re: /<link\b[^>]*\bhref\s*=\s*["']https?:/i },
    { label: "CSS @import", re: /@import\s+(?:url\(|["'])/i },
    { label: "localStorage", re: /\blocalStorage\b/ },
    { label: "sessionStorage", re: /\bsessionStorage\b/ },
    { label: "indexedDB", re: /\bindexedDB\b/i },
  ];
  const violations = forbiddenBundle.filter((item) => item.re.test(finalHtml));
  if (violations.length > 0) {
    throw new Error(
      `CSP/sandbox guard violation in dist/studio.html: ${violations.map((v) => v.label).join(", ")}`
    );
  }

  const sizeKb = (sizeBytes / 1024).toFixed(2);
  console.log(`Built ${outPath} (${sizeKb} KiB / ${sizeBytes} bytes)`);
}

main().catch((err) => {
  console.error(err?.stack || String(err));
  process.exit(1);
});
