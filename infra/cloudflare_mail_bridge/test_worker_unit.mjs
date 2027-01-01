import assert from "node:assert/strict";
import {
  BridgeValidationError,
  timingSafeEqualSha256,
  validateHostAndPort,
  assertSafeHeaderValue,
  sanitizeImapFolder,
  sanitizeImapQuery,
  sanitizeImapFlags,
  sanitizeSmtpAddress,
  sanitizeImapSection,
  sanitizeUid,
  sanitizeErrorMessage,
  dotStuffAndTerminateSmtp,
  ByteStream,
  parseBodyStructure,
  bytesToBase64,
  base64ToBytes,
  sanitizePresenceOwner,
  sanitizePresenceTtl,
  sanitizeSeqNamespace,
  handlePresenceHeartbeat,
  handlePresenceStatus,
  handlePresenceRelease,
  handleSeqNext,
  sanitizeKvKey,
  handleKvGet,
  handleKvPut,
  KV_MAX_VALUE_BYTES,
  BridgeStateSqlCore,
  resolveStateBackend,
  evaluateLocalPcArbitration,
  MAIL_ACTIONS,
  shouldRouteMailViaEuDo,
} from "./bridge_core.js";

const enc = new TextEncoder();
const dec = new TextDecoder();

let passed = 0;
let failed = 0;

async function test(name, fn) {
  try {
    await fn();
    passed += 1;
    console.log(`  PASS  ${name}`);
  } catch (err) {
    failed += 1;
    console.error(`  FAIL  ${name}`);
    console.error(`        ${err?.stack || err}`);
  }
}

function makeStream(chunks, delayMs = 0) {
  let idx = 0;
  return new ReadableStream({
    async pull(controller) {
      if (delayMs > 0) {
        await new Promise((r) => setTimeout(r, delayMs));
      }
      if (idx < chunks.length) {
        controller.enqueue(chunks[idx++]);
      } else {
        controller.close();
      }
    },
  });
}

console.log("=== Cloudflare Mail Bridge v2.1.0 — Unit Tests ===");

/* 1. timingSafeEqualSha256 */
await test("timingSafeEqualSha256: uguale / diverso / tipi invalidi / unicode", async () => {
  assert.equal(await timingSafeEqualSha256("super-secret-token-1234", "super-secret-token-1234"), true);
  assert.equal(await timingSafeEqualSha256("super-secret-token-1234", "super-secret-token-1235"), false);
  assert.equal(await timingSafeEqualSha256("short", "much-longer-secret"), false);
  assert.equal(await timingSafeEqualSha256("chiave-è-à-ù", "chiave-è-à-ù"), true);
  assert.equal(await timingSafeEqualSha256("", ""), true);
  assert.equal(await timingSafeEqualSha256(null, "abc"), false);
  assert.equal(await timingSafeEqualSha256("abc", undefined), false);
});

/* 2. Anti-SSRF validateHostAndPort */
await test("validateHostAndPort: porte valide IMAP/SMTP e blocco porte illegali", () => {
  assert.deepEqual(validateHostAndPort("mail.esempio.it", 993, "imap"), {
    host: "mail.esempio.it",
    port: 993,
  });
  assert.deepEqual(validateHostAndPort("IMAP.ESEMPIO.IT", 143, "imap"), {
    host: "imap.esempio.it",
    port: 143,
  });
  assert.deepEqual(validateHostAndPort("smtp.esempio.it", 465, "smtp"), {
    host: "smtp.esempio.it",
    port: 465,
  });
  assert.deepEqual(validateHostAndPort("smtp.esempio.it", 587, "smtp"), {
    host: "smtp.esempio.it",
    port: 587,
  });

  for (const [proto, badPort] of [
    ["imap", 22],
    ["imap", 25],
    ["imap", 80],
    ["imap", 443],
    ["imap", 465],
    ["imap", 8080],
    ["smtp", 993],
    ["smtp", 25],
    ["smtp", 2525],
    ["smtp", 0],
    ["smtp", "abc"],
    ["ftp", 21],
  ]) {
    assert.throws(
      () => validateHostAndPort("mail.esempio.it", badPort, proto),
      BridgeValidationError
    );
  }
});

await test("validateHostAndPort: blocco IP letterali (privati/pubblici/IPv6) e host locali", () => {
  const blockedHosts = [
    "127.0.0.1",
    "10.0.0.1",
    "172.16.0.5",
    "192.168.1.1",
    "169.254.169.254",
    "1.1.1.1",
    "8.8.8.8",
    "2130706433",
    "0x7f000001",
    "::1",
    "[::1]",
    "fe80::1",
    "2001:4860:4860::8888",
    "localhost",
    "sub.localhost",
    "printer.local",
    "metadata.google.internal",
    "intranet",
    "",
    "mail.esempio.it\r\n",
    "mail.esempio.it ",
    "mail\0.esempio.it",
  ];
  for (const h of blockedHosts) {
    assert.throws(
      () => validateHostAndPort(h, 993, "imap"),
      BridgeValidationError,
      `Host '${h}' doveva essere bloccato`
    );
  }
});

await test("validateHostAndPort: ALLOWED_HOSTS exact & wildcard case-insensitive", () => {
  const envCsv = "mail.andreasergon.com, *.aruba.it , *.pec.it";
  assert.equal(validateHostAndPort("MAIL.ANDREASERGON.COM", 993, "imap", envCsv).host, "mail.andreasergon.com");
  assert.equal(validateHostAndPort("imaps.pec.aruba.it", 993, "imap", envCsv).host, "imaps.pec.aruba.it");
  assert.equal(validateHostAndPort("smtps.aruba.it", 465, "smtp", envCsv).host, "smtps.aruba.it");
  assert.equal(validateHostAndPort("mbox.cert.pec.it", 993, "imap", envCsv).host, "mbox.cert.pec.it");

  for (const denied of [
    "aruba.it", // wildcard *.aruba.it richiede almeno un sottodominio
    "evil-aruba.it",
    "mail.andreasergon.com.evil.org",
    "imap.gmail.com",
  ]) {
    assert.throws(
      () => validateHostAndPort(denied, 993, "imap", envCsv),
      (err) => err instanceof BridgeValidationError && err.statusCode === 403,
      `Host '${denied}' doveva essere rifiutato da ALLOWED_HOSTS`
    );
  }
});

