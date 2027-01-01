"use strict";

const assert = require("assert");
const { spawnSync } = require("child_process");
const path = require("path");

const cdp = require(path.join(__dirname, "..", "tools", "cdp_helper.cjs"));
const yt = require(path.join(__dirname, "..", "tools", "video", "youtube_studio_upload.cjs"));

async function main() {
  // 1. cdp_helper exports & validation
  for (const fn of ["connectHiddenPage", "setFileInputFilesLarge", "stopChrome", "safeGoto"]) {
    assert.strictEqual(typeof cdp[fn], "function", `cdp_helper.${fn} deve essere una funzione`);
  }

  let errMsg = "";
  try {
    await cdp.connectHiddenPage({});
  } catch (e) {
    errMsg = String(e.message || e);
  }
  assert.ok(errMsg.includes("URL stringa valida"), `Atteso errore validazione URL, ottenuto: ${errMsg}`);

  // 2. safeGoto absorbs interrupted navigation and waits for load state
  let waited = false;
  const fakePage = {
    async goto() {
      throw new Error('page.goto: Navigation to "https://studio.youtube.com/" is interrupted by another navigation to "https://studio.youtube.com/"');
    },
    async waitForLoadState() {
      waited = true;
    },
  };
  await cdp.safeGoto(fakePage, "https://studio.youtube.com/", 5000);
  assert.strictEqual(waited, true, "safeGoto deve attendere waitForLoadState su navigation interrupted");

  // safeGoto rethrows unrelated errors
  let rethrown = false;
  try {
    await cdp.safeGoto({ async goto() { throw new Error("ERR_CONNECTION_REFUSED"); } }, "https://example.com", 5000);
  } catch (e) {
    rethrown = String(e.message).includes("ERR_CONNECTION_REFUSED");
  }
  assert.strictEqual(rethrown, true, "safeGoto deve rilanciare errori non correlati");

  // 3. youtube_studio_upload parseIsoDate & monthMatches
  assert.deepStrictEqual(yt.parseIsoDate("2027-01-05"), { year: 2027, month: 1, day: 5 });
  assert.throws(() => yt.parseIsoDate("bad"));
  assert.throws(() => yt.parseIsoDate("2027-02-30"));

  assert.strictEqual(yt.monthMatches("gennaio 2027", 2027, 1), true);
  assert.strictEqual(yt.monthMatches("Jan 2027", 2027, 1), true);
  assert.strictEqual(yt.monthMatches("febbraio 2027", 2027, 1), false);
  assert.strictEqual(yt.monthMatches("gennaio 2026", 2027, 1), false);

  // 4. youtube_studio_upload parseArgs
  const up = yt.parseArgs([
    "upload",
    "--file", "D:\\Video\\test.mp4",
    "--title", "Brano",
    "--description", "Desc",
    "--schedule-date", "2027-01-05",
    "--schedule-time", "18:00",
    "--category", "Musica",
    "--lang", "Italiano",
    "--disable-auto-captions",
    "--json",
  ]);
  assert.strictEqual(up.command, "upload");
  assert.strictEqual(up.scheduleDate, "2027-01-05");
  assert.strictEqual(up.scheduleTime, "18:00");
  assert.strictEqual(up.disableAutoCaptions, true);
  assert.strictEqual(up.json, true);

  const lr = yt.parseArgs(["list-recent", "--limit", "5", "--json"]);
  assert.strictEqual(lr.command, "list-recent");
  assert.strictEqual(lr.limit, 5);

  const cc = yt.parseArgs(["clean-captions", "--video-id", "UUH8Wzs4Cek", "--json"]);
  assert.strictEqual(cc.command, "clean-captions");
  assert.strictEqual(cc.videoId, "UUH8Wzs4Cek");

  // 5. CLI --help smoke test
  const cli = spawnSync(
    process.execPath,
    [path.join(__dirname, "..", "tools", "video", "youtube_studio_upload.cjs"), "--help"],
    { encoding: "utf-8" }
  );
  assert.strictEqual(cli.status, 0, `--help deve uscire 0 (stderr=${cli.stderr})`);
  assert.ok((cli.stdout || "").includes("clean-captions"));

  console.log("YOUTUBE_STUDIO_AND_CDP_TESTS_OK");
}

main()
  .then(() => process.exit(0))
  .catch((err) => {
    console.error("TEST_FAILED:", err);
    process.exit(1);
  });