/* 3. Anti-Command Injection */
await test("Anti-injection: header/folder/query/flags/section/smtp-address/uid", () => {
  assert.equal(assertSafeHeaderValue("valore pulito", "test"), "valore pulito");
  assert.throws(() => assertSafeHeaderValue("a\rb", "test"), BridgeValidationError);
  assert.throws(() => assertSafeHeaderValue("a\nb", "test"), BridgeValidationError);
  assert.throws(() => assertSafeHeaderValue("a\0b", "test"), BridgeValidationError);

  assert.equal(sanitizeImapFolder("INBOX.Sent Items"), "INBOX.Sent Items");
  assert.throws(() => sanitizeImapFolder("INBOX\r\nLOGOUT"), BridgeValidationError);
  assert.throws(() => sanitizeImapFolder("   "), BridgeValidationError);

  assert.equal(sanitizeImapQuery('SUBJECT "Fattura caffè"'), 'SUBJECT "Fattura caffè"');
  assert.throws(() => sanitizeImapQuery("ALL\r\nA999 LOGOUT"), BridgeValidationError);

  assert.deepEqual(sanitizeImapFlags("\\Seen \\Draft $Forwarded"), ["\\Seen", "\\Draft", "$Forwarded"]);
  assert.deepEqual(sanitizeImapFlags(["\\Flagged", "\\Answered"]), ["\\Flagged", "\\Answered"]);
  assert.deepEqual(sanitizeImapFlags(""), []);
  for (const badFlag of ["\\Seen)\r\nLOGOUT", "(bad)", '"quoted"', "*", "bad/flag", "\\123"]) {
    assert.throws(() => sanitizeImapFlags(badFlag), BridgeValidationError);
  }

  for (const okSec of ["1", "2", "1.1", "1.2.3", "1.MIME", "1.2.HEADER", "2.1.TEXT"]) {
    assert.equal(sanitizeImapSection(okSec), okSec);
  }
  for (const badSec of ["../1", "1..2", "1.2]", "1.2\r\n", "HEADER", "1.BODY", "1.2.mime", ""]) {
    assert.throws(() => sanitizeImapSection(badSec), BridgeValidationError);
  }

  assert.equal(sanitizeSmtpAddress("info@esempio.it"), "info@esempio.it");
  assert.equal(sanitizeSmtpAddress("fatture+2026@pec.azienda.it"), "fatture+2026@pec.azienda.it");
  for (const badAddr of [
    "user@esempio.it>\r\nRCPT TO:<evil@attacker.it",
    "<user@esempio.it>",
    "user name@esempio.it",
    "not-an-email",
    "user@localhost",
    "user@esempio.it\0",
  ]) {
    assert.throws(() => sanitizeSmtpAddress(badAddr), BridgeValidationError);
  }

  assert.equal(sanitizeUid(42), 42);
  assert.equal(sanitizeUid("105"), 105);
  for (const badUid of [0, -5, 1.5, "1:*", "12\r\nLOGOUT", "abc", null]) {
    assert.throws(() => sanitizeUid(badUid), BridgeValidationError);
  }
});

await test("sanitizeErrorMessage: redige segreti, AUTH/LOGIN e tronca banner lunghi", () => {
  const err = new Error("Fallito LOGIN utente@x.it SuperPass99\r\nAUTH PLAIN dXNlcjpwYXNz");
  const clean = sanitizeErrorMessage(err, ["SuperPass99"]);
  assert.equal(clean.includes("SuperPass99"), false);
  assert.equal(clean.includes("dXNlcjpwYXNz"), false);
  assert.equal(clean.includes("\r"), false);
  assert.equal(clean.includes("\n"), false);

  const huge = sanitizeErrorMessage("X".repeat(500));
  assert.equal(huge.length, 300);
  assert.equal(huge.endsWith("..."), true);
});

/* 4. dotStuffAndTerminateSmtp */
await test("dotStuffAndTerminateSmtp: CRLF, bare LF, leading dot, terminazione esatta", () => {
  // 1. Già terminato da CRLF, senza punti a inizio riga
  assert.equal(
    dec.decode(dotStuffAndTerminateSmtp(enc.encode("Subject: Test\r\n\r\nCiao mondo.\r\n"))),
    "Subject: Test\r\n\r\nCiao mondo.\r\n.\r\n"
  );

  // 2. Senza CRLF finale
  assert.equal(
    dec.decode(dotStuffAndTerminateSmtp(enc.encode("Ciao"))),
    "Ciao\r\n.\r\n"
  );

  // 3. Punto al byte 0 + punto dopo \r\n + punto singolo riga
  assert.equal(
    dec.decode(dotStuffAndTerminateSmtp(enc.encode(".inizio\r\n.seconda\r\n.\r\nok\r\n"))),
    "..inizio\r\n..seconda\r\n..\r\nok\r\n.\r\n"
  );

  // 4. Bare LF con punto (\n.) e fine con bare \n
  assert.equal(
    dec.decode(dotStuffAndTerminateSmtp(enc.encode("riga1\n.riga2\n.riga3\n"))),
    "riga1\n..riga2\n..riga3\n\r\n.\r\n"
  );

  // 5. Payload grande (~256 KB) su Uint8Array singolo
  const big = enc.encode("Line data with.mid.dot\r\n.stuffed\r\n".repeat(7500));
  const out = dotStuffAndTerminateSmtp(big);
  assert.equal(out instanceof Uint8Array, true);
  assert.equal(out.length, big.length + 7500 + 3);
  assert.equal(dec.decode(out.subarray(out.length - 5)), "\r\n.\r\n");
});

/* 5. ByteStream O(N) */
await test("ByteStream: assemblaggio multi-chunk, confine CR|LF e readExact misto", async () => {
  const chunks = [
    enc.encode("* OK Wel"),
    enc.encode("come\r"),
    enc.encode("\n* 1 FETCH (BODY[] {10}\r\n0123"),
    enc.encode("456789)\r\nA0001 OK Done\r\n"),
  ];
  const bs = new ByteStream(makeStream(chunks), 2000);
  assert.equal(await bs.readLineText(), "* OK Welcome");
  assert.equal(await bs.readLineText(), "* 1 FETCH (BODY[] {10}");
  const lit = await bs.readExact(10);
  assert.equal(dec.decode(lit), "0123456789");
  assert.equal(await bs.readLineText(), ")");
  assert.equal(await bs.readLineText(), "A0001 OK Done");
  await bs.cancel();
});

await test("ByteStream: timeout pulito con cancel del reader", async () => {
  const hanging = new ReadableStream({
    pull() {
      return new Promise(() => {}); // never resolves
    },
  });
  const bs = new ByteStream(hanging, 50);
  await assert.rejects(() => bs.readLineText(), /Timeout \(50ms\)/);
  await bs.cancel();
});

/* 6. parseBodyStructure */
await test("parseBodyStructure: text/plain singolo", () => {
  const raw = '("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "QUOTED-PRINTABLE" 1234 45 NIL NIL NIL NIL)';
  const res = parseBodyStructure(raw);
  assert.equal(res.has_attachments, false);
  assert.equal(res.total_attachment_bytes, 0);
  assert.deepEqual(res.parts, [
    {
      part_id: "1",
      mime_type: "text/plain",
      subtype: "plain",
      filename: null,
      disposition: null,
      encoding: "quoted-printable",
      charset: "UTF-8",
      size: 1234,
      is_attachment: false,
    },
  ]);
});

await test("parseBodyStructure: multipart/alternative", () => {
  const raw =
    '(("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "7BIT" 120 5 NIL NIL NIL)("TEXT" "HTML" ("CHARSET" "UTF-8") NIL NIL "QUOTED-PRINTABLE" 850 18 NIL NIL NIL) "ALTERNATIVE" ("BOUNDARY" "b1") NIL NIL)';
  const res = parseBodyStructure(raw);
  assert.equal(res.parts.length, 2);
  assert.equal(res.parts[0].part_id, "1");
  assert.equal(res.parts[0].mime_type, "text/plain");
  assert.equal(res.parts[1].part_id, "2");
  assert.equal(res.parts[1].mime_type, "text/html");
  assert.equal(res.has_attachments, false);
});

await test("parseBodyStructure: multipart/mixed con nested alternative + PDF + inline PNG", () => {
  const raw =
    '* 5 FETCH (UID 42 FLAGS (\\Seen) RFC822.SIZE 60000 BODYSTRUCTURE ((("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "7BIT" 100 4 NIL NIL NIL)("TEXT" "HTML" ("CHARSET" "UTF-8") NIL NIL "7BIT" 400 10 NIL NIL NIL) "ALTERNATIVE" ("BOUNDARY" "alt") NIL NIL)("APPLICATION" "PDF" ("NAME" "Fattura_2026_01.pdf") NIL NIL "BASE64" 52400 NIL ("ATTACHMENT" ("FILENAME" "Fattura_2026_01.pdf")) NIL)("IMAGE" "PNG" ("NAME" "logo.png") "<cid1>" NIL "BASE64" 4200 NIL ("INLINE" ("FILENAME" "logo.png")) NIL) "MIXED" ("BOUNDARY" "mix") NIL NIL))';
  const res = parseBodyStructure(raw);
  assert.equal(res.parts.length, 4);
  assert.equal(res.parts[0].part_id, "1.1");
  assert.equal(res.parts[1].part_id, "1.2");
  assert.equal(res.parts[2].part_id, "2");
  assert.equal(res.parts[2].mime_type, "application/pdf");
  assert.equal(res.parts[2].filename, "Fattura_2026_01.pdf");
  assert.equal(res.parts[2].is_attachment, true);
  assert.equal(res.parts[3].part_id, "3");
  assert.equal(res.parts[3].disposition, "inline");
  assert.equal(res.parts[3].is_attachment, false);
  assert.equal(res.has_attachments, true);
  assert.equal(res.total_attachment_bytes, 52400);
});

await test("parseBodyStructure: PEC con daticert.xml + postacert.eml (MESSAGE/RFC822) + smime.p7s", () => {
  const raw =
    '((("TEXT" "PLAIN" ("CHARSET" "ISO-8859-1") NIL NIL "7BIT" 320 12 NIL NIL NIL)("APPLICATION" "XML" ("NAME" "daticert.xml") NIL NIL "BASE64" 1842 NIL ("ATTACHMENT" ("FILENAME" "daticert.xml")) NIL)("MESSAGE" "RFC822" ("NAME" "postacert.eml") NIL NIL "7BIT" 45210 ("Mon, 23 Nov 2026 10:00:00 +0100" "Invio Fattura" (("Mittente" NIL "mittente" "pec.it")) NIL NIL NIL NIL NIL NIL "<id@pec.it>") (("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "7BIT" 100 3)("APPLICATION" "PDF" ("NAME" "doc.pdf") NIL NIL "BASE64" 20000 NIL ("ATTACHMENT" ("FILENAME" "doc.pdf"))) "MIXED") 520 NIL ("ATTACHMENT" ("FILENAME" "postacert.eml")) NIL) "MIXED" ("BOUNDARY" "m1"))("APPLICATION" "PKCS7-SIGNATURE" ("NAME" "smime.p7s") NIL NIL "BASE64" 3100 NIL ("ATTACHMENT" ("FILENAME" "smime.p7s")) NIL) "SIGNED" ("BOUNDARY" "s1"))';
  const res = parseBodyStructure(raw);
  assert.equal(res.parts.length, 4);
  assert.deepEqual(
    res.parts.map((p) => [p.part_id, p.mime_type, p.filename, p.is_attachment, p.size]),
    [
      ["1.1", "text/plain", null, false, 320],
      ["1.2", "application/xml", "daticert.xml", true, 1842],
      ["1.3", "message/rfc822", "postacert.eml", true, 45210],
      ["2", "application/pkcs7-signature", "smime.p7s", true, 3100],
    ]
  );
  assert.equal(res.has_attachments, true);
  assert.equal(res.total_attachment_bytes, 1842 + 45210 + 3100);
});

await test("parseBodyStructure: RFC 2231 FILENAME* e literal IMAP {N}", () => {
  const raw =
    '("APPLICATION" "PDF" NIL NIL NIL "BASE64" 9999 NIL ("ATTACHMENT" ("FILENAME*" "UTF-8\'\'Fattura%20Citt%C3%A0.pdf")) NIL)';
  const res = parseBodyStructure(raw);
  assert.equal(res.parts[0].filename, "Fattura Città.pdf");
  assert.equal(res.parts[0].is_attachment, true);

  const withLit =
    '("APPLICATION" "XML" ("NAME" {12}\r\ndaticert.xml) NIL NIL "BASE64" 500 NIL NIL NIL)';
  const resLit = parseBodyStructure(withLit);
  assert.equal(resLit.parts[0].filename, "daticert.xml");
  assert.equal(resLit.parts[0].is_attachment, true);
});

await test("bytesToBase64 / base64ToBytes roundtrip binario", () => {
  const raw = new Uint8Array(4099);
  for (let i = 0; i < raw.length; i++) raw[i] = i & 0xff;
  const rt = base64ToBytes(bytesToBase64(raw));
  assert.deepEqual(rt, raw);
});

/* 7. Presence Lease & Atomic Sequence (KV BRIDGE_STATE_KV) */
function createMockKv() {
  const store = new Map();
  return {
    store,
    lastOptions: new Map(),
    async put(key, value, opts) {
      if (opts && opts.expirationTtl !== undefined) {
        assert.equal(typeof opts.expirationTtl, "number");
        assert.ok(
          opts.expirationTtl >= 60,
          `Cloudflare KV richiede expirationTtl >= 60, ricevuto ${opts.expirationTtl}`
        );
        this.lastOptions.set(key, opts);
      }
      store.set(key, String(value));
    },
    async get(key, type) {
      if (!store.has(key)) return null;
      const raw = store.get(key);
      if (type === "json") return JSON.parse(raw);
      return raw;
    },
    async delete(key) {
      store.delete(key);
    },
  };
}

await test("Presence KV: degradazione graziosa senza binding BRIDGE_STATE_KV", async () => {
  const envNoKv = {};
  const hb = await handlePresenceHeartbeat({ ttl_sec: 180 }, envNoKv, 1_700_000_000_000);
  assert.equal(hb.ok, true);
  assert.equal(hb.kv_configured, false);
  assert.equal(hb.skipped, true);
  assert.equal(hb.reason, "kv_not_configured");

  const st = await handlePresenceStatus({}, envNoKv, 1_700_000_000_000);
  assert.equal(st.ok, true);
  assert.equal(st.kv_configured, false);
  assert.equal(st.active, false);
  assert.equal(st.local_pc_active, false);

  const rel = await handlePresenceRelease({}, envNoKv);
  assert.equal(rel.ok, true);
  assert.equal(rel.kv_configured, false);
  assert.equal(rel.released, false);

  const sq = await handleSeqNext({ namespace: "preventivi_2026" }, envNoKv);
  assert.equal(sq.ok, true);
  assert.equal(sq.kv_configured, false);
  assert.equal(sq.value, null);
});

await test("Presence KV: heartbeat TTL clamp [60..900], status attivo/scaduto e release", async () => {
  const kv = createMockKv();
  const env = { BRIDGE_STATE_KV: kv };
  const t0 = 1_700_000_000_000;

  // Clamp inferiore (< 60 -> 60), chiave unica con expirationTtl 7 giorni
  const hbMin = await handlePresenceHeartbeat({ ttl_sec: 5, meta: { host: "PC-UFFICIO", mode: "sidecar" } }, env, t0);
  assert.equal(hbMin.ok, true);
  assert.equal(hbMin.kv_configured, true);
  assert.equal(hbMin.local_pc_active, true);
  assert.equal(hbMin.ttl_sec, 60);
  assert.equal(kv.lastOptions.get("presence:local_pc").expirationTtl, 7 * 24 * 3600);
  assert.equal(kv.store.size, 1);
  assert.equal(hbMin.meta.host, "PC-UFFICIO");

  // Clamp superiore (> 900 -> 900)
  const hbMax = await handlePresenceHeartbeat({ ttl_sec: 9999 }, env, t0);
  assert.equal(hbMax.ttl_sec, 900);
  assert.equal(kv.lastOptions.get("presence:local_pc").expirationTtl, 7 * 24 * 3600);

  // Heartbeat standard 180s
  const hb = await handlePresenceHeartbeat({ ttl_sec: 180 }, env, t0);
  assert.equal(hb.ttl_sec, 180);

  // Status attivo a t0 + 100s
  const stActive = await handlePresenceStatus({}, env, t0 + 100_000);
  assert.equal(stActive.ok, true);
  assert.equal(stActive.kv_configured, true);
  assert.equal(stActive.active, true);
  assert.equal(stActive.local_pc_active, true);

  // Status scaduto a t0 + 181s (anche se KV non avesse ancora purgato la chiave)
  const stExpired = await handlePresenceStatus({}, env, t0 + 181_000);
  assert.equal(stExpired.ok, true);
  assert.equal(stExpired.kv_configured, true);
  assert.equal(stExpired.active, false);
  assert.equal(stExpired.local_pc_active, false);

  // Release immediato + persistenza cursore condiviso last_meta
  const rel = await handlePresenceRelease(
    {
      owner: "local_pc",
      meta: {
        email_account: "netsons_andrea",
        email_folder: "INBOX",
        email_uidvalidity: "1393154630",
        email_last_uid: 21893,
      },
    },
    env,
    t0 + 5_000
  );
  assert.equal(rel.ok, true);
  assert.equal(rel.released, true);
  const stAfterRel = await handlePresenceStatus({}, env, t0 + 10_000);
  assert.equal(stAfterRel.active, false);
  assert.equal(stAfterRel.local_pc_active, false);
  assert.equal(stAfterRel.last_meta.email_last_uid, 21893);
  assert.equal(stAfterRel.last_meta.email_uidvalidity, "1393154630");
});

await test("Presence KV: persistenza cursor meta su heartbeat e dopo scadenza TTL", async () => {
  const kv = createMockKv();
  const env = { BRIDGE_STATE_KV: kv };
  const t0 = 1_700_000_000_000;

  await handlePresenceHeartbeat(
    {
      ttl_sec: 180,
      meta: {
        email_account: "netsons_andrea",
        email_folder: "INBOX",
        email_uidvalidity: "1393154630",
        email_last_uid: 21892,
      },
    },
    env,
    t0
  );

  assert.equal(kv.store.size, 1);
  assert.ok(kv.store.has("presence:local_pc"));
  assert.ok(!kv.store.has("presence_meta:local_pc"));
  const stExpired = await handlePresenceStatus({}, env, t0 + 200_000);
  assert.equal(stExpired.active, false);
  assert.equal(stExpired.local_pc_active, false);
  assert.equal(stExpired.last_meta.email_account, "netsons_andrea");
  assert.equal(stExpired.last_meta.email_last_uid, 21892);
  assert.ok(stExpired.last_meta_updated_at);
});

await test("Presence KV & seq_next: validazione input e incremento con min_floor", async () => {
  const kv = createMockKv();
  const env = { BRIDGE_STATE_KV: kv };

  assert.equal(sanitizePresenceOwner(undefined), "local_pc");
  assert.equal(sanitizePresenceOwner("PC_Test-1"), "pc_test-1");
  assert.throws(() => sanitizePresenceOwner("bad owner!"), BridgeValidationError);
  assert.equal(sanitizePresenceTtl(15), 60);
  assert.equal(sanitizePresenceTtl(1200), 900);
  assert.throws(() => sanitizePresenceTtl("abc"), BridgeValidationError);
  assert.throws(() => sanitizeSeqNamespace(""), BridgeValidationError);
  assert.throws(() => sanitizeSeqNamespace("bad/ns"), BridgeValidationError);

  const s1 = await handleSeqNext({ namespace: "preventivi_2026" }, env);
  assert.equal(s1.value, 1);
  const s2 = await handleSeqNext({ namespace: "preventivi_2026" }, env);
  assert.equal(s2.value, 2);
  // min_floor più alto del contatore corrente -> salta a min_floor + 1
  const s3 = await handleSeqNext({ namespace: "preventivi_2026", min_floor: 15 }, env);
  assert.equal(s3.value, 16);
  const s4 = await handleSeqNext({ namespace: "preventivi_2026", min_floor: 3 }, env);
  assert.equal(s4.value, 17);
});

await test("KV state (kv_put / kv_get): round-trip, validazione chiavi, cap 24KB e fallback senza KV", async () => {
  const kv = createMockKv();
  const env = { BRIDGE_STATE_KV: kv };
  const t0 = 1_700_000_100_000;

  assert.equal(sanitizeKvKey("TG_Session_Context-1"), "tg_session_context-1");
  assert.throws(() => sanitizeKvKey(""), BridgeValidationError);
  assert.throws(() => sanitizeKvKey("bad/key!"), BridgeValidationError);
  assert.throws(() => sanitizeKvKey("a".repeat(65)), BridgeValidationError);

  // Chiave assente -> found: false
  const missing = await handleKvGet({ key: "tg_session_context" }, env);
  assert.equal(missing.ok, true);
  assert.equal(missing.kv_configured, true);
  assert.equal(missing.found, false);
  assert.equal(missing.value, null);

  // Round-trip put -> get
  const payload = {
    messages: [{ dir: "in", text: "Ciao", file_id: "AgAC123" }],
    recent_media: [{ type: "document", file_id: "BQAC456", filename: "Referto.pdf" }],
  };
  const putRes = await handleKvPut({ key: "tg_session_context", value: payload, ttl_sec: 172800 }, env, t0);
  assert.equal(putRes.ok, true);
  assert.equal(putRes.kv_configured, true);
  assert.equal(putRes.key, "tg_session_context");
  assert.equal(putRes.ttl_sec, 172800);
  assert.ok(putRes.bytes > 0 && putRes.bytes <= KV_MAX_VALUE_BYTES);
  assert.ok(kv.store.has("state:tg_session_context"));

  const getRes = await handleKvGet({ key: "tg_session_context" }, env);
  assert.equal(getRes.ok, true);
  assert.equal(getRes.found, true);
  assert.deepEqual(getRes.value, payload);
  assert.equal(getRes.updated_at, new Date(t0).toISOString());

  // Payload > 24KB rifiutato con 400
  await assert.rejects(
    () => handleKvPut({ key: "tg_big", value: { blob: "x".repeat(KV_MAX_VALUE_BYTES + 100) } }, env, t0),
    (err) => err instanceof BridgeValidationError && err.statusCode === 400
  );

  // Fallback senza BRIDGE_STATE_KV
  const noKvGet = await handleKvGet({ key: "tg_session_context" }, {});
  assert.equal(noKvGet.ok, true);
  assert.equal(noKvGet.kv_configured, false);
  assert.equal(noKvGet.found, false);
  const noKvPut = await handleKvPut({ key: "tg_session_context", value: { a: 1 } }, {});
  assert.equal(noKvPut.ok, true);
  assert.equal(noKvPut.kv_configured, false);
  assert.equal(noKvPut.skipped, true);
});

/* 8. Durable Object SQLite (BridgeStateSqlCore) + Migrazione one-shot da KV + Tombstone */
function createMockDoSql() {
  const rows = new Map();
  return {
    rows,
    exec(sql, ...params) {
      const q = sql.replace(/\s+/g, " ").trim().toUpperCase();
      if (q.startsWith("CREATE TABLE")) {
        return { toArray: () => [] };
      }
      if (q.startsWith("SELECT V, EXPIRES_AT_MS, IS_TOMBSTONE FROM KV_STORE WHERE K = ?")) {
        const k = String(params[0]);
        const r = rows.get(k);
        return { toArray: () => (r ? [{ ...r }] : []) };
      }
      if (q.startsWith("SELECT V, IS_TOMBSTONE FROM KV_STORE WHERE K = ?")) {
        const k = String(params[0]);
        const r = rows.get(k);
        return { toArray: () => (r ? [{ v: r.v, is_tombstone: r.is_tombstone }] : []) };
      }
      if (q.startsWith("INSERT OR REPLACE INTO KV_STORE (K, V, EXPIRES_AT_MS, IS_TOMBSTONE) VALUES (?, ?, ?, 0)")) {
        const [k, v, exp] = params;
        rows.set(String(k), { k: String(k), v: v === null ? null : String(v), expires_at_ms: exp ?? null, is_tombstone: 0 });
        return { toArray: () => [] };
      }
      if (q.startsWith("INSERT OR REPLACE INTO KV_STORE (K, V, EXPIRES_AT_MS, IS_TOMBSTONE) VALUES (?, NULL, NULL, 1)")) {
        const [k] = params;
        rows.set(String(k), { k: String(k), v: null, expires_at_ms: null, is_tombstone: 1 });
        return { toArray: () => [] };
      }
      if (q.startsWith("INSERT OR REPLACE INTO KV_STORE (K, V, EXPIRES_AT_MS, IS_TOMBSTONE) VALUES (?, ?, NULL, 0)")) {
        const [k, v] = params;
        rows.set(String(k), { k: String(k), v: v === null ? null : String(v), expires_at_ms: null, is_tombstone: 0 });
        return { toArray: () => [] };
      }
      if (q.startsWith("UPDATE KV_STORE SET V = NULL, EXPIRES_AT_MS = NULL, IS_TOMBSTONE = 1 WHERE K = ?")) {
        const k = String(params[0]);
        const r = rows.get(k);
        if (r) {
          rows.set(k, { k, v: null, expires_at_ms: null, is_tombstone: 1 });
        }
        return { toArray: () => [] };
      }
      if (q.startsWith("DELETE FROM KV_STORE WHERE K = ?")) {
        rows.delete(String(params[0]));
        return { toArray: () => [] };
      }
      if (q.startsWith("DELETE FROM KV_STORE WHERE IS_TOMBSTONE = 0 AND EXPIRES_AT_MS IS NOT NULL AND EXPIRES_AT_MS <= ?")) {
        const now = Number(params[0]);
        for (const [k, r] of rows.entries()) {
          if (r.is_tombstone === 0 && r.expires_at_ms !== null && Number(r.expires_at_ms) <= now) {
            rows.delete(k);
          }
        }
        return { toArray: () => [] };
      }
      throw new Error(`Query SQL mock non gestita: ${q}`);
    },
  };
}

function createMockDoBinding(sql) {
  const core = new BridgeStateSqlCore(sql);
  return {
    core,
    idFromName(name) {
      return `id:${name}`;
    },
    get() {
      return {
        async fetch(url, init) {
          return core.handleFetch(new Request(url, init));
        },
      };
    },
  };
}

function createCountingMockKv(initial = {}) {
  const base = createMockKv();
  for (const [k, v] of Object.entries(initial)) {
    base.store.set(k, String(v));
  }
  const counts = { get: 0, put: 0, delete: 0 };
  return {
    store: base.store,
    counts,
    async get(key, type) {
      counts.get += 1;
      return base.get(key, type);
    },
    async put(key, value, opts) {
      counts.put += 1;
      return base.put(key, value, opts);
    },
    async delete(key) {
      counts.delete += 1;
      return base.delete(key);
    },
  };
}

await test("resolveStateBackend: priorita DO -> KV -> none", () => {
  assert.deepEqual(resolveStateBackend({}), { configured: false, backend: "none" });
  assert.deepEqual(resolveStateBackend({ BRIDGE_STATE_KV: createMockKv() }), {
    configured: true,
    backend: "kv",
  });
  assert.deepEqual(
    resolveStateBackend({
      BRIDGE_STATE_DO: createMockDoBinding(createMockDoSql()),
      BRIDGE_STATE_KV: createMockKv(),
    }),
    { configured: true, backend: "durable_object" }
  );
});

await test("DO SQLite: presence heartbeat/status/release con 0 chiamate KV", async () => {
  const sql = createMockDoSql();
  const doBinding = createMockDoBinding(sql);
  const legacyKv = createCountingMockKv();
  const env = { BRIDGE_STATE_DO: doBinding, BRIDGE_STATE_KV: legacyKv };
  const t0 = 1_700_000_000_000;

  const hb = await handlePresenceHeartbeat(
    { owner: "local_pc", ttl_sec: 180, meta: { host: "PC-TEST" } },
    env,
    t0
  );
  assert.equal(hb.ok, true);
  assert.equal(hb.kv_configured, true);
  assert.equal(hb.storage_backend, "durable_object");
  assert.equal(hb.local_pc_active, true);

  const st = await handlePresenceStatus({ owner: "local_pc" }, env, t0 + 10_000);
  assert.equal(st.ok, true);
  assert.equal(st.kv_configured, true);
  assert.equal(st.storage_backend, "durable_object");
  assert.equal(st.active, true);
  assert.equal(st.local_pc_active, true);
  assert.equal(st.meta.host, "PC-TEST");

  const rel = await handlePresenceRelease({ owner: "local_pc" }, env, t0 + 20_000);
  assert.equal(rel.ok, true);
  assert.equal(rel.released, true);

  const stAfter = await handlePresenceStatus({ owner: "local_pc" }, env, t0 + 25_000);
  assert.equal(stAfter.active, false);
  assert.equal(stAfter.local_pc_active, false);
  assert.deepEqual(legacyKv.counts, { get: 0, put: 0, delete: 0 });
});

await test("DO SQLite: kv_put / kv_get con scadenza TTL", async () => {
  const sql = createMockDoSql();
  const env = { BRIDGE_STATE_DO: createMockDoBinding(sql) };
  const t0 = 1_700_000_000_000;

  const p = await handleKvPut({ key: "mute_state", value: { muted: true }, ttl_sec: 120 }, env, t0);
  assert.equal(p.ok, true);
  assert.equal(p.storage_backend, "durable_object");

  const g1 = await handleKvGet({ key: "mute_state" }, env, t0 + 60_000);
  assert.equal(g1.found, true);
  assert.deepEqual(g1.value, { muted: true });

  const g2 = await handleKvGet({ key: "mute_state" }, env, t0 + 121_000);
  assert.equal(g2.found, false);
  assert.equal(g2.value, null);
});

await test("DO SQLite: seq_next con migrazione one-shot da KV (1 lettura, 0 scritture KV)", async () => {
  const sql = createMockDoSql();
  const legacyKv = createCountingMockKv({ "seq:preventivi_2026": "12" });
  const env = { BRIDGE_STATE_DO: createMockDoBinding(sql), BRIDGE_STATE_KV: legacyKv };

  const s1 = await handleSeqNext({ namespace: "preventivi_2026" }, env);
  assert.equal(s1.ok, true);
  assert.equal(s1.storage_backend, "durable_object");
  assert.equal(s1.value, 13);

  const s2 = await handleSeqNext({ namespace: "preventivi_2026" }, env);
  assert.equal(s2.value, 14);

  const s3 = await handleSeqNext({ namespace: "preventivi_2026", min_floor: 20 }, env);
  assert.equal(s3.value, 21);

  assert.equal(legacyKv.counts.get, 1);
  assert.equal(legacyKv.counts.put, 0);
  assert.equal(legacyKv.counts.delete, 0);
});

await test("DO SQLite: anti-KV-miss-storm (tombstone su chiave assente)", async () => {
  const sql = createMockDoSql();
  const legacyKv = createCountingMockKv();
  const env = { BRIDGE_STATE_DO: createMockDoBinding(sql), BRIDGE_STATE_KV: legacyKv };

  for (let i = 0; i < 5; i++) {
    const r = await handleKvGet({ key: "mute_state" }, env);
    assert.equal(r.ok, true);
    assert.equal(r.found, false);
    assert.equal(r.value, null);
  }
  assert.equal(legacyKv.counts.get, 1);
  assert.equal(legacyKv.counts.put, 0);
  assert.equal(legacyKv.counts.delete, 0);
});

await test("DO SQLite: migrazione one-shot state:tg_session_context da KV", async () => {
  const sql = createMockDoSql();
  const payload = { messages: [{ text: "Ciao Elisa" }] };
  const legacyKv = createCountingMockKv({
    "state:tg_session_context": JSON.stringify({ updated_at: "2026-12-21T10:00:00.000Z", value: payload }),
  });
  const env = { BRIDGE_STATE_DO: createMockDoBinding(sql), BRIDGE_STATE_KV: legacyKv };

  const g1 = await handleKvGet({ key: "tg_session_context" }, env);
  assert.equal(g1.found, true);
  assert.deepEqual(g1.value, payload);
  assert.equal(legacyKv.counts.get, 1);

  const g2 = await handleKvGet({ key: "tg_session_context" }, env);
  assert.equal(g2.found, true);
  assert.deepEqual(g2.value, payload);
  assert.equal(legacyKv.counts.get, 1);
  assert.equal(legacyKv.counts.put, 0);
});

await test("DO SQLite: release senza meta scrive tombstone e blocca rilettura KV", async () => {
  const sql = createMockDoSql();
  const t0 = 1_700_000_000_000;
  const legacyKv = createCountingMockKv({
    "presence:local_pc": JSON.stringify({
      owner: "local_pc",
      updated_at: new Date(t0).toISOString(),
      expires_at: new Date(t0 + 600_000).toISOString(),
      ttl_sec: 600,
      released: false,
      meta: {},
    }),
  });
  const env = { BRIDGE_STATE_DO: createMockDoBinding(sql), BRIDGE_STATE_KV: legacyKv };

  await handlePresenceRelease({ owner: "local_pc" }, env, t0 + 1_000);
  const st = await handlePresenceStatus({ owner: "local_pc" }, env, t0 + 2_000);
  assert.equal(st.active, false);
  assert.equal(st.local_pc_active, false);
  assert.equal(legacyKv.counts.get, 0);
  assert.equal(legacyKv.counts.delete, 0);
});

await test("Multi-PC v2.5: acquire, renew, active steals from idle/locked, hysteresis & anti-flapping", async () => {
  const sql = createMockDoSql();
  const env = { BRIDGE_STATE_DO: createMockDoBinding(sql) };
  const t0 = 1_700_000_000_000;

  // 1. Vacant acquire -> PC-A becomes Leader (fence 1)
  const rA1 = await handlePresenceHeartbeat(
    {
      owner: "local_pc",
      ttl_sec: 600,
      device_id: "pc_a_001",
      host: "PC-A",
      idle_sec: 2,
      session_locked: false,
      last_active_ms: t0 - 2_000,
      meta: { host: "PC-A", email_last_uid: 100 },
    },
    env,
    t0
  );
  assert.equal(rA1.ok, true);
  assert.equal(rA1.protocol_version, 2);
  assert.equal(rA1.is_leader, true);
  assert.equal(rA1.leader_device_id, "pc_a_001");
  assert.equal(rA1.fencing_token, 1);
  assert.equal(rA1.handoff_reason, "acquired_vacant");

  // 2. Same device renew keeps fence 1
  const rA2 = await handlePresenceHeartbeat(
    {
      owner: "local_pc",
      ttl_sec: 600,
      device_id: "pc_a_001",
      host: "PC-A",
      idle_sec: 1,
      session_locked: false,
      last_active_ms: t0 + 4_000,
      meta: { host: "PC-A", email_last_uid: 105 },
    },
    env,
    t0 + 5_000
  );
  assert.equal(rA2.is_leader, true);
  assert.equal(rA2.fencing_token, 1);
  assert.equal(rA2.handoff_reason, "renewed");

  // 3. Anti-flapping: PC-B slightly newer inside min-hold (20s) -> PC-A retained & meta untouched
  const rB1 = await handlePresenceHeartbeat(
    {
      owner: "local_pc",
      ttl_sec: 600,
      device_id: "pc_b_002",
      host: "PC-B",
      idle_sec: 0,
      session_locked: false,
      last_active_ms: t0 + 10_000,
      meta: { host: "PC-B", email_last_uid: 50 },
    },
    env,
    t0 + 10_000
  );
  assert.equal(rB1.is_leader, false);
  assert.equal(rB1.leader_device_id, "pc_a_001");
  assert.equal(rB1.handoff_reason, "incumbent_retained");
  assert.equal(rB1.meta.email_last_uid, 105);

  // 4. Standby release from PC-B MUST NOT release PC-A's lease
  const relB = await handlePresenceRelease(
    { owner: "local_pc", device_id: "pc_b_002", meta: { host: "PC-B", email_last_uid: 50 } },
    env,
    t0 + 12_000
  );
  assert.equal(relB.released, false);
  assert.equal(relB.skipped_not_leader, true);
  assert.equal(relB.local_pc_active, true);
  assert.equal(relB.leader_device_id, "pc_a_001");

  // 5. After min-hold (>=20s), PC-B with last_active_ms > PC-A + 15s takes over (fence 2)
  const rB2 = await handlePresenceHeartbeat(
    {
      owner: "local_pc",
      ttl_sec: 600,
      device_id: "pc_b_002",
      host: "PC-B",
      idle_sec: 0,
      session_locked: false,
      last_active_ms: t0 + 25_000,
      meta: { host: "PC-B", email_last_uid: 108 },
    },
    env,
    t0 + 25_000
  );
  assert.equal(rB2.is_leader, true);
  assert.equal(rB2.leader_device_id, "pc_b_002");
  assert.equal(rB2.fencing_token, 2);
  assert.equal(rB2.handoff_reason, "challenger_more_recent_activity");

  // 6. Overnight both idle -> incumbent PC-B retained
  const rAIdle = await handlePresenceHeartbeat(
    {
      owner: "local_pc",
      ttl_sec: 600,
      device_id: "pc_a_001",
      host: "PC-A",
      idle_sec: 1200,
      session_locked: false,
      last_active_ms: t0 + 4_000,
    },
    env,
    t0 + 120_000
  );
  assert.equal(rAIdle.is_leader, false);
  assert.equal(rAIdle.leader_device_id, "pc_b_002");
  assert.equal(rAIdle.handoff_reason, "incumbent_retained");

  // 7. PC-A wakes up active while PC-B is effectively idle >=45s -> PC-A takes over (fence 3)
  const rAActive = await handlePresenceHeartbeat(
    {
      owner: "local_pc",
      ttl_sec: 600,
      device_id: "pc_a_001",
      host: "PC-A",
      idle_sec: 1,
      session_locked: false,
      last_active_ms: t0 + 121_000,
      meta: { host: "PC-A", email_last_uid: 112 },
    },
    env,
    t0 + 122_000
  );
  assert.equal(rAActive.is_leader, true);
  assert.equal(rAActive.leader_device_id, "pc_a_001");
  assert.equal(rAActive.fencing_token, 3);
  assert.equal(rAActive.handoff_reason, "incumbent_idle_or_locked");

  // 8. Leader release from PC-A succeeds preserving latest cursor meta
  const relA = await handlePresenceRelease(
    { owner: "local_pc", device_id: "pc_a_001", meta: { host: "PC-A", email_last_uid: 115 } },
    env,
    t0 + 125_000
  );
  assert.equal(relA.released, true);
  assert.equal(relA.local_pc_active, false);
  const stAfter = await handlePresenceStatus({ owner: "local_pc" }, env, t0 + 126_000);
  assert.equal(stAfter.active, false);
  assert.equal(stAfter.last_meta.email_last_uid, 115);

  // 9. Locked incumbent immediately yields to active challenger
  const arbLocked = evaluateLocalPcArbitration(
    {
      device_id: "pc_a_001",
      host: "PC-A",
      idle_sec: 0,
      session_locked: true,
      last_active_ms: t0 + 129_000,
      fencing_token: 3,
      leader_since_ms: t0 + 129_000,
      updated_at: new Date(t0 + 129_000).toISOString(),
      expires_at: new Date(t0 + 729_000).toISOString(),
      released: false,
    },
    {
      device_id: "pc_b_002",
      host: "PC-B",
      idle_sec: 0,
      session_locked: false,
      last_active_ms: t0 + 130_000,
    },
    t0 + 130_000
  );
  assert.equal(arbLocked.is_leader, true);
  assert.equal(arbLocked.fencing_token, 4);
  assert.equal(arbLocked.handoff_reason, "incumbent_idle_or_locked");

  // 10. Legacy KV backend fallback parity (no DO)
  const kvOnly = createCountingMockKv();
  const envKv = { BRIDGE_STATE_KV: kvOnly };
  const rKv1 = await handlePresenceHeartbeat(
    { owner: "local_pc", ttl_sec: 600, device_id: "pc_a_001", host: "PC-A", idle_sec: 0, session_locked: false },
    envKv,
    t0
  );
  assert.equal(rKv1.is_leader, true);
  assert.equal(rKv1.protocol_version, 2);
  const relKvB = await handlePresenceRelease({ owner: "local_pc", device_id: "pc_b_002" }, envKv, t0 + 1_000);
  assert.equal(relKvB.released, false);
  assert.equal(relKvB.skipped_not_leader, true);
});

/* shouldRouteMailViaEuDo */
await test("shouldRouteMailViaEuDo: routing EU-auto, override, mode e azioni non-mail", async () => {
  const envWithDo = { BRIDGE_STATE_DO: {} };
  const envWithoutDo = {};

  assert.equal(MAIL_ACTIONS.has("imap_folders"), true);
  assert.equal(MAIL_ACTIONS.has("smtp_send"), true);
  assert.equal(MAIL_ACTIONS.has("ping"), false);

  // eu_auto + non-EU -> true
  assert.equal(
    shouldRouteMailViaEuDo({ action: "imap_folders", body: {}, requestCf: { continent: "NA" }, env: envWithDo }),
    true
  );
  // eu_auto + EU -> false
  assert.equal(
    shouldRouteMailViaEuDo({ action: "imap_search", body: {}, requestCf: { continent: "EU" }, env: envWithDo }),
    false
  );
  // body.egress: "eu" da EU -> true
  assert.equal(
    shouldRouteMailViaEuDo({ action: "imap_folders", body: { egress: "eu" }, requestCf: { continent: "EU" }, env: envWithDo }),
    true
  );
  // body.egress: "direct" da NA -> false
  assert.equal(
    shouldRouteMailViaEuDo({ action: "imap_folders", body: { egress: "direct" }, requestCf: { continent: "NA" }, env: envWithDo }),
    false
  );
  // MAIL_EGRESS_MODE: "eu_always" da EU -> true
  assert.equal(
    shouldRouteMailViaEuDo({
      action: "smtp_send",
      body: {},
      requestCf: { continent: "EU" },
      env: { BRIDGE_STATE_DO: {}, MAIL_EGRESS_MODE: "eu_always" },
    }),
    true
  );
  // MAIL_EGRESS_MODE: "direct" da NA -> false
  assert.equal(
    shouldRouteMailViaEuDo({
      action: "imap_folders",
      body: {},
      requestCf: { continent: "NA" },
      env: { BRIDGE_STATE_DO: {}, MAIL_EGRESS_MODE: "direct" },
    }),
    false
  );
  // Azioni non-mail -> false
  for (const act of ["ping", "kv_get", "presence_heartbeat"]) {
    assert.equal(
      shouldRouteMailViaEuDo({ action: act, body: { egress: "eu" }, requestCf: { continent: "NA" }, env: envWithDo }),
      false
    );
  }
  // BRIDGE_STATE_DO assente -> false
  assert.equal(
    shouldRouteMailViaEuDo({ action: "imap_folders", body: { egress: "eu" }, requestCf: { continent: "NA" }, env: envWithoutDo }),
    false
  );
});

console.log(`\nRisultato: ${passed} passed, ${failed} failed.`);
if (failed > 0) process.exit(1);
process.exit(0);
