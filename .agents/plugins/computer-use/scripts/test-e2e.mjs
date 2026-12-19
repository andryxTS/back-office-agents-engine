/**
 * Computer-Use v2.7.0 End-to-End Verification Suite
 * Tests:
 *  1. Antigravity 'server/discover' pre-handshake quirk (-32601)
 *  2. 'initialize' normalization + 'tools/list' (6 consolidated Eager cu_* tools, <= 7680B budget)
 *  3. 'cu_observe' (include_status + rebuild, tools_count===6, modules_count===19, exclude_harness, monitors, Z-order)
 *  4. Live TRUE BACKGROUND test on Calculator:
 *     - cu_inspect (mode: snapshot, interactive_only, compact, diff: true + max_bytes, mode: ocr)
 *     - cu_run (steps/actions, bare semantic ref_ids, DSL ops v2 expect/wait_el, snapshot_after)
 *     - cu_screenshot (window + virtual_desktop + monitors)
 *     - Direct C# Worker tests (WorkerDirectHarness)
 *  5. Zero-focus reactive watch (cu_watch + then_batch + continuous guardian mode)
 *  6. Extended mouse/keyboard, 19 C# modules + StopOverlay, Safe Drafts, Panic Stop, Shell targets & Batched combos
 *  7. v2.2.0 new capabilities: cu_script (com_discover + recipe_help), PiP probe (session:"pip" + PiPHost.exe --probe)
 *  8. Physical input on-demand fallback & explicit confirm_foreground_intrusion=false guard via cu_run
 *  9. v2.5.0 Generalized Facilitator (7 Pillars: Polymorphic Gateway, Key Canonicalizer, CoordinateResolver,
 *     Modal Dialog Auto-Detection, State-Delta, Bilingual IT<->EN, WINDOW_NOT_FOUND available_windows)
 * 10. v2.5.1 Generalized Facilitator Regression (cu_inspect mode:"interactive", coord_space, scroll direction/amount,
 *     per-step atomic_physical clicks, Light-Dismiss flyout + physical drag, UWP minimized auto-unminimize & close_window telemetry)
 * 11. v2.5.2 Surgical Regression (step.type->action alias, hotkey/shortcut/key_combo/send_keys->physical_type,
 *     set_value text->value, cu_script PowerShell hint & COM_EVAL_FAILED Python-syntax recovery_hint)
 * 12. v2.6.0 Anti-Hallucination Coach & PMI COM Recipes (bin/coach.mjs loop-breaker & pending-dialog state guard,
 *     Notepad pending_dialog_action/still_unsaved/window_still_open, compact reality_snapshot on failed wait_el/expect,
 *     no_visible_change without false positives, dynamic PMI COM recipes via com_discover + recipe_help)
 * 13. v2.6.1 Surgical Coach & Facilitator Regression (aid/target_aid aliases, zero FP unresolved_pending_dialog on transient
 *     menus & dialog transitions, Coach JSON key prioritization + duplicate blocking_dialog pruning, Live Calculator aid,
 *     Notepad File->Save As dialog hygiene, Paint Forme flyout toggle without no_visible_change FP)
 * 14. v2.6.2 Adobe JSX Facilitator & Photoshop Recipe Regression (extendscript/photoshop/illustrator mode aliases,
 *     adobe_jsx script/jsx/extendscript->code & app normalization, zero unknown_params, live recipe_help photoshop ES3/TypeUnits)
 * 15. v2.7.0 Performance & Generalized Optimization Regression (Budget Gate tools/list===7235B & SKILL.md<=7KB & recipes,
 *     OPT-7 file_path, OPT-1 @cu-include + anti-recursion + path-traversal + OPT-3 source map line numbers,
 *     OPT-2 @cu-step fail-fast, OPT-5 Persistent PS Runspace STA + scope isolation + warm latency,
 *     OPT-6 verify_summary visual_diff_pct/changed, OPT-4 com_discover quick_hint)
 */

import { spawn, spawnSync } from 'node:child_process';
import assert from 'node:assert';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import readline from 'node:readline';
import { fileURLToPath } from 'node:url';
import {
  TOOLS,
  ToolValidationError,
  applyToolTrackers,
  buildRunToolContent,
  buildScreenshotToolContent,
  coach,
  extractNumericValue,
  parseCompactOps,
  prepareToolArgs,
  resetToolTrackers,
  toWorkerPayload
} from '../bin/mcp-server.mjs';
import {
  canonicalizeKeyInput,
  cleanClixmlStderr,
  cleanScriptResponseEgress,
  classifyStringTarget,
  coerceFieldTypes,
  collapseModifierKeyArray,
  detectUnknownParams,
  facilitateInspectArgs,
  facilitateRunArgs,
  flattenSemanticContainers,
  formatLaunchArgs,
  levenshteinDistance,
  normalizeCompactOpVerb,
  normalizeKeysToSnakeCase,
  suggestClosestKey
} from '../bin/facilitator.mjs';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const SERVER_PATH = path.resolve(__dirname, '..', 'bin', 'mcp-server.mjs');
const RUN_GUI = process.argv.includes('--gui') || process.env.CU_E2E_GUI === '1';

const EXPECTED_TOOLS = [
  'cu_observe',
  'cu_inspect',
  'cu_run',
  'cu_screenshot',
  'cu_script',
  'cu_watch'
];

class McpTestHarness {
  constructor() {
    this.proc = spawn(process.execPath, [SERVER_PATH], {
      stdio: ['pipe', 'pipe', 'pipe'],
      windowsHide: true
    });
    this.pending = new Map();
    this.nextId = 1;

    this.proc.stderr.on('data', (d) => {
      process.stderr.write(d.toString());
    });

    const rl = readline.createInterface({ input: this.proc.stdout, crlfDelay: Infinity });
    rl.on('line', (line) => {
      const clean = line.replace(/^\uFEFF/, '').trim();
      if (!clean) return;
      const msg = JSON.parse(clean);
      if (msg.id !== undefined && this.pending.has(msg.id)) {
        const resolve = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        resolve(msg);
      }
    });
  }

  request(method, params = {}) {
    const id = this.nextId++;
    return new Promise((resolve) => {
      this.pending.set(id, resolve);
      this.proc.stdin.write(JSON.stringify({ jsonrpc: '2.0', id, method, params }) + '\n');
    });
  }

  async callToolRaw(name, args = {}) {
    const resp = await this.request('tools/call', { name, arguments: args });
    assert.ok(resp.result, `Expected result for tool ${name}, got: ${JSON.stringify(resp)}`);
    const text = resp.result.content?.[0]?.text || '{}';
    return { resp, text, data: JSON.parse(text) };
  }

  async callTool(name, args = {}) {
    const { data } = await this.callToolRaw(name, args);
    return data;
  }

  close() {
    this.proc.stdin.end();
  }
}

class WorkerDirectHarness {
  constructor(exePath, extraEnv = {}) {
    const pluginRoot = path.resolve(__dirname, '..');
    this.proc = spawn(exePath, [], {
      cwd: pluginRoot,
      env: { ...process.env, CU_PLUGIN_ROOT: pluginRoot, ...extraEnv },
      stdio: ['pipe', 'pipe', 'pipe'],
      windowsHide: true
    });
    this.pending = new Map();
    this.nextId = 1;

    this.proc.stderr.on('data', (d) => {
      const msg = d.toString().trim();
      if (msg) process.stderr.write(`[direct-worker stderr] ${msg}\n`);
    });

    const rl = readline.createInterface({ input: this.proc.stdout, crlfDelay: Infinity });
    rl.on('line', (line) => {
      const clean = line.replace(/^\uFEFF/, '').trim();
      if (!clean) return;
      const msg = JSON.parse(clean);
      if (msg.id !== undefined && this.pending.has(msg.id)) {
        const resolve = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        resolve(msg);
      }
    });
  }

  call(command, params = {}) {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, (msg) => {
        if (msg.error) {
          reject(new Error(typeof msg.error === 'string' ? msg.error : JSON.stringify(msg.error)));
        } else {
          resolve(msg.result);
        }
      });
      this.proc.stdin.write(JSON.stringify({ id, command, params }) + '\n');
    });
  }

  async close() {
    try {
      this.proc.stdin.write(JSON.stringify({ id: 0, command: 'shutdown', params: {} }) + '\n');
      this.proc.stdin.end();
    } catch (_e) {}
    await new Promise((resolve) => {
      const timer = setTimeout(() => {
        try { this.proc.kill(); } catch (_e) {}
        resolve();
      }, 1500);
      this.proc.once('exit', () => {
        clearTimeout(timer);
        resolve();
      });
    });
  }
}

function findRefByAid(nodes, aid) {
  for (const node of nodes || []) {
    if (typeof node !== 'string') continue;
    const parts = node.split('|');
    if (parts.length >= 4 && parts[3] === aid) {
      return parts[0];
    }
  }
  return null;
}

/**
 * Ensures calcHwnd is unminimized in the background (HWND_BOTTOM) and
 * restores foreground focus to userFgHwnd if needed.
 */
function ensureBehindUserWindow(calcHwndHex, userFgHwndHex) {
  const psCode = `
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Threading;
public static class WinCuBgHelper {
    [DllImport("user32.dll", SetLastError = true)]
    public static extern IntPtr OpenInputDesktop(uint dwFlags, bool fInherit, uint dwDesiredAccess);
    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool SetThreadDesktop(IntPtr hDesktop);
    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool CloseDesktop(IntPtr hDesktop);
    [DllImport("user32.dll")]
    public static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);
    [DllImport("user32.dll")]
    public static extern bool ShowWindowAsync(IntPtr hWnd, int nCmdShow);
    [DllImport("user32.dll")]
    public static extern bool IsIconic(IntPtr hWnd);
    [DllImport("user32.dll")]
    public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")]
    public static extern bool BringWindowToTop(IntPtr hWnd);
    [DllImport("user32.dll")]
    public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")]
    public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
    [DllImport("kernel32.dll")]
    public static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")]
    public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);
    [DllImport("user32.dll")]
    public static extern void keybd_event(byte bVk, byte bScan, uint dwFlags, UIntPtr dwExtraInfo);
    [DllImport("user32.dll")]
    public static extern void SwitchToThisWindow(IntPtr hWnd, bool fAltTab);
    [DllImport("user32.dll")]
    public static extern IntPtr GetShellWindow();

    public static void RunOnInputDesktop(IntPtr calc, IntPtr fg) {
        Thread t = new Thread(() => {
            IntPtr hDesk = OpenInputDesktop(0, false, 0x01FF);
            if (hDesk != IntPtr.Zero) {
                SetThreadDesktop(hDesk);
            }
            try {
                if (IsIconic(calc)) {
                    ShowWindowAsync(calc, 4);
                    Thread.Sleep(350);
                }
                SetWindowPos(calc, (IntPtr)1, 0, 0, 0, 0, 0x0013);
                IntPtr target = (fg != IntPtr.Zero && fg != calc) ? fg : GetShellWindow();
                if (target != IntPtr.Zero) {
                    IntPtr curFg = GetForegroundWindow();
                    if (curFg != target) {
                        uint pid;
                        uint curFgTid = curFg != IntPtr.Zero ? GetWindowThreadProcessId(curFg, out pid) : 0;
                        uint myTid = GetCurrentThreadId();
                        bool attached = false;
                        try {
                            keybd_event(0x12, 0, 0x0001, UIntPtr.Zero);
                            keybd_event(0x12, 0, 0x0001 | 0x0002, UIntPtr.Zero);
                            if (curFgTid != 0 && curFgTid != myTid) {
                                attached = AttachThreadInput(myTid, curFgTid, true);
                            }
                            BringWindowToTop(target);
                            SetForegroundWindow(target);
                            SwitchToThisWindow(target, true);
                        } finally {
                            if (attached) AttachThreadInput(myTid, curFgTid, false);
                        }
                    }
                }
            } finally {
                if (hDesk != IntPtr.Zero) CloseDesktop(hDesk);
            }
        });
        t.SetApartmentState(ApartmentState.STA);
        t.Start();
        t.Join(4000);
    }
}
"@
$calc = [IntPtr]([Convert]::ToInt64("${calcHwndHex}", 16))
$fg   = [IntPtr]([Convert]::ToInt64("${userFgHwndHex}", 16))
[WinCuBgHelper]::RunOnInputDesktop($calc, $fg)
`;
  const encoded = Buffer.from(psCode, 'utf16le').toString('base64');
  const r = spawnSync('powershell', ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', encoded], {
    windowsHide: true,
    encoding: 'utf8'
  });
  if (r.status !== 0 && r.stderr) {
    console.error('[ensureBehindUserWindow stderr]', r.stderr.trim());
  }
}

function assertNoNullOrEmptyOrBloatFalse(
  val,
  pathStr = 'root',
  allowedFalseKeys = new Set(['ok', 'focus_stolen', 'exclude_harness', 'is_primary', 'truncated', 'is_diff', 'changed'])
) {
  if (val === null) {
    assert.fail(`Unexpected null value at ${pathStr}`);
  }
  if (val === '') {
    assert.fail(`Unexpected empty string at ${pathStr}`);
  }
  if (val === false) {
    const keyName = pathStr.split('.').pop();
    assert.ok(allowedFalseKeys.has(keyName), `Unexpected false bloat field at ${pathStr}`);
    return;
  }
  if (Array.isArray(val)) {
    val.forEach((item, idx) => assertNoNullOrEmptyOrBloatFalse(item, `${pathStr}[${idx}]`, allowedFalseKeys));
    return;
  }
  if (val && typeof val === 'object') {
    for (const [k, v] of Object.entries(val)) {
      assertNoNullOrEmptyOrBloatFalse(v, `${pathStr}.${k}`, allowedFalseKeys);
    }
  }
}

function assertCompactPayload(rawText, data, label, allowedFalseKeys) {
  assert.ok(!/\n  "/.test(rawText), `${label}: must not contain pretty-printed (null, 2) indentation`);
  assert.ok(!rawText.includes('output.txt'), `${label}: must not contain output.txt truncation marker`);
  assert.doesNotThrow(() => JSON.parse(rawText), `${label}: rawText must be valid JSON`);
  assertNoNullOrEmptyOrBloatFalse(data, label, allowedFalseKeys);
}

function parseCompactWindow(line) {
  assert.strictEqual(typeof line, 'string', `Expected compact window string, got: ${typeof line}`);
  const parts = line.split('|');
  assert.ok(parts.length >= 7 && parts.length <= 8, `Invalid compact window line (expected 7-8 fields): ${line}`);
  const [hwnd, pidStr, proc, title, rect, zStr, state, flagsStr = ''] = parts;
  assert.ok(/^0x[0-9a-f]+$/i.test(hwnd), `Invalid hwnd in compact window line: ${line}`);
  assert.ok(/^\d+$/.test(pidStr), `Invalid pid in compact window line: ${line}`);
  assert.ok(/^-?\d+$/.test(zStr), `Invalid z-index in compact window line: ${line}`);
  const flags = flagsStr ? flagsStr.split(',').filter(Boolean) : [];
  return {
    raw: line,
    hwnd,
    pid: Number(pidStr),
    proc,
    title,
    rect,
    z: Number(zStr),
    state,
    flags,
    is_foreground: flags.includes('fg'),
    is_minimized: state === 'minimized' || flags.includes('min'),
    is_harness: flags.includes('ag')
  };
}

function parseCompactMonitor(line) {
  assert.strictEqual(typeof line, 'string', `Expected compact monitor string, got: ${typeof line}`);
  assert.ok(
    /^m\d+\|\d+x\d+[+-]\d+[+-]\d+\|[\d.]+(\|primary)?$/.test(line),
    `Invalid compact monitor format: ${line}`
  );
  return line;
}

function parseCompactZWindow(line) {
  assert.strictEqual(typeof line, 'string', `Expected compact z-order window string, got: ${typeof line}`);
  const parts = line.split('|');
  assert.ok(parts.length >= 6 && parts.length <= 7, `Invalid compact z-order line (expected 6-7 fields): ${line}`);
  const [zStr, hwnd, proc, title, visStr, rect, flagsStr = ''] = parts;
  assert.ok(/^-?\d+$/.test(zStr), `Invalid z-index in windows_z_order line: ${line}`);
  assert.ok(/^0x[0-9a-f]+$/i.test(hwnd), `Invalid hwnd in windows_z_order line: ${line}`);
  assert.ok(visStr.endsWith('%'), `Expected percentage in vis% field: ${line}`);
  const visible_pct = parseFloat(visStr.slice(0, -1));
  assert.ok(!Number.isNaN(visible_pct) && visible_pct >= 0 && visible_pct <= 100, `vis% out of range [0,100]: ${line}`);
  const flags = flagsStr ? flagsStr.split(',').filter(Boolean) : [];
  return { raw: line, z: Number(zStr), hwnd, proc, title, visible_pct, rect, flags };
}

function setUwpCalcDebug(mode) {
  const psCode = `
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
[ComImport, Guid("B1AEC16F-2383-4852-B0E9-8F0B1DC66B4D")]
public class PackageDebugSettings {}
[ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("F27C3930-8029-4AD1-94E3-3DBA417810C1")]
public interface IPackageDebugSettings {
    int EnableDebugging([In] string packageFullName, [In] string debuggerCommandLine, [In] IntPtr environment);
    int DisableDebugging([In] string packageFullName);
    int Suspend([In] string packageFullName);
    int Resume([In] string packageFullName);
}
public static class WinUwpDbgHelper {
    public static void Run(string pkg, string mode) {
        var d = (IPackageDebugSettings)new PackageDebugSettings();
        if (mode == "enable") {
            d.EnableDebugging(pkg, null, IntPtr.Zero);
            d.Resume(pkg);
        } else {
            d.DisableDebugging(pkg);
        }
    }
}
"@
$pkg = (Get-AppxPackage *WindowsCalculator* -ErrorAction SilentlyContinue | Select-Object -First 1).PackageFullName
if ($pkg) {
    [WinUwpDbgHelper]::Run($pkg, "${mode}")
}
`;
  const encoded = Buffer.from(psCode, 'utf16le').toString('base64');
  spawnSync('powershell', ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', encoded], {
    windowsHide: true
  });
}

async function findCalculatorWindow(mcp, specificHwnd = null) {
  const obs = await mcp.callTool('cu_observe', {
    include_suite: false
  });
  const zCalcs = (obs.windows_z_order || [])
    .map(parseCompactZWindow)
    .filter((w) => w.title.toLowerCase().includes('calcolatrice') || w.title.toLowerCase().includes('calculator'));

  if (specificHwnd) {
    const exact = zCalcs.find((w) => w.hwnd.toLowerCase() === specificHwnd.toLowerCase());
    if (exact) {
      return {
        hwnd: exact.hwnd,
        proc: exact.proc,
        title: exact.title,
        is_minimized: exact.flags.includes('min'),
        is_foreground: exact.flags.includes('fg')
      };
    }
  }

  for (const zc of zCalcs) {
    if (specificHwnd && zc.hwnd.toLowerCase() !== specificHwnd.toLowerCase()) continue;
    const snap = await mcp.callTool('cu_inspect', {
      mode: 'snapshot',
      hwnd: zc.hwnd,
      max_depth: 6,
      max_nodes: 40
    });
    if (snap.ok && snap.node_count > 15) {
      return {
        hwnd: zc.hwnd,
        proc: zc.proc,
        title: zc.title,
        is_minimized: zc.flags.includes('min'),
        is_foreground: zc.flags.includes('fg')
      };
    }
  }
  return null;
}

function collectScreenshotPaths(res) {
  const paths = [];
  if (typeof res.file_path === 'string' && res.file_path) paths.push(res.file_path);
  if (typeof res.virtual_desktop_path === 'string' && res.virtual_desktop_path) {
    paths.push(res.virtual_desktop_path);
  }
  if (res.captures && typeof res.captures === 'object') {
    if (typeof res.captures.virtual_desktop?.file_path === 'string' && res.captures.virtual_desktop.file_path) {
      paths.push(res.captures.virtual_desktop.file_path);
    }
    if (Array.isArray(res.captures.monitors)) {
      for (const m of res.captures.monitors) {
        if (m && typeof m.file_path === 'string' && m.file_path) paths.push(m.file_path);
      }
    }
  }
  for (const key of ['files', 'screenshots', 'monitor_screenshots']) {
    const arr = res[key];
    if (Array.isArray(arr)) {
      for (const item of arr) {
        if (typeof item === 'string' && item) paths.push(item);
        else if (item && typeof item.file_path === 'string' && item.file_path) paths.push(item.file_path);
        else if (item && typeof item.path === 'string' && item.path) paths.push(item.path);
      }
    }
  }
  return Array.from(new Set(paths));
}

async function runTests() {
  console.log('=== [1/7] Starting Computer-Use MCP Server E2E Test ===');
  if (!RUN_GUI) {
    console.log('[SKIP GUI] Pass --gui (or CU_E2E_GUI=1) to run desktop GUI tests');
  }
  const mcp = new McpTestHarness();

  // 1. Antigravity server/discover quirk
  const disc = await mcp.request('server/discover', {});
  assert.strictEqual(disc.error?.code, -32601, 'server/discover must return -32601');
  console.log('[OK] server/discover quirk returned -32601 Method not found');

  // 2. initialize normalization & tools/list
  const init = await mcp.request('initialize', {
    protocolVersion: '',
    clientInfo: { name: 'antigravity', icons: [{ src: '' }, { invalid: true }] },
    capabilities: { roots: { listChanged: 1 }, experimental: { bad: 'string', good: { a: 1 } } }
  });
  assert.strictEqual(init.result?.protocolVersion, '2024-11-05');
  console.log('[OK] initialize normalized protocolVersion and capabilities');

  const listResp = await mcp.request('tools/list');
  const toolNames = listResp.result.tools.map((t) => t.name);
  for (const expected of EXPECTED_TOOLS) {
    assert.ok(toolNames.includes(expected), `tools/list must expose ${expected}`);
  }
  assert.strictEqual(toolNames.length, EXPECTED_TOOLS.length, `Expected ${EXPECTED_TOOLS.length} cu_* tools, got ${toolNames.length}`);
  const toolsListBytes = Buffer.byteLength(JSON.stringify(listResp.result), 'utf8');
  assert.ok(
    toolsListBytes <= 7680,
    `tools/list payload (${toolsListBytes} bytes) MUST stay within <= 7680 byte Eager budget`
  );
  console.log(`[OK] tools/list exposed all ${toolNames.length} Eager tools (${toolsListBytes} bytes <= 7680B):`, toolNames.join(', '));

  // 3. cu_observe(include_status: true, rebuild: true)
  const status = await mcp.callTool('cu_observe', {
    include_status: true,
    rebuild: true,
    include_suite: false
  });
  assert.strictEqual(status.ok, true, `cu_observe(include_status, rebuild) failed: ${JSON.stringify(status)}`);
  assert.strictEqual(status.worker_alive, true, 'worker_alive MUST be true');
  assert.strictEqual(status.tools_count, 6, 'tools_count MUST be 6');
  assert.ok(status.source_hash, 'source_hash MUST be present');
  assert.strictEqual(typeof status.suite_integration_available, 'boolean', 'suite_integration_available MUST be boolean');
  assert.strictEqual(typeof status.pip_supported, 'boolean', 'pip_supported MUST be boolean');
  console.log(
    `[OK] cu_observe(include_status: true, rebuild: true) verified worker_alive=true, tools_count=${status.tools_count}, source_hash=${status.source_hash}, pip_supported=${status.pip_supported}, suite_integration_available=${status.suite_integration_available}, PID=${status.worker_pid}`
  );

  // 4 & 5. cu_observe (OS Vision: monitors, windows_z_order, visible_pct, effective_target_window, exclude_harness)
  console.log('=== [4-5/8] Testing cu_observe (OS Vision & exclude_harness) ===');
  const { text: obsText, data: obs } = await mcp.callToolRaw('cu_observe', {
    include_suite: false
  });
  assertCompactPayload(obsText, obs, 'cu_observe', new Set(['ok', 'focus_stolen', 'is_primary', 'is_active', 'truncated', 'is_diff', 'chrome_backoffice_has_tab']));
  assert.strictEqual(obs.ok, true, `cu_observe must succeed: ${JSON.stringify(obs)}`);
  assert.ok(Array.isArray(obs.monitors) && obs.monitors.length >= 1, 'cu_observe must return at least 1 monitor');
  obs.monitors.forEach(parseCompactMonitor);
  assert.strictEqual(obs.windows_schema, 'z|hwnd|proc|title|vis%|rect|flags');
  assert.ok(Array.isArray(obs.windows_z_order), 'cu_observe must return windows_z_order array');
  const parsedZWindows = obs.windows_z_order.map(parseCompactZWindow);
  const BROWSER_PROCS = new Set(['chrome.exe', 'msedge.exe', 'brave.exe', 'firefox.exe', 'opera.exe', 'vivaldi.exe']);
  const leakedHarness = parsedZWindows.filter(
    (w) =>
      w.flags.includes('ag') ||
      w.proc.toLowerCase().includes('antigravity') ||
      (!BROWSER_PROCS.has(w.proc.toLowerCase()) && w.title.toLowerCase().includes('antigravity'))
  );
  assert.strictEqual(leakedHarness.length, 0, 'cu_observe must exclude harness/Antigravity windows by default');
  assert.ok(
    obs.effective_target_window && typeof obs.effective_target_window === 'object' && obs.effective_target_window.hwnd,
    'cu_observe must include effective_target_window object'
  );
  const isCalcWin = (w) =>
    w.title.toLowerCase().includes('calcolatrice') || w.title.toLowerCase().includes('calculator');
  const userFgWin =
    parsedZWindows.find((w) => w.flags.includes('fg') && !isCalcWin(w)) ||
    parsedZWindows.find((w) => !isCalcWin(w) && !w.flags.includes('min')) ||
    parsedZWindows.find((w) => !isCalcWin(w)) ||
    parsedZWindows[0];
  console.log(
    `[OK] cu_observe returned ${obs.monitors.length} compact monitor(s), ${parsedZWindows.length} compact Z-order window(s) (0 harness leaked), effective_target="${obs.effective_target_window?.title || 'none'}" (visible_pct=${obs.effective_target_window?.visible_pct ?? 'n/a'})`
  );

  // 6. Live TRUE BACKGROUND Test on Calculator
  if (RUN_GUI) {
  console.log('=== [6/7] True Background Test on Calculator ===');
  let uwpDebugEnabled = false;
  try {
    let calcWin = await findCalculatorWindow(mcp);
    if (!calcWin) {
      setUwpCalcDebug('enable');
      uwpDebugEnabled = true;
      await new Promise((r) => setTimeout(r, 400));
      calcWin = await findCalculatorWindow(mcp);
    }
    if (!calcWin) {
      console.log('[INFO] Calculator was not open or awake; launching it once and returning focus...');
      spawn('calc.exe', [], { detached: true, stdio: 'ignore' }).unref();
      await new Promise((r) => setTimeout(r, 1800));
      setUwpCalcDebug('enable');
      uwpDebugEnabled = true;
      await new Promise((r) => setTimeout(r, 400));
      calcWin = await findCalculatorWindow(mcp);
    } else {
      console.log(
        `[INFO] Reusing already-open Calculator HWND=${calcWin.hwnd} (proc=${calcWin.proc}, is_minimized=${calcWin.is_minimized}, is_foreground=${calcWin.is_foreground})`
      );
    }

    if (calcWin) {
      const targetHwnd = calcWin.hwnd;
      if (calcWin.is_minimized || calcWin.is_foreground) {
        ensureBehindUserWindow(targetHwnd, userFgWin ? userFgWin.hwnd : '0x0');
        await new Promise((r) => setTimeout(r, 300));
        calcWin = await findCalculatorWindow(mcp, targetHwnd);
      }

      assert.strictEqual(calcWin.is_foreground, false, 'Calculator must be in background before test');

      // Ensure repeat runs stay below compact byte budget if Calculator History accumulated previous runs
      await mcp.callTool('cu_run', {
        hwnd: targetHwnd,
        action: 'click',
        automation_id: 'ClearHistory',
        optional: true
      }).catch(() => {});

      const snapAllowedFalse = new Set(['ok', 'focus_stolen', 'truncated', 'is_diff']);
      const { text: snapText, data: snap } = await mcp.callToolRaw('cu_inspect', {
        mode: 'snapshot',
        hwnd: targetHwnd,
        max_depth: 8,
        max_nodes: 400
      });
      assertCompactPayload(snapText, snap, 'cu_inspect(snapshot, full)', snapAllowedFalse);
      const snapLines = snapText.split('\n').length;
      const snapBytes = Buffer.byteLength(snapText, 'utf8');
      assert.strictEqual(snap.ok, true);
      assert.strictEqual(snap.schema, 'ref|role|name|aid|rect|act|val');
      assert.strictEqual(
        snap.focus_stolen,
        false,
        `cu_inspect(snapshot) must not steal focus (reason=${snap.reason}, before=${snap.foreground_before}, after=${snap.foreground_after}, steal_count=${snap.focus_steal_count}, events=${JSON.stringify(snap.focus_steal_events)})`
      );
      assert.ok(snapLines < 80, `Expected compact snapshot (< 80 lines), got ${snapLines} lines`);
      assert.ok(snapBytes < 6000, `Expected compact snapshot (< 6000 bytes), got ${snapBytes} bytes`);
      assert.ok(
        (snap.nodes || []).every((n) => typeof n === 'string') &&
          snap.nodes.some((n) => n.includes('CalculatorResults')),
        'cu_inspect(snapshot) nodes must be compact strings containing CalculatorResults'
      );
      console.log(
        `[OK] cu_inspect(mode:"snapshot", full) extracted ${snap.node_count} nodes in ${snapLines} lines / ${snapBytes} bytes (focus_stolen=${snap.focus_stolen})`
      );

      // cu_inspect with interactive_only: true
      const { text: intSnapText, data: intSnap } = await mcp.callToolRaw('cu_inspect', {
        mode: 'snapshot',
        hwnd: targetHwnd,
        interactive_only: true
      });
      assertCompactPayload(intSnapText, intSnap, 'cu_inspect(snapshot, interactive_only=true)', snapAllowedFalse);
      const intLines = intSnapText.split('\n').length;
      const intBytes = Buffer.byteLength(intSnapText, 'utf8');
      assert.strictEqual(intSnap.ok, true);
      assert.strictEqual(intSnap.schema, 'ref|role|name|aid|rect|act|val');
      assert.ok(intLines < 80, `Expected interactive_only snapshot (< 80 lines), got ${intLines} lines`);
      assert.ok(intBytes < 6000, `Expected interactive_only snapshot (< 6000 bytes), got ${intBytes} bytes`);
      const calcBtnNode = (intSnap.nodes || []).find(
        (n) => typeof n === 'string' && n.includes('num8Button')
      );
      assert.ok(calcBtnNode, 'Interactive button num8Button must be included when interactive_only: true');
      assert.ok(
        intSnap.node_count <= snap.node_count,
        `interactive_only: true (${intSnap.node_count}) must not exceed full snapshot (${snap.node_count})`
      );
      console.log(
        `[OK] cu_inspect(mode:"snapshot", interactive_only: true) filtered to ${intSnap.node_count}/${snap.node_count} interactive nodes (${intLines} lines / ${intBytes} bytes)`
      );

      // cu_inspect with interactive_only: true, compact: true
      const { text: cmpSnapText, data: cmpSnap } = await mcp.callToolRaw('cu_inspect', {
        mode: 'snapshot',
        hwnd: targetHwnd,
        interactive_only: true,
        compact: true
      });
      assertCompactPayload(cmpSnapText, cmpSnap, 'cu_inspect(snapshot, interactive_only=true, compact=true)', snapAllowedFalse);
      const cmpLines = cmpSnapText.split('\n').length;
      const cmpBytes = Buffer.byteLength(cmpSnapText, 'utf8');
      assert.strictEqual(cmpSnap.ok, true);
      assert.strictEqual(cmpSnap.schema, 'ref|role|name|rect|act|val');
      assert.ok(cmpLines < 80 && cmpBytes < 6000, `Expected compact:true snapshot (<80 lines, <6000B), got ${cmpLines}/${cmpBytes}`);
      assert.ok(
        (cmpSnap.nodes || []).every((n) => typeof n === 'string' && n.split('|').length >= 4 && n.split('|').length <= 6),
        'compact:true nodes must match ref|role|name|rect[|act][|val]'
      );
      console.log(
        `[OK] cu_inspect(mode:"snapshot", interactive_only: true, compact: true) verified schema="${cmpSnap.schema}" (${cmpLines} lines / ${cmpBytes} bytes)`
      );

      // Execute 8 * 9 = 72 via cu_run(steps) + read_value + send_keys_post + snapshot_after: true
      const { text: batchText, data: batchRes } = await mcp.callToolRaw('cu_run', {
        hwnd: targetHwnd,
        snapshot_after: true,
        snapshot_after_options: { only_interactive: true, compact: true },
        steps: [
          { action: 'click', automation_id: 'clearEntryButton', optional: true },
          { action: 'click', automation_id: 'clearButton', optional: true },
          { action: 'click', automation_id: 'num8Button' },
          { action: 'click', automation_id: 'multiplyButton' },
          { action: 'click', automation_id: 'num9Button' },
          { action: 'click', automation_id: 'equalButton' },
          { action: 'read_value', automation_id: 'CalculatorResults' },
          { action: 'send_keys_post', text: ' ', optional: true }
        ]
      });

      assertCompactPayload(batchText, batchRes, 'cu_run(batch)', snapAllowedFalse);
      assert.strictEqual(batchRes.ok, true, `cu_run(batch) must succeed, got: ${JSON.stringify(batchRes)}`);
      assert.strictEqual(batchRes.focus_stolen, false, 'cu_run(batch) must NOT steal focus');
      assert.strictEqual(typeof batchRes.foreground_after, 'string', 'foreground_after must be compact string');
      const fgAfterHwnd = batchRes.foreground_after.split('|')[0];
      assert.ok(/^0x[0-9a-f]+$/i.test(fgAfterHwnd), `foreground_after must start with hwnd: ${batchRes.foreground_after}`);
      assert.notStrictEqual(fgAfterHwnd.toLowerCase(), targetHwnd.toLowerCase(), 'Calculator must remain in background');
      const readStep = batchRes.results?.[6] || {};
      const displayResult = String(readStep.val ?? readStep.value ?? readStep.name ?? readStep.text ?? '');
      assert.ok(displayResult.includes('72'), `Expected results[6].val to contain 72, got: ${JSON.stringify(readStep)}`);
      assert.ok(
        batchRes.snapshot_after && batchRes.snapshot_after.ok === true && batchRes.snapshot_after.node_count > 0,
        'cu_run(batch) with snapshot_after: true must include snapshot_after nodes'
      );
      assert.strictEqual(batchRes.snapshot_after.schema, 'ref|role|name|rect|act|val');
      assert.ok(
        Array.isArray(batchRes.snapshot_after.nodes) && batchRes.snapshot_after.nodes.every((n) => typeof n === 'string'),
        'snapshot_after.nodes must be compact strings'
      );
      const batchLines = batchText.split('\n').length;
      assert.ok(
        batchLines > 10 && batchText.includes('"nodes":[\n'),
        `cu_run(batch) with snapshot_after must be multi-line (not one mega-line), got ${batchLines} lines`
      );
      console.log(
        `[OK] cu_run(steps: 8*9=72 + read_value + send_keys_post + snapshot_after) passed in ${batchRes.duration_ms}ms (${batchLines} lines / ${Buffer.byteLength(batchText, 'utf8')} bytes, focus_stolen=${batchRes.focus_stolen}, snapshot_after_nodes=${batchRes.snapshot_after.node_count})`
      );

      // v2.2.0: cu_inspect with diff: true & max_bytes
      const { text: baseDiffText, data: baseDiff } = await mcp.callToolRaw('cu_inspect', {
        mode: 'snapshot',
        hwnd: targetHwnd,
        max_bytes: 4096
      });
      assertCompactPayload(baseDiffText, baseDiff, 'cu_inspect(diff baseline, max_bytes=4096)', snapAllowedFalse);
      assert.strictEqual(baseDiff.ok, true, `cu_inspect(diff baseline) failed: ${JSON.stringify(baseDiff)}`);
      assert.strictEqual(baseDiff.is_diff, false, 'Baseline snapshot without diff:true must report is_diff=false');
      assert.ok(
        Buffer.byteLength(baseDiffText, 'utf8') <= 6144,
        `cu_inspect(max_bytes=4096) payload unexpectedly large: ${Buffer.byteLength(baseDiffText, 'utf8')} bytes`
      );
      await mcp.callTool('cu_run', {
        hwnd: targetHwnd,
        snapshot_after: false,
        steps: [
          { action: 'click', automation_id: 'clearButton', optional: true },
          { action: 'click', automation_id: 'num6Button' },
          { action: 'click', automation_id: 'multiplyButton' },
          { action: 'click', automation_id: 'num7Button' },
          { action: 'click', automation_id: 'equalButton' }
        ]
      });
      const { text: diffSnapText, data: diffSnap } = await mcp.callToolRaw('cu_inspect', {
        mode: 'snapshot',
        hwnd: targetHwnd,
        diff: true,
        max_bytes: 4096
      });
      assertCompactPayload(diffSnapText, diffSnap, 'cu_inspect(diff=true, max_bytes=4096)', snapAllowedFalse);
      assert.strictEqual(diffSnap.ok, true, `cu_inspect(diff=true) failed: ${JSON.stringify(diffSnap)}`);
      assert.strictEqual(diffSnap.focus_stolen, false, 'cu_inspect(diff=true) must not steal focus');
      assert.strictEqual(diffSnap.is_diff, true, `cu_inspect(diff=true) must return is_diff=true, got: ${JSON.stringify(diffSnap)}`);
      assert.strictEqual(diffSnap.schema, '+/-/~ ref|role|name|rect|act|val', 'cu_inspect(diff=true) must use diff schema');
      assert.ok(
        (diffSnap.changes_count || 0) >= 1,
        `cu_inspect(diff=true) must detect at least 1 changed node after 6*7=42, got: ${JSON.stringify(diffSnap)}`
      );
      console.log(
        `[OK] v2.2.0 cu_inspect(diff: true, max_bytes: 4096) verified is_diff=true, changes_count=${diffSnap.changes_count}, bytes=${Buffer.byteLength(diffSnapText, 'utf8')}`
      );

      // v2.2.0: cu_run with DSL ops v2 (wait_el & expect)
      const { text: dslV2Text, data: dslV2 } = await mcp.callToolRaw('cu_run', {
        hwnd: targetHwnd,
        snapshot_after: false,
        ops: [
          'wait_el aid:"CalculatorResults" 3000 present',
          'expect aid:"CalculatorResults" enabled',
          'expect aid:"CalculatorResults" val:"42"'
        ].join('\n')
      });
      assertCompactPayload(dslV2Text, dslV2, 'cu_run(ops DSL v2 wait_el + expect)', snapAllowedFalse);
      assert.strictEqual(dslV2.ok, true, `cu_run(ops DSL v2) failed: ${JSON.stringify(dslV2)}`);
      assert.strictEqual(dslV2.focus_stolen, false, 'cu_run(ops DSL v2) must not steal focus');
      assert.strictEqual(dslV2.steps_executed, 3, `Expected 3 DSL v2 ops executed, got ${dslV2.steps_executed}`);
      console.log(
        `[OK] v2.2.0 cu_run(ops DSL v2: wait_el + expect enabled + expect val:"42") passed in ${dslV2.duration_ms}ms (focus_stolen=${dslV2.focus_stolen})`
      );

      // Fase 6 Regression 1: ops DSL parser Windows paths (\t, \n, \r) in '...' raw & "..." escaped
      {
        const winPath = 'C:\\temp\\new\\report.txt';
        const parsedPaths = parseCompactOps([
          `set @s2:edt_nome_file 'C:\\temp\\new\\report.txt'`,
          `set aid:'edt_path' "C:\\\\temp\\\\new\\\\report.txt"`,
          `set Edit:"Nome file" 'C:\\Users\\info\\AppData\\Local\\Temp\\cu_bench_v22\\t1.txt'`,
          `type 'C:\\temp\\new\\report.txt'`,
          `expect aid:'edt_path' val:'C:\\temp\\new\\report.txt'`
        ].join('\n'));
        assert.strictEqual(parsedPaths.length, 5, 'Expected 5 parsed ops steps for Windows path test');
        assert.strictEqual(parsedPaths[0].value, winPath, `Raw single-quoted path corrupted: ${JSON.stringify(parsedPaths[0].value)}`);
        assert.ok(!/[\t\n\r]/.test(parsedPaths[0].value), 'Raw single-quoted path must not contain TAB/LF/CR');
        assert.strictEqual(parsedPaths[1].automation_id, 'edt_path', 'aid single-quoted selector must parse');
        assert.strictEqual(parsedPaths[1].value, winPath, `Double-quoted escaped path corrupted: ${JSON.stringify(parsedPaths[1].value)}`);
        assert.ok(!/[\t\n\r]/.test(parsedPaths[1].value), 'Double-quoted escaped path must not contain TAB/LF/CR');
        assert.strictEqual(
          parsedPaths[2].value,
          'C:\\Users\\info\\AppData\\Local\\Temp\\cu_bench_v22\\t1.txt',
          `Raw single-quoted temp path corrupted: ${JSON.stringify(parsedPaths[2].value)}`
        );
        assert.strictEqual(parsedPaths[3].text, winPath, 'type raw single-quoted path must preserve backslashes');
        assert.strictEqual(parsedPaths[4].value_contains, winPath, 'expect val raw single-quoted path must preserve backslashes');
        console.log('[OK] Fase 6 Regression: ops DSL Windows paths (raw single-quoted & double-quoted escaped) preserved \\t/\\n/\\r literally');
      }

      // Fase 6 Regression 2: launch_app inside ops without hwnd
      {
        const preparedLaunchOps = prepareToolArgs('cu_run', {
          ops: [
            `launch_app 'notepad.exe' 'C:\\temp\\new\\report.txt' reuse`,
            'wait #32770 5000',
            'expect #32770'
          ].join('\n')
        });
        assert.strictEqual(preparedLaunchOps.hwnd, undefined, 'cu_run(ops: "launch_app ...") without hwnd must not inherit stale hwnd');
        assert.strictEqual(preparedLaunchOps.steps.length, 3, 'Expected 3 steps from launch_app ops');
        assert.deepStrictEqual(preparedLaunchOps.steps[0], {
          action: 'launch_app',
          command: 'notepad.exe',
          args: 'C:\\temp\\new\\report.txt',
          reuse_existing: true
        });
        assert.strictEqual(preparedLaunchOps.steps[1].action, 'wait_for_window');
        assert.strictEqual(preparedLaunchOps.steps[1].class_name, '#32770');
        assert.strictEqual(preparedLaunchOps.steps[1].timeout_ms, 5000);
        console.log('[OK] Fase 6 Regression: launch_app inside ops compiles cleanly without hwnd');
      }

      // Fase 6 Regression 3: Perception v2 filter_fallback -> Hard Cap <= 12288 B -> diff: true -> is_diff: true
      {
        const { text: fbSnapText, data: fbSnap } = await mcp.callToolRaw('cu_inspect', {
          mode: 'snapshot',
          hwnd: targetHwnd,
          filter_text: '___no_match___'
        });
        assertCompactPayload(fbSnapText, fbSnap, 'cu_inspect(filter_text no match -> filter_fallback)', snapAllowedFalse);
        assert.strictEqual(fbSnap.ok, true, `cu_inspect(filter_fallback) failed: ${JSON.stringify(fbSnap)}`);
        assert.strictEqual(fbSnap.focus_stolen, false, 'cu_inspect(filter_fallback) must not steal focus');
        assert.strictEqual(
          fbSnap.filter_fallback,
          true,
          `cu_inspect(filter_text: "___no_match___") must return filter_fallback=true, got: ${JSON.stringify(fbSnap)}`
        );
        const fbBytes = Buffer.byteLength(fbSnapText, 'utf8');
        assert.ok(
          fbBytes <= 12288,
          `cu_inspect(filter_fallback) serialized payload (${fbBytes} B) MUST strictly stay <= 12288 B`
        );

        const { text: afterFbDiffText, data: afterFbDiff } = await mcp.callToolRaw('cu_inspect', {
          mode: 'snapshot',
          hwnd: targetHwnd,
          diff: true
        });
        assertCompactPayload(afterFbDiffText, afterFbDiff, 'cu_inspect(diff=true after filter_fallback)', snapAllowedFalse);
        assert.strictEqual(afterFbDiff.ok, true, `cu_inspect(diff=true after filter_fallback) failed: ${JSON.stringify(afterFbDiff)}`);
        assert.strictEqual(afterFbDiff.focus_stolen, false, 'cu_inspect(diff=true after filter_fallback) must not steal focus');
        assert.strictEqual(
          afterFbDiff.is_diff,
          true,
          `cu_inspect(diff=true) immediately after filter_fallback must return is_diff=true, got: ${JSON.stringify(afterFbDiff)}`
        );
        console.log(
          `[OK] Fase 6 Regression: filter_fallback=true (${fbBytes} B <= 12288 B) saved baseline -> subsequent diff:true returned is_diff=true`
        );
      }

      // Explicit check: cu_inspect with hex hwnd string ("0x...") and with title_contains
      assert.match(targetHwnd, /^0x[0-9a-f]+$/i, `targetHwnd must be hex string 0x..., got: ${targetHwnd}`);
      assert.strictEqual(
        (intSnap.hwnd || '').toLowerCase(),
        targetHwnd.toLowerCase(),
        'cu_inspect(snapshot) with hex hwnd must return matching hex hwnd'
      );
      const calcTitleSubstr = calcWin.title.toLowerCase().includes('calcolatrice') ? 'Calcolatrice' : 'Calculator';
      const { text: titleSnapText, data: titleSnap } = await mcp.callToolRaw('cu_inspect', {
        mode: 'snapshot',
        title_contains: calcTitleSubstr,
        interactive_only: true
      });
      assertCompactPayload(titleSnapText, titleSnap, 'cu_inspect(snapshot, title_contains)', snapAllowedFalse);
      assert.strictEqual(titleSnap.ok, true, `cu_inspect(title_contains) failed: ${JSON.stringify(titleSnap)}`);
      assert.strictEqual(titleSnap.focus_stolen, false, 'cu_inspect(title_contains) must not steal focus');
      assert.match(titleSnap.hwnd || '', /^0x[0-9a-f]+$/i, `cu_inspect(title_contains) must return hex hwnd`);
      assert.ok(
        (titleSnap.nodes || []).some((n) => typeof n === 'string' && n.includes('num8Button')),
        'cu_inspect(title_contains, interactive_only=true) must include interactive Calculator buttons'
      );
      console.log(
        `[OK] cu_inspect(hwnd=0x..., title_contains="${calcTitleSubstr}") verified (hwnd=${titleSnap.hwnd}, nodes=${titleSnap.node_count}, focus_stolen=${titleSnap.focus_stolen})`
      );

      // Extract ref_ids from snap/intSnap for hwnd-free cu_run tests via MCP
      const refClearEntry = findRefByAid(intSnap.nodes, 'clearEntryButton');
      const refClear = findRefByAid(intSnap.nodes, 'clearButton');
      const refNum3 = findRefByAid(intSnap.nodes, 'num3Button');
      const refNum4 = findRefByAid(intSnap.nodes, 'num4Button');
      const refNum5 = findRefByAid(intSnap.nodes, 'num5Button');
      const refNum6 = findRefByAid(intSnap.nodes, 'num6Button');
      const refNum7 = findRefByAid(intSnap.nodes, 'num7Button');
      const refMul = findRefByAid(intSnap.nodes, 'multiplyButton');
      const refEq = findRefByAid(intSnap.nodes, 'equalButton');
      const refResults = findRefByAid(snap.nodes, 'CalculatorResults');
      assert.ok(
        refNum3 && refNum4 && refNum5 && refNum6 && refNum7 && refMul && refEq && refResults,
        'Missing expected Calculator ref_ids in intSnap.nodes'
      );
      assert.match(
        refResults,
        /^@s\d+:txt_calculator_results$/,
        `Expected CalculatorResults semantic ref_id @s<N>:txt_calculator_results, got: ${refResults}`
      );
      assert.match(
        refNum4,
        /^@s\d+:btn_[a-z0-9_]+$/,
        `Expected num4Button semantic ref_id @s<N>:btn_..., got: ${refNum4}`
      );
      assert.match(
        refEq,
        /^@s\d+:btn_[a-z0-9_]+$/,
        `Expected equalButton semantic ref_id @s<N>:btn_..., got: ${refEq}`
      );
      console.log(
        `[OK] Semantic ref_id format verified: num4="${refNum4}", mul="${refMul}", eq="${refEq}", results="${refResults}"`
      );

      const clearRefSteps = [];
      if (refClearEntry) clearRefSteps.push({ op: 'invoke', ref_id: refClearEntry, optional: true });
      if (refClear) clearRefSteps.push({ op: 'invoke', ref_id: refClear, optional: true });

      // cu_run(steps) via MCP WITHOUT hwnd + snapshot_after: true (5 * 6 = 30)
      const { text: batchNoHwndText, data: batchNoHwnd } = await mcp.callToolRaw('cu_run', {
        snapshot_after: true,
        snapshot_after_options: { only_interactive: true },
        steps: [
          ...clearRefSteps,
          { op: 'invoke', ref_id: refNum5 },
          { op: 'invoke', ref_id: refMul },
          { op: 'invoke', ref_id: refNum6 },
          { op: 'invoke', ref_id: refEq },
          { op: 'read_value', ref_id: refResults }
        ]
      });
      assertCompactPayload(batchNoHwndText, batchNoHwnd, 'cu_run(no_hwnd, steps)', snapAllowedFalse);
      assert.strictEqual(batchNoHwnd.ok, true, `cu_run(no_hwnd) failed: ${JSON.stringify(batchNoHwnd)}`);
      assert.strictEqual(batchNoHwnd.focus_stolen, false, 'cu_run(no_hwnd) must not steal focus');
      assert.match(batchNoHwnd.hwnd || '', /^0x[0-9a-f]+$/i, 'cu_run(no_hwnd) must infer hex hwnd');
      const noHwndRead = batchNoHwnd.results?.[batchNoHwnd.results.length - 1] || {};
      assert.ok(
        String(noHwndRead.val ?? '').includes('30'),
        `Expected cu_run(no_hwnd) read_value to contain 30, got: ${JSON.stringify(noHwndRead)}`
      );
      assert.ok(
        batchNoHwnd.snapshot_after && batchNoHwnd.snapshot_after.ok === true && batchNoHwnd.snapshot_after.node_count > 0,
        `cu_run(no_hwnd) snapshot_after must succeed: ${JSON.stringify(batchNoHwnd.snapshot_after)}`
      );
      assert.ok(
        (batchNoHwnd.snapshot_after.nodes || []).some((n) => typeof n === 'string' && (n.includes('CalculatorResults') || n.includes('txt_calculator_results')) && n.includes('30')),
        'cu_run(no_hwnd) snapshot_after.nodes must reflect updated CalculatorResults (30)'
      );
      console.log(
        `[OK] cu_run(no_hwnd, steps, snapshot_after: true) inferred hwnd=${batchNoHwnd.hwnd} and updated CalculatorResults to 30`
      );

      // cu_run via MCP WITHOUT hwnd + actions alias + snapshot_after: true (3 * 7 = 21)
      const { text: batchActionsText, data: batchActions } = await mcp.callToolRaw('cu_run', {
        snapshot_after: true,
        snapshot_after_options: { only_interactive: true },
        actions: [
          ...clearRefSteps,
          { op: 'invoke', ref_id: refNum3 },
          { op: 'invoke', ref_id: refMul },
          { op: 'invoke', ref_id: refNum7 },
          { op: 'invoke', ref_id: refEq },
          { op: 'read_value', ref_id: refResults }
        ]
      });
      assertCompactPayload(batchActionsText, batchActions, 'cu_run(no_hwnd, actions)', snapAllowedFalse);
      assert.strictEqual(batchActions.ok, true, `cu_run(actions) failed: ${JSON.stringify(batchActions)}`);
      assert.strictEqual(batchActions.focus_stolen, false, 'cu_run(actions) must not steal focus');
      assert.match(batchActions.hwnd || '', /^0x[0-9a-f]+$/i, 'cu_run(actions) must infer hex hwnd');
      const actionsRead = batchActions.results?.[batchActions.results.length - 1] || {};
      assert.ok(
        String(actionsRead.val ?? '').includes('21'),
        `Expected cu_run(actions) read_value to contain 21, got: ${JSON.stringify(actionsRead)}`
      );
      assert.ok(
        batchActions.snapshot_after && batchActions.snapshot_after.ok === true && batchActions.snapshot_after.node_count > 0,
        `cu_run(actions) snapshot_after must succeed: ${JSON.stringify(batchActions.snapshot_after)}`
      );
      assert.ok(
        (batchActions.snapshot_after.nodes || []).some((n) => typeof n === 'string' && (n.includes('CalculatorResults') || n.includes('txt_calculator_results')) && n.includes('21')),
        'cu_run(actions) snapshot_after.nodes must reflect updated CalculatorResults (21)'
      );
      console.log(
        `[OK] cu_run(no_hwnd, actions alias, snapshot_after: true) inferred hwnd=${batchActions.hwnd} and updated CalculatorResults to 21`
      );

      // Bare semantic ref_ids WITHOUT @s<N>: and WITHOUT hwnd in cu_run + snapshot_after: true (4 * 7 = 28)
      const stripSessionPrefix = (r) => (typeof r === 'string' ? r.replace(/^@?s\d+:/i, '') : r);
      const bareClearSteps = [];
      if (refClearEntry) bareClearSteps.push({ op: 'invoke', ref_id: stripSessionPrefix(refClearEntry), optional: true });
      if (refClear) bareClearSteps.push({ op: 'invoke', ref_id: stripSessionPrefix(refClear), optional: true });
      const { text: batchBareText, data: batchBare } = await mcp.callToolRaw('cu_run', {
        snapshot_after: true,
        snapshot_after_options: { only_interactive: true },
        steps: [
          ...bareClearSteps,
          stripSessionPrefix(refNum4),
          { op: 'invoke', ref_id: stripSessionPrefix(refMul) },
          stripSessionPrefix(refNum7),
          { op: 'invoke', ref_id: stripSessionPrefix(refEq) },
          { op: 'read_value', ref_id: 'txt_calculator_results' }
        ]
      });
      assertCompactPayload(batchBareText, batchBare, 'cu_run(bare semantic ref_ids, no_hwnd)', snapAllowedFalse);
      assert.strictEqual(batchBare.ok, true, `cu_run(bare semantic ref_ids) failed: ${JSON.stringify(batchBare)}`);
      assert.strictEqual(batchBare.focus_stolen, false, 'cu_run(bare semantic ref_ids) must not steal focus');
      assert.match(batchBare.hwnd || '', /^0x[0-9a-f]+$/i, 'cu_run(bare semantic ref_ids) must infer hex hwnd');
      const bareRead = batchBare.results?.[batchBare.results.length - 1] || {};
      assert.ok(
        String(bareRead.val ?? '').includes('28'),
        `Expected cu_run(bare semantic ref_ids) read_value to contain 28, got: ${JSON.stringify(bareRead)}`
      );
      assert.ok(
        batchBare.snapshot_after && batchBare.snapshot_after.ok === true && batchBare.snapshot_after.node_count > 0,
        `cu_run(bare semantic ref_ids) snapshot_after must succeed: ${JSON.stringify(batchBare.snapshot_after)}`
      );
      console.log(
        `[OK] cu_run(bare semantic ref_ids "${stripSessionPrefix(refNum4)}" * "${stripSessionPrefix(refNum7)}", no_hwnd, snapshot_after: true) -> 28`
      );

      // Legacy positional alias @s<N>:e<idx> backward compatibility check (uses unfiltered full snapshot so 1-based index matches e<N>)
      const fullAfterSnap = await mcp.callTool('cu_inspect', {
        mode: 'snapshot',
        hwnd: targetHwnd,
        max_depth: 8,
        max_nodes: 400
      });
      assert.strictEqual(fullAfterSnap.ok, true, 'Full snapshot for legacy positional alias test must succeed');
      const afterNodes = fullAfterSnap.nodes || [];
      const resultsIdx1Based = afterNodes.findIndex((n) => typeof n === 'string' && (n.includes('CalculatorResults') || n.includes('txt_calculator_results'))) + 1;
      assert.ok(resultsIdx1Based > 0, 'CalculatorResults must be found in fullAfterSnap.nodes');
      const afterSid = fullAfterSnap.snapshot_id || afterNodes[0].split(':')[0].replace(/^@/, '');
      const legacyPositionalRef = `@${afterSid}:e${resultsIdx1Based}`;
      const { text: legacyActText, data: legacyAct } = await mcp.callToolRaw('cu_run', {
        ref: legacyPositionalRef,
        action: 'read_value'
      });
      assertCompactPayload(legacyActText, legacyAct, 'cu_run(legacy positional alias)', snapAllowedFalse);
      assert.strictEqual(legacyAct.ok, true, `Legacy positional ref_id ${legacyPositionalRef} failed: ${JSON.stringify(legacyAct)}`);
      assert.strictEqual(legacyAct.focus_stolen, false, 'Legacy positional ref_id action must not steal focus');
      assert.ok(
        String(legacyAct.val ?? legacyAct.value ?? legacyAct.name ?? '').includes('28'),
        `Expected legacy positional ref_id ${legacyPositionalRef} read_value to contain 28, got: ${JSON.stringify(legacyAct)}`
      );
      console.log(`[OK] Legacy positional ref_id alias (${legacyPositionalRef} -> ${legacyAct.ref_id}) verified backward-compatible -> 28`);

      const countNonInteractiveRoles = (nodes) =>
        (nodes || []).filter((n) => {
          if (typeof n !== 'string' || n.startsWith('-')) return false;
          const parts = n.split('|');
          const role = parts[1] || '';
          const name = parts[2] || '';
          if (role === 'TitleBar') return true;
          // Exclude focusable Calculator History items (e.g. "2 × 5= 10") visible when Calculator is wide/maximized
          if (role === 'Group' && !name.includes('=')) return true;
          return false;
        }).length;

      // cu_run with string steps + snapshot_after inheriting interactive_only: true (2 * 5 = 10)
      const { data: inheritSnap } = await mcp.callToolRaw('cu_inspect', {
        mode: 'snapshot',
        title_contains: calcTitleSubstr,
        interactive_only: true
      });
      assert.strictEqual(inheritSnap.ok, true, 'Fresh interactive_only snapshot for cu_run(string steps) test must succeed');
      const iClearEntry = findRefByAid(inheritSnap.nodes, 'clearEntryButton');
      const iClear = findRefByAid(inheritSnap.nodes, 'clearButton');
      const iNum2 = findRefByAid(inheritSnap.nodes, 'num2Button');
      const iNum5 = findRefByAid(inheritSnap.nodes, 'num5Button');
      const iMul = findRefByAid(inheritSnap.nodes, 'multiplyButton');
      const iEq = findRefByAid(inheritSnap.nodes, 'equalButton');
      assert.ok(iNum2 && iNum5 && iMul && iEq, 'Missing expected Calculator ref_ids in inheritSnap.nodes');

      const actionStringSteps = [];
      if (iClearEntry) actionStringSteps.push(iClearEntry);
      if (iClear) actionStringSteps.push(iClear);
      actionStringSteps.push(iNum2, iMul, iNum5, iEq);

      const { text: actionBatchText, data: actionBatch } = await mcp.callToolRaw('cu_run', {
        steps: actionStringSteps,
        snapshot_after: true
      });
      assertCompactPayload(actionBatchText, actionBatch, 'cu_run(steps=strings, snapshot_after)', snapAllowedFalse);
      assert.strictEqual(actionBatch.ok, true, `cu_run(steps) failed: ${JSON.stringify(actionBatch)}`);
      assert.strictEqual(actionBatch.focus_stolen, false, 'cu_run(steps) must not steal focus');
      assert.strictEqual(actionBatch.steps_executed, actionStringSteps.length, 'cu_run(steps) must execute all string ref_id steps');
      assert.match(actionBatch.hwnd || '', /^0x[0-9a-f]+$/i, 'cu_run(steps) must infer hex hwnd');
      assert.ok(
        actionBatch.snapshot_after && actionBatch.snapshot_after.ok === true && actionBatch.snapshot_after.node_count > 0,
        `cu_run(steps) snapshot_after must succeed: ${JSON.stringify(actionBatch.snapshot_after)}`
      );
      assert.strictEqual(actionBatch.snapshot_after.schema, 'ref|role|name|rect|act|val');
      assert.ok(
        (actionBatch.snapshot_after.nodes || []).some((n) => typeof n === 'string' && (n.includes('CalculatorResults') || n.includes('txt_calculator_results')) && n.includes('10')),
        'cu_run(steps) snapshot_after.nodes must reflect updated CalculatorResults (10)'
      );
      assert.strictEqual(
        countNonInteractiveRoles(actionBatch.snapshot_after.nodes),
        0,
        'snapshot_after must inherit interactive_only: true (no Group/TitleBar extra nodes)'
      );
      assert.ok(
        actionBatch.snapshot_after.node_count < snap.node_count,
        `snapshot_after node_count (${actionBatch.snapshot_after.node_count}) must stay filtered (< full ${snap.node_count})`
      );
      console.log(
        `[OK] cu_run(steps=[string ref_ids], snapshot_after: true) -> 10 and inherited interactive_only=true (${actionBatch.snapshot_after.node_count} nodes)`
      );

      // Single cu_run with snapshot_after: true inheriting both interactive_only: true and compact: true
      const { data: compactInheritSnap } = await mcp.callToolRaw('cu_inspect', {
        mode: 'snapshot',
        title_contains: calcTitleSubstr,
        interactive_only: true,
        compact: true
      });
      assert.strictEqual(compactInheritSnap.ok, true, 'Fresh compact+interactive_only snapshot must succeed');
      const compactBtnLine = (compactInheritSnap.nodes || []).find(
        (n) => typeof n === 'string' && n.split('|')[1] === 'Button' && (n.includes('btn_uguale') || n.includes('btn_equals') || n.includes('btn_cinque') || n.includes('btn_five'))
      ) || (compactInheritSnap.nodes || [])[0];
      const compactResultRef = compactBtnLine ? compactBtnLine.split('|')[0] : null;
      assert.ok(compactResultRef, `Missing interactive node in compactInheritSnap: ${JSON.stringify(compactInheritSnap.nodes)}`);

      const { text: singleInheritText, data: singleInherit } = await mcp.callToolRaw('cu_run', {
        ref: compactResultRef,
        action: 'read_value',
        snapshot_after: true
      });
      assertCompactPayload(singleInheritText, singleInherit, 'cu_run(read_value, snapshot_after inherit compact)', snapAllowedFalse);
      assert.strictEqual(singleInherit.ok, true, `cu_run(read_value) failed: ${JSON.stringify(singleInherit)}`);
      assert.strictEqual(singleInherit.focus_stolen, false, 'cu_run(read_value) must not steal focus');
      assert.ok(
        singleInherit.snapshot_after && singleInherit.snapshot_after.ok === true && singleInherit.snapshot_after.node_count > 0,
        `cu_run single snapshot_after must succeed: ${JSON.stringify(singleInherit.snapshot_after)}`
      );
      assert.ok(
        singleInherit.snapshot_after.schema === 'ref|role|name|rect|act|val' ||
          singleInherit.snapshot_after.schema === '+/-/~ ref|role|name|rect|act|val',
        `single cu_run snapshot_after must inherit compact: true from source ref_id snapshot, got: ${singleInherit.snapshot_after.schema}`
      );
      assert.strictEqual(
        countNonInteractiveRoles(singleInherit.snapshot_after.nodes),
        0,
        `single cu_run snapshot_after must inherit interactive_only: true, got non-interactive: ${JSON.stringify((singleInherit.snapshot_after.nodes || []).filter((n) => typeof n === 'string' && !n.startsWith('- ') && (n.split('|')[1] === 'Group' || n.split('|')[1] === 'TitleBar')))}`
      );
      console.log(
        `[OK] cu_run(ref, snapshot_after: true) inherited interactive_only=true + compact=true (schema="${singleInherit.snapshot_after.schema}", nodes=${singleInherit.snapshot_after.node_count})`
      );

      // Flash-Lite Stress Test Case 1: cu_run with "ref" + title_contains + snapshot_after: true
      // Verifies: (a) buttons are really invoked and display changes (10 + 5 = 15), (b) snapshot_after inherits interactive_only: true + compact: true (< 80 nodes)
      const aliasSourceNodes = (singleInherit.snapshot_after.is_diff ? compactInheritSnap.nodes : singleInherit.snapshot_after.nodes) || [];
      const aliasRefPlusLine = aliasSourceNodes.find(
        (n) => typeof n === 'string' && n.startsWith('@s') && (n.includes('btn_piu|') || n.includes('btn_plus|'))
      );
      const aliasRefNum5Line = aliasSourceNodes.find(
        (n) => typeof n === 'string' && n.startsWith('@s') && (n.includes('btn_cinque|') || n.includes('btn_five|'))
      );
      const aliasRefEqLine = aliasSourceNodes.find(
        (n) => typeof n === 'string' && n.startsWith('@s') && (n.includes('btn_uguale|') || n.includes('btn_equals|'))
      );
      const aliasRefPlus = aliasRefPlusLine ? aliasRefPlusLine.split('|')[0] : iMul;
      const aliasRefNum5 = aliasRefNum5Line ? aliasRefNum5Line.split('|')[0] : iNum5;
      const aliasRefEq = aliasRefEqLine ? aliasRefEqLine.split('|')[0] : iEq;
      assert.ok(aliasRefPlus && aliasRefNum5 && aliasRefEq, 'Missing ref aliases for cu_run ref alias test');

      const { text: refAliasBatchText, data: refAliasBatch } = await mcp.callToolRaw('cu_run', {
        title_contains: calcTitleSubstr,
        snapshot_after: true,
        steps: [
          { op: 'invoke', ref: aliasRefPlus },
          { op: 'invoke', ref: aliasRefNum5 },
          { op: 'invoke', ref: aliasRefEq },
          { op: 'read_value', ref: refResults }
        ]
      });
      assertCompactPayload(refAliasBatchText, refAliasBatch, 'cu_run(ref alias + title_contains + snapshot_after)', snapAllowedFalse);
      assert.strictEqual(refAliasBatch.ok, true, `cu_run(ref alias) failed: ${JSON.stringify(refAliasBatch)}`);
      assert.strictEqual(refAliasBatch.focus_stolen, false, 'cu_run(ref alias) must not steal focus');
      const refAliasRead = refAliasBatch.results?.[refAliasBatch.results.length - 1] || {};
      assert.ok(
        String(refAliasRead.value ?? refAliasRead.val ?? refAliasRead.name ?? '').includes('15') ||
        String(refAliasRead.value ?? refAliasRead.val ?? refAliasRead.name ?? '').includes('50'),
        `Expected cu_run(ref alias) to change Calculator display to 15 (or 50), got: ${JSON.stringify(refAliasRead)}`
      );
      assert.ok(
        refAliasBatch.snapshot_after && refAliasBatch.snapshot_after.ok === true && refAliasBatch.snapshot_after.node_count > 0,
        `cu_run(ref alias) snapshot_after must succeed: ${JSON.stringify(refAliasBatch.snapshot_after)}`
      );
      assert.strictEqual(
        refAliasBatch.snapshot_after.schema,
        'ref|role|name|rect|act|val',
        'cu_run(ref alias + title_contains) snapshot_after must inherit compact: true'
      );
      assert.strictEqual(
        countNonInteractiveRoles(refAliasBatch.snapshot_after.nodes),
        0,
        'cu_run(ref alias + title_contains) snapshot_after must inherit interactive_only: true'
      );
      assert.ok(
        refAliasBatch.snapshot_after.node_count < 80,
        `cu_run(ref alias + title_contains) snapshot_after node_count (${refAliasBatch.snapshot_after.node_count}) must be < 80`
      );
      console.log(
        `[OK] cu_run(ref="@s...:btn_...", title_contains, snapshot_after: true) pressed buttons -> ${refAliasRead.value || refAliasRead.val} and inherited interactive_only+compact (${refAliasBatch.snapshot_after.node_count} nodes)`
      );

      // Flash-Lite Stress Test Case 2: cu_run with a step missing target ref_id/ref ({"op": "invoke"} with top-level title_contains)
      // Verifies it returns ok: false on the step and batch (failed: 1) instead of a silent false-positive ok: true on the window!
      const { data: missingTargetBatch } = await mcp.callToolRaw('cu_run', {
        title_contains: calcTitleSubstr,
        steps: [
          { op: 'invoke' }
        ]
      });
      assert.strictEqual(missingTargetBatch.ok, false, `cu_run with targetless step MUST return ok: false, got: ${JSON.stringify(missingTargetBatch)}`);
      assert.strictEqual(missingTargetBatch.failed, 1, `cu_run with targetless step MUST report failed: 1, got: ${JSON.stringify(missingTargetBatch)}`);
      assert.strictEqual(
        missingTargetBatch.results?.[0]?.ok,
        false,
        `Targetless step MUST return ok: false, got: ${JSON.stringify(missingTargetBatch.results?.[0])}`
      );
      assert.match(
        String(missingTargetBatch.results?.[0]?.error || missingTargetBatch.results?.[0]?.err || ''),
        /missing target ref_id/i,
        `Targetless step error message must mention missing target ref_id, got: ${JSON.stringify(missingTargetBatch.results?.[0])}`
      );
      console.log('[OK] cu_run({op:"invoke"} without ref_id/ref + title_contains) rejected targetless step with ok:false, failed:1 (no false positive)');

      // cu_screenshot window scope
      const { resp: shotWinResp, text: shotWinText, data: shotWin } = await mcp.callToolRaw('cu_screenshot', {
        hwnd: targetHwnd,
        scope: 'window',
        grid: true
      });
      const shotAllowedFalse = new Set(['ok', 'focus_stolen', 'inline_image_included', 'is_primary', 'truncated', 'is_diff', 'changed']);
      assertCompactPayload(shotWinText, shotWin, 'cu_screenshot(window)', shotAllowedFalse);
      assert.strictEqual(shotWin.ok, true, `cu_screenshot(window) failed: ${JSON.stringify(shotWin)}`);
      assert.strictEqual(shotWin.focus_stolen, false, 'cu_screenshot(window) must not steal focus');
      if (shotWin.inline_image_included) {
        assert.ok(shotWinResp.result.content.some((c) => c.type === 'image' && typeof c.data === 'string' && c.data.length > 0), 'Expected inline image block for window screenshot');
        console.log(`[OK] cu_screenshot(scope="window") returned inline image (${shotWin.width}x${shotWin.height})`);
      } else {
        assert.ok(shotWin.file_path && fs.existsSync(shotWin.file_path), `Window PNG missing: ${shotWin.file_path}`);
        console.log(`[OK] cu_screenshot(scope="window") saved ${shotWin.width}x${shotWin.height} -> ${shotWin.file_path}`);
      }

      // cu_screenshot virtual_desktop scope
      const { resp: shotDeskResp, text: shotDeskText, data: shotDesk } = await mcp.callToolRaw('cu_screenshot', {
        scope: 'virtual_desktop',
        grid: false
      });
      assertCompactPayload(shotDeskText, shotDesk, 'cu_screenshot(virtual_desktop)', shotAllowedFalse);
      assert.strictEqual(shotDesk.ok, true, `cu_screenshot(virtual_desktop) failed: ${JSON.stringify(shotDesk)}`);
      assert.strictEqual(shotDesk.focus_stolen, false, 'cu_screenshot(virtual_desktop) must not steal focus');
      if (shotDesk.inline_image_included) {
        assert.ok(shotDeskResp.result.content.some((c) => c.type === 'image' && typeof c.data === 'string' && c.data.length > 0), 'Expected inline image block for virtual_desktop screenshot');
        console.log('[OK] cu_screenshot(scope="virtual_desktop") returned inline image');
      } else {
        const deskPaths = collectScreenshotPaths(shotDesk);
        assert.ok(deskPaths.length > 0 && deskPaths.every((p) => fs.existsSync(p)), `Virtual desktop PNG missing: ${JSON.stringify(shotDesk)}`);
        console.log(`[OK] cu_screenshot(scope="virtual_desktop") saved -> ${deskPaths.join(', ')}`);
      }

      // cu_screenshot monitors scope
      const { resp: shotMonsResp, text: shotMonsText, data: shotMons } = await mcp.callToolRaw('cu_screenshot', {
        scope: 'monitors',
        grid: false
      });
      assertCompactPayload(shotMonsText, shotMons, 'cu_screenshot(monitors)', shotAllowedFalse);
      assert.strictEqual(shotMons.ok, true, `cu_screenshot(monitors) failed: ${JSON.stringify(shotMons)}`);
      assert.strictEqual(shotMons.focus_stolen, false, 'cu_screenshot(monitors) must not steal focus');
      const monPaths = collectScreenshotPaths(shotMons);
      if (shotMons.inline_image_included) {
        assert.ok(shotMonsResp.result.content.some((c) => c.type === 'image' && typeof c.data === 'string' && c.data.length > 0), 'Expected inline image block for monitors screenshot');
        console.log('[OK] cu_screenshot(scope="monitors") returned inline image');
      } else {
        assert.ok(monPaths.length > 0 && monPaths.every((p) => fs.existsSync(p)), `Monitors PNG missing: ${JSON.stringify(shotMons)}`);
        console.log(`[OK] cu_screenshot(scope="monitors") saved ${monPaths.length} monitor PNG(s)`);
      }

      // cu_inspect(mode: "ocr")
      const { text: ocrText, data: ocrRes } = await mcp.callToolRaw('cu_inspect', {
        mode: 'ocr',
        hwnd: targetHwnd
      });
      assertCompactPayload(ocrText, ocrRes, 'cu_inspect(mode="ocr")', snapAllowedFalse);
      assert.strictEqual(ocrRes.ok, true, `cu_inspect(mode="ocr") failed: ${JSON.stringify(ocrRes)}`);
      assert.strictEqual(ocrRes.focus_stolen, false, 'cu_inspect(mode="ocr") must not steal focus');
      console.log(`[OK] cu_inspect(mode="ocr") extracted ${ocrRes.line_count} line(s) in background`);

      // Direct C# Worker tests (bypassing mcp-server.mjs)
      const workerExe = status.build_meta?.exePath;
      assert.ok(workerExe && fs.existsSync(workerExe), `Worker exe missing for direct test: ${workerExe}`);
      const directWorker = new WorkerDirectHarness(workerExe);
      try {
        const directStatus = await directWorker.call('cu_status', {});
        assert.strictEqual(directStatus.ok, true, `Direct worker cu_status failed: ${JSON.stringify(directStatus)}`);
        assert.strictEqual(directStatus.auto_set_focus, 0, 'IUIAutomation2::AutoSetFocus MUST be 0');
        assert.strictEqual(directStatus.modules_count, 19, 'Direct worker cu_status must report modules_count === 19');
        assert.strictEqual(directStatus.stop_overlay_available, true, 'Direct worker cu_status must report stop_overlay_available === true');
        console.log(
          `[OK] Direct C# Worker cu_status verified AutoSetFocus===0, modules_count=${directStatus.modules_count}, stop_overlay_available=${directStatus.stop_overlay_available}`
        );
        const dSnapHex = await directWorker.call('cu_snapshot', {
          hwnd: targetHwnd,
          only_interactive: true
        });
        assert.strictEqual(dSnapHex.ok, true, `Direct worker cu_snapshot(hwnd=0x...) failed: ${JSON.stringify(dSnapHex)}`);
        assert.strictEqual(dSnapHex.focus_stolen, false, 'Direct worker cu_snapshot(hwnd) must not steal focus');
        assert.strictEqual(
          (dSnapHex.hwnd || '').toLowerCase(),
          targetHwnd.toLowerCase(),
          'Direct worker cu_snapshot(hwnd) must return matching hex hwnd'
        );

        const dSnapTitle = await directWorker.call('cu_snapshot', {
          title_contains: calcTitleSubstr,
          only_interactive: true
        });
        assert.strictEqual(dSnapTitle.ok, true, `Direct worker cu_snapshot(title_contains) failed: ${JSON.stringify(dSnapTitle)}`);
        assert.strictEqual(dSnapTitle.focus_stolen, false, 'Direct worker cu_snapshot(title_contains) must not steal focus');
        assert.ok(
          (dSnapTitle.nodes || []).some((n) => typeof n === 'string' && n.includes('CalculatorResults')),
          'Direct worker cu_snapshot(title_contains) must include CalculatorResults'
        );

        const dClearEntry = findRefByAid(dSnapHex.nodes, 'clearEntryButton');
        const dClear = findRefByAid(dSnapHex.nodes, 'clearButton');
        const dNum4 = findRefByAid(dSnapHex.nodes, 'num4Button');
        const dNum6 = findRefByAid(dSnapHex.nodes, 'num6Button');
        const dMul = findRefByAid(dSnapHex.nodes, 'multiplyButton');
        const dEq = findRefByAid(dSnapHex.nodes, 'equalButton');
        const dResults = findRefByAid(dSnapHex.nodes, 'CalculatorResults');
        assert.ok(dNum4 && dNum6 && dMul && dEq && dResults, 'Missing expected Calculator ref_ids in direct worker snapshot');

        const dClearActions = [];
        if (dClearEntry) dClearActions.push({ op: 'invoke', ref_id: dClearEntry, optional: true });
        if (dClear) dClearActions.push({ op: 'invoke', ref_id: dClear, optional: true });

        // Direct C# HandleBatch WITHOUT hwnd + actions alias + snapshot_after: true (4 * 6 = 24)
        const dBatch = await directWorker.call('cu_batch', {
          snapshot_after: true,
          snapshot_after_options: { only_interactive: true },
          actions: [
            ...dClearActions,
            { op: 'invoke', ref_id: dNum4 },
            { op: 'invoke', ref_id: dMul },
            { op: 'invoke', ref_id: dNum6 },
            { op: 'invoke', ref_id: dEq },
            { op: 'read_value', ref_id: dResults }
          ]
        });
        assert.strictEqual(dBatch.ok, true, `Direct worker cu_batch(actions, no hwnd) failed: ${JSON.stringify(dBatch)}`);
        assert.strictEqual(dBatch.focus_stolen, false, 'Direct worker cu_batch must not steal focus');
        assert.match(dBatch.hwnd || '', /^0x[0-9a-f]+$/i, 'Direct worker cu_batch must inherit hex hwnd from ref_id');
        const dRead = dBatch.results?.[dBatch.results.length - 1] || {};
        assert.ok(
          String(dRead.value ?? dRead.val ?? dRead.name ?? '').includes('24'),
          `Expected direct worker cu_batch read_value to contain 24, got: ${JSON.stringify(dRead)}`
        );
        assert.ok(
          dBatch.snapshot_after && dBatch.snapshot_after.ok === true && dBatch.snapshot_after.node_count > 0,
          `Direct worker cu_batch snapshot_after must succeed: ${JSON.stringify(dBatch.snapshot_after)}`
        );
        assert.ok(
          (dBatch.snapshot_after.nodes || []).some((n) => typeof n === 'string' && (n.includes('CalculatorResults') || n.includes('txt_calculator_results')) && n.includes('24')),
          'Direct worker cu_batch snapshot_after.nodes must reflect updated CalculatorResults (24)'
        );
        console.log(
          `[OK] Direct C# Worker (cu_snapshot hwnd/title_contains + HandleBatch actions/no-hwnd/snapshot_after=true -> 24) passed (hwnd=${dBatch.hwnd}, snapshot_after_nodes=${dBatch.snapshot_after.node_count})`
        );

        // Direct C# HandleAction with string steps (auto-forwarded to HandleBatch) + inherited only_interactive: true (2 * 9 = 18)
        const dSnapInherit = await directWorker.call('cu_snapshot', {
          hwnd: targetHwnd,
          only_interactive: true
        });
        assert.strictEqual(dSnapInherit.ok, true, 'Direct worker fresh only_interactive snapshot must succeed');
        const dInhClearEntry = findRefByAid(dSnapInherit.nodes, 'clearEntryButton');
        const dInhClear = findRefByAid(dSnapInherit.nodes, 'clearButton');
        const dInhNum2 = findRefByAid(dSnapInherit.nodes, 'num2Button');
        const dInhNum9 = findRefByAid(dSnapInherit.nodes, 'num9Button');
        const dInhMul = findRefByAid(dSnapInherit.nodes, 'multiplyButton');
        const dInhEq = findRefByAid(dSnapInherit.nodes, 'equalButton');
        assert.ok(dInhNum2 && dInhNum9 && dInhMul && dInhEq, 'Missing expected Calculator ref_ids in dSnapInherit');

        const dStringSteps = [];
        if (dInhClearEntry) dStringSteps.push(dInhClearEntry);
        if (dInhClear) dStringSteps.push(dInhClear);
        dStringSteps.push(dInhNum2, dInhMul, dInhNum9, dInhEq);

        const dActionBatch = await directWorker.call('cu_action', {
          steps: dStringSteps,
          snapshot_after: true
        });
        assert.strictEqual(dActionBatch.ok, true, `Direct worker cu_action(steps) failed: ${JSON.stringify(dActionBatch)}`);
        assert.strictEqual(dActionBatch.focus_stolen, false, 'Direct worker cu_action(steps) must not steal focus');
        assert.strictEqual(dActionBatch.steps_executed, dStringSteps.length, 'Direct worker cu_action(steps) must execute all string ref_id steps');
        assert.match(dActionBatch.hwnd || '', /^0x[0-9a-f]+$/i, 'Direct worker cu_action(steps) must inherit hex hwnd');
        assert.ok(
          dActionBatch.snapshot_after && dActionBatch.snapshot_after.ok === true && dActionBatch.snapshot_after.node_count > 0,
          `Direct worker cu_action(steps) snapshot_after must succeed: ${JSON.stringify(dActionBatch.snapshot_after)}`
        );
        assert.ok(
          (dActionBatch.snapshot_after.nodes || []).some((n) => typeof n === 'string' && (n.includes('CalculatorResults') || n.includes('txt_calculator_results')) && n.includes('18')),
          'Direct worker cu_action(steps) snapshot_after.nodes must reflect updated CalculatorResults (18)'
        );
        assert.strictEqual(
          countNonInteractiveRoles(dActionBatch.snapshot_after.nodes),
          0,
          'Direct worker cu_action(steps) snapshot_after must inherit only_interactive: true (no Group/TitleBar extra nodes)'
        );
        console.log(
          `[OK] Direct C# Worker HandleAction(steps=[string ref_ids], snapshot_after=true -> 18) inherited only_interactive=true (nodes=${dActionBatch.snapshot_after.node_count})`
        );

        // Direct C# HandleBatch with BARE semantic ref_ids (no @s<N>:, no hwnd) + snapshot_after: true (3 * 9 = 27)
        const dInhNum3 = findRefByAid(dSnapInherit.nodes, 'num3Button');
        const dBareSteps = [];
        if (dInhClearEntry) dBareSteps.push({ op: 'invoke', ref_id: stripSessionPrefix(dInhClearEntry), optional: true });
        if (dInhClear) dBareSteps.push({ op: 'invoke', ref_id: stripSessionPrefix(dInhClear), optional: true });
        dBareSteps.push(
          stripSessionPrefix(dInhNum3),
          { op: 'invoke', ref_id: stripSessionPrefix(dInhMul) },
          stripSessionPrefix(dInhNum9),
          { op: 'invoke', ref_id: stripSessionPrefix(dInhEq) },
          { op: 'read_value', ref_id: 'txt_calculator_results' }
        );
        const dBareBatch = await directWorker.call('cu_batch', {
          steps: dBareSteps,
          snapshot_after: true
        });
        assert.strictEqual(dBareBatch.ok, true, `Direct worker cu_batch(bare semantic ref_ids) failed: ${JSON.stringify(dBareBatch)}`);
        assert.strictEqual(dBareBatch.focus_stolen, false, 'Direct worker cu_batch(bare semantic ref_ids) must not steal focus');
        assert.match(dBareBatch.hwnd || '', /^0x[0-9a-f]+$/i, 'Direct worker cu_batch(bare semantic ref_ids) must infer hex hwnd');
        const dBareRead = dBareBatch.results?.[dBareBatch.results.length - 1] || {};
        assert.ok(
          String(dBareRead.value ?? dBareRead.val ?? dBareRead.name ?? '').includes('27'),
          `Expected direct worker cu_batch(bare semantic ref_ids) read_value to contain 27, got: ${JSON.stringify(dBareRead)}`
        );
        console.log(
          `[OK] Direct C# Worker HandleBatch(bare semantic ref_ids, no_hwnd, snapshot_after=true -> 27) passed (hwnd=${dBareBatch.hwnd})`
        );

        // Direct C# Worker: compact+only_interactive snapshot followed by cu_batch with "ref" alias + title_contains + snapshot_after: true
        const dSnapCompact = await directWorker.call('cu_snapshot', {
          title_contains: calcTitleSubstr,
          only_interactive: true,
          compact: true
        });
        assert.strictEqual(dSnapCompact.ok, true, 'Direct worker compact+only_interactive snapshot must succeed');
        const dDirectRefBatch = await directWorker.call('cu_batch', {
          title_contains: calcTitleSubstr,
          snapshot_after: true,
          steps: [
            ...(dInhClearEntry ? [{ op: 'invoke', ref: stripSessionPrefix(dInhClearEntry), optional: true }] : []),
            ...(dInhClear ? [{ op: 'invoke', ref: stripSessionPrefix(dInhClear), optional: true }] : []),
            { op: 'invoke', ref: stripSessionPrefix(dInhNum2) },
            { op: 'invoke', ref: stripSessionPrefix(dInhMul) },
            { op: 'invoke', ref: stripSessionPrefix(dInhNum3) },
            { op: 'invoke', ref: stripSessionPrefix(dInhEq) },
            { op: 'read_value', ref: 'txt_calculator_results' }
          ]
        });
        assert.strictEqual(dDirectRefBatch.ok, true, `Direct worker cu_batch(ref alias + title_contains) failed: ${JSON.stringify(dDirectRefBatch)}`);
        assert.strictEqual(dDirectRefBatch.focus_stolen, false, 'Direct worker cu_batch(ref alias) must not steal focus');
        const dDirectRefRead = dDirectRefBatch.results?.[dDirectRefBatch.results.length - 1] || {};
        assert.ok(
          String(dDirectRefRead.value ?? dDirectRefRead.val ?? dDirectRefRead.name ?? '').includes('6'),
          `Expected direct worker cu_batch(ref alias) read_value to contain 6, got: ${JSON.stringify(dDirectRefRead)}`
        );
        assert.strictEqual(
          dDirectRefBatch.snapshot_after?.schema,
          'ref|role|name|rect|act|val',
          'Direct worker cu_batch(title_contains + snapshot_after) must inherit compact: true via hwnd session fallback'
        );
        assert.strictEqual(
          countNonInteractiveRoles(dDirectRefBatch.snapshot_after?.nodes || []),
          0,
          'Direct worker cu_batch(title_contains + snapshot_after) must inherit only_interactive: true via hwnd session fallback'
        );
        assert.ok(
          (dDirectRefBatch.snapshot_after?.node_count || 999) < 80,
          `Direct worker snapshot_after node_count (${dDirectRefBatch.snapshot_after?.node_count}) must be < 80`
        );

        // Direct C# Worker: targetless step in cu_batch with title_contains must fail (ok: false, failed: 1)
        const dMissingTarget = await directWorker.call('cu_batch', {
          title_contains: calcTitleSubstr,
          steps: [
            { op: 'invoke' }
          ]
        });
        assert.strictEqual(dMissingTarget.ok, false, `Direct worker cu_batch with targetless step MUST return ok: false, got: ${JSON.stringify(dMissingTarget)}`);
        assert.strictEqual(dMissingTarget.failed, 1, `Direct worker cu_batch with targetless step MUST report failed: 1, got: ${JSON.stringify(dMissingTarget)}`);
        assert.strictEqual(dMissingTarget.results?.[0]?.ok, false, 'Direct worker targetless step MUST have ok: false');
        console.log(
          `[OK] Direct C# Worker (ref alias + hwnd session fallback for compact/only_interactive + targetless step rejection) passed`
        );

        // =====================================================================
        // 6B. Zero-Focus Watch & Reactive Trigger (cu_watch)
        // =====================================================================
        console.log('=== [6B/8] Testing cu_watch + Guardian Mode ===');

        // 1. Unit tests for extractNumericValue
        assert.strictEqual(extractNumericValue('Lo schermo è 12'), 12);
        assert.strictEqual(extractNumericValue('Display is 12'), 12);
        assert.strictEqual(extractNumericValue('Lo schermo è -1.250,5'), -1250.5);
        assert.strictEqual(extractNumericValue('Totale: € 45,00'), 45);
        assert.strictEqual(extractNumericValue('-1,250.5'), -1250.5);
        assert.strictEqual(extractNumericValue('Lo schermo è 1.250'), 1250);
        assert.strictEqual(extractNumericValue('Display is 1,250'), 1250);
        assert.strictEqual(extractNumericValue('0,25'), 0.25);
        assert.strictEqual(extractNumericValue('−42,75'), -42.75);
        console.log('[OK] extractNumericValue parser verified on IT/EN localized strings');

        // Prepare Calculator to 10 (= 1 0 =)
        const watchCalcHwnd = dSnapCompact.hwnd;
        const snapWatchPrep = await mcp.callTool('cu_inspect', {
          mode: 'snapshot',
          hwnd: watchCalcHwnd,
          interactive_only: true,
          compact: true
        });
        assert.strictEqual(snapWatchPrep.ok, true);
        const wSid = snapWatchPrep.snapshot_id;

        await mcp.callTool('cu_run', {
          steps: [
            `@${wSid}:btn_cancella`,
            `@${wSid}:btn_uno`,
            `@${wSid}:btn_zero`,
            `@${wSid}:btn_uguale`
          ]
        });

        // 2. Reactive Sensor Mode: cu_watch(condition: "changed") with settle_ms debounce
        const sensorPromise = mcp.callTool('cu_watch', {
          ref: `@${wSid}:txt_calculator_results`,
          condition: 'changed',
          interval_ms: 30,
          settle_ms: 150,
          timeout_ms: 4000
        });

        // Simulate user typing "2" then "5" rapidly within 60ms -> must settle on 25!
        setTimeout(async () => {
          try {
            await directWorker.call('cu_batch', {
              hwnd: watchCalcHwnd,
              snapshot_after: false,
              steps: [`@${wSid}:btn_cancella`, `@${wSid}:btn_due`]
            });
            setTimeout(async () => {
              await directWorker.call('cu_batch', {
                hwnd: watchCalcHwnd,
                snapshot_after: false,
                steps: [`@${wSid}:btn_cinque`]
              });
            }, 40);
          } catch (_e) {}
        }, 120);

        const sensorRes = await sensorPromise;
        assert.strictEqual(sensorRes.ok, true, 'cu_watch(changed) sensor must return ok: true');
        assert.strictEqual(sensorRes.matched, true, 'cu_watch(changed) sensor must match');
        assert.strictEqual(sensorRes.value_numeric, 25, `Debounce settle_ms must wait for '25' instead of firing on '2', got: ${JSON.stringify(sensorRes)}`);
        assert.strictEqual(sensorRes.focus_stolen, false, 'cu_watch(changed) must NOT steal focus');
        console.log(`[OK] cu_watch(condition: "changed") settled on 25 (${sensorRes.elapsed_ms} ms, focus_stolen: false)`);

        // 3. Mode 2: cu_watch with then_batch (when value becomes equals 40, add 5 =)
        const thenBatchPromise = mcp.callTool('cu_watch', {
          ref: 'txt_calculator_results',
          condition: 'equals',
          expected: 40,
          interval_ms: 30,
          settle_ms: 0,
          timeout_ms: 4000,
          then_batch: [
            `@${wSid}:btn_piu`,
            `@${wSid}:btn_cinque`,
            `@${wSid}:btn_uguale`
          ]
        });

        setTimeout(async () => {
          try {
            await directWorker.call('cu_batch', {
              hwnd: watchCalcHwnd,
              steps: [`@${wSid}:btn_cancella`, `@${wSid}:btn_quattro`, `@${wSid}:btn_zero`, `@${wSid}:btn_uguale`]
            });
          } catch (_e) {}
        }, 100);

        const thenBatchRes = await thenBatchPromise;
        assert.strictEqual(thenBatchRes.ok, true);
        assert.strictEqual(thenBatchRes.matched, true);
        assert.strictEqual(thenBatchRes.value_numeric, 45, `then_batch must immediately turn 40 into 45, got: ${JSON.stringify(thenBatchRes)}`);
        assert.strictEqual(thenBatchRes.focus_stolen, false);
        console.log(`[OK] cu_watch with then_batch executed locally -> 45 (reaction_ms: ${thenBatchRes.events?.[0]?.reaction_ms} ms)`);

        // 4. Mode 3: Universal Continuous Watch + then_batch (condition: "not_equals", expected: 10, duration_ms: 2800, max_triggers: 2)
        await mcp.callTool('cu_run', {
          steps: [`@${wSid}:btn_cancella`, `@${wSid}:btn_uno`, `@${wSid}:btn_zero`, `@${wSid}:btn_uguale`]
        });

        const guardianPromise = mcp.callTool('cu_watch', {
          title_contains: calcTitleSubstr,
          ref: 'txt_calculator_results',
          condition: 'not_equals',
          expected: 10,
          interval_ms: 30,
          settle_ms: 120,
          duration_ms: 2800,
          max_triggers: 2,
          then_batch: [
            `@${wSid}:btn_cancella`,
            `@${wSid}:btn_uno`,
            `@${wSid}:btn_zero`,
            `@${wSid}:btn_uguale`
          ]
        });

        // Perturbation 1 at t=150ms: change Calculator to 7 (=) -> then_batch resets it to 10
        setTimeout(async () => {
          try {
            await directWorker.call('cu_batch', {
              hwnd: watchCalcHwnd,
              snapshot_after: false,
              steps: [`@${wSid}:btn_cancella`, `@${wSid}:btn_sette`, `@${wSid}:btn_uguale`]
            });
          } catch (_e) {}
        }, 150);

        // Perturbation 2 at t=1200ms (after perturbation 1 then_batch + snapshot_after completes): multi-digit typing "2" then "5" (= 25) -> settle_ms waits for 25, then_batch resets it to 10
        setTimeout(async () => {
          try {
            await directWorker.call('cu_batch', {
              hwnd: watchCalcHwnd,
              snapshot_after: false,
              steps: [`@${wSid}:btn_cancella`, `@${wSid}:btn_due`]
            });
            setTimeout(async () => {
              await directWorker.call('cu_batch', {
                hwnd: watchCalcHwnd,
                snapshot_after: false,
                steps: [`@${wSid}:btn_cinque`, `@${wSid}:btn_uguale`]
              });
            }, 35);
          } catch (_e) {}
        }, 1200);

        const guardianRes = await guardianPromise;
        assert.strictEqual(guardianRes.ok, true, `Continuous cu_watch must return ok: true, got: ${JSON.stringify(guardianRes)}`);
        assert.strictEqual(guardianRes.matched, true, 'Continuous cu_watch must match perturbations');
        assert.strictEqual(guardianRes.value_numeric, 10, `Continuous cu_watch must leave Calculator at 10, got: ${guardianRes.value_numeric}`);
        assert.strictEqual(guardianRes.focus_stolen, false, 'Continuous cu_watch must NOT steal focus');
        assert.strictEqual(guardianRes.events?.length, 2, `Continuous cu_watch with max_triggers=2 must record 2 events, got: ${JSON.stringify(guardianRes.events)}`);
        assert.strictEqual(guardianRes.events[0].value_numeric_detected, 7, 'First event must detect 7');
        assert.strictEqual(guardianRes.events[1].value_numeric_detected, 25, 'Second event must settle on 25 before reacting');
        for (const ev of guardianRes.events) {
          assert.strictEqual(ev.value_numeric_restored, 10, `Each event must restore 10 via then_batch, got: ${JSON.stringify(ev)}`);
          assert.strictEqual(ev.focus_stolen, false, 'Event must have focus_stolen: false');
          assert.ok(ev.reaction_ms <= 1000, `Reaction latency (${ev.reaction_ms}ms) must be <= 1000ms (includes HandleBatch default snapshot_after)`);
        }
        console.log(
          `[OK] Continuous Watch + then_batch (condition: "not_equals", expected: 10, max_triggers: 2) intercepted ${guardianRes.events.length} changes (7->10 in ${guardianRes.events[0].reaction_ms}ms; 25->10 in ${guardianRes.events[1].reaction_ms}ms, focus_stolen: false)`
        );

        // =====================================================================
        // 6C. Extended Mouse/Keyboard Actions, Safe Drafts & Panic Stop Tests
        // =====================================================================
        console.log('=== [6C/8] Testing double_click_at, right_click_at, drag_and_drop, mouse_wheel, ESC Suppression, Safe Drafts & Panic Stop ===');

        // 1. Verify 19 C# modular files (incl. 4 src/Facilitator/*.cs & 3 src/Scripting/*.cs) & StopOverlay.exe existence
        const pluginRootDir = path.resolve(__dirname, '..');
        const expectedModules = [
          'src/Core/Program.cs',
          'src/Engine/WorkerEngine.cs',
          'src/Engine/InputLockGuard.cs',
          'src/Engine/PolicyGuard.cs',
          'src/Interop/NativeMethods.cs',
          'src/Interop/UiaCom.cs',
          'src/Snapshot/SnapshotWalker.cs',
          'src/Actions/ActionDispatcher.cs',
          'src/Actions/MouseKeyboardDispatcher.cs',
          'src/Scripting/ComScriptEngine.cs',
          'src/Scripting/ScriptDirectiveEngine.cs',
          'src/Scripting/PersistentPowerShellRunner.cs',
          'src/Sensors/WatchEngine.cs',
          'src/Telemetry/FocusTelemetry.cs'
        ];
        for (const relMod of expectedModules) {
          const fullMod = path.join(pluginRootDir, relMod);
          assert.ok(fs.existsSync(fullMod), `Missing modular C# file: ${relMod}`);
        }
        const facilitatorDir = path.join(pluginRootDir, 'src', 'Facilitator');
        assert.ok(fs.existsSync(facilitatorDir), 'Missing src/Facilitator/ directory');
        const facilitatorCsFiles = fs.readdirSync(facilitatorDir).filter((f) => f.toLowerCase().endsWith('.cs'));
        assert.strictEqual(
          facilitatorCsFiles.length,
          4,
          `Expected 4 C# modules under src/Facilitator/, got ${facilitatorCsFiles.length}: ${facilitatorCsFiles.join(', ')}`
        );
        assert.ok(
          !fs.existsSync(path.join(pluginRootDir, 'src', 'ComputerUseWorker.cs')),
          'Monolithic src/ComputerUseWorker.cs must be removed'
        );
        const stopOverlayPrebuilt = path.join(pluginRootDir, 'bin', 'prebuilt', 'StopOverlay.exe');
        const stopOverlayCache = path.join(pluginRootDir, 'bin', 'cache', 'StopOverlay.exe');
        assert.ok(fs.existsSync(stopOverlayPrebuilt), 'bin/prebuilt/StopOverlay.exe must exist');
        assert.ok(fs.existsSync(stopOverlayCache), 'bin/cache/StopOverlay.exe must exist');
        assert.strictEqual(directStatus.modules_count, 19, 'cu_status must report modules_count === 19');
        assert.strictEqual(directStatus.stop_overlay_available, true, 'cu_status must report stop_overlay_available === true');

        // Run StopOverlay.exe --self-test and verify coordinate persistence in utente/config/overlay_pos.json
        const selfTestOverlay = spawnSync(stopOverlayPrebuilt, ['--self-test'], {
          cwd: pluginRootDir,
          windowsHide: true,
          timeout: 5000
        });
        assert.strictEqual(selfTestOverlay.status, 0, 'StopOverlay.exe --self-test must exit with code 0');
        const overlayPosPath = path.resolve(pluginRootDir, '..', '..', '..', 'utente', 'config', 'overlay_pos.json');
        assert.ok(fs.existsSync(overlayPosPath), `Expected overlay_pos.json at ${overlayPosPath}`);
        const overlayPosData = JSON.parse(fs.readFileSync(overlayPosPath, 'utf8'));
        const expectedCorners = ['top-left', 'top-right', 'bottom-left', 'bottom-right'];
        for (const corner of expectedCorners) {
          const entry = overlayPosData[corner];
          assert.ok(entry && typeof entry === 'object', `overlay_pos.json must contain corner '${corner}'`);
          assert.strictEqual(typeof entry.x, 'number', `overlay_pos.json[${corner}] must contain numeric x`);
          assert.strictEqual(typeof entry.y, 'number', `overlay_pos.json[${corner}] must contain numeric y`);
          assert.strictEqual(typeof entry.visible, 'boolean', `overlay_pos.json[${corner}] must contain boolean visible`);
        }
        const cornerSummary = expectedCorners
          .map(c => `${c}=(${overlayPosData[c].x},${overlayPosData[c].y},vis=${overlayPosData[c].visible})`)
          .join(', ');
        console.log(`[OK] 19 C# modules + StopOverlay.exe verified (overlay_pos.json: ${cornerSummary})`);

        // 2. double_click_at
        const dblRes = await mcp.callTool('cu_run', {
          hwnd: targetHwnd,
          action: 'double_click_at',
          x: 80,
          y: 120
        });
        assert.strictEqual(dblRes.ok, true, `double_click_at failed: ${JSON.stringify(dblRes)}`);
        assert.strictEqual(dblRes.focus_stolen, false, 'double_click_at must not steal focus');
        assert.strictEqual(dblRes.method_used, 'Win32_PostMessage_DoubleClickAt');
        console.log(`[OK] double_click_at verified (${dblRes.method_used}, focus_stolen=${dblRes.focus_stolen})`);

        // 3. right_click_at
        const rclickRes = await mcp.callTool('cu_run', {
          hwnd: targetHwnd,
          action: 'right_click_at',
          x: 80,
          y: 120
        });
        assert.strictEqual(rclickRes.ok, true, `right_click_at failed: ${JSON.stringify(rclickRes)}`);
        assert.strictEqual(rclickRes.focus_stolen, false, 'right_click_at must not steal focus');
        assert.strictEqual(rclickRes.method_used, 'Win32_PostMessage_RightClickAt_WM_CONTEXTMENU');
        console.log(`[OK] right_click_at verified (${rclickRes.method_used}, focus_stolen=${rclickRes.focus_stolen})`);

        // 4. drag_and_drop
        const dragRes = await mcp.callTool('cu_run', {
          hwnd: targetHwnd,
          action: 'drag_and_drop',
          x: 60,
          y: 150,
          x2: 160,
          y2: 180,
          steps: 6
        });
        assert.strictEqual(dragRes.ok, true, `drag_and_drop failed: ${JSON.stringify(dragRes)}`);
        assert.strictEqual(dragRes.focus_stolen, false, 'drag_and_drop must not steal focus');
        assert.strictEqual(dragRes.method_used, 'Win32_PostMessage_DragAndDrop');
        assert.strictEqual(dragRes.from_x, 60);
        assert.strictEqual(dragRes.to_x, 160);
        assert.strictEqual(dragRes.steps, 6);
        console.log(`[OK] drag_and_drop verified (${dragRes.from_x},${dragRes.from_y} -> ${dragRes.to_x},${dragRes.to_y} in ${dragRes.steps} steps, focus_stolen=${dragRes.focus_stolen})`);

        // 5. mouse_wheel
        const wheelRes = await mcp.callTool('cu_run', {
          hwnd: targetHwnd,
          action: 'mouse_wheel',
          x: 100,
          y: 150,
          delta: -120
        });
        assert.strictEqual(wheelRes.ok, true, `mouse_wheel failed: ${JSON.stringify(wheelRes)}`);
        assert.strictEqual(wheelRes.focus_stolen, false, 'mouse_wheel must not steal focus');
        assert.strictEqual(wheelRes.method_used, 'Win32_PostMessage_WM_MOUSEWHEEL');
        assert.strictEqual(wheelRes.delta, -120);
        console.log(`[OK] mouse_wheel verified (delta=${wheelRes.delta}, method=${wheelRes.method_used}, focus_stolen=${wheelRes.focus_stolen})`);

        // 6. send_keys_post with {ESC} and SuppressionEscHook
        const escKeyRes = await mcp.callTool('cu_run', {
          hwnd: targetHwnd,
          action: 'send_keys_post',
          text: '{ESC}'
        });
        assert.strictEqual(escKeyRes.ok, true, `send_keys_post({ESC}) failed: ${JSON.stringify(escKeyRes)}`);
        assert.strictEqual(escKeyRes.esc_hook_suppressed, true, 'send_keys_post({ESC}) must activate SuppressionEscHook');
        assert.strictEqual(escKeyRes.focus_stolen, false);
        console.log('[OK] send_keys_post("{ESC}") activated SuppressionEscHook without triggering Panic Stop');

        // 7. Safe Drafts by Default Guardrail check
        const { resp: safeDraftResp, data: safeDraftData } = await mcp.callToolRaw('cu_run', {
          hwnd: targetHwnd,
          action: 'invoke',
          name: 'Conferma Pagamento'
        });
        assert.strictEqual(safeDraftResp.result.isError, true, 'Safe Drafts guardrail must return isError=true');
        assert.strictEqual(safeDraftData.ok, false, 'Safe Drafts guardrail must return ok=false');
        assert.strictEqual(safeDraftData.safe_draft_blocked, true, 'Safe Drafts guardrail must set safe_draft_blocked=true');
        assert.strictEqual(safeDraftData.requires_confirmation, 'confirm_critical_action');
        console.log(`[OK] Safe Drafts by Default guardrail blocked critical action "Conferma Pagamento" (safe_draft_blocked=true)`);

        // 8. Panic / Stop immediate abort check (< 10ms abort mid-batch)
        const { data: panicBatchData } = await mcp.callToolRaw('cu_run', {
          hwnd: targetHwnd,
          panic_after_step: 0,
          steps: [
            { op: 'sleep_ms', sleep_ms: 10 },
            { op: 'sleep_ms', sleep_ms: 500 }
          ]
        });
        assert.strictEqual(panicBatchData.ok, false, 'Aborted batch must return ok=false');
        assert.strictEqual(panicBatchData.status, 'aborted', 'Aborted batch must return status="aborted"');
        assert.strictEqual(panicBatchData.stopped_by_user, true, 'Aborted batch must return stopped_by_user=true');
        assert.strictEqual(panicBatchData.reason, 'PANIC_STOP_TRIGGERED', 'Aborted batch must return reason="PANIC_STOP_TRIGGERED"');
        assert.strictEqual(panicBatchData.steps_executed, 1, 'Aborted batch after step 0 must stop before step 1');
        console.log(`[OK] Panic/Stop system aborted cu_run(steps) immediately after step 0 (status="${panicBatchData.status}", reason="${panicBatchData.reason}")`);
      } finally {
        await directWorker.close();
      }
    } else {
      assert.fail('Calculator window with active UIA tree not found on this desktop session');
    }
  } finally {
    if (uwpDebugEnabled) {
      setUwpCalcDebug('disable');
    }
  }
  } else {
    console.log('[SKIP GUI] Skipping Section 6/6B/6C (Calculator, cu_watch, StopOverlay & extended GUI tests)');
  }

  // 6D. Keyboard+Mouse Combos, Composable Batch Primitives & Windows Shell Targets
  console.log('=== [6D] Testing v2.2.0 Schemas, Rejected Primitives, Shell Targets & Batched Combos ===');

  // 6D.1 Schema & enum assertions for the 6 consolidated Eager tools
  const toolsByName = new Map((listResp.result?.tools || []).map((t) => [t.name, t]));
  const obsProps = toolsByName.get('cu_observe')?.inputSchema?.properties || {};
  assert.ok(
    obsProps.include_shell && obsProps.include_status && obsProps.rebuild && obsProps.session,
    'cu_observe must expose include_shell, include_status, rebuild & session'
  );
  const inspectProps = toolsByName.get('cu_inspect')?.inputSchema?.properties || {};
  assert.ok(
    inspectProps.mode && inspectProps.shell_target && inspectProps.diff && inspectProps.max_bytes && inspectProps.session,
    'cu_inspect must expose mode, shell_target, diff, max_bytes & session'
  );
  const runSchema = toolsByName.get('cu_run')?.inputSchema?.properties || {};
  const runEnum = runSchema.action?.enum || [];
  for (const reqOp of ['invoke', 'toggle', 'set_value', 'click', 'drag_and_drop', 'mouse_wheel', 'physical_click', 'physical_type', 'expect', 'wait_el']) {
    assert.ok(runEnum.includes(reqOp), `cu_run action enum must include ${reqOp}`);
  }
  for (const reqProp of ['ops', 'steps', 'modifiers', 'button', 'hold_ms', 'keep_popup_open', 'shell_target', 'atomic_physical', 'session']) {
    assert.ok(runSchema[reqProp], `cu_run schema must expose ${reqProp}`);
  }
  const scriptProps = toolsByName.get('cu_script')?.inputSchema?.properties || {};
  assert.ok(scriptProps.mode && scriptProps.name && scriptProps.app, 'cu_script must expose mode, name, app');
  const watchProps = toolsByName.get('cu_watch')?.inputSchema?.properties || {};
  assert.ok(watchProps.condition && watchProps.then_ops && watchProps.then_batch && watchProps.session, 'cu_watch must expose condition, then_ops, then_batch, session');
  console.log('[OK] 6D.1 All 6 consolidated v2.2.0 MCP tool schemas verified (ops DSL v2, diff, Shell targets, cu_script, session)');

  // 6D.2 Reject standalone key_down / mouse_down outside cu_run(steps)
  const { resp: kdResp, data: kdData } = await mcp.callToolRaw('cu_run', {
    action: 'key_down',
    key: 'Shift'
  });
  assert.ok(kdResp.result?.isError === true || kdData.ok === false, 'Standalone key_down outside cu_run(steps) must be rejected');
  assert.ok(
    /cu_batch|cu_run/i.test(String(kdData.error || kdData.recovery_hint || '')),
    `Standalone key_down error should mention cu_run/cu_batch, got: ${JSON.stringify(kdData)}`
  );

  const { resp: mdResp, data: mdData } = await mcp.callToolRaw('cu_run', {
    action: 'mouse_down',
    x: 50,
    y: 50,
    is_screen_coords: true
  });
  assert.ok(mdResp.result?.isError === true || mdData.ok === false, 'Standalone mouse_down outside cu_run(steps) must be rejected');
  assert.ok(
    /cu_batch|cu_run/i.test(String(mdData.error || mdData.recovery_hint || '')),
    `Standalone mouse_down error should mention cu_run/cu_batch, got: ${JSON.stringify(mdData)}`
  );
  console.log('[OK] 6D.2 Standalone key_down and mouse_down safely rejected outside cu_run(steps)');

  // 6D.3 Shell cu_observe(include_shell: true) + desktop & taskbar cu_inspect snapshots
  const shellObs = await mcp.callTool('cu_observe', { include_shell: true, include_suite: false });
  assert.strictEqual(shellObs.ok, true, `cu_observe(include_shell=true) failed: ${JSON.stringify(shellObs)}`);
  const shellZLines = shellObs.windows_z_order || [];
  assert.ok(
    shellZLines.some((w) => w.includes('Shell_TrayWnd') || w.toLowerCase().includes('explorer')),
    'cu_observe(include_shell=true) must include Shell surfaces'
  );

  const deskSnap = await mcp.callTool('cu_inspect', {
    mode: 'snapshot',
    shell_target: 'desktop',
    interactive_only: true,
    compact: true,
    max_depth: 3,
    max_nodes: 20
  });
  assert.strictEqual(deskSnap.ok, true, `cu_inspect(shell_target="desktop") failed: ${JSON.stringify(deskSnap)}`);
  assert.ok(
    deskSnap.class_name === 'Progman' || deskSnap.class_name === 'WorkerW',
    `Expected desktop class Progman/WorkerW, got ${deskSnap.class_name}`
  );

  const tbSnap = await mcp.callTool('cu_inspect', {
    mode: 'snapshot',
    shell_target: 'taskbar',
    interactive_only: true,
    compact: true,
    max_depth: 10,
    max_nodes: 40
  });
  assert.strictEqual(tbSnap.ok, true, `cu_inspect(shell_target="taskbar") failed: ${JSON.stringify(tbSnap)}`);
  assert.strictEqual(tbSnap.class_name, 'Shell_TrayWnd', `Expected taskbar class Shell_TrayWnd, got ${tbSnap.class_name}`);
  assert.ok(Array.isArray(tbSnap.nodes) && tbSnap.nodes.length > 0, 'Taskbar snapshot must return interactive nodes');
  console.log(
    `[OK] 6D.3 Shell surfaces verified (desktop=${deskSnap.class_name} nodes=${deskSnap.node_count}, taskbar=${tbSnap.class_name} nodes=${tbSnap.node_count})`
  );

  // 6D.4 WinForms Event-Recorder Canvas: 7 batched keyboard+mouse combo scenarios + GetAsyncKeyState check
  if (RUN_GUI) {
  const tmpId = `${Date.now()}_${process.pid}`;
  const psScriptPath = path.join(os.tmpdir(), `cu_combo_canvas_${tmpId}.ps1`);
  const logPath = path.join(os.tmpdir(), `cu_combo_events_${tmpId}.jsonl`);
  const canvasTitle = `CU_Combo_Test_Canvas_${tmpId}`;
  let canvasProc = null;

  const psCanvasCode = `
Add-Type -ReferencedAssemblies System.Windows.Forms,System.Drawing -TypeDefinition @"
using System;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;

public static class CuComboHost
{
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr OpenDesktopW(string lpszDesktop, uint dwFlags, bool fInherit, uint dwDesiredAccess);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern IntPtr OpenInputDesktop(uint dwFlags, bool fInherit, uint dwDesiredAccess);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool SetThreadDesktop(IntPtr hDesktop);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool CloseDesktop(IntPtr hDesktop);

    [DllImport("user32.dll")]
    private static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

    private static string CleanVal(string s)
    {
        if (s == null) return "";
        return s.Replace(((char)92).ToString(), "_").Replace(((char)34).ToString(), "'");
    }

    private static void LogEvt(StreamWriter sw, object gate, string t, string btn, int x, int y, int delta)
    {
        string mods = CleanVal(Control.ModifierKeys.ToString());
        string q = ((char)34).ToString();
        string line = "{" + q + "type" + q + ":" + q + CleanVal(t) + q +
                      "," + q + "button" + q + ":" + q + CleanVal(btn) + q +
                      "," + q + "modifiers" + q + ":" + q + mods + q +
                      "," + q + "x" + q + ":" + x +
                      "," + q + "y" + q + ":" + y +
                      "," + q + "delta" + q + ":" + delta + "}";
        lock (gate)
        {
            sw.WriteLine(line);
            sw.Flush();
        }
    }

    public static void Run(string title, string logFile)
    {
        Thread t = new Thread(delegate()
        {
            IntPtr hDesk = OpenDesktopW("default", 0, false, 0x01FF);
            if (hDesk == IntPtr.Zero) hDesk = OpenInputDesktop(0, false, 0x01FF);
            if (hDesk != IntPtr.Zero) SetThreadDesktop(hDesk);

            StreamWriter sw = new StreamWriter(logFile, false, Encoding.UTF8);
            object gate = new object();
            Form form = new Form();
            try
            {
                form.Text = title;
                form.Size = new Size(520, 420);
                form.StartPosition = FormStartPosition.Manual;
                form.Location = new Point(220, 140);
                form.FormBorderStyle = FormBorderStyle.FixedSingle;
                form.ShowInTaskbar = true;
                form.KeyPreview = true;

                form.MouseDown += delegate(object s, MouseEventArgs e) { LogEvt(sw, gate, "mouse_down", e.Button.ToString(), e.X, e.Y, 0); };
                form.MouseMove += delegate(object s, MouseEventArgs e)
                {
                    if (e.Button != MouseButtons.None)
                    {
                        LogEvt(sw, gate, "mouse_move", e.Button.ToString(), e.X, e.Y, 0);
                    }
                };
                form.MouseUp += delegate(object s, MouseEventArgs e) { LogEvt(sw, gate, "mouse_up", e.Button.ToString(), e.X, e.Y, 0); };
                form.MouseWheel += delegate(object s, MouseEventArgs e) { LogEvt(sw, gate, "mouse_wheel", "None", e.X, e.Y, e.Delta); };
                form.KeyDown += delegate(object s, KeyEventArgs e) { LogEvt(sw, gate, "key_down", e.KeyCode.ToString(), 0, 0, 0); };
                form.KeyUp += delegate(object s, KeyEventArgs e) { LogEvt(sw, gate, "key_up", e.KeyCode.ToString(), 0, 0, 0); };
                form.FormClosed += delegate(object s, FormClosedEventArgs e) { Application.ExitThread(); };

                IntPtr handle = form.Handle;
                form.Show();
                ShowWindow(handle, 8);
                Application.Run();
            }
            finally
            {
                sw.Dispose();
                if (hDesk != IntPtr.Zero) CloseDesktop(hDesk);
            }
        });
        t.SetApartmentState(ApartmentState.STA);
        t.Start();
        t.Join();
    }
}
"@
[CuComboHost]::Run('${canvasTitle}', '${logPath.replace(/'/g, "''")}')
`;

  function readCanvasEvents() {
    if (!fs.existsSync(logPath)) return [];
    return fs
      .readFileSync(logPath, 'utf8')
      .replace(/^\uFEFF/, '')
      .split(/\r?\n/)
      .map((l) => l.replace(/^\uFEFF/, '').trim())
      .filter(Boolean)
      .map((l) => JSON.parse(l));
  }

  async function waitForEvents(minCount, timeoutMs = 2500) {
    const start = Date.now();
    while (Date.now() - start < timeoutMs) {
      const evts = readCanvasEvents();
      if (evts.length >= minCount) return evts;
      await new Promise((r) => setTimeout(r, 40));
    }
    return readCanvasEvents();
  }

  let canvasStderr = '';
  try {
    fs.writeFileSync(psScriptPath, psCanvasCode, 'utf8');
    canvasProc = spawn(
      'powershell',
      ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-STA', '-File', psScriptPath],
      { stdio: ['ignore', 'ignore', 'pipe'], windowsHide: true }
    );
    canvasProc.stderr.on('data', (d) => {
      canvasStderr += d.toString();
    });

    let canvasHwnd = null;
    for (let attempt = 0; attempt < 50; attempt++) {
      await new Promise((r) => setTimeout(r, 150));
      const obsCanvas = await mcp.callTool('cu_observe', { include_suite: false });
      const parsed = (obsCanvas.windows_z_order || []).map(parseCompactZWindow);
      const match = parsed.find((w) => w.title === canvasTitle);
      if (match) {
        canvasHwnd = match.hwnd;
        break;
      }
    }
    assert.ok(canvasHwnd, `${canvasTitle} WinForms window failed to appear within timeout (stderr=${canvasStderr})`);
    await new Promise((r) => setTimeout(r, 200));

    // Scenario 1: Shift+Click in batch
    let startIdx = readCanvasEvents().length;
    const s1 = await mcp.callTool('cu_run', {
      hwnd: canvasHwnd,
      atomic_physical: true,
      snapshot_after: false,
      steps: [{ action: 'click', x: 140, y: 140, modifiers: ['shift'] }]
    });
    assert.strictEqual(s1.ok, true, `Scenario 1 Shift+Click failed: ${JSON.stringify(s1)}`);
    let evts = (await waitForEvents(startIdx + 2)).slice(startIdx);
    assert.ok(
      evts.some((e) => e.type === 'mouse_down' && e.button === 'Left' && e.modifiers.includes('Shift')),
      `Scenario 1 expected Left mouse_down with Shift, got: ${JSON.stringify(evts)}`
    );
    assert.ok(
      evts.some((e) => e.type === 'mouse_up' && e.button === 'Left'),
      `Scenario 1 expected Left mouse_up, got: ${JSON.stringify(evts)}`
    );

    // Scenario 2: Ctrl+LeftDrag
    startIdx = readCanvasEvents().length;
    const s2 = await mcp.callTool('cu_run', {
      hwnd: canvasHwnd,
      atomic_physical: true,
      snapshot_after: false,
      steps: [
        {
          action: 'drag_and_drop',
          x: 120,
          y: 160,
          to_x: 240,
          to_y: 200,
          steps: 5,
          use_physical_drag: true,
          modifiers: ['ctrl']
        }
      ]
    });
    assert.strictEqual(s2.ok, true, `Scenario 2 Ctrl+LeftDrag failed: ${JSON.stringify(s2)}`);
    evts = (await waitForEvents(startIdx + 3)).slice(startIdx);
    assert.ok(
      evts.some((e) => e.type === 'mouse_down' && e.button === 'Left' && e.modifiers.includes('Control')),
      `Scenario 2 expected Left mouse_down with Control, got: ${JSON.stringify(evts)}`
    );
    assert.ok(
      evts.some((e) => e.type === 'mouse_move' && e.button === 'Left') &&
        evts.some((e) => e.type === 'mouse_up' && e.button === 'Left'),
      `Scenario 2 expected Left mouse_move & mouse_up, got: ${JSON.stringify(evts)}`
    );

    // Scenario 3: Shift+MiddleDrag
    startIdx = readCanvasEvents().length;
    const s3 = await mcp.callTool('cu_run', {
      hwnd: canvasHwnd,
      atomic_physical: true,
      snapshot_after: false,
      steps: [
        {
          action: 'drag_and_drop',
          x: 150,
          y: 180,
          to_x: 280,
          to_y: 220,
          steps: 5,
          button: 'middle',
          modifiers: ['shift']
        }
      ]
    });
    assert.strictEqual(s3.ok, true, `Scenario 3 Shift+MiddleDrag failed: ${JSON.stringify(s3)}`);
    evts = (await waitForEvents(startIdx + 3)).slice(startIdx);
    assert.ok(
      evts.some((e) => e.type === 'mouse_down' && e.button === 'Middle' && e.modifiers.includes('Shift')),
      `Scenario 3 expected Middle mouse_down with Shift, got: ${JSON.stringify(evts)}`
    );
    assert.ok(
      evts.some((e) => e.type === 'mouse_move' && e.button === 'Middle') &&
        evts.some((e) => e.type === 'mouse_up' && e.button === 'Middle'),
      `Scenario 3 expected Middle mouse_move & mouse_up, got: ${JSON.stringify(evts)}`
    );

    // Scenario 4: Ctrl+Shift+Polyline (points array)
    startIdx = readCanvasEvents().length;
    const s4 = await mcp.callTool('cu_run', {
      hwnd: canvasHwnd,
      atomic_physical: true,
      snapshot_after: false,
      steps: [
        {
          action: 'drag_and_drop',
          points: [
            { x: 100, y: 120 },
            { x: 240, y: 130 },
            { x: 240, y: 270 }
          ],
          steps: 4,
          modifiers: ['ctrl', 'shift']
        }
      ]
    });
    assert.strictEqual(s4.ok, true, `Scenario 4 Ctrl+Shift+Polyline failed: ${JSON.stringify(s4)}`);
    evts = (await waitForEvents(startIdx + 5)).slice(startIdx);
    assert.ok(
      evts.some(
        (e) =>
          e.type === 'mouse_down' &&
          e.button === 'Left' &&
          e.modifiers.includes('Control') &&
          e.modifiers.includes('Shift')
      ),
      `Scenario 4 expected Left mouse_down with Control+Shift, got: ${JSON.stringify(evts)}`
    );
    assert.ok(
      evts.some((e) => e.type === 'mouse_move' && e.x >= 200 && e.y <= 140),
      `Scenario 4 expected intermediate polyline waypoint near (240,130), got: ${JSON.stringify(evts)}`
    );

    // Scenario 5: Composable key_down("Shift") -> multiple click_at (implicit held-span!) -> key_up("Shift")
    startIdx = readCanvasEvents().length;
    const s5 = await mcp.callTool('cu_run', {
      hwnd: canvasHwnd,
      snapshot_after: false,
      steps: [
        { action: 'key_down', key: 'Shift' },
        { action: 'click', x: 130, y: 150 },
        { action: 'click', x: 190, y: 190 },
        { action: 'key_up', key: 'Shift' }
      ]
    });
    assert.strictEqual(s5.ok, true, `Scenario 5 key_down->clicks->key_up failed: ${JSON.stringify(s5)}`);
    evts = (await waitForEvents(startIdx + 4)).slice(startIdx);
    const s5ShiftDowns = evts.filter(
      (e) => e.type === 'mouse_down' && e.button === 'Left' && e.modifiers.includes('Shift')
    );
    assert.strictEqual(
      s5ShiftDowns.length,
      2,
      `Scenario 5 expected 2 Left mouse_down events while Shift held, got ${s5ShiftDowns.length}: ${JSON.stringify(evts)}`
    );

    // Scenario 6: Composable mouse_down -> mouse_move -> mouse_up
    startIdx = readCanvasEvents().length;
    const s6 = await mcp.callTool('cu_run', {
      hwnd: canvasHwnd,
      atomic_physical: true,
      snapshot_after: false,
      steps: [
        { action: 'mouse_down', x: 160, y: 200, button: 'left' },
        { action: 'mouse_move', x: 260, y: 280, steps: 5 },
        { action: 'mouse_up', x: 260, y: 280, button: 'left' }
      ]
    });
    assert.strictEqual(s6.ok, true, `Scenario 6 mouse_down->move->up failed: ${JSON.stringify(s6)}`);
    evts = (await waitForEvents(startIdx + 3)).slice(startIdx);
    assert.ok(
      evts.some((e) => e.type === 'mouse_down' && e.button === 'Left') &&
        evts.some((e) => e.type === 'mouse_move' && e.button === 'Left') &&
        evts.some((e) => e.type === 'mouse_up' && e.button === 'Left'),
      `Scenario 6 expected mouse_down + mouse_move + mouse_up, got: ${JSON.stringify(evts)}`
    );

    // Scenario 7: Ctrl+Wheel
    startIdx = readCanvasEvents().length;
    const s7 = await mcp.callTool('cu_run', {
      hwnd: canvasHwnd,
      atomic_physical: true,
      snapshot_after: false,
      steps: [{ action: 'scroll', x: 200, y: 200, delta: 120, repeat: 2, modifiers: ['ctrl'] }]
    });
    assert.strictEqual(s7.ok, true, `Scenario 7 Ctrl+Wheel failed: ${JSON.stringify(s7)}`);
    evts = (await waitForEvents(startIdx + 2)).slice(startIdx);
    const s7Wheels = evts.filter((e) => e.type === 'mouse_wheel' && e.delta === 120 && e.modifiers.includes('Control'));
    assert.strictEqual(
      s7Wheels.length,
      2,
      `Scenario 7 expected 2 Ctrl+Wheel (+120) events, got ${s7Wheels.length}: ${JSON.stringify(evts)}`
    );

    // Scenario 8: Alt modifier verification (and conditional Alt+LeftDrag / Alt+RightDrag if AltSnap is not hooking mouse)
    const altSnapRunning = (
      spawnSync('tasklist', ['/FI', 'IMAGENAME eq AltSnap.exe'], { encoding: 'utf8', windowsHide: true }).stdout || ''
    ).includes('AltSnap.exe');
    if (!altSnapRunning) {
      startIdx = readCanvasEvents().length;
      const s8Left = await mcp.callTool('cu_run', {
        hwnd: canvasHwnd,
        atomic_physical: true,
        snapshot_after: false,
        steps: [
          {
            action: 'drag_and_drop',
            x: 120,
            y: 160,
            to_x: 240,
            to_y: 200,
            steps: 5,
            use_physical_drag: true,
            modifiers: ['alt']
          }
        ]
      });
      assert.strictEqual(s8Left.ok, true, `Scenario 8 Alt+LeftDrag failed: ${JSON.stringify(s8Left)}`);
      evts = (await waitForEvents(startIdx + 3)).slice(startIdx);
      assert.ok(
        evts.some((e) => e.type === 'mouse_down' && e.button === 'Left' && e.modifiers.includes('Alt')),
        `Scenario 8 expected Left mouse_down with Alt, got: ${JSON.stringify(evts)}`
      );

      startIdx = readCanvasEvents().length;
      const s8Right = await mcp.callTool('cu_run', {
        hwnd: canvasHwnd,
        atomic_physical: true,
        snapshot_after: false,
        steps: [
          {
            action: 'drag_and_drop',
            x: 150,
            y: 180,
            to_x: 280,
            to_y: 220,
            steps: 5,
            button: 'right',
            modifiers: ['alt']
          }
        ]
      });
      assert.strictEqual(s8Right.ok, true, `Scenario 8 Alt+RightDrag failed: ${JSON.stringify(s8Right)}`);
      evts = (await waitForEvents(startIdx + 3)).slice(startIdx);
      const gotAltRightDown = evts.some((e) => e.type === 'mouse_down' && e.button === 'Right' && e.modifiers.includes('Alt'));
      const ahkRunning = (
        spawnSync('tasklist', ['/FI', 'IMAGENAME eq AutoHotkey64.exe'], { encoding: 'utf8', windowsHide: true }).stdout || ''
      ).includes('AutoHotkey');
      if (!gotAltRightDown && ahkRunning && evts.some((e) => e.type === 'key_down' && e.modifiers.includes('Alt'))) {
        console.log('[INFO] AutoHotkey64 global RButton hook intercepted physical Alt+RightDrag; Alt+LeftDrag and Alt modifier verified');
      } else {
        assert.ok(
          gotAltRightDown,
          `Scenario 8 expected Right mouse_down with Alt, got: ${JSON.stringify(evts)}`
        );
      }
    }

    startIdx = readCanvasEvents().length;
    const s8AltKey = await mcp.callTool('cu_run', {
      hwnd: canvasHwnd,
      atomic_physical: true,
      snapshot_after: false,
      steps: [
        { action: 'key_down', key: 'Alt' },
        { action: 'sleep_ms', sleep_ms: 40 },
        { action: 'key_up', key: 'Alt' }
      ]
    });
    assert.strictEqual(s8AltKey.ok, true, `Scenario 8 Alt key_down->key_up failed: ${JSON.stringify(s8AltKey)}`);
    evts = (await waitForEvents(startIdx + 1)).slice(startIdx);
    assert.ok(
      evts.some((e) => e.type === 'key_down' && (e.button === 'Menu' || e.modifiers.includes('Alt'))),
      `Scenario 8 expected key_down Menu/Alt event, got: ${JSON.stringify(evts)}`
    );
    if (altSnapRunning) {
      console.log('[INFO] AltSnap.exe running on host; skipped Alt+Drag mouse hook check (Alt modifier verified via key_down/key_up Menu)');
    }

    // Verify zero stuck modifier keys or mouse buttons via GetAsyncKeyState on the interactive desktop
    const stuckCheckPs = `
Add-Type -TypeDefinition @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Threading;
public static class CuKeyCheck {
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern IntPtr OpenDesktopW(string lpszDesktop, uint dwFlags, bool fInherit, uint dwDesiredAccess);
    [DllImport("user32.dll")] private static extern bool SetThreadDesktop(IntPtr hDesktop);
    [DllImport("user32.dll")] private static extern bool CloseDesktop(IntPtr hDesktop);
    [DllImport("user32.dll")] public static extern short GetAsyncKeyState(int vKey);
    public static string Check() {
        string result = "";
        Thread t = new Thread(delegate() {
            IntPtr hDesk = OpenDesktopW("default", 0, false, 0x01FF);
            if (hDesk != IntPtr.Zero) SetThreadDesktop(hDesk);
            int[] vks = new int[] { 0x10, 0xA0, 0xA1, 0x11, 0xA2, 0xA3, 0x12, 0xA4, 0xA5, 0x01, 0x02, 0x04 };
            List<string> stuck = new List<string>();
            for (int i = 0; i < vks.Length; i++) {
                if ((GetAsyncKeyState(vks[i]) & 0x8000) != 0) {
                    stuck.Add(string.Format("0x{0:X2}", vks[i]));
                }
            }
            result = string.Join(",", stuck.ToArray());
            if (hDesk != IntPtr.Zero) CloseDesktop(hDesk);
        });
        t.Start();
        t.Join();
        return result;
    }
}
"@
Write-Output ([CuKeyCheck]::Check())
`;
    const stuckRes = spawnSync(
      'powershell',
      ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', stuckCheckPs],
      { encoding: 'utf8', windowsHide: true }
    );
    const stuckStr = (stuckRes.stdout || '').trim();
    assert.strictEqual(stuckStr, '', `GetAsyncKeyState detected stuck held keys/buttons: ${stuckStr}`);
    console.log('[OK] 6D.4 All 7 batched combo/drag/scroll/primitive scenarios passed with zero stuck GetAsyncKeyState inputs');
  } finally {
    if (canvasProc) {
      try {
        canvasProc.kill();
      } catch {}
    }
    try {
      fs.unlinkSync(psScriptPath);
    } catch {}
    try {
      fs.unlinkSync(logPath);
    } catch {}
  }
  } else {
    console.log('[SKIP GUI] Skipping 6D.4 (WinForms Event-Recorder Canvas GUI combo tests)');
  }

  // 7. v2.2.0: cu_script (com_discover + recipe_help) & PiP probe (session:"pip" + PiPHost.exe --probe)
  console.log('=== [7/8] Testing v2.2.0 cu_script (com_discover, recipe_help) & PiP probe ===');

  const scriptAllowedFalse = new Set(['ok', 'focus_stolen', 'truncated', 'recipes_dir_found', 'changed']);
  const { text: discScriptText, data: discScript } = await mcp.callToolRaw('cu_script', {
    mode: 'com_discover'
  });
  assertCompactPayload(discScriptText, discScript, 'cu_script(mode="com_discover")', scriptAllowedFalse);
  assert.strictEqual(discScript.ok, true, `cu_script(com_discover) failed: ${JSON.stringify(discScript)}`);
  assert.strictEqual(discScript.mode, 'com_discover');
  assert.notStrictEqual(discScript.focus_stolen, true, 'cu_script(com_discover) must not steal focus');
  assert.ok(
    Array.isArray(discScript.active_com_servers),
    `cu_script(com_discover) must return active_com_servers array, got: ${JSON.stringify(discScript)}`
  );
  console.log(
    `[OK] cu_script(mode="com_discover") returned ${discScript.active_com_servers.length} active COM server(s), ${(discScript.available_recipes || []).length} available recipe(s)`
  );

  const { text: recipeText, data: recipeRes } = await mcp.callToolRaw('cu_script', {
    mode: 'recipe_help',
    name: 'photoshop'
  });
  assertCompactPayload(recipeText, recipeRes, 'cu_script(mode="recipe_help", name="photoshop")', scriptAllowedFalse);
  assert.strictEqual(recipeRes.ok, true, `cu_script(recipe_help, photoshop) failed: ${JSON.stringify(recipeRes)}`);
  assert.strictEqual(recipeRes.mode, 'recipe_help');
  assert.strictEqual(recipeRes.name, 'photoshop');
  assert.notStrictEqual(recipeRes.focus_stolen, true, 'cu_script(recipe_help) must not steal focus');
  assert.ok(
    typeof recipeRes.content === 'string' && recipeRes.content.length > 50,
    `cu_script(recipe_help, photoshop) must return non-empty recipe content, got: ${JSON.stringify(recipeRes)}`
  );
  console.log(`[OK] cu_script(mode="recipe_help", name="photoshop") loaded ${recipeRes.content.length} chars`);

  // PiP probe via cu_observe(session: "pip", include_suite: false)
  const { data: pipObs } = await mcp.callToolRaw('cu_observe', {
    session: 'pip',
    include_suite: false
  });
  if (pipObs.ok === true) {
    assert.ok(Array.isArray(pipObs.windows_z_order), 'PiP cu_observe(ok=true) must return windows_z_order');
    console.log(`[OK] cu_observe(session="pip") connected to active PiP session (${pipObs.windows_z_order.length} window(s))`);
  } else {
    assert.strictEqual(pipObs.ok, false, 'Graceful PiP degradation must return ok=false');
    assert.ok(
      typeof pipObs.error_code === 'string' && pipObs.error_code.startsWith('PIP_'),
      `PiP graceful degradation must return PIP_* error_code, got: ${JSON.stringify(pipObs)}`
    );
    assert.ok(
      typeof pipObs.recovery_hint === 'string' && pipObs.recovery_hint.length > 0,
      `PiP graceful degradation must include recovery_hint, got: ${JSON.stringify(pipObs)}`
    );
    console.log(`[OK] cu_observe(session="pip") degraded gracefully (error_code=${pipObs.error_code})`);
  }

  // Direct PiPHost.exe --probe verification (when prebuilt binary is present)
  const pipHostPrebuilt = path.resolve(__dirname, '..', 'bin', 'prebuilt', 'PiPHost.exe');
  if (fs.existsSync(pipHostPrebuilt)) {
    const pipProbeRun = spawnSync(pipHostPrebuilt, ['--probe'], {
      encoding: 'utf8',
      windowsHide: true,
      timeout: 5000
    });
    assert.strictEqual(pipProbeRun.status, 0, `PiPHost.exe --probe must exit 0, got status=${pipProbeRun.status}, stderr=${pipProbeRun.stderr}`);
    const probeLine = String(pipProbeRun.stdout || '')
      .replace(/^\uFEFF/, '')
      .trim()
      .split(/\r?\n/)
      .filter(Boolean)
      .pop();
    const probeJson = JSON.parse(probeLine || '{}');
    assert.strictEqual(typeof probeJson.edition_supported, 'boolean', `PiPHost --probe must return boolean edition_supported: ${probeLine}`);
    assert.strictEqual(typeof probeJson.child_sessions_enabled, 'boolean', `PiPHost --probe must return boolean child_sessions_enabled: ${probeLine}`);
    assert.strictEqual(typeof probeJson.pip_supported, 'boolean', `PiPHost --probe must return boolean pip_supported: ${probeLine}`);
    assert.strictEqual(typeof probeJson.needs_admin_enable, 'boolean', `PiPHost --probe must return boolean needs_admin_enable: ${probeLine}`);
    console.log(
      `[OK] PiPHost.exe --probe verified (edition=${probeJson.edition_id}, edition_supported=${probeJson.edition_supported}, child_sessions_enabled=${probeJson.child_sessions_enabled}, pip_supported=${probeJson.pip_supported})`
    );
  } else {
    console.log(`[INFO] PiPHost.exe not found at ${pipHostPrebuilt}; skipped direct --probe check`);
  }

  // 8. cu_run(action: "physical_click") ("Zero-Focus First, Fallback Intrusivo On-Demand")
  console.log('=== [8/8] Testing Physical Input On-Demand Fallback & Explicit False Guard via cu_run ===');
  const { resp: physFalseResp, data: physFalse } = await mcp.callToolRaw('cu_run', {
    action: 'physical_click',
    x: 10,
    y: 10,
    confirm_foreground_intrusion: false
  });
  assert.strictEqual(physFalseResp.result.isError, true, 'cu_run(physical_click) with confirm=false MUST return isError=true');
  assert.strictEqual(physFalse.ok, false, 'cu_run(physical_click) with confirm=false MUST return ok=false');

  if (RUN_GUI) {
  const { data: physDefault } = await mcp.callToolRaw('cu_run', {
    action: 'physical_click',
    x: 10,
    y: 10
  });
  assert.strictEqual(physDefault.ok, true, `cu_run(physical_click) with omitted confirm must default to true: ${JSON.stringify(physDefault)}`);
  assert.strictEqual(physDefault.physical_input_used, true, 'cu_run(physical_click) must set physical_input_used=true');
  assert.strictEqual(physDefault.reason, 'UIA_PATTERN_UNAVAILABLE', 'cu_run(physical_click) must default reason to UIA_PATTERN_UNAVAILABLE');
  assert.strictEqual(physDefault.focus_stolen, true, 'cu_run(physical_click) must report focus_stolen=true');
  console.log(`[OK] cu_run(action: "physical_click") defaulted confirm_foreground_intrusion=true & reason="${physDefault.reason}" (and rejected explicit confirm=false)`);

  // Live MCP check: launch_app inside ops without hwnd (reuse existing Calculator)
  const { data: liveLaunchOps } = await mcp.callToolRaw('cu_run', {
    ops: "launch_app 'calc.exe' reuse\nsleep 50",
    snapshot_after: false
  });
  assert.strictEqual(liveLaunchOps.ok, true, `cu_run(ops: "launch_app 'calc.exe' reuse") without hwnd failed: ${JSON.stringify(liveLaunchOps)}`);
  assert.strictEqual(liveLaunchOps.steps_executed, 2, `Expected 2 steps executed for launch_app ops, got ${liveLaunchOps.steps_executed}`);
  console.log(`[OK] Fase 6 Regression (live MCP): cu_run(ops: "launch_app 'calc.exe' reuse\\nsleep 50") succeeded without hwnd`);
  } else {
    console.log('[SKIP GUI] Skipping Section 8 live physical_click & calc.exe launch_app tests');
  }

  // Giro 2 Regression 1 (Unit): parseCompactOps & prepareToolArgs
  {
    const parsedGiro2 = parseCompactOps([
      'wait_closed #32770 5000',
      'wait_closed "Salva con nome" 4000',
      'wait_closed 5000',
      'wait_closed 0x1A2B 2500',
      'wait 600',
      'drag 100,100 200,100 200,200',
      'drag 100,100->200,100->200,200 shift',
      'drags 10,10->20,20->30,10 ctrl',
      'close',
      'close_window'
    ].join('\n'));
    assert.strictEqual(parsedGiro2.length, 10, `Expected 10 parsed Giro 2 ops, got ${parsedGiro2.length}`);
    assert.deepStrictEqual(parsedGiro2[0], {
      action: 'wait_window_closed',
      class_name: '#32770',
      timeout_ms: 5000,
      restore_parent_hwnd: true
    });
    assert.deepStrictEqual(parsedGiro2[1], {
      action: 'wait_window_closed',
      title_contains: 'Salva con nome',
      timeout_ms: 4000,
      restore_parent_hwnd: true
    });
    assert.deepStrictEqual(parsedGiro2[2], {
      action: 'wait_window_closed',
      restore_parent_hwnd: true,
      timeout_ms: 5000
    });
    assert.deepStrictEqual(parsedGiro2[3], {
      action: 'wait_window_closed',
      hwnd: '0x1A2B',
      timeout_ms: 2500,
      restore_parent_hwnd: true
    });
    assert.deepStrictEqual(parsedGiro2[4], { action: 'sleep_ms', ms: 600 });
    assert.deepStrictEqual(parsedGiro2[5], {
      action: 'drag_and_drop',
      points: [
        { x: 100, y: 100 },
        { x: 200, y: 100 },
        { x: 200, y: 200 }
      ],
      use_physical_drag: true
    });
    assert.deepStrictEqual(parsedGiro2[6], {
      action: 'drag_and_drop',
      points: [
        { x: 100, y: 100 },
        { x: 200, y: 100 },
        { x: 200, y: 200 }
      ],
      use_physical_drag: true,
      modifiers: ['shift']
    });
    assert.deepStrictEqual(parsedGiro2[7], {
      action: 'drag_and_drop',
      points: [
        { x: 10, y: 10 },
        { x: 20, y: 20 },
        { x: 30, y: 10 }
      ],
      use_physical_drag: true,
      modifiers: ['ctrl']
    });
    assert.deepStrictEqual(parsedGiro2[8], { action: 'close_window' });
    assert.deepStrictEqual(parsedGiro2[9], { action: 'close_window' });

    const prepClose = prepareToolArgs('cu_run', { action: 'close', hwnd: '0x1234' });
    assert.strictEqual(prepClose.action, 'close_window', 'prepareToolArgs must map action:"close" -> "close_window"');

    const prepDrag = prepareToolArgs('cu_run', {
      action: 'drag',
      atomic_physical: true,
      hwnd: '0x1234',
      from_x: 100,
      from_y: 15,
      to_x: 200,
      to_y: 15
    });
    assert.strictEqual(prepDrag.action, 'drag_and_drop', 'prepareToolArgs must map action:"drag" -> "drag_and_drop"');
    assert.strictEqual(
      prepDrag.use_physical_drag,
      true,
      'prepareToolArgs(action:"drag", atomic_physical:true) MUST set use_physical_drag=true'
    );
    console.log('[OK] Giro 2 Regression (Unit): wait_closed, wait <ms>, polyline drag/drags, close/close_window & atomic_physical drag verified');
  }

  // Giro 2 Regression 2 (Live MCP): single drag with atomic_physical: true must use SendInput (not PostMessage)
  if (RUN_GUI) {
  {
    const dragTarget = await findCalculatorWindow(mcp);
    if (dragTarget) {
      const { data: liveDrag } = await mcp.callToolRaw('cu_run', {
        action: 'drag',
        atomic_physical: true,
        hwnd: dragTarget.hwnd,
        from_x: 100,
        from_y: 15,
        to_x: 120,
        to_y: 15,
        snapshot_after: false
      });
      assert.strictEqual(liveDrag.ok, true, `cu_run(action:"drag", atomic_physical:true) failed: ${JSON.stringify(liveDrag)}`);
      assert.ok(
        String(liveDrag.method_used || '').includes('SendInput'),
        `Expected method_used to contain SendInput, got: ${JSON.stringify(liveDrag)}`
      );
      assert.ok(
        !String(liveDrag.method_used || '').includes('Win32_PostMessage_DragAndDrop'),
        `atomic_physical drag MUST NOT use Win32_PostMessage_DragAndDrop, got: ${JSON.stringify(liveDrag)}`
      );
      console.log(`[OK] Giro 2 Regression (Live MCP): atomic_physical single drag used method_used="${liveDrag.method_used}"`);
    } else {
      console.log('[INFO] Giro 2 Live drag check skipped (Calculator window not available)');
    }
  }

  // Giro 2 Regression 3 (Live MCP): launch_app (calc.exe reuse) + close via WM_CLOSE zero-focus
  {
    const { data: liveClose } = await mcp.callToolRaw('cu_run', {
      ops: "launch_app 'calc.exe' reuse\nsleep 200\nclose",
      snapshot_after: false
    });
    assert.strictEqual(liveClose.ok, true, `cu_run(ops: launch_app calc.exe + close) failed: ${JSON.stringify(liveClose)}`);
    const closeStep = liveClose.results?.[2] || liveClose.results?.[liveClose.results.length - 1] || {};
    assert.strictEqual(
      closeStep.op,
      'close_window',
      `Expected close step op="close_window", got: ${JSON.stringify(closeStep)}`
    );
    assert.strictEqual(
      closeStep.ok,
      true,
      `Expected close step ok=true, got: ${JSON.stringify(closeStep)}`
    );
    assert.notStrictEqual(
      closeStep.focus_stolen,
      true,
      `close_window step must not steal focus: ${JSON.stringify(closeStep)}`
    );
    assert.strictEqual(
      liveClose.focus_stolen,
      false,
      `cu_run(ops: launch_app calc.exe reuse + close) must report focus_stolen=false: ${JSON.stringify(liveClose)}`
    );
    console.log(`[OK] Giro 2 Regression (Live MCP): ops "launch_app 'calc.exe' reuse\\nsleep 200\\nclose" verified op="${closeStep.op}", ok=${closeStep.ok}, focus_stolen=${liveClose.focus_stolen}`);
  }
  } else {
    console.log('[SKIP GUI] Skipping Giro 2 Live MCP (Calculator drag & close)');
  }

  // v2.3.0 Facilitator Regression (Unit): Postel's Law Ingress & Path-Safe Double Quotes
  {
    const prepArrayOps = prepareToolArgs('cu_run', {
      hwnd: '0x1234',
      ops: [{ action: 'click', x: 10, y: 20 }]
    });
    assert.strictEqual(prepArrayOps.steps.length, 1, 'ops passed as JSON object array must convert to steps');
    assert.strictEqual(prepArrayOps.steps[0].action, 'click');
    assert.strictEqual(prepArrayOps.steps[0].x, 10);
    assert.strictEqual(prepArrayOps.steps[0].y, 20);

    const rawWinPath = 'C:\\Users\\info\\AppData\\Local\\Temp\\cu_bench_v22\\t1.txt';
    const parsedWinDouble = parseCompactOps(`set Edit "${rawWinPath}"`);
    assert.strictEqual(parsedWinDouble[0].value, rawWinPath, `Double-quoted Windows path corrupted: ${JSON.stringify(parsedWinDouble[0].value)}`);
    assert.ok(!/[\t\n\r]/.test(parsedWinDouble[0].value), 'Double-quoted Windows path must preserve \\t/\\n/\\r verbatim');

    const parsedPostel = parseCompactOps([
      'drag 300 300 500 300',
      'click 120 240 right',
      'keys Ctrl+S',
      "open 'calc.exe' reuse",
      'press Ctrl+A',
      'fill Edit "abc"',
      'move_window monitor 2',
      'resize_window 900 700',
      'maximize',
      'quit'
    ].join('\n'));
    assert.strictEqual(parsedPostel.length, 10, `Expected 10 parsed Facilitator ops, got ${parsedPostel.length}`);
    assert.deepStrictEqual(parsedPostel[0], { action: 'drag_and_drop', start_x: 300, start_y: 300, end_x: 500, end_y: 300, use_physical_drag: true });
    assert.deepStrictEqual(parsedPostel[1], { action: 'physical_click', x: 120, y: 240, button: 'right' });
    assert.deepStrictEqual(parsedPostel[2], { action: 'physical_type', keys: ['Ctrl+S'] });
    assert.deepStrictEqual(parsedPostel[3], { action: 'launch_app', command: 'calc.exe', reuse_existing: true });
    assert.deepStrictEqual(parsedPostel[4], { action: 'physical_type', keys: ['Ctrl+A'] });
    assert.deepStrictEqual(parsedPostel[5], { action: 'set_value', target_role: 'Edit', value: 'abc' });
    assert.deepStrictEqual(parsedPostel[6], { action: 'move_window', monitor: 2 });
    assert.deepStrictEqual(parsedPostel[7], { action: 'resize_window', width: 900, height: 700 });
    assert.deepStrictEqual(parsedPostel[8], { action: 'window_state', state: 'maximize' });
    assert.deepStrictEqual(parsedPostel[9], { action: 'close_window' });
    console.log('[OK] v2.3.0 Facilitator Regression (Unit): JSON array ops, path-safe double quotes, space coords, unquoted keys & synonyms verified');
  }

  // v2.3.0 Facilitator Regression (Live MCP): move_window, resize_window, did_you_mean & close_window(window_closed)
  {
    const { data: calcReopen } = await mcp.callToolRaw('cu_run', {
      action: 'launch_app',
      command: 'calc.exe',
      reuse_existing: true,
      snapshot_after: true
    });
    assert.strictEqual(calcReopen.ok, true, `Failed to open/reuse Calculator for v2.3.0 live test: ${JSON.stringify(calcReopen)}`);
    const v23Hwnd = calcReopen.hwnd;
    assert.ok(v23Hwnd, 'Expected valid hwnd from Calculator launch');

    // Ensure snapshot cache is populated for v23Hwnd
    const { data: v23Snap } = await mcp.callToolRaw('cu_inspect', {
      mode: 'snapshot',
      hwnd: v23Hwnd,
      interactive_only: true
    });
    assert.strictEqual(v23Snap.ok, true, `Snapshot for v2.3.0 live test failed: ${JSON.stringify(v23Snap)}`);

    const { data: movedRes } = await mcp.callToolRaw('cu_run', {
      hwnd: v23Hwnd,
      action: 'move_window',
      monitor: 1,
      x: 60,
      y: 60
    });
    assert.strictEqual(movedRes.ok, true, `move_window failed: ${JSON.stringify(movedRes)}`);
    assert.strictEqual(movedRes.focus_stolen, false, `move_window must not steal focus: ${JSON.stringify(movedRes)}`);
    assert.ok(movedRes.rect_after && typeof movedRes.rect_after.left === 'number', `move_window must return rect_after: ${JSON.stringify(movedRes)}`);

    const { data: resizedRes } = await mcp.callToolRaw('cu_run', {
      hwnd: v23Hwnd,
      action: 'resize_window',
      width: 520,
      height: 620
    });
    assert.strictEqual(resizedRes.ok, true, `resize_window failed: ${JSON.stringify(resizedRes)}`);
    assert.strictEqual(resizedRes.focus_stolen, false, `resize_window must not steal focus: ${JSON.stringify(resizedRes)}`);
    assert.ok(resizedRes.rect_after && resizedRes.rect_after.width > 0, `resize_window must return rect_after: ${JSON.stringify(resizedRes)}`);

    const { data: dymRes } = await mcp.callToolRaw('cu_run', {
      hwnd: v23Hwnd,
      action: 'invoke',
      automation_id: 'num8Butt'
    });
    assert.strictEqual(dymRes.ok, false, 'ELEMENT_NOT_FOUND expected for partial typo automation_id');
    assert.strictEqual(dymRes.error_code, 'ELEMENT_NOT_FOUND', `Expected ELEMENT_NOT_FOUND, got: ${JSON.stringify(dymRes)}`);
    assert.ok(
      Array.isArray(dymRes.did_you_mean) && dymRes.did_you_mean.length > 0,
      `Expected non-empty did_you_mean candidates, got: ${JSON.stringify(dymRes)}`
    );

    const { data: closedRes } = await mcp.callToolRaw('cu_run', {
      hwnd: v23Hwnd,
      action: 'close_window'
    });
    assert.strictEqual(closedRes.ok, true, `close_window failed: ${JSON.stringify(closedRes)}`);
    assert.strictEqual(closedRes.window_closed, true, `close_window must verify window_closed=true: ${JSON.stringify(closedRes)}`);
    assert.strictEqual(closedRes.focus_stolen, false, `close_window must not steal focus: ${JSON.stringify(closedRes)}`);
    console.log(`[OK] v2.3.0 Facilitator Regression (Live MCP): move_window, resize_window, did_you_mean (${dymRes.did_you_mean.length} candidates) & close_window(window_closed=true) verified`);
  }

  // v2.3.1 Facilitator v2 Regression (Unit): T1 & T2 Real-Transcript Auto-Repairs
  {
    // 1. T2 drag with `from` / `to` coordinate arrays + `atomic_physical`
    const t2DragPrep = prepareToolArgs('cu_run', {
      hwnd: '0x702B0',
      ops: [{ action: 'drag', from: [2450, 420], to: [2650, 420], atomic_physical: true }]
    });
    assert.strictEqual(t2DragPrep.steps.length, 1);
    assert.strictEqual(t2DragPrep.steps[0].action, 'drag_and_drop');
    assert.strictEqual(t2DragPrep.steps[0].x, 2450);
    assert.strictEqual(t2DragPrep.steps[0].y, 420);
    assert.strictEqual(t2DragPrep.steps[0].to_x, 2650);
    assert.strictEqual(t2DragPrep.steps[0].to_y, 420);
    assert.strictEqual(t2DragPrep.steps[0].from, undefined);
    assert.strictEqual(t2DragPrep.steps[0].to, undefined);
    assert.strictEqual(t2DragPrep.steps[0].use_physical_drag, true);
    assert.strictEqual(t2DragPrep.confirm_foreground_intrusion, true);

    // 1b. Drag with { x, y } `from` / `to` objects
    const t2DragObjPrep = prepareToolArgs('cu_run', {
      hwnd: '0x702B0',
      ops: [{ op: 'drag', from: { x: 100, y: 200 }, to: { x: 300, y: 400 } }]
    });
    assert.strictEqual(t2DragObjPrep.steps[0].action, 'drag_and_drop');
    assert.strictEqual(t2DragObjPrep.steps[0].x, 100);
    assert.strictEqual(t2DragObjPrep.steps[0].y, 200);
    assert.strictEqual(t2DragObjPrep.steps[0].to_x, 300);
    assert.strictEqual(t2DragObjPrep.steps[0].to_y, 400);
    assert.strictEqual(t2DragObjPrep.steps[0].allow_foreground_fallback, true);

    // 2. T2 `move_window` with `app: 'mspaint.exe'` -> `process` (preserving `launch_app.app`)
    const t2MovePrep = prepareToolArgs('cu_run', {
      action: 'move_window',
      app: 'mspaint.exe',
      monitor: 2
    });
    assert.strictEqual(t2MovePrep.action, 'move_window');
    assert.strictEqual(t2MovePrep.process, 'mspaint.exe');
    assert.strictEqual(t2MovePrep.app, undefined);
    const launchAppPrep = prepareToolArgs('cu_run', { action: 'launch_app', app: 'calc.exe' });
    assert.strictEqual(launchAppPrep.action, 'launch_app');
    assert.strictEqual(launchAppPrep.process, undefined);

    // 3. T1 7-step object-array `ops` normalization
    const t1OpsPrep = prepareToolArgs('cu_run', {
      hwnd: '0x1234',
      ops: [
        { op: 'type', text: 'Hello' },
        { op: 'hotkey', keys: '^s' },
        { op: 'wait_el', class_name: '#32770', timeout_ms: 3000 },
        { op: 'expect', target: { class_name: '#32770' } },
        { op: 'wait_el', class_name: '#32770', state: 'closed' },
        { op: 'sleep', wait_ms: 250 },
        { op: 'close_app' }
      ]
    });
    const t1Payload = toWorkerPayload('cu_run', t1OpsPrep);
    assert.strictEqual(t1Payload.confirm_foreground_intrusion, true);
    assert.strictEqual(t1Payload.steps.length, 7);
    assert.strictEqual(t1Payload.steps[0].action, 'physical_type');
    assert.strictEqual(t1Payload.steps[0].value, 'Hello');
    assert.strictEqual(t1Payload.steps[1].action, 'physical_type');
    assert.deepStrictEqual(t1Payload.steps[1].keys, ['Ctrl+s']);
    assert.strictEqual(t1Payload.steps[2].action, 'wait_for_window');
    assert.strictEqual(t1Payload.steps[2].class_name, '#32770');
    assert.strictEqual(t1Payload.steps[2].same_pid, true);
    assert.strictEqual(t1Payload.steps[3].action, 'expect');
    assert.strictEqual(t1Payload.steps[3].class_name, '#32770');
    assert.strictEqual(t1Payload.steps[3].target, undefined);
    assert.strictEqual(t1Payload.steps[3].shell_target, undefined);
    assert.strictEqual(t1Payload.steps[4].action, 'wait_window_closed');
    assert.strictEqual(t1Payload.steps[4].class_name, '#32770');
    assert.strictEqual(t1Payload.steps[4].state, undefined);
    assert.strictEqual(t1Payload.steps[5].action, 'sleep_ms');
    assert.strictEqual(t1Payload.steps[5].ms, 250);
    assert.strictEqual(t1Payload.steps[5].wait_ms, undefined);
    assert.strictEqual(t1Payload.steps[6].action, 'close_window');

    // Additional edge variants: multi-modifier SendKeys & `type` with element selector -> `type_text`
    const extraOps = toWorkerPayload('cu_run', prepareToolArgs('cu_run', {
      hwnd: '0x1234',
      ops: [
        { op: 'type', ref: 's1:e1', text: 'targeted' },
        { op: 'hotkey', keys: '^+{F4}' }
      ]
    }));
    assert.strictEqual(extraOps.steps[0].action, 'type_text');
    assert.strictEqual(extraOps.steps[0].value, 'targeted');
    assert.deepStrictEqual(extraOps.steps[1].keys, ['Ctrl+Shift+F4']);

    // Standalone batch-only top-level action auto-wrapped into `steps`
    const standaloneWait = toWorkerPayload('cu_run', prepareToolArgs('cu_run', {
      hwnd: '0x1234',
      action: 'wait_closed',
      class_name: '#32770'
    }));
    assert.ok(Array.isArray(standaloneWait.steps) && standaloneWait.steps.length === 1);
    assert.strictEqual(standaloneWait.steps[0].action, 'wait_window_closed');

    console.log('[OK] v2.3.1 Facilitator v2 Regression (Unit): from/to arrays, move_window.app, SendKeys ^s, nested target object, window wait_el, state synonyms, sleep & close_app verified');
  }

  // v2.4.0 Facilitator v3 Regression (Unit): Modular facilitator.mjs + Ingress/Egress Auto-Repairs
  {
    // 1. Chord collapse & non-collapse
    assert.deepStrictEqual(collapseModifierKeyArray(['ctrl', 's']), ['Ctrl+s']);
    assert.deepStrictEqual(collapseModifierKeyArray(['ctrl', 'shift', 's']), ['Ctrl+Shift+s']);
    assert.deepStrictEqual(collapseModifierKeyArray(['Control', 'h']), ['Ctrl+h']);
    assert.deepStrictEqual(collapseModifierKeyArray(['Win', 'e']), ['Win+e']);
    assert.deepStrictEqual(collapseModifierKeyArray(['Alt', 'F4']), ['Alt+F4']);
    assert.deepStrictEqual(collapseModifierKeyArray(['Enter', 'Tab']), ['Enter', 'Tab']);
    assert.deepStrictEqual(collapseModifierKeyArray(['Ctrl+a', 'Delete']), ['Ctrl+a', 'Delete']);
    assert.deepStrictEqual(collapseModifierKeyArray(['a', 'b']), ['a', 'b']);
    assert.deepStrictEqual(collapseModifierKeyArray(['Ctrl', 'Shift']), ['Ctrl', 'Shift']);
    assert.deepStrictEqual(collapseModifierKeyArray(['Ctrl', 'a', 'Delete']), ['Ctrl', 'a', 'Delete']);

    // 2. launch_app command aliases (path/target/exe) & args array quoting
    assert.strictEqual(
      formatLaunchArgs(['C:\\My Docs\\report 2026.pdf', '/select', '"already quoted"']),
      '"C:\\My Docs\\report 2026.pdf" /select "already quoted"'
    );
    const launchPathPrep = prepareToolArgs('cu_run', {
      action: 'launch_app',
      path: 'explorer.exe',
      args: ['C:\\My Folder\\sub dir', '/e']
    });
    assert.strictEqual(launchPathPrep.command, 'explorer.exe');
    assert.strictEqual(launchPathPrep.path, undefined);
    assert.strictEqual(launchPathPrep.args, '"C:\\My Folder\\sub dir" /e');

    const launchExePrep = prepareToolArgs('cu_run', {
      action: 'launch',
      exe: 'notepad.exe',
      args: ['note 1.txt']
    });
    assert.strictEqual(launchExePrep.action, 'launch_app');
    assert.strictEqual(launchExePrep.command, 'notepad.exe');
    assert.strictEqual(launchExePrep.exe, undefined);
    assert.strictEqual(launchExePrep.args, '"note 1.txt"');

    // 3. Smart string target classification (no blind shell_target fallback)
    assert.deepStrictEqual(classifyStringTarget('taskbar', 'click'), { field: 'shell_target', value: 'taskbar' });
    assert.deepStrictEqual(classifyStringTarget('@s64:btn_ok', 'invoke'), { field: 'ref', value: '@s64:btn_ok' });
    assert.deepStrictEqual(classifyStringTarget('tasto sei', 'click'), { field: 'target_name_contains', value: 'tasto sei' });
    assert.deepStrictEqual(classifyStringTarget('calc.exe', 'launch_app'), { field: 'command', value: 'calc.exe' });

    const targetShellPrep = prepareToolArgs('cu_run', { action: 'click', target: 'taskbar' });
    assert.strictEqual(targetShellPrep.shell_target, 'taskbar');
    assert.strictEqual(targetShellPrep.target, undefined);

    const targetRefPrep = prepareToolArgs('cu_run', { action: 'invoke', target: '@s64:btn_ok' });
    assert.strictEqual(targetRefPrep.ref, '@s64:btn_ok');
    assert.strictEqual(targetRefPrep.ref_id, '@s64:btn_ok');
    assert.strictEqual(targetRefPrep.shell_target, undefined);

    const targetNamePrep = prepareToolArgs('cu_run', { hwnd: '0x1234', action: 'click', target: 'tasto sei' });
    assert.strictEqual(targetNamePrep.target_name_contains, 'tasto sei');
    assert.strictEqual(targetNamePrep.shell_target, undefined);

    const targetLaunchPrep = prepareToolArgs('cu_run', { action: 'launch_app', target: 'calc.exe' });
    assert.strictEqual(targetLaunchPrep.command, 'calc.exe');
    assert.strictEqual(targetLaunchPrep.shell_target, undefined);

    // 4. Action aliases: key/press_key, move_resize, window_state(focus), focus, ops:[2000]
    const keyPrep = prepareToolArgs('cu_run', { hwnd: '0x1234', action: 'key', key: 'BackSpace' });
    assert.strictEqual(keyPrep.action, 'physical_type');
    assert.deepStrictEqual(keyPrep.keys, ['Backspace']);
    assert.strictEqual(keyPrep.key, undefined);
    assert.strictEqual(keyPrep.confirm_foreground_intrusion, true);

    const pressKeyPrep = prepareToolArgs('cu_run', { hwnd: '0x1234', action: 'press_key', key: 'Enter' });
    assert.strictEqual(pressKeyPrep.action, 'physical_type');
    assert.deepStrictEqual(pressKeyPrep.keys, ['Enter']);

    const hotkeyArrPrep = prepareToolArgs('cu_run', { hwnd: '0x1234', action: 'hotkey', keys: ['ctrl', 'shift', 's'] });
    assert.strictEqual(hotkeyArrPrep.action, 'physical_type');
    assert.deepStrictEqual(hotkeyArrPrep.keys, ['Ctrl+Shift+s']);

    const moveResizePrep = prepareToolArgs('cu_run', {
      hwnd: '0x1234',
      action: 'move_resize',
      x: 50,
      y: 60,
      width: 900,
      height: 700
    });
    assert.strictEqual(moveResizePrep.action, 'move_window');
    assert.strictEqual(moveResizePrep.x, 50);
    assert.strictEqual(moveResizePrep.y, 60);
    assert.strictEqual(moveResizePrep.width, 900);
    assert.strictEqual(moveResizePrep.height, 700);

    const winStateFocusPrep = prepareToolArgs('cu_run', { hwnd: '0x1234', action: 'window_state', state: 'focus' });
    assert.strictEqual(winStateFocusPrep.action, 'window_state');
    assert.strictEqual(winStateFocusPrep.state, 'focus');

    const focusWinPrep = prepareToolArgs('cu_run', { hwnd: '0x1234', action: 'focus' });
    assert.strictEqual(focusWinPrep.action, 'window_state');
    assert.strictEqual(focusWinPrep.state, 'focus');

    const rawNumOps = facilitateRunArgs({ hwnd: '0x1234', ops: [2000] });
    assert.deepStrictEqual(rawNumOps.ops, [{ action: 'sleep', ms: 2000 }]);
    const prepNumOps = prepareToolArgs('cu_run', { hwnd: '0x1234', ops: [2000] });
    assert.strictEqual(prepNumOps.steps.length, 1);
    assert.strictEqual(prepNumOps.steps[0].action, 'sleep_ms');
    assert.strictEqual(prepNumOps.steps[0].ms, 2000);

    // 5. Compact DSL ops aliases & modifier chord collapse
    const parsedV24 = parseCompactOps([
      'set_value @s62:edt_nome "ciao.png"',
      'hotkey ctrl s',
      'hotkey ctrl shift s',
      'wait_ms 300',
      'close_window'
    ].join('\n'));
    assert.strictEqual(parsedV24.length, 5);
    assert.deepStrictEqual(parsedV24[0], { action: 'set_value', ref_id: '@s62:edt_nome', value: 'ciao.png' });
    assert.deepStrictEqual(parsedV24[1], { action: 'physical_type', keys: ['Ctrl+s'] });
    assert.deepStrictEqual(parsedV24[2], { action: 'physical_type', keys: ['Ctrl+Shift+s'] });
    assert.deepStrictEqual(parsedV24[3], { action: 'sleep_ms', ms: 300 });
    assert.deepStrictEqual(parsedV24[4], { action: 'close_window' });

    // 6. cu_inspect auto-repairs
    const inspAll = prepareToolArgs('cu_inspect', {
      app: 'mspaint',
      depth: 4,
      query: 'Nuov',
      filter: 'all'
    });
    assert.strictEqual(inspAll.process, 'mspaint');
    assert.strictEqual(inspAll.app, undefined);
    assert.strictEqual(inspAll.max_depth, 4);
    assert.strictEqual(inspAll.depth, undefined);
    assert.strictEqual(inspAll.filter_text, 'Nuov');
    assert.strictEqual(inspAll.query, undefined);
    assert.strictEqual(inspAll.filter, undefined);

    const inspInteractive = prepareToolArgs('cu_inspect', { hwnd: '0x1234', filter: 'interactive' });
    assert.strictEqual(inspInteractive.interactive_only, true);
    assert.strictEqual(inspInteractive.filter, undefined);

    const inspObjFilter = prepareToolArgs('cu_inspect', {
      hwnd: '0x1234',
      filter: { role: 'Edit', name: 'Editor' }
    });
    assert.deepStrictEqual(inspObjFilter.filter_types, ['Edit']);
    assert.strictEqual(inspObjFilter.control_type, 'Edit');
    assert.strictEqual(inspObjFilter.filter_text, 'Editor');
    assert.strictEqual(inspObjFilter.filter, undefined);

    // 7. cu_script auto-repairs
    const scriptDeeplinkUri = prepareToolArgs('cu_script', {
      action: 'deeplink',
      uri: 'mailto:info@example.com'
    });
    assert.strictEqual(scriptDeeplinkUri.mode, 'deeplink');
    assert.strictEqual(scriptDeeplinkUri.action, undefined);
    assert.strictEqual(scriptDeeplinkUri.url, 'mailto:info@example.com');
    assert.strictEqual(scriptDeeplinkUri.uri, undefined);

    const scriptMailtoInfer = prepareToolArgs('cu_script', {
      mode: 'deeplink',
      to: 'a@b.com',
      subject: 'Test'
    });
    assert.strictEqual(scriptMailtoInfer.app, 'mailto');

    const scriptComEval = prepareToolArgs('cu_script', {
      mode: 'com',
      progid: 'Shell.Application',
      code: '$app.Windows().Count'
    });
    assert.strictEqual(scriptComEval.mode, 'com_eval');
    assert.strictEqual(scriptComEval.prog_id, 'Shell.Application');
    assert.strictEqual(scriptComEval.progid, undefined);
    assert.strictEqual(scriptComEval.script, '$app.Windows().Count');
    assert.strictEqual(scriptComEval.code, undefined);

    const scriptRecipeApp = prepareToolArgs('cu_script', { mode: 'recipe_help', app: 'excel' });
    assert.strictEqual(scriptRecipeApp.mode, 'recipe_help');
    assert.strictEqual(scriptRecipeApp.name, 'excel');
    assert.strictEqual(scriptRecipeApp.app, undefined);

    // 8. CLIXML stderr cleanup (progress-only -> "" & key deleted; error XML -> readable text)
    const progressXml =
      '#< CLIXML\r\n<Objs Version="1.1.0.1" xmlns="http://schemas.microsoft.com/powershell/2004/04">' +
      '<Obj S="progress" RefId="0"><MS><PR N="Record"><AV>Preparing modules for first use.</AV></PR></MS></Obj></Objs>';
    assert.strictEqual(cleanClixmlStderr(progressXml), '');
    const cleanedProgressObj = cleanScriptResponseEgress({ ok: true, stderr: progressXml });
    assert.strictEqual('stderr' in cleanedProgressObj, false, 'Empty cleaned stderr key must be removed');

    const errorXml =
      '#< CLIXML\r\n<Objs Version="1.1.0.1" xmlns="http://schemas.microsoft.com/powershell/2004/04">' +
      '<S S="Error">Boom &lt;test&gt;_x000D__x000A_</S></Objs>';
    assert.strictEqual(cleanClixmlStderr(errorXml), 'Boom <test>');

    console.log('[OK] v2.4.0 Facilitator v3 Regression (Unit): chord collapse, launch_app args/aliases, target classification, ops aliases, cu_inspect/cu_script auto-repairs & CLIXML cleanup verified');
  }

  // v2.4.0 Facilitator v3 Regression (Live MCP): recipe_help alias, deeplink hint, compact WINDOW_NOT_FOUND & clean com_eval
  {
    const { text: excelRecipeText, data: excelRecipe } = await mcp.callToolRaw('cu_script', {
      mode: 'recipe_help',
      app: 'excel'
    });
    assertCompactPayload(excelRecipeText, excelRecipe, 'cu_script(recipe_help, app="excel")', scriptAllowedFalse);
    assert.strictEqual(excelRecipe.ok, true, `cu_script(recipe_help, app="excel") failed: ${JSON.stringify(excelRecipe)}`);
    assert.ok(
      String(excelRecipe.name || '').toLowerCase().includes('excel'),
      `Expected excel_live recipe name, got: ${JSON.stringify(excelRecipe)}`
    );

    const { text: badSchemeText, data: badScheme } = await mcp.callToolRaw('cu_script', {
      mode: 'deeplink',
      url: 'C:\\Windows'
    });
    assertCompactPayload(badSchemeText, badScheme, 'cu_script(deeplink, C:\\Windows)', scriptAllowedFalse);
    assert.strictEqual(badScheme.ok, false, 'deeplink with file path must fail');
    assert.strictEqual(badScheme.error_code, 'DISALLOWED_SCHEME', `Expected DISALLOWED_SCHEME, got: ${JSON.stringify(badScheme)}`);
    assert.ok(
      String(badScheme.recovery_hint || '').toLowerCase().includes('explorer.exe'),
      `Expected recovery_hint to mention explorer.exe, got: ${JSON.stringify(badScheme)}`
    );

    const { text: missingWinText, data: missingWin } = await mcp.callToolRaw('cu_inspect', {
      app: '__nonexistent_proc_v240__',
      depth: 2,
      filter: 'all'
    });
    assertCompactPayload(missingWinText, missingWin, 'cu_inspect(nonexistent proc)', new Set(['ok', 'focus_stolen']));
    assert.strictEqual(missingWin.ok, false, 'cu_inspect on nonexistent process must fail');
    assert.strictEqual(missingWin.error_code, 'WINDOW_NOT_FOUND', `Expected WINDOW_NOT_FOUND, got: ${JSON.stringify(missingWin)}`);
    assert.strictEqual(missingWin.stack, undefined, 'WINDOW_NOT_FOUND error must NOT leak stack trace');

    const { text: comEvalText, data: comEval } = await mcp.callToolRaw('cu_script', {
      mode: 'com_eval',
      progid: 'Shell.Application',
      code: '$app.Windows().Count'
    });
    assertCompactPayload(comEvalText, comEval, 'cu_script(com_eval, Shell.Application)', scriptAllowedFalse);
    assert.strictEqual(comEval.ok, true, `cu_script(com_eval, Shell.Application) failed: ${JSON.stringify(comEval)}`);
    assert.ok(
      !String(comEval.stderr || '').includes('#< CLIXML'),
      `cu_script(com_eval) stderr must not contain #< CLIXML, got: ${JSON.stringify(comEval.stderr)}`
    );

    console.log('[OK] v2.4.0 Facilitator v3 Regression (Live MCP): recipe_help(app:"excel"), deeplink DISALLOWED_SCHEME hint, compact WINDOW_NOT_FOUND & clean com_eval verified');
  }

  // =========================================================================
  // v2.5.0 Generalized Facilitator Regression (Unit — Pillars 1 & 2)
  // =========================================================================
  {
    // 1. Universal camelCase -> snake_case (preserving string values & explicit snake_case priority)
    const camelInspect = prepareToolArgs('cu_inspect', {
      titleContains: 'MyCamelCaseTitle',
      maxDepth: 6,
      interactiveOnly: true,
      maxBytes: 8192
    });
    assert.strictEqual(camelInspect.title_contains, 'MyCamelCaseTitle');
    assert.strictEqual(camelInspect.max_depth, 6);
    assert.strictEqual(camelInspect.interactive_only, true);
    assert.strictEqual(camelInspect.max_bytes, 8192);
    assert.strictEqual(camelInspect.titleContains, undefined);

    const snakePriority = normalizeKeysToSnakeCase({
      timeout_ms: 1000,
      timeoutMs: 9999,
      script: 'Get-Process | Select-Object MainWindowTitle'
    });
    assert.strictEqual(snakePriority.timeout_ms, 1000, 'Explicit snake_case must not be overwritten by camelCase');
    assert.strictEqual(snakePriority.script, 'Get-Process | Select-Object MainWindowTitle', 'String values must never be altered');

    const camelScript = prepareToolArgs('cu_script', {
      mode: 'com_eval',
      progId: 'Shell.Application',
      wrapHistory: true,
      timeoutMs: '2s',
      script: '$app.Windows().Count'
    });
    assert.strictEqual(camelScript.prog_id, 'Shell.Application');
    assert.strictEqual(camelScript.wrap_history, true);
    assert.strictEqual(camelScript.timeout_ms, 2000);
    assert.strictEqual(camelScript.script, '$app.Windows().Count');

    const camelShot = prepareToolArgs('cu_screenshot', {
      windowHandle: '0x1A2B',
      maxDim: '800px',
      drawGrid: 'false'
    });
    assert.strictEqual(camelShot.hwnd, '0x1A2B');
    assert.strictEqual(camelShot.max_dim, 800);
    assert.strictEqual(camelShot.grid, false);

    const camelWatch = prepareToolArgs('cu_watch', {
      hwnd: '0x1234',
      refId: '@s1:txt_total',
      timeoutMs: '1.5s',
      intervalMs: '50ms',
      snapshotAfter: 'true',
      thenBatch: [{ action: 'moveTo', x: '50%', y: '50%' }]
    });
    assert.strictEqual(camelWatch.ref_id, '@s1:txt_total');
    assert.strictEqual(camelWatch.timeout_ms, 1500);
    assert.strictEqual(camelWatch.interval_ms, 50);
    assert.strictEqual(camelWatch.snapshot_after, true);
    assert.strictEqual(camelWatch.then_batch[0].action, 'mouse_move');
    assert.strictEqual(camelWatch.then_batch[0].x, '50%');
    assert.strictEqual(camelWatch.then_batch[0].y, '50%');

    // 2. Semantic Container Auto-Flattening (window, target, selector/locator, options/params, rect/bounds/bbox, start/end, point/position)
    const flatWinTarget = prepareToolArgs('cu_run', {
      window: { handle: '0xABCD', title: 'Documento', app: 'notepad' },
      target: { role: 'Button', name: 'Salva', id: 'btnSave' },
      options: { snapshotAfter: 'false', timeout: '3s' },
      action: 'click'
    });
    assert.strictEqual(flatWinTarget.hwnd, '0xABCD');
    assert.strictEqual(flatWinTarget.title_contains, 'Documento');
    assert.strictEqual(flatWinTarget.process, 'notepad');
    assert.strictEqual(flatWinTarget.target_role, 'Button');
    assert.strictEqual(flatWinTarget.target_name_contains, 'Salva');
    assert.strictEqual(flatWinTarget.target_automation_id, 'btnSave');
    assert.strictEqual(flatWinTarget.snapshot_after, false);
    assert.strictEqual(flatWinTarget.timeout_ms, 3000);
    assert.strictEqual(flatWinTarget.window, undefined);
    assert.strictEqual(flatWinTarget.target, undefined);
    assert.strictEqual(flatWinTarget.options, undefined);
    const flatWinWorker = toWorkerPayload('cu_run', flatWinTarget);
    assert.strictEqual(flatWinWorker.automation_id, 'btnSave');

    const flatLocatorStr = prepareToolArgs('cu_run', { hwnd: '0x1234', action: 'invoke', locator: '@s5:btn_ok' });
    assert.strictEqual(flatLocatorStr.ref, '@s5:btn_ok');
    assert.strictEqual(flatLocatorStr.locator, undefined);

    const flatSelectorObj = prepareToolArgs('cu_run', {
      hwnd: '0x1234',
      action: 'click',
      selector: { controlType: 'Edit', text: 'Email' },
      params: { keepPopupOpen: 'true' }
    });
    assert.strictEqual(flatSelectorObj.target_role, 'Edit');
    assert.strictEqual(flatSelectorObj.target_name_contains, 'Email');
    assert.strictEqual(flatSelectorObj.keep_popup_open, true);
    assert.strictEqual(flatSelectorObj.selector, undefined);
    assert.strictEqual(flatSelectorObj.params, undefined);

    const shotBboxLTRB = prepareToolArgs('cu_screenshot', {
      hwnd: '0x1234',
      bbox: { left: 10, top: 20, right: 210, bottom: 120 }
    });
    assert.deepStrictEqual(shotBboxLTRB.crop, { x: 10, y: 20, w: 200, h: 100, width: 200, height: 100 });
    assert.strictEqual(shotBboxLTRB.bbox, undefined);

    const inspRectArr = prepareToolArgs('cu_inspect', {
      hwnd: '0x1234',
      bounds: [5, 15, 300, 200]
    });
    assert.deepStrictEqual(inspRectArr.region, { x: 5, y: 15, w: 300, h: 200, width: 300, height: 200 });
    assert.strictEqual(inspRectArr.bounds, undefined);

    const moveBounds = prepareToolArgs('cu_run', {
      hwnd: '0x1234',
      action: 'move_window',
      rect: { x: 40, y: 50, width: 800, height: 600 }
    });
    assert.strictEqual(moveBounds.x, 40);
    assert.strictEqual(moveBounds.y, 50);
    assert.strictEqual(moveBounds.width, 800);
    assert.strictEqual(moveBounds.height, 600);
    assert.strictEqual(moveBounds.rect, undefined);

    const dragPctStr = prepareToolArgs('cu_run', {
      hwnd: '0x1234',
      action: 'dragTo',
      start: '25%, 50%',
      end: ['75%', '50%'],
      steps: '8'
    });
    assert.strictEqual(dragPctStr.action, 'drag_and_drop');
    assert.strictEqual(dragPctStr.x, '25%');
    assert.strictEqual(dragPctStr.y, '50%');
    assert.strictEqual(dragPctStr.from_x, '25%');
    assert.strictEqual(dragPctStr.from_y, '50%');
    assert.strictEqual(dragPctStr.to_x, '75%');
    assert.strictEqual(dragPctStr.to_y, '50%');
    assert.strictEqual(dragPctStr.steps, 8);
    assert.strictEqual(dragPctStr.start, undefined);
    assert.strictEqual(dragPctStr.end, undefined);

    const posAnchor = prepareToolArgs('cu_run', {
      hwnd: '0x1234',
      action: 'dblclick',
      position: 'center'
    });
    assert.strictEqual(posAnchor.action, 'double_click_at');
    assert.strictEqual(posAnchor.anchor, 'center');
    assert.strictEqual(posAnchor.position, undefined);

    const pointArr = prepareToolArgs('cu_run', {
      hwnd: '0x1234',
      action: 'hover',
      point: ['120px', '25.5%']
    });
    assert.strictEqual(pointArr.action, 'mouse_move');
    assert.strictEqual(pointArr.x, 120);
    assert.strictEqual(pointArr.y, '25.5%');
    assert.strictEqual(pointArr.point, undefined);

    // 3. Type coercion (durations, px/ints, booleans, single-element arrays, preserved % & anchors)
    const coerced = coerceFieldTypes(
      {
        hwnd: ['0x123'],
        timeout_ms: '500ms',
        wait_ms: '1.5s',
        hold_ms: '250',
        width: '640px',
        height: '480',
        x: '50%',
        y: '25.5%',
        anchor: 'top-left',
        atomic_physical: 'true',
        include_shell: '0',
        interactive_only: '1',
        snapshot_after: 'false'
      },
      'cu_run'
    );
    assert.strictEqual(coerced.hwnd, '0x123');
    assert.strictEqual(coerced.timeout_ms, 500);
    assert.strictEqual(coerced.wait_ms, 1500);
    assert.strictEqual(coerced.hold_ms, 250);
    assert.strictEqual(coerced.width, 640);
    assert.strictEqual(coerced.height, 480);
    assert.strictEqual(coerced.x, '50%');
    assert.strictEqual(coerced.y, '25.5%');
    assert.strictEqual(coerced.anchor, 'top_left');
    assert.strictEqual(coerced.atomic_physical, true);
    assert.strictEqual(coerced.include_shell, false);
    assert.strictEqual(coerced.interactive_only, true);
    assert.strictEqual(coerced.snapshot_after, false);

    // 4. Standard LLM Training Vocabulary (Playwright/Puppeteer/PyAutoGUI/Selenium/WinAppDriver)
    const vocabSteps = prepareToolArgs('cu_run', {
      handle: '0x1234',
      windowTitle: 'TestWin',
      steps: [
        { action: 'dblclick', ref: '@s1:btn_a' },
        { action: 'context_click', x: 50, y: 60 },
        { action: 'typewrite', text: 'Hello world' },
        { action: 'write_text', ref: '@s1:edt_name', text: 'Targeted' },
        { action: 'moveTo', x: 100, y: 200 },
        { action: 'waitForSelector', target_name_contains: 'Salva', timeout: '4s' },
        { action: 'waitForTimeout', timeout: '350ms' },
        { action: 'fill', ref: '@s1:edt_email', value: 'a@b.com' },
        { action: 'press', shortcut: 'Ctrl + Shift + S' }
      ]
    });
    assert.strictEqual(vocabSteps.hwnd, '0x1234');
    assert.strictEqual(vocabSteps.title_contains, 'TestWin');
    assert.strictEqual(vocabSteps.steps[0].action, 'double_click');
    assert.strictEqual(vocabSteps.steps[1].action, 'right_click_at');
    assert.strictEqual(vocabSteps.steps[2].action, 'physical_type');
    assert.strictEqual(vocabSteps.steps[3].action, 'type_text');
    assert.strictEqual(vocabSteps.steps[4].action, 'mouse_move');
    assert.strictEqual(vocabSteps.steps[5].action, 'wait_el');
    assert.strictEqual(vocabSteps.steps[5].timeout_ms, 4000);
    assert.strictEqual(vocabSteps.steps[6].action, 'sleep_ms');
    assert.strictEqual(vocabSteps.steps[6].ms, 350);
    assert.strictEqual(vocabSteps.steps[7].action, 'set_value');
    assert.strictEqual(vocabSteps.steps[8].action, 'physical_type');
    assert.deepStrictEqual(vocabSteps.steps[8].keys, ['Ctrl+Shift+S']);

    // Compact DSL ops aliases
    assert.strictEqual(normalizeCompactOpVerb('dblclick'), 'double_click');
    assert.strictEqual(normalizeCompactOpVerb('hover'), 'mouse_move');
    assert.strictEqual(normalizeCompactOpVerb('moveTo'), 'mouse_move');
    assert.strictEqual(normalizeCompactOpVerb('drag_to'), 'drag_and_drop');
    assert.strictEqual(normalizeCompactOpVerb('wait_for_selector'), 'wait_el');
    assert.strictEqual(normalizeCompactOpVerb('fill'), 'set');
    assert.strictEqual(normalizeCompactOpVerb('typewrite'), 'type');
    assert.strictEqual(normalizeCompactOpVerb('pause'), 'sleep');
    assert.strictEqual(normalizeCompactOpVerb('delay'), 'sleep');

    const parsedV25Ops = parseCompactOps([
      'dblclick 100,200',
      'hover 50%,50%',
      'drag_to 10,20 30,40',
      'wait_for_selector Button:"Salva" 2500',
      'typewrite "ciao"',
      'pause 400ms',
      'delay 1.5s',
      'keys ^+s'
    ].join('\n'));
    assert.strictEqual(parsedV25Ops.length, 8);
    assert.deepStrictEqual(parsedV25Ops[0], { action: 'double_click_at', x: 100, y: 200 });
    assert.deepStrictEqual(parsedV25Ops[1], { action: 'mouse_move', x: '50%', y: '50%' });
    assert.strictEqual(parsedV25Ops[2].action, 'drag_and_drop');
    assert.strictEqual(parsedV25Ops[3].action, 'wait_el');
    assert.strictEqual(parsedV25Ops[4].action, 'physical_type');
    assert.strictEqual(parsedV25Ops[4].text, 'ciao');
    assert.deepStrictEqual(parsedV25Ops[5], { action: 'sleep_ms', ms: 400 });
    assert.deepStrictEqual(parsedV25Ops[6], { action: 'sleep_ms', ms: 1500 });
    assert.deepStrictEqual(parsedV25Ops[7], { action: 'physical_type', keys: ['Ctrl+Shift+s'] });

    // 5. Levenshtein did_you_mean & cu_script mode protection
    assert.strictEqual(levenshteinDistance('deplink', 'deeplink'), 1);
    assert.strictEqual(levenshteinDistance('com_evl', 'com_eval'), 1);
    assert.deepStrictEqual(suggestClosestKey('max_dept', ['max_depth', 'max_nodes', 'max_bytes']), ['max_depth']);

    const repairedDeeplink = prepareToolArgs('cu_script', { mode: 'deplink', url: 'mailto:test@example.com' });
    assert.strictEqual(repairedDeeplink.mode, 'deeplink', '1-edit typo "deplink" must auto-repair to "deeplink"');
    const repairedComEval = prepareToolArgs('cu_script', { mode: 'com_evl', progId: 'Shell.Application', code: '1' });
    assert.strictEqual(repairedComEval.mode, 'com_eval', '1-edit typo "com_evl" must auto-repair to "com_eval"');

    let invalidModeErr = null;
    try {
      prepareToolArgs('cu_script', { mode: 'deplnk' });
    } catch (e) {
      invalidModeErr = e;
    }
    assert.ok(invalidModeErr instanceof ToolValidationError, '2-edit typo mode must throw ToolValidationError');
    assert.strictEqual(invalidModeErr.error_code, 'INVALID_MODE');
    assert.ok(
      Array.isArray(invalidModeErr.did_you_mean) && invalidModeErr.did_you_mean.includes('deeplink'),
      `Expected did_you_mean to include "deeplink", got: ${JSON.stringify(invalidModeErr.did_you_mean)}`
    );

    const unkDiag = detectUnknownParams('cu_inspect', { hwnd: '0x1234', max_dept: 5, timeot_ms: 1000 });
    assert.deepStrictEqual(unkDiag.unknown_params, ['max_dept', 'timeot_ms']);
    assert.ok(unkDiag.did_you_mean.includes('max_depth'));
    assert.ok(unkDiag.did_you_mean.includes('timeout_ms'));

    // 6. Pillar 2: Universal Key Input Canonicalizer
    assert.deepStrictEqual(canonicalizeKeyInput('^s'), ['Ctrl+s']);
    assert.deepStrictEqual(canonicalizeKeyInput('^+s'), ['Ctrl+Shift+s']);
    assert.deepStrictEqual(canonicalizeKeyInput('%{F4}'), ['Alt+F4']);
    assert.deepStrictEqual(canonicalizeKeyInput('^a'), ['Ctrl+a']);
    assert.deepStrictEqual(canonicalizeKeyInput('{ENTER}'), ['Enter']);
    assert.deepStrictEqual(canonicalizeKeyInput('{TAB}'), ['Tab']);
    assert.deepStrictEqual(canonicalizeKeyInput('{ESC}'), ['Esc']);
    assert.deepStrictEqual(canonicalizeKeyInput('{BS}'), ['Backspace']);
    assert.deepStrictEqual(canonicalizeKeyInput('{BACKSPACE}'), ['Backspace']);
    assert.deepStrictEqual(canonicalizeKeyInput('{DEL}'), ['Delete']);
    assert.deepStrictEqual(canonicalizeKeyInput('{PGUP}'), ['PageUp']);
    assert.deepStrictEqual(canonicalizeKeyInput('{PGDN}'), ['PageDown']);
    assert.deepStrictEqual(canonicalizeKeyInput('+'), ['+'], 'Standalone "+" must not be treated as Shift prefix');
    assert.deepStrictEqual(canonicalizeKeyInput('Ctrl + Shift + S'), ['Ctrl+Shift+S']);
    assert.deepStrictEqual(canonicalizeKeyInput('control + a'), ['Ctrl+a']);
    assert.deepStrictEqual(canonicalizeKeyInput('alt + f4'), ['Alt+F4']);
    assert.deepStrictEqual(canonicalizeKeyInput(['ctrl', 's']), ['Ctrl+s']);
    assert.deepStrictEqual(canonicalizeKeyInput(['Control', 'Shift', 'Escape']), ['Ctrl+Shift+Esc']);
    assert.deepStrictEqual(canonicalizeKeyInput(['Command', 'Spacebar']), ['Win+Space']);
    assert.deepStrictEqual(canonicalizeKeyInput(['Option', 'Return']), ['Alt+Enter']);
    assert.deepStrictEqual(canonicalizeKeyInput(['Super', 'Bksp']), ['Win+Backspace']);
    assert.deepStrictEqual(canonicalizeKeyInput(['Meta', 'Ins']), ['Win+Insert']);
    assert.deepStrictEqual(canonicalizeKeyInput({ modifiers: ['ctrl', 'shift'], key: 's' }), ['Ctrl+Shift+s']);
    assert.deepStrictEqual(canonicalizeKeyInput(['Enter', 'Tab']), ['Enter', 'Tab']);
    assert.deepStrictEqual(canonicalizeKeyInput(['Return', 'Del']), ['Enter', 'Delete']);
    assert.deepStrictEqual(canonicalizeKeyInput(['Ctrl+a', 'Delete']), ['Ctrl+a', 'Delete']);
    assert.deepStrictEqual(canonicalizeKeyInput(['a', 'b']), ['a', 'b']);
    assert.deepStrictEqual(canonicalizeKeyInput(['Ctrl', 'Shift']), ['Ctrl', 'Shift']);
    assert.deepStrictEqual(canonicalizeKeyInput(['Ctrl', 'a', 'Delete']), ['Ctrl', 'a', 'Delete']);

    const modKeyRun = prepareToolArgs('cu_run', {
      hwnd: '0x1234',
      action: 'press',
      modifiers: ['ctrl', 'shift'],
      key: 's'
    });
    assert.strictEqual(modKeyRun.action, 'physical_type');
    assert.deepStrictEqual(modKeyRun.keys, ['Ctrl+Shift+s']);
    assert.strictEqual(modKeyRun.modifiers, undefined);
    assert.strictEqual(modKeyRun.key, undefined);

    // Ensure mouse action modifiers are NOT consumed by key canonicalizer
    const shiftClickKeep = prepareToolArgs('cu_run', {
      hwnd: '0x1234',
      action: 'click',
      x: 100,
      y: 100,
      modifiers: ['shift']
    });
    assert.deepStrictEqual(shiftClickKeep.modifiers, ['shift']);

    console.log('[OK] v2.5.0 Generalized Facilitator Regression (Unit): Pillars 1 & 2 (camelCase, auto-flatten, coercion, LLM vocab, Levenshtein mode guard, Key Canonicalizer) verified');
  }

  // =========================================================================
  // v2.5.0 Generalized Facilitator Regression (Live MCP — Pillars 3, 4, 5, 6, 7)
  // =========================================================================
  {
    // Pillar 7: WINDOW_NOT_FOUND + available_windows (up to 5 real visible windows, zero stack)
    const { text: nfText, data: nfData } = await mcp.callToolRaw('cu_inspect', {
      app: '__nonexistent_v250__'
    });
    assertCompactPayload(nfText, nfData, 'cu_inspect(v250 WINDOW_NOT_FOUND)', new Set(['ok', 'focus_stolen']));
    assert.strictEqual(nfData.ok, false, 'cu_inspect on nonexistent app must fail');
    assert.strictEqual(nfData.error_code, 'WINDOW_NOT_FOUND', `Expected WINDOW_NOT_FOUND, got: ${JSON.stringify(nfData)}`);
    assert.strictEqual(nfData.stack, undefined, 'WINDOW_NOT_FOUND must NEVER leak stack trace');
    assert.ok(
      Array.isArray(nfData.available_windows) && nfData.available_windows.length <= 5,
      `Expected available_windows array (<= 5 entries), got: ${JSON.stringify(nfData)}`
    );
    if (nfData.available_windows.length > 0) {
      const sampleWin = nfData.available_windows[0];
      const validShape =
        (typeof sampleWin === 'string' && sampleWin.includes('0x')) ||
        (sampleWin && typeof sampleWin === 'object' && Boolean(sampleWin.hwnd || sampleWin.process || sampleWin.title));
      assert.ok(validShape, `Unexpected available_windows entry shape: ${JSON.stringify(sampleWin)}`);
    }
    console.log(`[OK] v2.5.0 Pillar 7 (Live MCP): WINDOW_NOT_FOUND returned ${nfData.available_windows.length} available_windows (zero stack)`);

    // Pillars 3 & 6 on Calculator (launched & closed cleanly)
    if (RUN_GUI) {
    let v25CalcHwnd = null;
    try {
      const { data: calcOpen } = await mcp.callToolRaw('cu_run', {
        action: 'launch_app',
        command: 'calc.exe',
        reuse_existing: true,
        snapshot_after: true
      });
      assert.strictEqual(calcOpen.ok, true, `Failed to launch/reuse Calculator for v2.5.0 live test: ${JSON.stringify(calcOpen)}`);
      v25CalcHwnd = calcOpen.hwnd;
      assert.ok(v25CalcHwnd, 'Expected valid Calculator hwnd');

      await mcp.callTool('cu_inspect', {
        mode: 'snapshot',
        hwnd: v25CalcHwnd,
        interactive_only: true
      });

      // Pillar 6 (Bilingual IT<->EN): invoke English "Equals" / "Clear" on Italian (or English) Calculator
      const v25RunAllowedFalse = new Set(['ok', 'focus_stolen', 'truncated', 'is_diff']);
      const { text: biText, data: biRes } = await mcp.callToolRaw('cu_run', {
        hwnd: v25CalcHwnd,
        action: 'invoke',
        target: 'Equals',
        snapshot_after: false
      });
      assertCompactPayload(biText, biRes, 'cu_run(v250 Pillar 6 Bilingual Equals)', v25RunAllowedFalse);
      assert.strictEqual(biRes.ok, true, `Pillar 6 bilingual invoke("Equals") failed: ${JSON.stringify(biRes)}`);
      assert.strictEqual(biRes.focus_stolen, false, 'Pillar 6 bilingual invoke must not steal focus');

      // Pillar 3 (CoordinateResolver: percentage "50%" and semantic anchor "center")
      const { text: pctText, data: pctRes } = await mcp.callToolRaw('cu_run', {
        hwnd: v25CalcHwnd,
        action: 'double_click_at',
        x: '50%',
        y: '50%',
        snapshot_after: false
      });
      assertCompactPayload(pctText, pctRes, 'cu_run(v250 Pillar 3 percent coords)', v25RunAllowedFalse);
      assert.strictEqual(pctRes.ok, true, `Pillar 3 percentage coords failed: ${JSON.stringify(pctRes)}`);
      assert.notStrictEqual(pctRes.error_code, 'INVALID_COORDS');

      const { text: ancText, data: ancRes } = await mcp.callToolRaw('cu_run', {
        hwnd: v25CalcHwnd,
        action: 'right_click_at',
        anchor: 'center',
        snapshot_after: false
      });
      assertCompactPayload(ancText, ancRes, 'cu_run(v250 Pillar 3 anchor center)', v25RunAllowedFalse);
      assert.strictEqual(ancRes.ok, true, `Pillar 3 semantic anchor "center" failed: ${JSON.stringify(ancRes)}`);
      assert.notStrictEqual(ancRes.error_code, 'INVALID_COORDS');

      console.log('[OK] v2.5.0 Pillars 3 & 6 (Live MCP): CoordinateResolver ("50%", anchor:"center") & Bilingual IT<->EN ("Equals") verified');
    } finally {
      if (v25CalcHwnd) {
        await mcp.callTool('cu_run', { hwnd: v25CalcHwnd, action: 'close_window', snapshot_after: false }).catch(() => {});
      }
    }

    // Pillars 4 & 5 on Notepad (Modal Dialog Auto-Detection & State-Delta title_changed + zero bloat)
    let npHwnd = null;
    let npPid = null;
    try {
      const { data: npOpen } = await mcp.callToolRaw('cu_run', {
        action: 'launch_app',
        command: 'notepad.exe',
        reuse_existing: false,
        snapshot_after: true
      });
      npPid = (npOpen && npOpen.pid) || null;
      if (npOpen && npOpen.ok && npOpen.hwnd) {
        npHwnd = npOpen.hwnd;

        // Type into Notepad so title mutates (e.g. adds '*') -> Pillar 5 State-Delta + compact check
        const { text: npTypeText, data: npTypeRes } = await mcp.callToolRaw('cu_run', {
          hwnd: npHwnd,
          action: 'typewrite',
          text: 'v250_state_delta_test',
          snapshot_after: false
        });
        assertCompactPayload(
          npTypeText,
          npTypeRes,
          'cu_run(v250 Pillar 5 Notepad state-delta)',
          new Set(['ok', 'focus_stolen', 'physical_input_used', 'truncated', 'is_diff'])
        );
        assert.strictEqual(npTypeRes.ok, true, `Notepad typewrite failed: ${JSON.stringify(npTypeRes)}`);

        // Open Save As (#32770) modal dialog via Ctrl+S -> Pillar 4 Modal Dialog Auto-Detection
        const { text: saveText, data: saveRes } = await mcp.callToolRaw('cu_run', {
          hwnd: npHwnd,
          action: 'press',
          shortcut: '^s',
          snapshot_after: false
        });
        assertCompactPayload(
          saveText,
          saveRes,
          'cu_run(v250 Pillar 4 Ctrl+S)',
          new Set(['ok', 'focus_stolen', 'physical_input_used', 'truncated', 'is_diff'])
        );
        await new Promise((r) => setTimeout(r, 450));

        const { text: probeText, data: probeRes } = await mcp.callToolRaw('cu_inspect', {
          mode: 'snapshot',
          hwnd: npHwnd,
          interactive_only: true
        });
        assertCompactPayload(
          probeText,
          probeRes,
          'cu_inspect(v250 Pillar 4 blocking_dialog probe)',
          new Set(['ok', 'focus_stolen', 'truncated', 'is_diff'])
        );
        const modalInfo = probeRes.blocking_dialog || saveRes.blocking_dialog;
        if (modalInfo) {
          assert.match(String(modalInfo.hwnd || ''), /^0x[0-9a-f]+$/i, `blocking_dialog must include hex hwnd: ${JSON.stringify(modalInfo)}`);
          assert.ok(
            Array.isArray(modalInfo.buttons) && modalInfo.buttons.length > 0,
            `blocking_dialog must list buttons with ref_id: ${JSON.stringify(modalInfo)}`
          );
          // Dismiss modal cleanly via Cancel / Annulla (Pillar 6 bilingual) or Esc fallback
          const cancelRes = await mcp.callTool('cu_run', {
            hwnd: modalInfo.hwnd,
            action: 'invoke',
            target: 'Cancel',
            snapshot_after: false
          });
          if (!cancelRes.ok) {
            await mcp.callTool('cu_run', { hwnd: modalInfo.hwnd, action: 'press', key: 'Esc', snapshot_after: false }).catch(() => {});
          }
          console.log(
            `[OK] v2.5.0 Pillars 4 & 5 (Live MCP): blocking_dialog detected (hwnd=${modalInfo.hwnd}, buttons=${modalInfo.buttons.length}) & dismissed cleanly; title_changed=${npTypeRes.title_changed ?? 'n/a'}`
          );
        } else {
          // Dismiss any dialog with Esc just in case
          await mcp.callTool('cu_run', { hwnd: npHwnd, action: 'press', key: 'Esc', snapshot_after: false }).catch(() => {});
          console.log(`[OK] v2.5.0 Pillar 5 (Live MCP): Notepad state-delta compact payload verified (title_changed=${npTypeRes.title_changed ?? 'n/a'})`);
        }
      }
    } finally {
      if (npHwnd) {
        await mcp.callTool('cu_run', { hwnd: npHwnd, action: 'press', key: 'Esc', snapshot_after: false }).catch(() => {});
        const closeNp = await mcp.callTool('cu_run', { hwnd: npHwnd, action: 'close_window', snapshot_after: false }).catch(() => ({}));
        if (closeNp && closeNp.blocking_dialog && closeNp.blocking_dialog.hwnd) {
          await mcp.callTool('cu_run', {
            hwnd: closeNp.blocking_dialog.hwnd,
            action: 'invoke',
            target: "Don't save",
            snapshot_after: false
          }).catch(() => {});
        } else if (!closeNp || closeNp.window_closed !== true) {
          await new Promise((r) => setTimeout(r, 250));
          await mcp.callTool('cu_run', {
            hwnd: npHwnd,
            action: 'invoke',
            target: "Don't save",
            snapshot_after: false
          }).catch(() => {});
        }
      }
      if (npPid) {
        try {
          spawnSync('taskkill', ['/F', '/PID', String(npPid)], { windowsHide: true, timeout: 3000 });
        } catch (_e) {}
      }
    }
    } else {
      console.log('[SKIP GUI] Skipping v2.5.0 Live MCP (Calculator & Notepad GUI tests)');
    }
  }

  // =========================================================================
  // v2.5.1 Generalized Facilitator Regression (Unit JS)
  // =========================================================================
  {
    // 1. cu_inspect(mode:"interactive" / aliases) -> mode:"snapshot" + interactive_only:true (zero INVALID_MODE)
    const directInspectInt = facilitateInspectArgs({ mode: 'interactive', hwnd: '0x1' });
    assert.strictEqual(directInspectInt.mode, 'snapshot');
    assert.strictEqual(directInspectInt.interactive_only, true);
    assert.strictEqual(directInspectInt.hwnd, '0x1');

    for (const modeAlias of ['interactive', 'interactive_only', 'controls', 'elements', 'Interactive']) {
      const prepInt = prepareToolArgs('cu_inspect', { mode: modeAlias, hwnd: '0x1' });
      assert.strictEqual(prepInt.mode, 'snapshot', `cu_inspect(mode:"${modeAlias}") must rewrite to "snapshot"`);
      assert.strictEqual(prepInt.interactive_only, true, `cu_inspect(mode:"${modeAlias}") must set interactive_only:true`);
      assert.strictEqual(prepInt.hwnd, '0x1');
    }
    const prepIntOverride = prepareToolArgs('cu_inspect', { mode: 'interactive', interactive_only: false, hwnd: '0x1' });
    assert.strictEqual(prepIntOverride.mode, 'snapshot');
    assert.strictEqual(prepIntOverride.interactive_only, false, 'Explicit interactive_only:false must be preserved');

    // 2. coord_space + atomic_physical:true on click (top-level)
    const clickScreenPrep = prepareToolArgs('cu_run', {
      action: 'click',
      x: 100,
      y: 200,
      coord_space: 'screen',
      atomic_physical: true
    });
    assert.strictEqual(clickScreenPrep.coord_mode, 'screen');
    assert.strictEqual(clickScreenPrep.is_screen_coords, true);
    assert.strictEqual(clickScreenPrep.force_foreground_fallback, true);
    assert.strictEqual(clickScreenPrep.atomic_physical, true);
    assert.strictEqual(clickScreenPrep.coord_space, undefined);
    const clickScreenWorker = toWorkerPayload('cu_run', clickScreenPrep);
    assert.strictEqual(clickScreenWorker.coord_mode, 'screen');
    assert.strictEqual(clickScreenWorker.is_screen_coords, true);
    assert.strictEqual(clickScreenWorker.force_foreground_fallback, true);
    assert.strictEqual(clickScreenWorker.atomic_physical, true);

    // Ensure invoke does NOT receive force_foreground_fallback even with atomic_physical:true
    const invokeBgPrep = prepareToolArgs('cu_run', {
      hwnd: '0x1',
      action: 'invoke',
      ref: '@s1:btn_ok',
      atomic_physical: true
    });
    assert.strictEqual(invokeBgPrep.force_foreground_fallback, undefined, 'action:"invoke" must stay UIA background (no force_foreground_fallback)');
    const invokeBgWorker = toWorkerPayload('cu_run', invokeBgPrep);
    assert.strictEqual(invokeBgWorker.force_foreground_fallback, undefined);

    // 3. Per-step atomic_physical:true + coord_space:"window" inside ops batch (no top-level atomic_physical)
    const opsS10Prep = prepareToolArgs('cu_run', {
      hwnd: '0x1',
      ops: [
        { action: 'click', x: 350, y: 400, atomic_physical: true, coord_space: 'window' },
        { action: 'wait', ms: 200 },
        { action: 'type', text: 'S10 OK', atomic_physical: true }
      ]
    });
    assert.strictEqual(opsS10Prep.confirm_foreground_intrusion, true);
    assert.strictEqual(opsS10Prep.steps.length, 3);
    assert.strictEqual(opsS10Prep.steps[0].force_foreground_fallback, true);
    assert.strictEqual(opsS10Prep.steps[0].atomic_physical, true);
    assert.strictEqual(opsS10Prep.steps[0].coord_mode, 'window');
    assert.strictEqual(opsS10Prep.steps[0].is_screen_coords, false);
    assert.strictEqual(opsS10Prep.steps[0].coord_space, undefined);
    assert.strictEqual(opsS10Prep.steps[1].action, 'sleep_ms');
    assert.strictEqual(opsS10Prep.steps[1].ms, 200);
    assert.strictEqual(opsS10Prep.steps[2].action, 'physical_type');
    assert.strictEqual(opsS10Prep.steps[2].atomic_physical, true);

    const opsS10Worker = toWorkerPayload('cu_run', opsS10Prep);
    assert.strictEqual(opsS10Worker.steps[0].force_foreground_fallback, true);
    assert.strictEqual(opsS10Worker.steps[0].atomic_physical, true);
    assert.strictEqual(opsS10Worker.steps[0].coord_mode, 'window');
    assert.strictEqual(opsS10Worker.steps[0].is_screen_coords, false);
    assert.strictEqual(opsS10Worker.steps[2].value, 'S10 OK');

    // 4. scroll(direction, amount) -> lowercase direction, integer amount & copied repeat
    const scrollPrep = prepareToolArgs('cu_run', {
      action: 'scroll',
      ref: '@s1:lst_items',
      direction: 'down',
      amount: '15'
    });
    assert.strictEqual(scrollPrep.action, 'scroll');
    assert.strictEqual(scrollPrep.direction, 'down');
    assert.strictEqual(scrollPrep.amount, 15);
    assert.strictEqual(scrollPrep.repeat, 15);
    const scrollWorker = toWorkerPayload('cu_run', scrollPrep);
    assert.strictEqual(scrollWorker.action, 'scroll');
    assert.strictEqual(scrollWorker.direction, 'down');
    assert.strictEqual(scrollWorker.amount, 15);
    assert.strictEqual(scrollWorker.repeat, 15);

    // Explicit repeat must not be overwritten by amount
    const scrollRepeatPrep = prepareToolArgs('cu_run', {
      action: 'scroll',
      ref: '@s1:lst_items',
      direction: 'UP',
      amount: '15',
      repeat: 3
    });
    assert.strictEqual(scrollRepeatPrep.direction, 'up');
    assert.strictEqual(scrollRepeatPrep.amount, 15);
    assert.strictEqual(scrollRepeatPrep.repeat, 3);

    console.log('[OK] v2.5.1 Generalized Facilitator Regression (Unit): cu_inspect(mode:"interactive"), coord_space, per-step atomic_physical clicks & scroll(direction, amount) verified');
  }

  // =========================================================================
  // v2.5.1 Generalized Facilitator Regression (Live MCP: T-v251-1, T-v251-2, T-v251-3)
  // =========================================================================
  if (RUN_GUI) {
    const v251AllowedFalse = new Set(['ok', 'focus_stolen', 'truncated', 'is_diff']);
    const parseCompactNode = (line) => {
      if (typeof line !== 'string') return null;
      const clean = line.replace(/^[+~-]\s*/, '');
      const parts = clean.split('|');
      if (parts.length < 3) return null;
      return {
        raw: line,
        ref: parts[0].trim(),
        role: (parts[1] || '').trim(),
        name: (parts[2] || '').trim(),
        tail: parts.slice(3).join('|')
      };
    };
    const isUndoEnabledInNodes = (nodes) => {
      for (const line of nodes || []) {
        const n = parseCompactNode(line);
        if (!n) continue;
        const nameHit = /^(annulla|undo)\b/i.test(n.name);
        const refHit = n.ref.toLowerCase().includes('annulla') || n.ref.toLowerCase().includes('undo');
        if ((nameHit || refHit) && !/\bdisabled\b/i.test(n.tail)) {
          return true;
        }
      }
      return false;
    };
    const cleanupPaintInstance = async (hwnd, pid) => {
      if (hwnd) {
        await mcp.callTool('cu_run', { hwnd, action: 'press', key: 'Esc', snapshot_after: false }).catch(() => {});
        const closeRes = await mcp.callTool('cu_run', { hwnd, action: 'close_window', snapshot_after: false }).catch(() => ({}));
        if (closeRes && closeRes.blocking_dialog && closeRes.blocking_dialog.hwnd) {
          await mcp.callTool('cu_run', {
            hwnd: closeRes.blocking_dialog.hwnd,
            action: 'invoke',
            target: "Don't save",
            snapshot_after: false
          }).catch(() => {});
        } else if (!closeRes || closeRes.window_closed !== true) {
          await new Promise((r) => setTimeout(r, 250));
          await mcp.callTool('cu_run', {
            hwnd,
            action: 'invoke',
            target: "Don't save",
            snapshot_after: false
          }).catch(() => {});
        }
      }
      if (pid) {
        try {
          spawnSync('taskkill', ['/F', '/PID', String(pid)], { windowsHide: true, timeout: 3000 });
        } catch (_e) {}
      }
    };

    // T-v251-1: Light-Dismiss Flyout + Physical Drag on mspaint.exe (regression S08/S09)
    let paint1Hwnd = null;
    let paint1Pid = null;
    try {
      const { data: paintOpen } = await mcp.callToolRaw('cu_run', {
        action: 'launch_app',
        command: 'mspaint.exe',
        reuse_existing: false,
        snapshot_after: true
      });
      paint1Pid = (paintOpen && paintOpen.pid) || null;
      assert.strictEqual(paintOpen.ok, true, `T-v251-1 failed to launch mspaint.exe: ${JSON.stringify(paintOpen)}`);
      paint1Hwnd = paintOpen.hwnd;
      assert.ok(paint1Hwnd, 'T-v251-1 expected valid Paint hwnd');

      await new Promise((r) => setTimeout(r, 450));
      const { text: pSnapText, data: pSnap } = await mcp.callToolRaw('cu_inspect', {
        hwnd: paint1Hwnd,
        mode: 'interactive'
      });
      assertCompactPayload(pSnapText, pSnap, 'cu_inspect(v251 T1 Paint interactive)', v251AllowedFalse);
      assert.strictEqual(pSnap.ok, true, `T-v251-1 Paint inspect failed: ${JSON.stringify(pSnap)}`);
      assert.ok((pSnap.node_count || 0) > 0, 'T-v251-1 Paint inspect must return nodes');

      const paintNodes = (pSnap.nodes || []).map(parseCompactNode).filter(Boolean);
      const shapesBtn =
        paintNodes.find((n) => /^(forme|shapes)$/i.test(n.name) && /button|split|toggle|menu/i.test(n.role)) ||
        paintNodes.find((n) => /\b(forme|shapes)\b/i.test(n.name) && /button|split|toggle|menu/i.test(n.role));

      if (shapesBtn) {
        const shapesRes = await mcp.callTool('cu_run', {
          hwnd: paint1Hwnd,
          action: 'click',
          ref: shapesBtn.ref,
          keep_popup_open: true,
          snapshot_after: false
        });
        await new Promise((r) => setTimeout(r, 300));
        const popupNodes = ((shapesRes && shapesRes.popup_snapshot && shapesRes.popup_snapshot.nodes) || [])
          .map(parseCompactNode)
          .filter(Boolean);
        const shapeTarget =
          popupNodes.find((n) => /\b(ovale|oval|ellisse|ellipse|rettangolo|rectangle)\b/i.test(n.name)) ||
          popupNodes.find((n) => /toggle|button|listitem|menuitem/i.test(n.role) && n.ref.startsWith('@'));
        if (shapeTarget) {
          await mcp.callTool('cu_run', {
            hwnd: (shapesRes && shapesRes.popup_hwnd) || paint1Hwnd,
            action: 'click',
            ref: shapeTarget.ref,
            keep_popup_open: true,
            snapshot_after: false
          }).catch(() => {});
          await new Promise((r) => setTimeout(r, 150));
        }
      } else {
        // Wide ribbon where shapes are directly inline
        const inlineShape = paintNodes.find(
          (n) => /\b(ovale|oval|ellisse|ellipse|rettangolo|rectangle)\b/i.test(n.name) && /toggle|button|listitem/i.test(n.role)
        );
        if (inlineShape) {
          await mcp.callTool('cu_run', {
            hwnd: paint1Hwnd,
            action: 'click',
            ref: inlineShape.ref,
            keep_popup_open: true,
            snapshot_after: false
          }).catch(() => {});
          await new Promise((r) => setTimeout(r, 150));
        }
      }

      // Execute physical drag WITHOUT manually closing any light-dismiss flyout
      const { text: dragText, data: dragRes } = await mcp.callToolRaw('cu_run', {
        hwnd: paint1Hwnd,
        action: 'drag',
        atomic_physical: true,
        from: ['35%', '45%'],
        to: ['60%', '65%'],
        snapshot_after: true
      });
      assertCompactPayload(dragText, dragRes, 'cu_run(v251 T1 Paint physical drag over flyout)', v251AllowedFalse);
      assert.strictEqual(dragRes.ok, true, `T-v251-1 drag must succeed: ${JSON.stringify(dragRes)}`);

      const { text: pAfterText, data: pAfterSnap } = await mcp.callToolRaw('cu_inspect', {
        hwnd: paint1Hwnd,
        mode: 'interactive'
      });
      assertCompactPayload(pAfterText, pAfterSnap, 'cu_inspect(v251 T1 post-drag verify)', v251AllowedFalse);
      const undoEnabledAfterDrag =
        isUndoEnabledInNodes(dragRes.snapshot_after?.nodes) ||
        isUndoEnabledInNodes(pAfterSnap?.nodes);
      assert.ok(
        Boolean(dragRes.dismissed_transient_popup) || undoEnabledAfterDrag,
        `T-v251-1 drag must report dismissed_transient_popup or enable Undo/Annulla: dragRes=${JSON.stringify(dragRes)}`
      );
      console.log(
        `[OK] v2.5.1 T-v251-1 (Live MCP): Light-Dismiss flyout + physical drag verified (dismissed_transient_popup=${dragRes.dismissed_transient_popup ?? 'n/a'}, undo_enabled=${undoEnabledAfterDrag})`
      );
    } finally {
      await cleanupPaintInstance(paint1Hwnd, paint1Pid);
    }

    // T-v251-2: Per-Step atomic_physical:true Click + Wait + Type without top-level atomic_physical (regression S10)
    let paint2Hwnd = null;
    let paint2Pid = null;
    try {
      const { data: paint2Open } = await mcp.callToolRaw('cu_run', {
        action: 'launch_app',
        command: 'mspaint.exe',
        reuse_existing: false,
        snapshot_after: true
      });
      paint2Pid = (paint2Open && paint2Open.pid) || null;
      assert.strictEqual(paint2Open.ok, true, `T-v251-2 failed to launch mspaint.exe: ${JSON.stringify(paint2Open)}`);
      paint2Hwnd = paint2Open.hwnd;
      assert.ok(paint2Hwnd, 'T-v251-2 expected valid Paint hwnd');

      await new Promise((r) => setTimeout(r, 450));
      const p2Snap = await mcp.callTool('cu_inspect', { hwnd: paint2Hwnd, mode: 'interactive' });
      const p2Nodes = (p2Snap.nodes || []).map(parseCompactNode).filter(Boolean);
      const textBtn =
        p2Nodes.find((n) => /^(testo|text)$/i.test(n.name) && /button|toggle/i.test(n.role)) ||
        p2Nodes.find((n) => /\b(testo|text)\b/i.test(n.name) && /button|toggle/i.test(n.role));
      let textToolSelected = false;
      if (textBtn) {
        const selTextRes = await mcp.callTool('cu_run', {
          hwnd: paint2Hwnd,
          action: 'click',
          ref: textBtn.ref,
          snapshot_after: false
        }).catch(() => ({}));
        textToolSelected = Boolean(selTextRes && selTextRes.ok);
        await new Promise((r) => setTimeout(r, 200));
      }

      // Put Paint behind user foreground window so per-step physical click MUST visibly steal focus (not silent PostMessage)
      ensureBehindUserWindow(paint2Hwnd, userFgWin ? userFgWin.hwnd : '0x0');
      await new Promise((r) => setTimeout(r, 250));

      const { text: s10Text, data: s10Res } = await mcp.callToolRaw('cu_run', {
        hwnd: paint2Hwnd,
        ops: [
          { action: 'click', x: '40%', y: '50%', atomic_physical: true, coord_space: 'window' },
          { action: 'wait', ms: 150 },
          { action: 'type', text: 'v251', atomic_physical: true },
          { action: 'wait', ms: 150 },
          { action: 'click', x: '20%', y: '30%', atomic_physical: true, coord_space: 'window' }
        ],
        snapshot_after: true
      });
      assertCompactPayload(s10Text, s10Res, 'cu_run(v251 T2 per-step atomic_physical ops)', v251AllowedFalse);
      assert.strictEqual(s10Res.ok, true, `T-v251-2 batch must succeed: ${JSON.stringify(s10Res)}`);
      assert.strictEqual(s10Res.steps_executed, 5, `T-v251-2 expected 5 steps executed, got ${s10Res.steps_executed}`);

      const step0 = s10Res.results?.[0] || {};
      assert.strictEqual(step0.ok, true, `T-v251-2 step 0 click must succeed: ${JSON.stringify(step0)}`);
      assert.strictEqual(
        step0.focus_stolen,
        true,
        `T-v251-2 step 0 click must execute in physical mode (focus_stolen===true, not silent PostMessage): ${JSON.stringify(step0)}`
      );
      assert.ok(
        !/postmessage/i.test(String(step0.method_used || '')),
        `T-v251-2 step 0 click must not use silent PostMessage: ${JSON.stringify(step0)}`
      );

      let undoEnabledAfterText = false;
      if (textToolSelected) {
        const p2After = await mcp.callTool('cu_inspect', { hwnd: paint2Hwnd, mode: 'interactive' });
        undoEnabledAfterText =
          isUndoEnabledInNodes(s10Res.snapshot_after?.nodes) ||
          isUndoEnabledInNodes(p2After?.nodes);
        assert.ok(
          undoEnabledAfterText,
          `T-v251-2 expected Undo/Annulla enabled after selecting Text tool & running physical click+type batch`
        );
      }
      console.log(
        `[OK] v2.5.1 T-v251-2 (Live MCP): Per-step atomic_physical click+wait+type verified (step0.focus_stolen=${step0.focus_stolen}, step0.method=${step0.method_used ?? 'n/a'}, text_tool=${textToolSelected}, undo_enabled=${undoEnabledAfterText})`
      );
    } finally {
      await cleanupPaintInstance(paint2Hwnd, paint2Pid);
    }

    // T-v251-3: cu_inspect(mode:"interactive") + UWP Minimized Auto-Unminimize + close_window Telemetry (regression S13/S17)
    let v251CalcHwnd = null;
    try {
      const { data: calcOpen } = await mcp.callToolRaw('cu_run', {
        action: 'launch_app',
        command: 'calc.exe',
        reuse_existing: true,
        snapshot_after: false
      });
      assert.strictEqual(calcOpen.ok, true, `T-v251-3 failed to launch/reuse calc.exe: ${JSON.stringify(calcOpen)}`);
      v251CalcHwnd = calcOpen.hwnd;
      assert.ok(v251CalcHwnd, 'T-v251-3 expected valid Calculator hwnd');

      ensureBehindUserWindow(v251CalcHwnd, userFgWin ? userFgWin.hwnd : '0x0');
      await new Promise((r) => setTimeout(r, 250));

      // 1. cu_inspect(mode:"interactive") -> ok===true, node_count > 0
      const { text: intModeText, data: intModeData } = await mcp.callToolRaw('cu_inspect', {
        hwnd: v251CalcHwnd,
        mode: 'interactive'
      });
      assertCompactPayload(intModeText, intModeData, 'cu_inspect(v251 T3 mode:interactive)', v251AllowedFalse);
      assert.strictEqual(intModeData.ok, true, `T-v251-3 cu_inspect(mode:"interactive") failed: ${JSON.stringify(intModeData)}`);
      assert.ok((intModeData.node_count || 0) > 0, `T-v251-3 expected node_count > 0, got: ${JSON.stringify(intModeData)}`);

      // 2. Minimize Calculator, then execute background UIA batch (9 * 9 = 81)
      const { text: minText, data: minRes } = await mcp.callToolRaw('cu_run', {
        hwnd: v251CalcHwnd,
        action: 'window_state',
        state: 'minimize',
        snapshot_after: false
      });
      assertCompactPayload(minText, minRes, 'cu_run(v251 T3 minimize calc)', v251AllowedFalse);
      assert.strictEqual(minRes.ok, true, `T-v251-3 minimize failed: ${JSON.stringify(minRes)}`);
      await new Promise((r) => setTimeout(r, 350));

      const { text: minBatchText, data: minBatchRes } = await mcp.callToolRaw('cu_run', {
        hwnd: v251CalcHwnd,
        snapshot_after: false,
        steps: [
          { action: 'click', automation_id: 'clearEntryButton', optional: true },
          { action: 'click', automation_id: 'clearButton', optional: true },
          { action: 'click', automation_id: 'num9Button' },
          { action: 'click', automation_id: 'multiplyButton' },
          { action: 'click', automation_id: 'num9Button' },
          { action: 'click', automation_id: 'equalButton' },
          { action: 'read_value', automation_id: 'CalculatorResults' }
        ]
      });
      assertCompactPayload(minBatchText, minBatchRes, 'cu_run(v251 T3 UWP minimized batch)', v251AllowedFalse);
      assert.strictEqual(minBatchRes.ok, true, `T-v251-3 minimized UIA batch failed: ${JSON.stringify(minBatchRes)}`);
      assert.strictEqual(
        minBatchRes.auto_unminimized,
        true,
        `T-v251-3 expected auto_unminimized===true on minimized UWP batch, got: ${JSON.stringify(minBatchRes)}`
      );
      assert.strictEqual(
        minBatchRes.focus_stolen,
        false,
        `T-v251-3 expected focus_stolen===false on minimized UWP batch, got: ${JSON.stringify(minBatchRes)}`
      );
      const calcVal = String(
        minBatchRes.results?.[6]?.val ??
          minBatchRes.results?.[6]?.value ??
          minBatchRes.results?.[6]?.name ??
          ''
      );
      assert.ok(calcVal.includes('81'), `T-v251-3 expected 9*9=81, got: ${JSON.stringify(minBatchRes.results?.[6])}`);

      // 3. Close Calculator with close_window -> ok===true & focus_stolen===false (zero telemetry false positive)
      const { text: closeText, data: closeRes } = await mcp.callToolRaw('cu_run', {
        hwnd: v251CalcHwnd,
        action: 'close_window',
        snapshot_after: false
      });
      v251CalcHwnd = null;
      assertCompactPayload(closeText, closeRes, 'cu_run(v251 T3 close_window telemetry)', v251AllowedFalse);
      assert.strictEqual(closeRes.ok, true, `T-v251-3 close_window must succeed: ${JSON.stringify(closeRes)}`);
      assert.strictEqual(
        closeRes.focus_stolen,
        false,
        `T-v251-3 close_window must report focus_stolen===false (zero telemetry false positive): ${JSON.stringify(closeRes)}`
      );

      console.log(
        `[OK] v2.5.1 T-v251-3 (Live MCP): cu_inspect(mode:"interactive") (${intModeData.node_count} nodes), UWP minimized auto_unminimized=true/focus_stolen=false (9*9=81) & close_window focus_stolen=false verified`
      );
    } finally {
      if (v251CalcHwnd) {
        await mcp.callTool('cu_run', { hwnd: v251CalcHwnd, action: 'close_window', snapshot_after: false }).catch(() => {});
      }
    }
  } else {
    console.log('[SKIP GUI] Skipping v2.5.1 Live MCP (Paint & Calculator GUI tests)');
  }

  // =========================================================================
  // v2.5.2 Surgical Regression (Unit JS + Live MCP)
  // =========================================================================
  {
    // Unit JS 1: ops: [{ type: "move_window", x: 0, y: 0, width: 960, height: 1040 }]
    const movePrep = prepareToolArgs('cu_run', {
      hwnd: '0x1',
      ops: [{ type: 'move_window', x: 0, y: 0, width: 960, height: 1040 }]
    });
    assert.strictEqual(movePrep.steps.length, 1);
    assert.strictEqual(movePrep.steps[0].action, 'move_window', 'type:"move_window" must promote to action:"move_window" (NOT click_at)');
    assert.strictEqual(movePrep.steps[0].type, undefined, 'step.type must be removed after promotion');
    assert.strictEqual(movePrep.steps[0].x, 0);
    assert.strictEqual(movePrep.steps[0].y, 0);
    assert.strictEqual(movePrep.steps[0].width, 960);
    assert.strictEqual(movePrep.steps[0].height, 1040);
    const moveWorker = toWorkerPayload('cu_run', movePrep);
    assert.strictEqual(moveWorker.steps[0].action, 'move_window');
    assert.strictEqual(moveWorker.steps[0].type, undefined);

    // Unit JS 2: ops: [{ type: "set_value", ref, text }, { type: "hotkey", keys: ["ctrl", "s"] }]
    const setHotkeyPrep = prepareToolArgs('cu_run', {
      hwnd: '0x1',
      ops: [
        { type: 'set_value', ref: '@s60:edt_editor', text: 'Risultato=6776' },
        { type: 'hotkey', keys: ['ctrl', 's'] }
      ]
    });
    assert.strictEqual(setHotkeyPrep.steps.length, 2);
    assert.strictEqual(setHotkeyPrep.steps[0].action, 'set_value');
    assert.strictEqual(setHotkeyPrep.steps[0].type, undefined);
    assert.strictEqual(setHotkeyPrep.steps[0].ref, '@s60:edt_editor');
    assert.strictEqual(setHotkeyPrep.steps[0].value, 'Risultato=6776');
    assert.strictEqual(setHotkeyPrep.steps[1].action, 'physical_type');
    assert.strictEqual(setHotkeyPrep.steps[1].type, undefined);
    assert.deepStrictEqual(setHotkeyPrep.steps[1].keys, ['Ctrl+s']);
    assert.strictEqual(setHotkeyPrep.confirm_foreground_intrusion, true);
    const setHotkeyWorker = toWorkerPayload('cu_run', setHotkeyPrep);
    assert.strictEqual(setHotkeyWorker.steps[0].action, 'set_value');
    assert.strictEqual(setHotkeyWorker.steps[0].value, 'Risultato=6776');
    assert.strictEqual(setHotkeyWorker.steps[1].action, 'physical_type');
    assert.deepStrictEqual(setHotkeyWorker.steps[1].keys, ['Ctrl+s']);

    // Unit JS 3: ops: [{ type: "physical_click" }, { type: "physical_type" }, { type: "click" }]
    const physOpsPrep = prepareToolArgs('cu_run', {
      hwnd: '0x1',
      ops: [
        { type: 'physical_click', ref: '@s60:edt' },
        { type: 'physical_type', text: 'abc' },
        { type: 'click', ref: '@s60:mni_file' }
      ]
    });
    assert.strictEqual(physOpsPrep.steps.length, 3);
    assert.strictEqual(physOpsPrep.steps[0].action, 'physical_click');
    assert.strictEqual(physOpsPrep.steps[0].type, undefined);
    assert.strictEqual(physOpsPrep.steps[1].action, 'physical_type');
    assert.strictEqual(physOpsPrep.steps[1].type, undefined);
    assert.strictEqual(physOpsPrep.steps[1].text, 'abc');
    assert.strictEqual(physOpsPrep.steps[2].action, 'click');
    assert.strictEqual(physOpsPrep.steps[2].type, undefined);

    // Unit JS 4: standalone facilitateRunArgs + key aliases (shortcut, key_combo, send_keys, press) + UIA ControlType guard
    const directAliasOps = facilitateRunArgs({
      ops: [
        { type: 'shortcut', keys: ['ctrl', 'shift', 's'] },
        { type: 'key_combo', keys: ['alt', 'f4'] },
        { type: 'send_keys', keys: 'Enter' },
        { type: 'press', key: 'Esc' },
        { type: 'Button', target_name_contains: 'OK' }
      ]
    });
    assert.strictEqual(directAliasOps.ops[0].action, 'physical_type');
    assert.deepStrictEqual(directAliasOps.ops[0].keys, ['Ctrl+Shift+s']);
    assert.strictEqual(directAliasOps.ops[1].action, 'physical_type');
    assert.deepStrictEqual(directAliasOps.ops[1].keys, ['Alt+F4']);
    assert.strictEqual(directAliasOps.ops[2].action, 'physical_type');
    assert.deepStrictEqual(directAliasOps.ops[2].keys, ['Enter']);
    assert.strictEqual(directAliasOps.ops[3].action, 'physical_type');
    assert.deepStrictEqual(directAliasOps.ops[3].keys, ['Esc']);
    assert.strictEqual(directAliasOps.ops[4].action, undefined, 'Pure UIA ControlType "Button" must NOT be promoted to action');
    assert.strictEqual(directAliasOps.ops[4].type, 'Button');

    console.log('[OK] v2.5.2 Surgical Regression (Unit JS): step.type->action promotion, hotkey/shortcut/key_combo/send_keys->physical_type, set_value text->value & UIA ControlType guard verified');

    // Live MCP: cu_script(mode:"com_eval") with Python syntax -> COM_EVAL_FAILED + PowerShell recovery_hint + zero CLIXML
    const { text: pyComText, data: pyComRes } = await mcp.callToolRaw('cu_script', {
      mode: 'com_eval',
      prog_id: 'Shell.Application',
      code: '[w.LocationURL for w in app.Windows()]'
    });
    assertCompactPayload(pyComText, pyComRes, 'cu_script(v252 com_eval Python syntax)', scriptAllowedFalse);
    assert.strictEqual(pyComRes.ok, false, `Expected com_eval with Python syntax to fail, got: ${JSON.stringify(pyComRes)}`);
    assert.strictEqual(
      pyComRes.error_code,
      'COM_EVAL_FAILED',
      `Expected error_code==="COM_EVAL_FAILED", got: ${JSON.stringify(pyComRes)}`
    );
    assert.ok(
      String(pyComRes.recovery_hint || '').includes('PowerShell'),
      `Expected recovery_hint to mention "PowerShell", got: ${JSON.stringify(pyComRes)}`
    );
    assert.ok(
      !String(pyComRes.stderr || '').includes('#< CLIXML') && !String(pyComRes.error || '').includes('#< CLIXML'),
      `com_eval error must not contain #< CLIXML, got: ${JSON.stringify(pyComRes)}`
    );
    console.log('[OK] v2.5.2 Surgical Regression (Live MCP): com_eval Python-syntax error returned COM_EVAL_FAILED + PowerShell recovery_hint (zero CLIXML)');
  }

  // =========================================================================
  // v2.6.0 Anti-Hallucination Coach & PMI COM Recipes (Unit JS + Live MCP)
  // =========================================================================
  {
    // --- Unit JS: bin/coach.mjs & applyToolTrackers / resetToolTrackers ---
    resetToolTrackers();

    // 1. Healthy turn -> ZERO coach keys
    const healthyRes = { ok: true, method_used: 'UIA_Invoke' };
    coach.recordAndEnrichOutcome('cu_run', { hwnd: '0xA1', action: 'click', ref: '@s1:btn_ok' }, healthyRes);
    assert.strictEqual(healthyRes.coach_escalation, undefined, 'Healthy turn must NOT emit coach_escalation');
    assert.strictEqual(healthyRes.loop_detected, undefined, 'Healthy turn must NOT emit loop_detected');
    assert.strictEqual(healthyRes.unresolved_pending_dialog, undefined, 'Healthy turn must NOT emit unresolved_pending_dialog');

    // 2a. Progressive 3-level loop-breaker (UIA background -> atomic_physical hint)
    const uiaFailArgs = { hwnd: '0xB1', action: 'click', ref: '@s1:btn_save' };
    const uiaAttempt1 = coach.recordAndEnrichOutcome('cu_run', uiaFailArgs, { ok: false, error_code: 'UIA_PATTERN_UNAVAILABLE' });
    assert.strictEqual(uiaAttempt1.coach_escalation, undefined, 'Attempt 1 failure must NOT emit coach_escalation');
    assert.strictEqual(uiaAttempt1.loop_detected, undefined, 'Attempt 1 failure must NOT emit loop_detected');

    // Equivalent signature with ref_id and different case HWND
    const uiaAttempt2 = coach.recordAndEnrichOutcome(
      'cu_run',
      { hwnd: '0xb1', action: 'click', ref_id: '@s2:btn_save' },
      { ok: false, error_code: 'UIA_PATTERN_UNAVAILABLE' }
    );
    assert.strictEqual(uiaAttempt2.loop_detected, undefined, 'Attempt 2 must NOT set loop_detected');
    assert.ok(uiaAttempt2.coach_escalation && uiaAttempt2.coach_escalation.attempt === 2, `Expected attempt===2 escalation: ${JSON.stringify(uiaAttempt2)}`);
    assert.ok(
      String(uiaAttempt2.coach_escalation.strategy_hint || '').includes('atomic_physical: true'),
      `UIA branch hint must suggest atomic_physical: true, got: ${uiaAttempt2.coach_escalation.strategy_hint}`
    );

    const uiaAttempt3 = coach.recordAndEnrichOutcome('cu_run', uiaFailArgs, { ok: false, error_code: 'UIA_PATTERN_UNAVAILABLE' });
    assert.strictEqual(uiaAttempt3.loop_detected, true, 'Attempt 3 MUST set loop_detected: true');
    assert.strictEqual(uiaAttempt3.coach_escalation?.attempt, 3, 'Attempt 3 MUST report coach_escalation.attempt === 3');
    assert.ok(
      String(uiaAttempt3.coach_escalation?.strategy_hint || '').includes('Loop detected:') &&
        String(uiaAttempt3.coach_escalation?.strategy_hint || '').includes('Decision Ladder'),
      `Attempt 3 hint must include strong Decision Ladder tier switch prefix: ${uiaAttempt3.coach_escalation?.strategy_hint}`
    );

    // Success with effect resets failure streak on the same signature
    const uiaRecovered = coach.recordAndEnrichOutcome('cu_run', uiaFailArgs, { ok: true });
    assert.strictEqual(uiaRecovered.coach_escalation, undefined);
    assert.strictEqual(uiaRecovered.loop_detected, undefined);
    const uiaAfterResetFail = coach.recordAndEnrichOutcome('cu_run', uiaFailArgs, { ok: false, error_code: 'UIA_PATTERN_UNAVAILABLE' });
    assert.strictEqual(uiaAfterResetFail.coach_escalation, undefined, 'Failure after a successful recovery must restart at attempt 1 (silent)');

    // 2b. Strategy hint branches: ELEMENT_NOT_FOUND, coordinate action, com_eval
    const enfArgs = { hwnd: '0xB2', action: 'click', target_name_contains: 'Salva' };
    coach.recordAndEnrichOutcome('cu_run', enfArgs, { ok: false, error_code: 'ELEMENT_NOT_FOUND' });
    const enf2 = coach.recordAndEnrichOutcome('cu_run', enfArgs, { ok: false, error_code: 'ELEMENT_NOT_FOUND' });
    assert.ok(
      String(enf2.coach_escalation?.strategy_hint || '').includes('cu_inspect(mode:"snapshot", diff:false)'),
      `ELEMENT_NOT_FOUND hint must suggest cu_inspect snapshot: ${enf2.coach_escalation?.strategy_hint}`
    );

    const coordArgs = { hwnd: '0xB3', action: 'click_at', x: 120, y: 240 };
    coach.recordAndEnrichOutcome('cu_run', coordArgs, { ok: false, error_code: 'CLICK_FAILED' });
    const coord2 = coach.recordAndEnrichOutcome('cu_run', coordArgs, { ok: false, error_code: 'CLICK_FAILED' });
    assert.ok(
      String(coord2.coach_escalation?.strategy_hint || '').includes('cu_screenshot(crop)') &&
        String(coord2.coach_escalation?.strategy_hint || '').includes('cu_inspect(mode:"snapshot", diff:false)'),
      `Coordinate branch hint must suggest cu_screenshot(crop) + cu_inspect: ${coord2.coach_escalation?.strategy_hint}`
    );

    const comArgs = { mode: 'com_eval', prog_id: 'Excel.Application', code: '$app.BadProp()' };
    coach.recordAndEnrichOutcome('cu_script', comArgs, { ok: false, error_code: 'COM_EVAL_FAILED' });
    const com2 = coach.recordAndEnrichOutcome('cu_script', comArgs, { ok: false, error_code: 'COM_EVAL_FAILED' });
    assert.ok(
      String(com2.coach_escalation?.strategy_hint || '').includes('recipe_help') &&
        String(com2.coach_escalation?.strategy_hint || '').includes('com_inspect'),
      `com_eval branch hint must suggest recipe_help & com_inspect: ${com2.coach_escalation?.strategy_hint}`
    );

    // 3. Repeated no_visible_change: true (even with ok: true) escalates at attempt 2 and 3
    coach.resetCoachState();
    const noopArgs = { hwnd: '0xC1', action: 'click', automation_id: 'CalculatorResults' };
    const n1 = coach.recordAndEnrichOutcome('cu_run', noopArgs, { ok: true, no_visible_change: true });
    assert.strictEqual(n1.coach_escalation, undefined, 'no_visible_change attempt 1 must be silent');
    const n2 = coach.recordAndEnrichOutcome('cu_run', noopArgs, { ok: true, no_visible_change: true });
    assert.strictEqual(n2.coach_escalation?.attempt, 2, 'no_visible_change attempt 2 must escalate');
    assert.strictEqual(n2.loop_detected, undefined, 'no_visible_change attempt 2 must not set loop_detected');
    const n3 = coach.recordAndEnrichOutcome('cu_run', noopArgs, { ok: true, no_visible_change: true });
    assert.strictEqual(n3.loop_detected, true, 'no_visible_change attempt 3 must set loop_detected: true');
    assert.strictEqual(n3.coach_escalation?.attempt, 3, 'no_visible_change attempt 3 must report attempt === 3');

    // 4. Pending dialog state memory (Turn T -> T+1 ignored -> T+2 resolved -> T+3 clean)
    coach.resetCoachState();
    const turnT = coach.recordAndEnrichOutcome(
      'cu_run',
      { hwnd: '0xA1', action: 'physical_type', keys: ['Ctrl+s'] },
      {
        ok: true,
        pending_dialog_action: true,
        still_unsaved: true,
        blocking_dialog: {
          hwnd: '0xD1',
          title: 'Salva con nome',
          buttons: [{ name: 'Salva', ref_id: '@s1:btn_salva' }]
        }
      }
    );
    assert.strictEqual(turnT.unresolved_pending_dialog, undefined, 'Turn T opening dialog must not self-warn');

    // Read-only cu_inspect on 0xA1 must NOT trigger unresolved_pending_dialog
    const readOnlyWhilePending = coach.recordAndEnrichOutcome(
      'cu_inspect',
      { mode: 'snapshot', hwnd: '0xA1' },
      { ok: true, node_count: 5 }
    );
    assert.strictEqual(readOnlyWhilePending.unresolved_pending_dialog, undefined, 'Read-only cu_inspect must not emit unresolved_pending_dialog');

    // Turn T+1 ignores 0xD1 and acts on parent 0xA1 -> receives unresolved_pending_dialog
    const turnT1 = coach.recordAndEnrichOutcome(
      'cu_run',
      { hwnd: '0xA1', action: 'click', ref: '@s1:edt_body' },
      { ok: true }
    );
    assert.ok(
      turnT1.unresolved_pending_dialog && turnT1.unresolved_pending_dialog.hwnd === '0xD1',
      `Turn T+1 ignoring dialog 0xD1 must receive unresolved_pending_dialog with hwnd:"0xD1", got: ${JSON.stringify(turnT1)}`
    );
    assert.strictEqual(turnT1.unresolved_pending_dialog.title, 'Salva con nome');
    assert.ok(Array.isArray(turnT1.unresolved_pending_dialog.buttons) && turnT1.unresolved_pending_dialog.buttons.length === 1);

    // Turn T+2 acts directly on dialog 0xD1 with ok: true -> clears pending state
    const turnT2 = coach.recordAndEnrichOutcome(
      'cu_run',
      { hwnd: '0xD1', action: 'invoke', ref: '@s1:btn_salva' },
      { ok: true }
    );
    assert.strictEqual(turnT2.unresolved_pending_dialog, undefined, 'Turn T+2 acting on dialog 0xD1 must not warn');

    // Turn T+3 acts on parent 0xA1 -> pending state is cleared, zero warning
    const turnT3 = coach.recordAndEnrichOutcome(
      'cu_run',
      { hwnd: '0xA1', action: 'click', ref: '@s1:edt_body' },
      { ok: true }
    );
    assert.strictEqual(
      turnT3.unresolved_pending_dialog,
      undefined,
      `Turn T+3 after resolving 0xD1 must NOT emit unresolved_pending_dialog, got: ${JSON.stringify(turnT3)}`
    );

    // 5. resetToolTrackers() resets both existing trackers and Coach state
    applyToolTrackers('cu_run', { hwnd: '0xE1', action: 'click', ref: '@s1:btn_x' }, { ok: false, error_code: 'ERR' });
    assert.ok(coach.getCoachSnapshot().history.length > 0, 'applyToolTrackers must feed coach history');
    resetToolTrackers();
    const afterResetSnap = coach.getCoachSnapshot();
    assert.strictEqual(afterResetSnap.history.length, 0, 'resetToolTrackers() must clear coach history');
    assert.strictEqual(Object.keys(afterResetSnap.pendingByHwnd).length, 0, 'resetToolTrackers() must clear pendingByHwnd');

    console.log('[OK] v2.6.0 Anti-Hallucination Coach (Unit JS): healthy zero-overhead, 3-level loop-breaker (UIA/coords/com_eval/no_visible_change), pending-dialog state memory & resetToolTrackers verified');

    // --- Live MCP (v2.6.0) ---
    const v26AllowedFalse = new Set([
      'ok',
      'focus_stolen',
      'physical_input_used',
      'truncated',
      'is_diff',
      'window_alive',
      'window_closed',
      'matched',
      'passed',
      'exists'
    ]);

    // Live 1: Pending Dialog & window_still_open & still_unsaved on Notepad
    if (RUN_GUI) {
    let np26Hwnd = null;
    let np26Pid = null;
    try {
      const { data: npOpen } = await mcp.callToolRaw('cu_run', {
        action: 'launch_app',
        command: 'notepad.exe',
        reuse_existing: false,
        snapshot_after: false
      });
      np26Pid = (npOpen && npOpen.pid) || null;
      assert.strictEqual(npOpen.ok, true, `v2.6.0 Notepad launch failed: ${JSON.stringify(npOpen)}`);
      np26Hwnd = npOpen.hwnd;
      assert.ok(np26Hwnd, 'v2.6.0 Notepad launch must return valid hwnd');

      await new Promise((r) => setTimeout(r, 400));

      // Open a fresh untitled tab so Win11 Notepad Session Restore (already-saved tab) never hijacks Ctrl+S
      await mcp.callTool('cu_run', {
        hwnd: np26Hwnd,
        action: 'press',
        keys: ['Ctrl+n'],
        snapshot_after: false
      });
      await new Promise((r) => setTimeout(r, 250));

      // Write unsaved text so document becomes dirty
      const { text: typeText, data: typeRes } = await mcp.callToolRaw('cu_run', {
        hwnd: np26Hwnd,
        action: 'typewrite',
        text: 'Test v260 unsaved',
        snapshot_after: false
      });
      assertCompactPayload(typeText, typeRes, 'cu_run(v260 Notepad typewrite)', v26AllowedFalse);
      assert.strictEqual(typeRes.ok, true, `v2.6.0 Notepad typewrite failed: ${JSON.stringify(typeRes)}`);
      await new Promise((r) => setTimeout(r, 250));

      // Send Ctrl+S on untitled unsaved Notepad -> Save As dialog MUST trigger pending_dialog_action + still_unsaved
      const { text: save26Text, data: save26Res } = await mcp.callToolRaw('cu_run', {
        hwnd: np26Hwnd,
        action: 'press',
        keys: ['Ctrl+s'],
        snapshot_after: false
      });
      assertCompactPayload(save26Text, save26Res, 'cu_run(v260 Notepad Ctrl+S)', v26AllowedFalse);
      assert.strictEqual(
        save26Res.pending_dialog_action,
        true,
        `v2.6.0 Ctrl+S on unsaved Notepad must report pending_dialog_action===true, got: ${JSON.stringify(save26Res)}`
      );
      assert.strictEqual(
        save26Res.still_unsaved,
        true,
        `v2.6.0 Ctrl+S on unsaved Notepad must report still_unsaved===true, got: ${JSON.stringify(save26Res)}`
      );
      assert.ok(
        save26Res.blocking_dialog &&
          /^0x[0-9a-f]+$/i.test(String(save26Res.blocking_dialog.hwnd || '')) &&
          Array.isArray(save26Res.blocking_dialog.buttons) &&
          save26Res.blocking_dialog.buttons.length > 0,
        `v2.6.0 Ctrl+S must include blocking_dialog with hwnd and buttons, got: ${JSON.stringify(save26Res)}`
      );
      assert.ok(
        typeof save26Res.next_step_hint === 'string' && save26Res.next_step_hint.length > 0,
        `v2.6.0 Ctrl+S must include next_step_hint, got: ${JSON.stringify(save26Res)}`
      );

      // Dismiss Save As dialog cleanly (Cancel/Annulla or Escape fallback)
      const saveDlgHwnd = save26Res.blocking_dialog.hwnd;
      const cancelBtn = (save26Res.blocking_dialog.buttons || []).find((b) =>
        /annulla|cancel/i.test(String(b?.name || ''))
      );
      let dismissedSave = false;
      if (cancelBtn && (cancelBtn.ref_id || cancelBtn.ref)) {
        const cRes = await mcp.callTool('cu_run', {
          hwnd: saveDlgHwnd,
          action: 'invoke',
          ref: cancelBtn.ref_id || cancelBtn.ref,
          snapshot_after: false
        }).catch(() => ({}));
        dismissedSave = Boolean(cRes && cRes.ok);
      }
      if (!dismissedSave) {
        const cRes2 = await mcp.callTool('cu_run', {
          hwnd: saveDlgHwnd,
          action: 'invoke',
          target: 'Cancel',
          snapshot_after: false
        }).catch(() => ({}));
        dismissedSave = Boolean(cRes2 && cRes2.ok);
      }
      if (!dismissedSave) {
        await mcp.callTool('cu_run', { hwnd: saveDlgHwnd, action: 'press', keys: ['Esc'], snapshot_after: false }).catch(() => {});
      }
      await new Promise((r) => setTimeout(r, 350));

      // Send close_window on unsaved Notepad.
      // Note: Win11 Notepad with Session Restore enabled closes silently on WM_CLOSE without prompting;
      // in that case we verify close_window -> window_still_open + pending_dialog_action + blocking_dialog on dirty mspaint.exe.
      const { text: close26Text, data: close26Res } = await mcp.callToolRaw('cu_run', {
        hwnd: np26Hwnd,
        action: 'close_window',
        snapshot_after: false
      });
      assertCompactPayload(close26Text, close26Res, 'cu_run(v260 Notepad close_window unsaved)', v26AllowedFalse);

      let closeCheckRes = close26Res;
      let closeCheckHwnd = np26Hwnd;
      let closeCheckLabel = 'Notepad';
      let paint26Hwnd = null;
      let paint26Pid = null;

      try {
        if (close26Res.window_closed === true) {
          np26Hwnd = null;
          closeCheckLabel = 'Paint';
          const { data: paint26Open } = await mcp.callToolRaw('cu_run', {
            action: 'launch_app',
            command: 'mspaint.exe',
            reuse_existing: false,
            snapshot_after: false
          });
          paint26Pid = (paint26Open && paint26Open.pid) || null;
          assert.strictEqual(paint26Open.ok, true, `v2.6.0 Paint launch failed: ${JSON.stringify(paint26Open)}`);
          paint26Hwnd = paint26Open.hwnd;
          assert.ok(paint26Hwnd, 'v2.6.0 Paint launch must return valid hwnd');
          await new Promise((r) => setTimeout(r, 400));

          // Draw a short stroke on the canvas center so Paint becomes dirty and blocks WM_CLOSE with a Save dialog
          const strokeRes = await mcp.callTool('cu_run', {
            hwnd: paint26Hwnd,
            atomic_physical: true,
            steps: [
              { action: 'drag', x1: '45%', y1: '50%', x2: '55%', y2: '50%', steps: 4, duration_ms: 80 }
            ],
            snapshot_after: false
          });
          assert.strictEqual(strokeRes.ok, true, `v2.6.0 Paint stroke failed: ${JSON.stringify(strokeRes)}`);
          await new Promise((r) => setTimeout(r, 250));

          const { text: closePaintText, data: closePaintRes } = await mcp.callToolRaw('cu_run', {
            hwnd: paint26Hwnd,
            action: 'close_window',
            snapshot_after: false
          });
          assertCompactPayload(closePaintText, closePaintRes, 'cu_run(v260 Paint close_window unsaved)', v26AllowedFalse);
          closeCheckRes = closePaintRes;
          closeCheckHwnd = paint26Hwnd;
        }

        assert.strictEqual(
          closeCheckRes.window_still_open,
          true,
          `v2.6.0 close_window on unsaved ${closeCheckLabel} must report window_still_open===true, got: ${JSON.stringify(closeCheckRes)}`
        );
        assert.strictEqual(
          closeCheckRes.pending_dialog_action,
          true,
          `v2.6.0 close_window on unsaved ${closeCheckLabel} must report pending_dialog_action===true, got: ${JSON.stringify(closeCheckRes)}`
        );
        assert.ok(
          closeCheckRes.blocking_dialog &&
            Array.isArray(closeCheckRes.blocking_dialog.buttons) &&
            closeCheckRes.blocking_dialog.buttons.some((b) => Boolean(b && (b.ref_id || b.ref))),
          `v2.6.0 close_window blocking_dialog must expose buttons with ref_id, got: ${JSON.stringify(closeCheckRes)}`
        );

        // Click "Non salvare" / "Don't save" cleanly
        const dontSaveDlgHwnd = closeCheckRes.blocking_dialog.hwnd || closeCheckHwnd;
        const dontSaveBtn = (closeCheckRes.blocking_dialog.buttons || []).find((b) =>
          /non\s+salvare|don'?t\s+save/i.test(String(b?.name || ''))
        );
        let closedCleanly = false;
        if (dontSaveBtn && (dontSaveBtn.ref_id || dontSaveBtn.ref)) {
          const dsRes = await mcp.callTool('cu_run', {
            hwnd: dontSaveDlgHwnd,
            action: 'invoke',
            ref: dontSaveBtn.ref_id || dontSaveBtn.ref,
            snapshot_after: false
          }).catch(() => ({}));
          closedCleanly = Boolean(dsRes && dsRes.ok);
        }
        if (!closedCleanly) {
          await mcp.callTool('cu_run', {
            hwnd: dontSaveDlgHwnd,
            action: 'invoke',
            target: "Don't save",
            snapshot_after: false
          }).catch(() => {});
        }
        await new Promise((r) => setTimeout(r, 300));
        if (closeCheckLabel === 'Notepad') {
          np26Hwnd = null;
        } else {
          paint26Hwnd = null;
        }
        console.log(
          `[OK] v2.6.0 Live 1 (Notepad+${closeCheckLabel}): Ctrl+S pending_dialog_action=true/still_unsaved=true (${save26Res.blocking_dialog.buttons.length} buttons) & close_window window_still_open=true -> dismissed via Don't save`
        );
      } finally {
        if (paint26Hwnd) {
          await mcp.callTool('cu_run', { hwnd: paint26Hwnd, action: 'press', keys: ['Esc'], snapshot_after: false }).catch(() => {});
          const pFallback = await mcp.callTool('cu_run', { hwnd: paint26Hwnd, action: 'close_window', snapshot_after: false }).catch(() => ({}));
          const pdHwnd = pFallback?.blocking_dialog?.hwnd || paint26Hwnd;
          await mcp.callTool('cu_run', { hwnd: pdHwnd, action: 'invoke', target: "Don't save", snapshot_after: false }).catch(() => {});
        }
        if (paint26Pid) {
          try {
            spawnSync('taskkill', ['/F', '/PID', String(paint26Pid)], { windowsHide: true, timeout: 3000 });
          } catch (_e) {}
        }
      }
    } finally {
      if (np26Hwnd) {
        await mcp.callTool('cu_run', { hwnd: np26Hwnd, action: 'press', keys: ['Esc'], snapshot_after: false }).catch(() => {});
        const cFallback = await mcp.callTool('cu_run', { hwnd: np26Hwnd, action: 'close_window', snapshot_after: false }).catch(() => ({}));
        const dHwnd = cFallback?.blocking_dialog?.hwnd || np26Hwnd;
        await mcp.callTool('cu_run', { hwnd: dHwnd, action: 'invoke', target: "Don't save", snapshot_after: false }).catch(() => {});
      }
      if (np26Pid) {
        try {
          spawnSync('taskkill', ['/F', '/PID', String(np26Pid)], { windowsHide: true, timeout: 3000 });
        } catch (_e) {}
      }
    }

    // Live 2 & 3: Failed wait_el -> compact reality_snapshot (< 650 B) + no_visible_change without false positives (Calculator)
    let calc26Hwnd = null;
    try {
      const { data: calc26Open } = await mcp.callToolRaw('cu_run', {
        action: 'launch_app',
        command: 'calc.exe',
        reuse_existing: true,
        snapshot_after: false
      });
      assert.strictEqual(calc26Open.ok, true, `v2.6.0 Calculator launch failed: ${JSON.stringify(calc26Open)}`);
      calc26Hwnd = calc26Open.hwnd;
      assert.ok(calc26Hwnd, 'v2.6.0 expected valid Calculator hwnd');

      ensureBehindUserWindow(calc26Hwnd, userFgWin ? userFgWin.hwnd : '0x0');
      await new Promise((r) => setTimeout(r, 250));

      // Fresh snapshot to populate refs
      const { data: calc26Snap } = await mcp.callToolRaw('cu_inspect', {
        mode: 'snapshot',
        hwnd: calc26Hwnd,
        interactive_only: true
      });
      assert.strictEqual(calc26Snap.ok, true, `v2.6.0 Calculator snapshot failed: ${JSON.stringify(calc26Snap)}`);

      // Live 2: wait_el on nonexistent control -> ok:false + compact reality_snapshot (< 650 B) with window_title & closest_elements
      const { text: waitFailText, data: waitFailRes } = await mcp.callToolRaw('cu_run', {
        hwnd: calc26Hwnd,
        ops: [{ action: 'wait_el', target_name_contains: 'PulsanteInesistenteXYZ', timeout_ms: 250 }],
        snapshot_after: false
      });
      assertCompactPayload(waitFailText, waitFailRes, 'cu_run(v260 wait_el failed -> reality_snapshot)', v26AllowedFalse);
      assert.strictEqual(waitFailRes.ok, false, `v2.6.0 wait_el on nonexistent element must return ok:false, got: ${JSON.stringify(waitFailRes)}`);
      const realitySnap = waitFailRes.reality_snapshot || waitFailRes.results?.[0]?.reality_snapshot;
      assert.ok(
        realitySnap && typeof realitySnap === 'object',
        `v2.6.0 failed wait_el must attach reality_snapshot, got: ${JSON.stringify(waitFailRes)}`
      );
      const rsBytes = Buffer.byteLength(JSON.stringify(realitySnap), 'utf8');
      assert.ok(
        rsBytes < 650,
        `v2.6.0 reality_snapshot MUST be compact (< 650 B, target < 600 B), got ${rsBytes} B: ${JSON.stringify(realitySnap)}`
      );
      assert.ok(
        typeof realitySnap.window_title === 'string' && realitySnap.window_title.length > 0,
        `v2.6.0 reality_snapshot must include non-empty window_title: ${JSON.stringify(realitySnap)}`
      );
      assert.ok(
        Array.isArray(realitySnap.closest_elements) && realitySnap.closest_elements.length > 0,
        `v2.6.0 reality_snapshot must include non-empty closest_elements: ${JSON.stringify(realitySnap)}`
      );
      assert.ok(
        realitySnap.closest_elements.every((el) =>
          typeof el === 'string' ? el.includes('@') : Boolean(el && (el.ref_id || el.ref))
        ),
        `v2.6.0 reality_snapshot.closest_elements must contain ref_id entries: ${JSON.stringify(realitySnap.closest_elements)}`
      );
      console.log(
        `[OK] v2.6.0 Live 2 (reality_snapshot): failed wait_el returned compact reality_snapshot (${rsBytes} B < 650 B, title="${realitySnap.window_title}", closest=${realitySnap.closest_elements.length})`
      );

      // Live 3a: Valid digit click on Calculator -> ok:true AND NO no_visible_change false positive!
      await mcp.callTool('cu_run', { hwnd: calc26Hwnd, action: 'click', automation_id: 'clearButton', snapshot_after: false }).catch(() => {});
      const { text: validDigitText, data: validDigitRes } = await mcp.callToolRaw('cu_run', {
        hwnd: calc26Hwnd,
        action: 'click',
        automation_id: 'num5Button',
        snapshot_after: false
      });
      assertCompactPayload(validDigitText, validDigitRes, 'cu_run(v260 valid digit click)', v26AllowedFalse);
      assert.strictEqual(validDigitRes.ok, true, `v2.6.0 valid digit click failed: ${JSON.stringify(validDigitRes)}`);
      assert.notStrictEqual(
        validDigitRes.no_visible_change,
        true,
        `v2.6.0 valid digit click MUST NOT emit no_visible_change:true (false positive): ${JSON.stringify(validDigitRes)}`
      );

      // Live 3b: Mutative click on static display text (CalculatorResults) -> no_visible_change:true + coaching_hint
      const { text: noopClickText, data: noopClickRes } = await mcp.callToolRaw('cu_run', {
        hwnd: calc26Hwnd,
        action: 'click',
        automation_id: 'CalculatorResults',
        snapshot_after: false
      });
      assertCompactPayload(noopClickText, noopClickRes, 'cu_run(v260 no_visible_change on static text)', v26AllowedFalse);
      assert.strictEqual(
        noopClickRes.no_visible_change,
        true,
        `v2.6.0 click on static CalculatorResults must detect no_visible_change===true, got: ${JSON.stringify(noopClickRes)}`
      );
      assert.ok(
        typeof noopClickRes.coaching_hint === 'string' && noopClickRes.coaching_hint.length > 0,
        `v2.6.0 no_visible_change response must include coaching_hint, got: ${JSON.stringify(noopClickRes)}`
      );
      console.log(
        `[OK] v2.6.0 Live 3 (no_visible_change): valid digit click had zero false positives; static CalculatorResults click reported no_visible_change=true + coaching_hint`
      );
    } finally {
      if (calc26Hwnd) {
        await mcp.callTool('cu_run', { hwnd: calc26Hwnd, action: 'close_window', snapshot_after: false }).catch(() => {});
      }
    }
    } else {
      console.log('[SKIP GUI] Skipping v2.6.0 Live 1-3 (Notepad, Paint & Calculator GUI tests)');
    }

    // Live 4: Dynamic PMI COM Recipes (com_discover + recipe_help + fuzzy-match)
    {
      const { text: pmiDiscText, data: pmiDisc } = await mcp.callToolRaw('cu_script', {
        mode: 'com_discover'
      });
      assertCompactPayload(pmiDiscText, pmiDisc, 'cu_script(v260 com_discover PMI recipes)', scriptAllowedFalse);
      assert.strictEqual(pmiDisc.ok, true, `v2.6.0 com_discover failed: ${JSON.stringify(pmiDisc)}`);
      const availRecipes = Array.isArray(pmiDisc.available_recipes) ? pmiDisc.available_recipes : [];
      const expectedPmiRecipes = [
        'libreoffice_calc',
        'outlook_live',
        'autocad_live',
        'acrobat_live',
        'shell_explorer',
        'sap_gui',
        'solidworks_live',
        'coreldraw_live',
        'visio_live',
        'project_live',
        'whatsapp',
        'telegram',
        'wia_scanner',
        'gestionali_pmi_italia'
      ];
      for (const recName of expectedPmiRecipes) {
        assert.ok(
          availRecipes.includes(recName),
          `v2.6.0 com_discover available_recipes missing "${recName}": ${JSON.stringify(availRecipes)}`
        );
      }
      assert.strictEqual(
        new Set(availRecipes).size,
        availRecipes.length,
        `v2.6.0 com_discover available_recipes must not contain duplicates: ${JSON.stringify(availRecipes)}`
      );

      // libreoffice_calc recipe
      const { text: loText, data: loRes } = await mcp.callToolRaw('cu_script', {
        mode: 'recipe_help',
        name: 'libreoffice_calc'
      });
      assertCompactPayload(loText, loRes, 'cu_script(v260 recipe_help libreoffice_calc)', scriptAllowedFalse);
      assert.strictEqual(loRes.ok, true, `v2.6.0 recipe_help(libreoffice_calc) failed: ${JSON.stringify(loRes)}`);
      assert.ok(
        typeof loRes.content === 'string' && loRes.content.length > 200 && loRes.content.includes('com.sun.star.ServiceManager'),
        `v2.6.0 libreoffice_calc recipe must be >200 chars and mention com.sun.star.ServiceManager`
      );

      // outlook_live recipe (Safe-Drafts-First: .Save()/.Display() + .Send() forbidden)
      const { text: olText, data: olRes } = await mcp.callToolRaw('cu_script', {
        mode: 'recipe_help',
        name: 'outlook_live'
      });
      assertCompactPayload(olText, olRes, 'cu_script(v260 recipe_help outlook_live)', scriptAllowedFalse);
      assert.strictEqual(olRes.ok, true, `v2.6.0 recipe_help(outlook_live) failed: ${JSON.stringify(olRes)}`);
      assert.ok(
        typeof olRes.content === 'string' &&
          /\.Save\(\)|\.Display\(\)/i.test(olRes.content) &&
          /\.Send\(\)/i.test(olRes.content) &&
          /(divieto|never|vietat|do not|non\s+chiamare|forbid|prohibit|mai\s+chiamare|safe[\s-]draft)/i.test(olRes.content),
        `v2.6.0 outlook_live recipe must enforce Safe-Drafts-First (.Save()/.Display() and forbid .Send())`
      );

      // autocad fuzzy-match -> resolves autocad_live
      const { text: cadText, data: cadRes } = await mcp.callToolRaw('cu_script', {
        mode: 'recipe_help',
        name: 'autocad'
      });
      assertCompactPayload(cadText, cadRes, 'cu_script(v260 recipe_help autocad fuzzy)', scriptAllowedFalse);
      assert.strictEqual(cadRes.ok, true, `v2.6.0 recipe_help("autocad") fuzzy match failed: ${JSON.stringify(cadRes)}`);
      const cadMeta = `${cadRes.recipe || ''} ${cadRes.name || ''} ${cadRes.resolved_recipe || ''} ${cadRes.file || ''}`;
      assert.ok(
        /autocad_live/i.test(cadMeta) || /AutoCAD\.Application/i.test(String(cadRes.content || '')),
        `v2.6.0 recipe_help("autocad") must resolve autocad_live, got: ${JSON.stringify(cadRes)}`
      );

      // sap_gui recipe (exact + fuzzy "sap")
      const { text: sapText, data: sapRes } = await mcp.callToolRaw('cu_script', {
        mode: 'recipe_help',
        name: 'sap_gui'
      });
      assertCompactPayload(sapText, sapRes, 'cu_script(v260 recipe_help sap_gui)', scriptAllowedFalse);
      assert.strictEqual(sapRes.ok, true, `v2.6.0 recipe_help("sap_gui") failed: ${JSON.stringify(sapRes)}`);
      assert.strictEqual(sapRes.name, 'sap_gui', `v2.6.0 recipe_help("sap_gui") must return name==="sap_gui", got: ${sapRes.name}`);
      assert.ok(
        typeof sapRes.content === 'string' &&
          sapRes.content.includes('GetScriptingEngine') &&
          sapRes.content.includes('SapROTWr'),
        `v2.6.0 sap_gui recipe must mention GetScriptingEngine and SapROTWr`
      );
      const { data: sapFuzzy } = await mcp.callToolRaw('cu_script', { mode: 'recipe_help', name: 'sap' });
      assert.strictEqual(sapFuzzy.ok, true, `v2.6.0 recipe_help("sap") fuzzy failed: ${JSON.stringify(sapFuzzy)}`);
      assert.strictEqual(sapFuzzy.name, 'sap_gui', `v2.6.0 recipe_help("sap") must resolve sap_gui, got: ${sapFuzzy.name}`);

      // Italian PMI ERP aliases -> gestionali_pmi_italia (while generic_com_erp keeps exact match)
      for (const erpAlias of ['teamsystem', 'zucchetti', 'easyfatt']) {
        const { text: erpText, data: erpRes } = await mcp.callToolRaw('cu_script', {
          mode: 'recipe_help',
          name: erpAlias
        });
        assertCompactPayload(erpText, erpRes, `cu_script(v260 recipe_help ${erpAlias})`, scriptAllowedFalse);
        assert.strictEqual(erpRes.ok, true, `v2.6.0 recipe_help("${erpAlias}") failed: ${JSON.stringify(erpRes)}`);
        assert.strictEqual(
          erpRes.name,
          'gestionali_pmi_italia',
          `v2.6.0 recipe_help("${erpAlias}") must resolve gestionali_pmi_italia, got: ${erpRes.name}`
        );
        assert.ok(
          typeof erpRes.content === 'string' &&
            /NESSUNA Interfaccia COM Live|NON espongono server COM live/i.test(erpRes.content) &&
            /Decision Ladder/i.test(erpRes.content),
          `v2.6.0 gestionali_pmi_italia recipe must state absence of COM live and Decision Ladder`
        );
      }
      const { data: genericErpRes } = await mcp.callToolRaw('cu_script', {
        mode: 'recipe_help',
        name: 'generic_com_erp'
      });
      assert.strictEqual(genericErpRes.ok, true, `v2.6.0 recipe_help("generic_com_erp") failed: ${JSON.stringify(genericErpRes)}`);
      assert.strictEqual(
        genericErpRes.name,
        'generic_com_erp',
        `v2.6.0 exact match "generic_com_erp" must NOT be overridden by aliases, got: ${genericErpRes.name}`
      );

      console.log(
        `[OK] v2.6.0 Live 4 (PMI COM Recipes & Italian ERP Playbook): com_discover listed ${availRecipes.length} unique recipes; recipe_help verified libreoffice_calc (${loRes.content.length}c), outlook_live, autocad->autocad_live, sap_gui/sap, teamsystem/zucchetti/easyfatt->gestionali_pmi_italia & exact generic_com_erp`
      );
    }
  }

  // =========================================================================
  // v2.6.1 Surgical Coach & Facilitator Regression (Unit JS + Live MCP)
  // =========================================================================
  {
    const v261AllowedFalse = new Set([
      'ok',
      'focus_stolen',
      'physical_input_used',
      'truncated',
      'is_diff',
      'window_alive',
      'window_closed',
      'matched',
      'passed',
      'exists'
    ]);
    const parseNodeV261 = (line) => {
      if (typeof line !== 'string') return null;
      const clean = line.replace(/^[+~-]\s*/, '');
      const parts = clean.split('|');
      if (parts.length < 3) return null;
      return {
        raw: line,
        ref: parts[0].trim(),
        role: (parts[1] || '').trim(),
        name: (parts[2] || '').trim(),
        aid: (parts[3] || '').trim(),
        act: (parts[5] || '').trim(),
        tail: parts.slice(3).join('|')
      };
    };

    // --- Unit JS 1: aid / target_aid alias normalization across cu_run, cu_inspect, cu_watch ---
    const runTopAid = prepareToolArgs('cu_run', { hwnd: '0x1', action: 'click', aid: 'num7Button' });
    assert.strictEqual(runTopAid.aid, undefined, 'cu_run top-level aid must be removed after promotion');
    assert.strictEqual(runTopAid.target_automation_id, 'num7Button');
    assert.strictEqual(runTopAid.automation_id, 'num7Button');
    const runTopAidWorker = toWorkerPayload('cu_run', runTopAid);
    assert.strictEqual(runTopAidWorker.aid, undefined);
    assert.strictEqual(runTopAidWorker.automation_id, 'num7Button');

    const runTopTargetAid = prepareToolArgs('cu_run', { hwnd: '0x1', action: 'click', target_aid: ['num8Button'] });
    assert.strictEqual(runTopTargetAid.target_aid, undefined, 'cu_run top-level target_aid must be removed');
    assert.strictEqual(runTopTargetAid.target_automation_id, 'num8Button');
    assert.strictEqual(runTopTargetAid.automation_id, 'num8Button');

    const runOpsAid = prepareToolArgs('cu_run', {
      hwnd: '0x1',
      ops: [
        { action: 'click', aid: 'num7Button' },
        { action: 'click', target_aid: 'equalButton' },
        { action: 'click', target: { aid: 'num5Button' } }
      ]
    });
    assert.strictEqual(runOpsAid.steps.length, 3);
    assert.strictEqual(runOpsAid.steps[0].aid, undefined);
    assert.strictEqual(runOpsAid.steps[0].target_automation_id, 'num7Button');
    assert.strictEqual(runOpsAid.steps[0].automation_id, 'num7Button');
    assert.strictEqual(runOpsAid.steps[1].target_aid, undefined);
    assert.strictEqual(runOpsAid.steps[1].target_automation_id, 'equalButton');
    assert.strictEqual(runOpsAid.steps[1].automation_id, 'equalButton');
    assert.strictEqual(runOpsAid.steps[2].aid, undefined);
    assert.strictEqual(runOpsAid.steps[2].target_automation_id, 'num5Button');
    const runOpsAidWorker = toWorkerPayload('cu_run', runOpsAid);
    assert.strictEqual(runOpsAidWorker.steps[0].automation_id, 'num7Button');
    assert.strictEqual(runOpsAidWorker.steps[1].automation_id, 'equalButton');
    assert.strictEqual(runOpsAidWorker.steps[2].automation_id, 'num5Button');

    const inspectAid = prepareToolArgs('cu_inspect', { hwnd: '0x1', aid: 'num7Button' });
    assert.strictEqual(inspectAid.aid, undefined, 'cu_inspect aid must be removed');
    assert.strictEqual(inspectAid.automation_id, 'num7Button');
    const inspectTargetAid = prepareToolArgs('cu_inspect', { hwnd: '0x1', target_aid: 'num9Button' });
    assert.strictEqual(inspectTargetAid.target_aid, undefined);
    assert.strictEqual(inspectTargetAid.automation_id, 'num9Button');
    const inspectFilterAid = prepareToolArgs('cu_inspect', { hwnd: '0x1', filter: { aid: 'clearButton' } });
    assert.strictEqual(inspectFilterAid.filter, undefined);
    assert.strictEqual(inspectFilterAid.automation_id, 'clearButton');

    const watchAid = prepareToolArgs('cu_watch', { hwnd: '0x1', aid: 'CalculatorResults', condition: 'changed' });
    assert.strictEqual(watchAid.aid, undefined, 'cu_watch aid must be removed');
    assert.strictEqual(watchAid.automation_id, 'CalculatorResults');
    const watchTargetAid = prepareToolArgs('cu_watch', {
      hwnd: '0x1',
      target_aid: 'CalculatorResults',
      condition: 'changed'
    });
    assert.strictEqual(watchTargetAid.target_aid, undefined);
    assert.strictEqual(watchTargetAid.automation_id, 'CalculatorResults');

    // --- Unit JS 2: coach.mjs zero FP on transient menu popups & dialog transitions ---
    coach.resetCoachState();
    // (a) Transient menu popup (PopupWindowSiteBridge / Xaml_WindowedPopupClass) without buttons MUST NOT be stored in pendingByHwnd
    coach.recordAndEnrichOutcome(
      'cu_run',
      { hwnd: '0xF1', action: 'click', ref: '@s1:mni_file' },
      {
        ok: true,
        pending_dialog_action: true,
        blocking_dialog: {
          hwnd: '0x6B033E',
          class_name: 'Microsoft.UI.Content.PopupWindowSiteBridge',
          title: 'Host popup',
          buttons: []
        }
      }
    );
    assert.strictEqual(
      Object.keys(coach.getCoachSnapshot().pendingByHwnd).length,
      0,
      'PopupWindowSiteBridge without buttons must NOT be stored in pendingByHwnd'
    );
    coach.recordAndEnrichOutcome(
      'cu_run',
      { hwnd: '0xF1', action: 'click', ref: '@s1:btn_shapes' },
      {
        ok: true,
        pending_dialog_action: true,
        blocking_dialog: {
          hwnd: '0x6B033F',
          class_name: 'Xaml_WindowedPopupClass',
          title: 'Popup'
        }
      }
    );
    assert.strictEqual(
      Object.keys(coach.getCoachSnapshot().pendingByHwnd).length,
      0,
      'Xaml_WindowedPopupClass without buttons must NOT be stored in pendingByHwnd'
    );

    // (b) Transition from dialog 0xD1 -> new dialog 0xD2 MUST NOT emit unresolved_pending_dialog for 0xD1
    coach.recordAndEnrichOutcome(
      'cu_run',
      { hwnd: '0xF2', action: 'click', ref: '@s1:btn_menu' },
      {
        ok: true,
        pending_dialog_action: true,
        blocking_dialog: {
          hwnd: '0xD1',
          class_name: '#32770',
          title: 'Primo Dialog',
          buttons: [{ name: 'Avanti', ref_id: '@s1:btn_avanti' }]
        }
      }
    );
    assert.strictEqual(coach.getCoachSnapshot().pendingByHwnd['0xf2']?.dialogHwnd, '0xD1');
    const transitionRes = coach.recordAndEnrichOutcome(
      'cu_run',
      { hwnd: '0xF2', action: 'click', ref: '@s1:mni_salva' },
      {
        ok: true,
        pending_dialog_action: true,
        still_unsaved: true,
        blocking_dialog: {
          hwnd: '0xD2',
          class_name: '#32770',
          title: 'Salva con nome',
          buttons: [{ name: 'Salva', ref_id: '@s2:btn_salva' }]
        }
      }
    );
    assert.strictEqual(
      transitionRes.unresolved_pending_dialog,
      undefined,
      `Transition from 0xD1 to new dialog 0xD2 must NOT emit unresolved_pending_dialog: ${JSON.stringify(transitionRes)}`
    );
    assert.strictEqual(
      coach.getCoachSnapshot().pendingByHwnd['0xf2']?.dialogHwnd,
      '0xD2',
      'pendingByHwnd must update to new dialog 0xD2'
    );

    // (c) Real modal #32770 (0xD2) genuinely ignored on parent 0xF2 MUST STILL emit unresolved_pending_dialog!
    const ignoredRealModal = coach.recordAndEnrichOutcome(
      'cu_run',
      { hwnd: '0xF2', action: 'click', ref: '@s2:edt_body' },
      { ok: true }
    );
    assert.ok(
      ignoredRealModal.unresolved_pending_dialog && ignoredRealModal.unresolved_pending_dialog.hwnd === '0xD2',
      `Ignoring real #32770 modal 0xD2 MUST still emit unresolved_pending_dialog, got: ${JSON.stringify(ignoredRealModal)}`
    );

    // (d) Popup entry without buttons + clicking mni_/itm_ ref MUST NOT emit unresolved_pending_dialog
    coach.resetCoachState();
    coach.recordAndEnrichOutcome(
      'cu_run',
      { hwnd: '0xF3', action: 'click', ref: '@s1:btn_open' },
      {
        ok: true,
        pending_dialog_action: true,
        blocking_dialog: {
          hwnd: '0xE1',
          class_name: 'CustomMenuPopup',
          title: 'Menu',
          buttons: []
        }
      }
    );
    const clickMenuItemRes = coach.recordAndEnrichOutcome(
      'cu_run',
      { hwnd: '0xF3', action: 'click', ref: '@s1:mni_salva' },
      { ok: true }
    );
    assert.strictEqual(
      clickMenuItemRes.unresolved_pending_dialog,
      undefined,
      `Clicking mni_ ref on buttonless popup must NOT emit unresolved_pending_dialog: ${JSON.stringify(clickMenuItemRes)}`
    );
    coach.resetCoachState();

    // --- Unit JS 3: Priority Coach JSON key ordering + duplicate snapshot_after.blocking_dialog pruning ---
    const bigNodes = Array.from({ length: 30 }, (_, i) => `@s1:btn_${i}|Button|Item ${i}|id_${i}|10,10,50,20|invoke|`);
    const sampleBlockingDialog = {
      hwnd: '0x260A8E',
      title: 'Salva con nome',
      class_name: '#32770',
      primary_edit: { name: 'Nome file:', ref_id: '@s2:edt_nome_file', automation_id: '1001' },
      buttons: [
        { name: 'Salva', ref_id: '@s2:btn_salva' },
        { name: 'Annulla', ref_id: '@s2:btn_annulla' }
      ]
    };
    const rawOrderInput = {
      snapshot_after: {
        ok: true,
        hwnd: '0xF2',
        node_count: bigNodes.length,
        nodes: bigNodes,
        blocking_dialog: { ...sampleBlockingDialog }
      },
      method_used: 'UIA_Invoke',
      focus_stolen: false,
      elapsed_ms: 42,
      blocking_dialog: sampleBlockingDialog,
      next_step_hint: 'Enter filename and click Salva on 0x260A8E.',
      still_unsaved: true,
      pending_dialog_action: true,
      hwnd: '0xF2',
      ok: true
    };
    const prioritizedContent = buildRunToolContent(rawOrderInput);
    const prioritizedText = prioritizedContent[0].text;
    const prioritizedParsed = JSON.parse(prioritizedText);
    assertCompactPayload(prioritizedText, prioritizedParsed, 'v261 prioritizeCoachResponseKeys', v261AllowedFalse);
    const idxPending = prioritizedText.indexOf('"pending_dialog_action"');
    const idxHint = prioritizedText.indexOf('"next_step_hint"');
    const idxDlg = prioritizedText.indexOf('"blocking_dialog"');
    const idxSnap = prioritizedText.indexOf('"snapshot_after"');
    assert.ok(idxPending > 0 && idxSnap > 0 && idxPending < idxSnap, `Expected pending_dialog_action (${idxPending}) before snapshot_after (${idxSnap})`);
    assert.ok(idxHint > 0 && idxHint < idxSnap, `Expected next_step_hint (${idxHint}) before snapshot_after (${idxSnap})`);
    assert.ok(idxDlg > 0 && idxDlg < idxSnap, `Expected blocking_dialog (${idxDlg}) before snapshot_after (${idxSnap})`);
    assert.strictEqual(
      prioritizedParsed.snapshot_after?.blocking_dialog,
      undefined,
      'Duplicate blocking_dialog with same hwnd inside snapshot_after must be pruned'
    );
    assert.strictEqual(prioritizedParsed.blocking_dialog?.hwnd, '0x260A8E');

    console.log('[OK] v2.6.1 Surgical Coach & Facilitator Regression (Unit JS): aid/target_aid aliases, zero FP transient menus & dialog transitions, Coach JSON key ordering & blocking_dialog deduplication verified');

    // --- Live MCP 1: Calculator with aid alias in ops ---
    if (RUN_GUI) {
    let calc261Hwnd = null;
    try {
      const { data: calc261Open } = await mcp.callToolRaw('cu_run', {
        action: 'launch_app',
        command: 'calc.exe',
        reuse_existing: true,
        snapshot_after: false
      });
      assert.strictEqual(calc261Open.ok, true, `v2.6.1 Calculator launch failed: ${JSON.stringify(calc261Open)}`);
      calc261Hwnd = calc261Open.hwnd;
      assert.ok(calc261Hwnd, 'v2.6.1 expected valid Calculator hwnd');
      ensureBehindUserWindow(calc261Hwnd, userFgWin ? userFgWin.hwnd : '0x0');
      await new Promise((r) => setTimeout(r, 250));

      const { text: aidText, data: aidRes } = await mcp.callToolRaw('cu_run', {
        hwnd: calc261Hwnd,
        ops: [{ action: 'click', aid: 'num5Button' }],
        snapshot_after: false
      });
      assertCompactPayload(aidText, aidRes, 'cu_run(v261 Calculator aid alias)', v261AllowedFalse);
      assert.strictEqual(aidRes.ok, true, `v2.6.1 cu_run with aid:"num5Button" must succeed (no MISSING_TARGET), got: ${JSON.stringify(aidRes)}`);
      assert.notStrictEqual(aidRes.error_code, 'MISSING_TARGET');
      console.log('[OK] v2.6.1 Live 1 (Calculator aid): cu_run(ops:[{action:"click", aid:"num5Button"}]) succeeded with zero MISSING_TARGET');
    } finally {
      if (calc261Hwnd) {
        await mcp.callTool('cu_run', { hwnd: calc261Hwnd, action: 'close_window', snapshot_after: false }).catch(() => {});
      }
    }

    // --- Live MCP 2: Notepad File menu (transient popup) -> Salva (#32770 Salva con nome) ---
    let np261Hwnd = null;
    let np261Pid = null;
    try {
      const { data: np261Open } = await mcp.callToolRaw('cu_run', {
        action: 'launch_app',
        command: 'notepad.exe',
        reuse_existing: false,
        snapshot_after: false
      });
      np261Pid = (np261Open && np261Open.pid) || null;
      assert.strictEqual(np261Open.ok, true, `v2.6.1 Notepad launch failed: ${JSON.stringify(np261Open)}`);
      np261Hwnd = np261Open.hwnd;
      assert.ok(np261Hwnd, 'v2.6.1 expected valid Notepad hwnd');
      await new Promise((r) => setTimeout(r, 400));

      // Open a fresh untitled tab so Win11 Notepad Session Restore never hijacks File -> Save
      await mcp.callTool('cu_run', {
        hwnd: np261Hwnd,
        action: 'press',
        keys: ['Ctrl+n'],
        snapshot_after: false
      });
      await new Promise((r) => setTimeout(r, 250));

      // Make Notepad dirty so Save opens Save As (#32770)
      await mcp.callTool('cu_run', {
        hwnd: np261Hwnd,
        action: 'typewrite',
        text: 'Test v261 File Save As',
        snapshot_after: false
      });
      await new Promise((r) => setTimeout(r, 250));

      const np261Snap = await mcp.callTool('cu_inspect', {
        hwnd: np261Hwnd,
        mode: 'snapshot',
        interactive_only: true
      });
      const np261Nodes = (np261Snap.nodes || []).map(parseNodeV261).filter(Boolean);
      const fileMenuNode =
        np261Nodes.find((n) => /^file$/i.test(n.name) && /menuitem|button/i.test(n.role)) ||
        np261Nodes.find((n) => n.ref.toLowerCase().includes('mni_file'));
      assert.ok(fileMenuNode, `v2.6.1 Notepad must expose File menu item, nodes=${JSON.stringify(np261Nodes.slice(0, 10))}`);

      // Step 1: Click File -> opens transient Host popup dropdown menu
      const { text: fileMenuText, data: fileMenuRes } = await mcp.callToolRaw('cu_run', {
        hwnd: np261Hwnd,
        action: 'click',
        ref: fileMenuNode.ref,
        keep_popup_open: true,
        snapshot_after: false
      });
      assertCompactPayload(fileMenuText, fileMenuRes, 'cu_run(v261 Notepad File menu)', v261AllowedFalse);
      assert.strictEqual(fileMenuRes.ok, true, `v2.6.1 File menu click failed: ${JSON.stringify(fileMenuRes)}`);
      assert.notStrictEqual(
        fileMenuRes.pending_dialog_action,
        true,
        `v2.6.1 transient File dropdown menu must NOT set pending_dialog_action===true, got: ${JSON.stringify(fileMenuRes)}`
      );
      await new Promise((r) => setTimeout(r, 250));

      // Step 2: Click Salva / Save (or Save As) from popup menu to open #32770 Save As dialog
      const menuPopupNodes = (fileMenuRes.popup_snapshot?.nodes || []).map(parseNodeV261).filter(Boolean);
      const saveMenuItem =
        menuPopupNodes.find((n) => /^(salva|save)$/i.test(n.name)) ||
        menuPopupNodes.find((n) => /^(salva\s+con\s+nome|save\s+as)$/i.test(n.name)) ||
        menuPopupNodes.find((n) => /salva|save/i.test(n.name) && /menuitem|listitem/i.test(n.role));

      let saveDlgText;
      let saveDlgRes;
      if (saveMenuItem) {
        ({ text: saveDlgText, data: saveDlgRes } = await mcp.callToolRaw('cu_run', {
          hwnd: fileMenuRes.popup_hwnd || np261Hwnd,
          action: 'click',
          ref: saveMenuItem.ref,
          snapshot_after: true
        }));
      }
      if (!saveDlgRes || saveDlgRes.pending_dialog_action !== true) {
        // Fallback if menu auto-dismissed before click
        ({ text: saveDlgText, data: saveDlgRes } = await mcp.callToolRaw('cu_run', {
          hwnd: np261Hwnd,
          action: 'press',
          keys: ['Ctrl+s'],
          snapshot_after: true
        }));
      }

      assertCompactPayload(saveDlgText, saveDlgRes, 'cu_run(v261 Notepad Save As #32770)', v261AllowedFalse);
      assert.strictEqual(
        saveDlgRes.pending_dialog_action,
        true,
        `v2.6.1 Save As dialog must set pending_dialog_action===true, got: ${JSON.stringify(saveDlgRes)}`
      );
      assert.strictEqual(
        saveDlgRes.unresolved_pending_dialog,
        undefined,
        `v2.6.1 File->Save transition must NOT emit unresolved_pending_dialog, got: ${JSON.stringify(saveDlgRes)}`
      );
      assert.ok(
        saveDlgRes.blocking_dialog &&
          Array.isArray(saveDlgRes.blocking_dialog.buttons) &&
          saveDlgRes.blocking_dialog.buttons.length > 0,
        `v2.6.1 Save As must expose blocking_dialog.buttons, got: ${JSON.stringify(saveDlgRes)}`
      );

      // Verify blocking_dialog appears before snapshot_after / popup_snapshot in raw compact JSON
      const dlgIdx = saveDlgText.indexOf('"blocking_dialog"');
      const snapAfterIdx = saveDlgText.indexOf('"snapshot_after"');
      const popupSnapIdx = saveDlgText.indexOf('"popup_snapshot"');
      if (snapAfterIdx > 0) {
        assert.ok(dlgIdx > 0 && dlgIdx < snapAfterIdx, `v2.6.1 blocking_dialog (${dlgIdx}) must appear before snapshot_after (${snapAfterIdx})`);
      }
      if (popupSnapIdx > 0) {
        assert.ok(dlgIdx > 0 && dlgIdx < popupSnapIdx, `v2.6.1 blocking_dialog (${dlgIdx}) must appear before popup_snapshot (${popupSnapIdx})`);
      }

      // Verify NO duplicate _2 ref_ids in blocking_dialog.buttons
      const dupButtons = saveDlgRes.blocking_dialog.buttons.filter((b) =>
        /_2$/i.test(String(b?.ref_id || b?.ref || ''))
      );
      assert.strictEqual(
        dupButtons.length,
        0,
        `v2.6.1 blocking_dialog.buttons must NOT contain duplicate _2 ref_ids, got: ${JSON.stringify(saveDlgRes.blocking_dialog.buttons)}`
      );

      // Verify primary_edit (when present) is NOT the list-header "Nome" / System.ItemNameDisplay
      if (saveDlgRes.blocking_dialog.primary_edit) {
        const pe = saveDlgRes.blocking_dialog.primary_edit;
        assert.notStrictEqual(
          String(pe.name || '').trim().toLowerCase(),
          'nome',
          `v2.6.1 primary_edit must NOT be list column header "Nome": ${JSON.stringify(pe)}`
        );
        assert.ok(
          !String(pe.ref_id || pe.ref || '').toLowerCase().includes('system_item_name_display'),
          `v2.6.1 primary_edit ref_id must NOT contain system_item_name_display: ${JSON.stringify(pe)}`
        );
      }

      // Dismiss Save As cleanly
      const cancel261Btn = saveDlgRes.blocking_dialog.buttons.find((b) => /annulla|cancel/i.test(String(b?.name || '')));
      if (cancel261Btn && (cancel261Btn.ref_id || cancel261Btn.ref)) {
        await mcp.callTool('cu_run', {
          hwnd: saveDlgRes.blocking_dialog.hwnd,
          action: 'invoke',
          ref: cancel261Btn.ref_id || cancel261Btn.ref,
          snapshot_after: false
        }).catch(() => {});
      } else {
        await mcp.callTool('cu_run', {
          hwnd: saveDlgRes.blocking_dialog.hwnd || np261Hwnd,
          action: 'press',
          keys: ['Esc'],
          snapshot_after: false
        }).catch(() => {});
      }
      await new Promise((r) => setTimeout(r, 250));

      console.log(
        `[OK] v2.6.1 Live 2 (Notepad File -> Save As): File dropdown non-blocking, Save As pending_dialog_action=true & zero unresolved_pending_dialog, blocking_dialog prioritized, 0 _2 duplicate buttons, primary_edit="${saveDlgRes.blocking_dialog.primary_edit?.name || 'n/a'}"`
      );
    } finally {
      if (np261Hwnd) {
        await mcp.callTool('cu_run', { hwnd: np261Hwnd, action: 'press', keys: ['Esc'], snapshot_after: false }).catch(() => {});
        const cClose = await mcp.callTool('cu_run', { hwnd: np261Hwnd, action: 'close_window', snapshot_after: false }).catch(() => ({}));
        const dHwnd = cClose?.blocking_dialog?.hwnd || np261Hwnd;
        await mcp.callTool('cu_run', { hwnd: dHwnd, action: 'invoke', target: "Don't save", snapshot_after: false }).catch(() => {});
      }
      if (np261Pid) {
        try {
          spawnSync('taskkill', ['/F', '/PID', String(np261Pid)], { windowsHide: true, timeout: 3000 });
        } catch (_e) {}
      }
    }

    // --- Live MCP 3: Paint Forme flyout -> toggle/select shape without no_visible_change FP ---
    let paint261Hwnd = null;
    let paint261Pid = null;
    try {
      const { data: paint261Open } = await mcp.callToolRaw('cu_run', {
        action: 'launch_app',
        command: 'mspaint.exe',
        reuse_existing: false,
        snapshot_after: false
      });
      paint261Pid = (paint261Open && paint261Open.pid) || null;
      assert.strictEqual(paint261Open.ok, true, `v2.6.1 Paint launch failed: ${JSON.stringify(paint261Open)}`);
      paint261Hwnd = paint261Open.hwnd;
      assert.ok(paint261Hwnd, 'v2.6.1 expected valid Paint hwnd');
      await new Promise((r) => setTimeout(r, 450));

      const p261Snap = await mcp.callTool('cu_inspect', { hwnd: paint261Hwnd, mode: 'interactive' });
      const p261Nodes = (p261Snap.nodes || []).map(parseNodeV261).filter(Boolean);
      const shapes261Btn =
        p261Nodes.find((n) => /^(forme|shapes)$/i.test(n.name) && /button|split|toggle|menu/i.test(n.role)) ||
        p261Nodes.find((n) => /\b(forme|shapes)\b/i.test(n.name) && /button|split|toggle|menu/i.test(n.role));

      let shapeActionRes = null;
      if (shapes261Btn) {
        const shapesOpenRes = await mcp.callTool('cu_run', {
          hwnd: paint261Hwnd,
          action: 'click',
          ref: shapes261Btn.ref,
          keep_popup_open: true,
          snapshot_after: false
        });
        await new Promise((r) => setTimeout(r, 250));
        const popupNodes261 = (shapesOpenRes?.popup_snapshot?.nodes || []).map(parseNodeV261).filter(Boolean);
        const targetShape =
          popupNodes261.find((n) => /\b(ovale|oval|ellisse|ellipse|rettangolo|rectangle)\b/i.test(n.name)) ||
          popupNodes261.find((n) => /toggle|button|listitem|menuitem/i.test(n.role) && n.ref.startsWith('@'));
        if (targetShape) {
          const shapeAct = /toggle/i.test(targetShape.act) ? 'toggle' : 'click';
          shapeActionRes = await mcp.callTool('cu_run', {
            hwnd: shapesOpenRes.popup_hwnd || paint261Hwnd,
            action: shapeAct,
            ref: targetShape.ref,
            snapshot_after: false
          });
          if (
            shapeActionRes &&
            !shapeActionRes.ok &&
            shapeActionRes.error_code === 'VIRTUALIZED_ITEM_REQUIRES_PHYSICAL_CLICK'
          ) {
            shapeActionRes = await mcp.callTool('cu_run', {
              hwnd: shapesOpenRes.popup_hwnd || paint261Hwnd,
              action: shapeAct,
              ref: targetShape.ref,
              allow_foreground_fallback: true,
              snapshot_after: false
            });
          }
        }
      } else {
        const inlineShape261 = p261Nodes.find(
          (n) => /\b(ovale|oval|ellisse|ellipse|rettangolo|rectangle)\b/i.test(n.name) && /toggle|button|listitem/i.test(n.role)
        );
        if (inlineShape261) {
          const shapeAct = /toggle/i.test(inlineShape261.act) ? 'toggle' : 'click';
          shapeActionRes = await mcp.callTool('cu_run', {
            hwnd: paint261Hwnd,
            action: shapeAct,
            ref: inlineShape261.ref,
            snapshot_after: false
          });
        }
      }

      if (shapeActionRes) {
        assert.strictEqual(
          shapeActionRes.ok,
          true,
          `v2.6.1 Paint shape selection must succeed: ${JSON.stringify(shapeActionRes)}`
        );
        assert.notStrictEqual(
          shapeActionRes.no_visible_change,
          true,
          `v2.6.1 Paint Forme flyout toggle/click must NOT emit no_visible_change:true FP: ${JSON.stringify(shapeActionRes)}`
        );
      }
      console.log(
        `[OK] v2.6.1 Live 3 (Paint Forme flyout): shape selection verified with zero no_visible_change false positive (ok=${shapeActionRes?.ok ?? 'skipped-ui'}, no_visible_change=${shapeActionRes?.no_visible_change ?? 'absent'})`
      );
    } finally {
      if (paint261Hwnd) {
        await mcp.callTool('cu_run', { hwnd: paint261Hwnd, action: 'press', key: 'Esc', snapshot_after: false }).catch(() => {});
        const pClose = await mcp.callTool('cu_run', { hwnd: paint261Hwnd, action: 'close_window', snapshot_after: false }).catch(() => ({}));
        const pdHwnd = pClose?.blocking_dialog?.hwnd || paint261Hwnd;
        await mcp.callTool('cu_run', { hwnd: pdHwnd, action: 'invoke', target: "Don't save", snapshot_after: false }).catch(() => {});
      }
      if (paint261Pid) {
        try {
          spawnSync('taskkill', ['/F', '/PID', String(paint261Pid)], { windowsHide: true, timeout: 3000 });
        } catch (_e) {}
      }
    }
    } else {
      console.log('[SKIP GUI] Skipping v2.6.1 Live MCP 1-3 (Calculator, Notepad & Paint GUI tests)');
    }
  }

  // =========================================================================
  // v2.6.2 Adobe JSX Facilitator & Photoshop Recipe Regression (Unit JS + Live MCP)
  // =========================================================================
  {
    const v262AllowedFalse = new Set(['ok', 'focus_stolen', 'truncated']);

    // --- Unit JS: adobe_jsx mode aliases, app inference/normalization & code alias promotion ---
    const jsxCase1 = prepareToolArgs('cu_script', {
      mode: 'adobe_jsx',
      app: 'ps',
      script: 'app.name'
    });
    assert.strictEqual(jsxCase1.mode, 'adobe_jsx');
    assert.strictEqual(jsxCase1.app, 'photoshop');
    assert.strictEqual(jsxCase1.code, 'app.name');
    assert.strictEqual(jsxCase1.script, undefined, 'adobe_jsx script alias must be removed after promotion to code');
    assert.strictEqual(detectUnknownParams('cu_script', jsxCase1).unknown_params.length, 0);

    const jsxCase2 = prepareToolArgs('cu_script', {
      mode: 'extendscript',
      app: 'Photoshop.Application',
      jsx: '1+1'
    });
    assert.strictEqual(jsxCase2.mode, 'adobe_jsx');
    assert.strictEqual(jsxCase2.app, 'photoshop');
    assert.strictEqual(jsxCase2.code, '1+1');
    assert.strictEqual(jsxCase2.jsx, undefined, 'adobe_jsx jsx alias must be removed after promotion to code');
    assert.strictEqual(detectUnknownParams('cu_script', jsxCase2).unknown_params.length, 0);

    const jsxCase3 = prepareToolArgs('cu_script', {
      mode: 'photoshop',
      script: 'app.version'
    });
    assert.strictEqual(jsxCase3.mode, 'adobe_jsx');
    assert.strictEqual(jsxCase3.app, 'photoshop');
    assert.strictEqual(jsxCase3.code, 'app.version');
    assert.strictEqual(jsxCase3.script, undefined);
    assert.strictEqual(detectUnknownParams('cu_script', jsxCase3).unknown_params.length, 0);

    const jsxCase4 = prepareToolArgs('cu_script', {
      mode: 'illustrator',
      code: 'app.name'
    });
    assert.strictEqual(jsxCase4.mode, 'adobe_jsx');
    assert.strictEqual(jsxCase4.app, 'illustrator');
    assert.strictEqual(jsxCase4.code, 'app.name');
    assert.strictEqual(detectUnknownParams('cu_script', jsxCase4).unknown_params.length, 0);

    // Extra guards: extendscript code alias + Illustrator/Photoshop app normalization + zero unknown_params
    const jsxCase5 = prepareToolArgs('cu_script', {
      mode: 'adobe_jsx',
      app: 'Illustrator.Application',
      extendscript: 'app.documents.length'
    });
    assert.strictEqual(jsxCase5.mode, 'adobe_jsx');
    assert.strictEqual(jsxCase5.app, 'illustrator');
    assert.strictEqual(jsxCase5.code, 'app.documents.length');
    assert.strictEqual(jsxCase5.extendscript, undefined);
    assert.strictEqual(
      detectUnknownParams('cu_script', { mode: 'adobe_jsx', jsx: '1+1', extendscript: '2+2' }).unknown_params.length,
      0,
      'jsx and extendscript must not trigger unknown_params on cu_script'
    );

    console.log(
      '[OK] v2.6.2 Adobe JSX Facilitator Regression (Unit JS): adobe_jsx/extendscript/photoshop/illustrator aliases, script/jsx/extendscript->code, app normalization & zero unknown_params verified'
    );

    // --- Live MCP: recipe_help("photoshop") non-truncated (< 12288 B) with ES3 & Photoshop API essentials ---
    const { text: psRecipeText, data: psRecipeRes } = await mcp.callToolRaw('cu_script', {
      mode: 'recipe_help',
      name: 'photoshop'
    });
    assertCompactPayload(psRecipeText, psRecipeRes, 'cu_script(v262 recipe_help photoshop)', v262AllowedFalse);
    assert.strictEqual(psRecipeRes.ok, true, `v2.6.2 recipe_help(photoshop) failed: ${JSON.stringify(psRecipeRes)}`);
    assert.strictEqual(psRecipeRes.mode, 'recipe_help');
    assert.strictEqual(psRecipeRes.name, 'photoshop');
    assert.notStrictEqual(psRecipeRes.truncated, true, 'v2.6.2 recipe_help(photoshop) must NOT be truncated');
    const psContent = String(psRecipeRes.content || '');
    const psContentBytes = Buffer.byteLength(psContent, 'utf8');
    assert.ok(
      psContentBytes > 200 && psContentBytes < 12288,
      `v2.6.2 recipe_help(photoshop) content must be non-empty and < 12288 B, got ${psContentBytes} B`
    );
    for (const token of ['TypeUnits.PIXELS', 'LayerKind.TEXT', 'DONOTSAVECHANGES', 'Arial-BoldMT', '\\r']) {
      assert.ok(
        psContent.includes(token),
        `v2.6.2 recipe_help(photoshop) must include "${token}"`
      );
    }
    assert.ok(
      /ES3/i.test(psContent) && /(anti[- ]?crash|crash|let\b|const\b|JSON\.stringify)/i.test(psContent),
      'v2.6.2 recipe_help(photoshop) must include ES3 anti-crash guidance'
    );
    console.log(
      `[OK] v2.6.2 Live (Photoshop Recipe): recipe_help("photoshop") verified (${psContentBytes} B < 12288 B, TypeUnits.PIXELS, LayerKind.TEXT, DONOTSAVECHANGES, Arial-BoldMT, \\r & ES3 anti-crash)`
    );
  }

  // =========================================================================
  // v2.7.0 Performance & Generalized Optimization Regression (Unit + Live MCP)
  // =========================================================================
  {
    const v270AllowedFalse = new Set([
      'ok',
      'focus_stolen',
      'inline_image_included',
      'is_primary',
      'truncated',
      'is_diff',
      'recipes_dir_found',
      'changed'
    ]);
    const pluginRootV270 = path.resolve(__dirname, '..');

    // --- 1. Budget Gate (Unit) ---
    const exactToolsBytes = Buffer.byteLength(JSON.stringify({ tools: TOOLS }), 'utf8');
    assert.strictEqual(
      exactToolsBytes,
      7275,
      `v2.7.0 tools/list payload MUST remain exactly 7275 bytes (+40 B for background/focus), got ${exactToolsBytes} B`
    );
    assert.ok(exactToolsBytes <= 7680, `v2.7.0 tools/list payload (${exactToolsBytes} B) exceeds 7680 B budget`);

    const skillMdPath = path.resolve(pluginRootV270, '..', '..', 'skills', 'computer-use', 'SKILL.md');
    assert.ok(fs.existsSync(skillMdPath), `v2.7.0 SKILL.md missing at ${skillMdPath}`);
    const skillMdText = fs.readFileSync(skillMdPath, 'utf8');
    const skillMdBytes = Buffer.byteLength(skillMdText, 'utf8');
    assert.ok(
      skillMdBytes <= 7168,
      `v2.7.0 SKILL.md (${skillMdBytes} B) MUST stay <= 7168 B (7 KB)`
    );
    assert.ok(
      !skillMdText.includes('OPTIMIZATION_PRINCIPLES'),
      'v2.7.0 SKILL.md must NEVER cite or load OPTIMIZATION_PRINCIPLES.md'
    );

    const recipeCheckDirs = [
      path.join(pluginRootV270, 'recipes'),
      path.join(pluginRootV270, 'recipes', 'com')
    ];
    let checkedRecipes = 0;
    for (const dir of recipeCheckDirs) {
      if (!fs.existsSync(dir)) continue;
      for (const entry of fs.readdirSync(dir)) {
        if (!entry.toLowerCase().endsWith('.md')) continue;
        const fullRecipePath = path.join(dir, entry);
        const recipeBytes = fs.statSync(fullRecipePath).size;
        assert.ok(
          recipeBytes <= 3800,
          `v2.7.0 recipe ${path.relative(pluginRootV270, fullRecipePath)} (${recipeBytes} B) exceeds 3800 B budget`
        );
        checkedRecipes++;
      }
    }
    assert.ok(checkedRecipes >= 1, 'v2.7.0 expected at least 1 recipe .md file checked');

    const psRecipeMdPath = path.join(pluginRootV270, 'recipes', 'com', 'photoshop.md');
    assert.ok(fs.existsSync(psRecipeMdPath), 'v2.7.0 recipes/com/photoshop.md must exist');
    const psRecipeMdBytes = fs.statSync(psRecipeMdPath).size;
    assert.ok(
      psRecipeMdBytes <= 3584,
      `v2.7.0 recipes/com/photoshop.md (${psRecipeMdBytes} B) MUST be <= 3584 B (< 3.5 KB)`
    );

    const psHelpersJsxPath = path.join(pluginRootV270, 'recipes', 'lib', 'ps_helpers.jsx');
    assert.ok(
      fs.existsSync(psHelpersJsxPath) && fs.statSync(psHelpersJsxPath).size > 0,
      `v2.7.0 recipes/lib/ps_helpers.jsx must exist and be non-empty`
    );

    // Facilitator unit check: script_path & path -> file_path on com_eval & adobe_jsx, 0 unknown_params
    const fpEval1 = prepareToolArgs('cu_script', {
      mode: 'com_eval',
      script_path: 'C:\\temp\\a.ps1'
    });
    assert.strictEqual(fpEval1.mode, 'com_eval');
    assert.strictEqual(fpEval1.file_path, 'C:\\temp\\a.ps1');
    assert.strictEqual(fpEval1.script_path, undefined, 'script_path alias must be removed after promotion to file_path');
    assert.strictEqual(detectUnknownParams('cu_script', fpEval1).unknown_params.length, 0);

    const fpEval2 = prepareToolArgs('cu_script', {
      mode: 'com_eval',
      path: 'C:\\temp\\b.ps1'
    });
    assert.strictEqual(fpEval2.file_path, 'C:\\temp\\b.ps1');
    assert.strictEqual(fpEval2.path, undefined);
    assert.strictEqual(detectUnknownParams('cu_script', fpEval2).unknown_params.length, 0);

    const fpJsx = prepareToolArgs('cu_script', {
      mode: 'adobe_jsx',
      app: 'ps',
      scriptPath: 'C:\\temp\\c.jsx'
    });
    assert.strictEqual(fpJsx.mode, 'adobe_jsx');
    assert.strictEqual(fpJsx.app, 'photoshop');
    assert.strictEqual(fpJsx.file_path, 'C:\\temp\\c.jsx');
    assert.strictEqual(detectUnknownParams('cu_script', fpJsx).unknown_params.length, 0);

    // Compact response preservation unit check: verify_summary, steps_executed, code_context, quick_hint
    const sampleShotMeta = buildScreenshotToolContent({
      ok: true,
      width: 320,
      height: 240,
      verify_summary: { width: 320, height: 240, bytes: 4096, visual_diff_pct: 0, changed: false }
    });
    const sampleShotParsed = JSON.parse(sampleShotMeta[0].text);
    assert.strictEqual(sampleShotParsed.verify_summary?.changed, false, 'verify_summary.changed=false must be preserved');
    assert.strictEqual(sampleShotParsed.verify_summary?.visual_diff_pct, 0, 'verify_summary.visual_diff_pct=0 must be preserved');

    const sampleStepMeta = buildRunToolContent({
      ok: true,
      steps_executed: [
        { label: 'StepOne', duration_ms: 5 },
        { label: 'StepTwo', duration_ms: 7 }
      ],
      code_context: '4: throw "BOOM"',
      quick_hint: 'Use com_eval'
    });
    const sampleStepText = sampleStepMeta[0].text;
    const sampleStepParsed = JSON.parse(sampleStepText);
    assert.ok(sampleStepText.includes('"steps_executed":[\n'), 'steps_executed array must serialize 1-per-line via COMPACT_ARRAY_KEYS');
    assert.strictEqual(sampleStepParsed.code_context, '4: throw "BOOM"');
    assert.strictEqual(sampleStepParsed.quick_hint, 'Use com_eval');

    console.log(
      `[OK] v2.7.0 Budget Gate (Unit): tools/list=${exactToolsBytes} B (===7235 B), SKILL.md=${skillMdBytes} B (<=7168 B), ${checkedRecipes} recipes <=3800 B (photoshop.md=${psRecipeMdBytes} B <=3584 B), ps_helpers.jsx present, facilitator file_path/script_path/path verified`
    );

    const v270TmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'cu-v270-'));
    try {
      // --- 2. Live MCP — OPT-7 (file_path on com_eval) ---
      const opt7Ps1 = path.join(v270TmpDir, 'v270_test.ps1');
      fs.writeFileSync(opt7Ps1, '"FILE_PATH_OK:" + (6 * 7)\r\n', 'utf8');
      const { text: fpLiveText, data: fpLiveRes } = await mcp.callToolRaw('cu_script', {
        mode: 'com_eval',
        file_path: opt7Ps1
      });
      assertCompactPayload(fpLiveText, fpLiveRes, 'cu_script(v270 OPT-7 file_path)', v270AllowedFalse);
      assert.strictEqual(fpLiveRes.ok, true, `v2.7.0 OPT-7 com_eval(file_path) failed: ${JSON.stringify(fpLiveRes)}`);
      assert.ok(
        String(fpLiveRes.stdout || '').includes('FILE_PATH_OK:42'),
        `v2.7.0 OPT-7 expected stdout to include FILE_PATH_OK:42, got: ${JSON.stringify(fpLiveRes)}`
      );
      console.log('[OK] v2.7.0 Live OPT-7 (file_path): com_eval executed external .ps1 -> FILE_PATH_OK:42');

      // --- 3. Live MCP — OPT-1 (@cu-include + Anti-Recursion + Path Traversal) + OPT-3 (Source Map Line Numbers) ---
      const libAPath = path.join(v270TmpDir, 'lib_a.ps1');
      fs.writeFileSync(
        libAPath,
        [
          '# lib_a helper (5 lines)',
          'function Add-V270($a, $b) {',
          '  $res = $a + $b',
          '  return $res',
          '}'
        ].join('\r\n') + '\r\n',
        'utf8'
      );

      // 3a: Basic @cu-include
      const { text: incOkText, data: incOkRes } = await mcp.callToolRaw('cu_script', {
        mode: 'com_eval',
        script: `# @cu-include ${libAPath}\nAdd-V270 19 23`
      });
      assertCompactPayload(incOkText, incOkRes, 'cu_script(v270 OPT-1 @cu-include)', v270AllowedFalse);
      assert.strictEqual(incOkRes.ok, true, `v2.7.0 OPT-1 @cu-include failed: ${JSON.stringify(incOkRes)}`);
      assert.ok(
        String(incOkRes.stdout || '').includes('42'),
        `v2.7.0 OPT-1 expected stdout to include 42, got: ${JSON.stringify(incOkRes)}`
      );

      // 3b: Cycle detection
      const cyc1Path = path.join(v270TmpDir, 'cyc1.ps1');
      const cyc2Path = path.join(v270TmpDir, 'cyc2.ps1');
      fs.writeFileSync(cyc1Path, `# @cu-include ${cyc2Path}\n"CYC1"\r\n`, 'utf8');
      fs.writeFileSync(cyc2Path, `# @cu-include ${cyc1Path}\n"CYC2"\r\n`, 'utf8');
      const { text: cycText, data: cycRes } = await mcp.callToolRaw('cu_script', {
        mode: 'com_eval',
        file_path: cyc1Path
      });
      assertCompactPayload(cycText, cycRes, 'cu_script(v270 OPT-1 cycle reject)', v270AllowedFalse);
      assert.strictEqual(cycRes.ok, false, `v2.7.0 OPT-1 cyclic include must fail: ${JSON.stringify(cycRes)}`);
      assert.ok(
        /INCLUDE_(DEPTH_EXCEEDED|CYCLE_DETECTED|ERROR)/i.test(String(cycRes.error_code || '')),
        `v2.7.0 OPT-1 cyclic include must return INCLUDE_CYCLE_DETECTED/INCLUDE_DEPTH_EXCEEDED/INCLUDE_ERROR, got: ${JSON.stringify(cycRes)}`
      );

      // 3b-ii: Depth > 3 chain
      const d4Path = path.join(v270TmpDir, 'd4.ps1');
      const d3Path = path.join(v270TmpDir, 'd3.ps1');
      const d2Path = path.join(v270TmpDir, 'd2.ps1');
      const d1Path = path.join(v270TmpDir, 'd1.ps1');
      fs.writeFileSync(d4Path, '"LEAF"\r\n', 'utf8');
      fs.writeFileSync(d3Path, `# @cu-include ${d4Path}\r\n`, 'utf8');
      fs.writeFileSync(d2Path, `# @cu-include ${d3Path}\r\n`, 'utf8');
      fs.writeFileSync(d1Path, `# @cu-include ${d2Path}\r\n`, 'utf8');
      const { data: depthRes } = await mcp.callToolRaw('cu_script', {
        mode: 'com_eval',
        script: `# @cu-include ${d1Path}\n"DEPTH"`
      });
      assert.strictEqual(depthRes.ok, false, `v2.7.0 OPT-1 include depth > 3 must fail: ${JSON.stringify(depthRes)}`);
      assert.ok(
        /INCLUDE_(DEPTH_EXCEEDED|CYCLE_DETECTED|ERROR)/i.test(String(depthRes.error_code || '')),
        `v2.7.0 OPT-1 include depth > 3 must return include error_code, got: ${JSON.stringify(depthRes)}`
      );

      // 3c: Path traversal / outside whitelist reject
      const { text: travText, data: travRes } = await mcp.callToolRaw('cu_script', {
        mode: 'com_eval',
        script: '# @cu-include C:\\Windows\\System32\\drivers\\etc\\hosts\n"NOPE"'
      });
      assertCompactPayload(travText, travRes, 'cu_script(v270 OPT-1 path traversal reject)', v270AllowedFalse);
      assert.strictEqual(travRes.ok, false, `v2.7.0 OPT-1 out-of-whitelist include must fail: ${JSON.stringify(travRes)}`);
      assert.ok(
        /INCLUDE_(PATH_DENIED|ERROR)/i.test(String(travRes.error_code || '')),
        `v2.7.0 OPT-1 out-of-whitelist include must return INCLUDE_PATH_DENIED/INCLUDE_ERROR, got: ${JSON.stringify(travRes)}`
      );

      // 3d: OPT-3 Source Map Line Numbers (main script line 4 after 5-line include)
      const srcMapScript = [
        `# @cu-include ${libAPath}`,
        '$v270x = Add-V270 10 20',
        '$v270y = $v270x + 1',
        'throw "BOOM_LINE_4"'
      ].join('\n');
      const { text: smText, data: smRes } = await mcp.callToolRaw('cu_script', {
        mode: 'com_eval',
        script: srcMapScript
      });
      assertCompactPayload(smText, smRes, 'cu_script(v270 OPT-3 source map)', v270AllowedFalse);
      assert.strictEqual(smRes.ok, false, `v2.7.0 OPT-3 intentional throw must fail: ${JSON.stringify(smRes)}`);
      assert.strictEqual(
        Number(smRes.source_line),
        4,
        `v2.7.0 OPT-3 source_line must map to line 4 of main script (not shifted by 5-line include), got: ${JSON.stringify(smRes)}`
      );
      assert.ok(
        String(smRes.code_context || '').includes('BOOM_LINE_4'),
        `v2.7.0 OPT-3 code_context must contain BOOM_LINE_4, got: ${JSON.stringify(smRes)}`
      );
      console.log(
        `[OK] v2.7.0 Live OPT-1 & OPT-3 (@cu-include + security + source map): include=42, cycle=${cycRes.error_code}, depth=${depthRes.error_code}, whitelist=${travRes.error_code}, source_line=${smRes.source_line}`
      );

      // --- 4. Live MCP — OPT-2 (@cu-step without pause_ms + Fail-Fast) ---
      const stepOkScript = [
        '# @cu-step StepOne',
        '"ONE"',
        '# @cu-step StepTwo',
        '"TWO"'
      ].join('\n');
      const { text: stepOkText, data: stepOkRes } = await mcp.callToolRaw('cu_script', {
        mode: 'com_eval',
        script: stepOkScript
      });
      assertCompactPayload(stepOkText, stepOkRes, 'cu_script(v270 OPT-2 @cu-step ok)', v270AllowedFalse);
      assert.strictEqual(stepOkRes.ok, true, `v2.7.0 OPT-2 @cu-step script failed: ${JSON.stringify(stepOkRes)}`);
      assert.ok(
        Array.isArray(stepOkRes.steps_executed) && stepOkRes.steps_executed.length === 2,
        `v2.7.0 OPT-2 expected 2 steps_executed, got: ${JSON.stringify(stepOkRes)}`
      );
      assert.strictEqual(stepOkRes.steps_executed[0].label, 'StepOne');
      assert.strictEqual(stepOkRes.steps_executed[1].label, 'StepTwo');
      assert.ok(
        stepOkText.includes('"steps_executed":[\n'),
        'v2.7.0 OPT-2 steps_executed must be formatted 1-per-line via COMPACT_ARRAY_KEYS'
      );

      const stepFailScript = [
        '# @cu-step StepAlpha',
        '"ALPHA_OK"',
        '# @cu-step StepBeta',
        'throw "FAIL_STEP_2"',
        '# @cu-step StepGamma',
        '"GAMMA_NEVER"'
      ].join('\n');
      const { text: stepFailText, data: stepFailRes } = await mcp.callToolRaw('cu_script', {
        mode: 'com_eval',
        script: stepFailScript
      });
      assertCompactPayload(stepFailText, stepFailRes, 'cu_script(v270 OPT-2 @cu-step fail-fast)', v270AllowedFalse);
      assert.strictEqual(stepFailRes.ok, false, `v2.7.0 OPT-2 fail-fast script must fail: ${JSON.stringify(stepFailRes)}`);
      assert.ok(
        Array.isArray(stepFailRes.steps_executed) && stepFailRes.steps_executed.length === 2,
        `v2.7.0 OPT-2 fail-fast must stop at step 2 (steps_executed.length===2), got: ${JSON.stringify(stepFailRes)}`
      );
      assert.strictEqual(stepFailRes.steps_executed[0].label, 'StepAlpha');
      assert.strictEqual(stepFailRes.steps_executed[1].label, 'StepBeta');
      assert.ok(
        !String(stepFailRes.stdout || '').includes('GAMMA_NEVER'),
        `v2.7.0 OPT-2 Step 3 must NOT execute after Step 2 failure: ${JSON.stringify(stepFailRes)}`
      );
      console.log('[OK] v2.7.0 Live OPT-2 (@cu-step fail-fast): 2-step pass + 3-step fail-fast at step 2 verified');

      // --- 5. Live MCP — OPT-5 (Persistent PowerShell Runspace -STA + Scope Isolation + Warm Latency) ---
      const { text: staText, data: staRes } = await mcp.callToolRaw('cu_script', {
        mode: 'com_eval',
        script: '[System.Threading.Thread]::CurrentThread.GetApartmentState().ToString()'
      });
      assertCompactPayload(staText, staRes, 'cu_script(v270 OPT-5 STA check)', v270AllowedFalse);
      assert.strictEqual(staRes.ok, true, `v2.7.0 OPT-5 STA check failed: ${JSON.stringify(staRes)}`);
      assert.strictEqual(
        String(staRes.stdout || '').trim(),
        'STA',
        `v2.7.0 OPT-5 Persistent PowerShell Runspace MUST run in STA apartment, got: ${JSON.stringify(staRes)}`
      );

      const { data: scopeSetRes } = await mcp.callToolRaw('cu_script', {
        mode: 'com_eval',
        script: '$leakTestVar = "LEAKED_123"; "SET"'
      });
      assert.strictEqual(scopeSetRes.ok, true, `v2.7.0 OPT-5 scope set failed: ${JSON.stringify(scopeSetRes)}`);
      assert.ok(String(scopeSetRes.stdout || '').includes('SET'));

      const { data: scopeReadRes } = await mcp.callToolRaw('cu_script', {
        mode: 'com_eval',
        script: '"VAL:" + $leakTestVar'
      });
      assert.strictEqual(scopeReadRes.ok, true, `v2.7.0 OPT-5 scope read failed: ${JSON.stringify(scopeReadRes)}`);
      assert.strictEqual(
        String(scopeReadRes.stdout || '').trim(),
        'VAL:',
        `v2.7.0 OPT-5 scope isolation violated! Variable leaked across calls: ${JSON.stringify(scopeReadRes)}`
      );

      const warmLatencies = [];
      for (let i = 0; i < 2; i++) {
        const t0 = Date.now();
        const { data: pingRes } = await mcp.callToolRaw('cu_script', {
          mode: 'com_eval',
          script: '"PING"'
        });
        const wallMs = Date.now() - t0;
        assert.strictEqual(pingRes.ok, true, `v2.7.0 OPT-5 warm ping #${i + 1} failed: ${JSON.stringify(pingRes)}`);
        assert.strictEqual(String(pingRes.stdout || '').trim(), 'PING');
        const measured = typeof pingRes.duration_ms === 'number' ? pingRes.duration_ms : wallMs;
        warmLatencies.push(measured);
        assert.ok(
          measured < 500,
          `v2.7.0 OPT-5 warm com_eval #${i + 1} expected < 500ms, got ${measured}ms (${JSON.stringify(pingRes)})`
        );
      }
      console.log(
        `[OK] v2.7.0 Live OPT-5 (Persistent PS Runspace): STA verified, 0 scope leak, warm PING latencies=${warmLatencies.join('ms, ')}ms (< 500ms)`
      );

      // --- 6. Live MCP — OPT-6 (verify_summary with visual_diff_pct & changed) ---
      if (RUN_GUI) {
      let calc270Hwnd = null;
      try {
        const { data: calc270Open } = await mcp.callToolRaw('cu_run', {
          action: 'launch_app',
          command: 'calc.exe',
          reuse_existing: true,
          snapshot_after: false
        });
        if (calc270Open.ok && calc270Open.hwnd) {
          calc270Hwnd = calc270Open.hwnd;
          ensureBehindUserWindow(calc270Hwnd, userFgWin ? userFgWin.hwnd : '0x0');
          await new Promise((r) => setTimeout(r, 250));
        }

        const shotArgs270 = calc270Hwnd
          ? { hwnd: calc270Hwnd, scope: 'window', grid: false }
          : { scope: 'virtual_desktop', crop: { x: 0, y: 0, w: 120, h: 120 }, grid: false };

        const { text: vs1Text, data: vs1 } = await mcp.callToolRaw('cu_screenshot', shotArgs270);
        assertCompactPayload(vs1Text, vs1, 'cu_screenshot(v270 OPT-6 verify_summary #1)', v270AllowedFalse);
        assert.strictEqual(vs1.ok, true, `v2.7.0 OPT-6 screenshot #1 failed: ${JSON.stringify(vs1)}`);
        assert.ok(
          vs1.verify_summary &&
            typeof vs1.verify_summary === 'object' &&
            vs1.verify_summary.width > 0 &&
            vs1.verify_summary.height > 0 &&
            vs1.verify_summary.bytes > 0,
          `v2.7.0 OPT-6 screenshot #1 must include verify_summary(width/height/bytes > 0), got: ${JSON.stringify(vs1)}`
        );

        const { text: vs2Text, data: vs2 } = await mcp.callToolRaw('cu_screenshot', shotArgs270);
        assertCompactPayload(vs2Text, vs2, 'cu_screenshot(v270 OPT-6 verify_summary #2)', v270AllowedFalse);
        assert.strictEqual(vs2.ok, true, `v2.7.0 OPT-6 screenshot #2 failed: ${JSON.stringify(vs2)}`);
        assert.ok(
          vs2.verify_summary &&
            typeof vs2.verify_summary === 'object' &&
            vs2.verify_summary.width > 0 &&
            vs2.verify_summary.height > 0 &&
            vs2.verify_summary.bytes > 0,
          `v2.7.0 OPT-6 screenshot #2 must include verify_summary, got: ${JSON.stringify(vs2)}`
        );
        assert.strictEqual(
          typeof vs2.verify_summary.visual_diff_pct,
          'number',
          `v2.7.0 OPT-6 screenshot #2 must include numeric verify_summary.visual_diff_pct, got: ${JSON.stringify(vs2.verify_summary)}`
        );
        assert.strictEqual(
          typeof vs2.verify_summary.changed,
          'boolean',
          `v2.7.0 OPT-6 screenshot #2 must include boolean verify_summary.changed, got: ${JSON.stringify(vs2.verify_summary)}`
        );
        console.log(
          `[OK] v2.7.0 Live OPT-6 (verify_summary): ${vs2.verify_summary.width}x${vs2.verify_summary.height} (${vs2.verify_summary.bytes} B), visual_diff_pct=${vs2.verify_summary.visual_diff_pct}, changed=${vs2.verify_summary.changed}`
        );
      } finally {
        if (calc270Hwnd) {
          await mcp.callTool('cu_run', { hwnd: calc270Hwnd, action: 'close_window', snapshot_after: false }).catch(() => {});
        }
      }
      } else {
        console.log('[SKIP GUI] Skipping v2.7.0 Live OPT-6 (Calculator screenshot verify_summary)');
      }

      // --- 7. Live MCP — OPT-4 (com_discover quick_hint) ---
      const { text: disc270Text, data: disc270Res } = await mcp.callToolRaw('cu_script', {
        mode: 'com_discover'
      });
      assertCompactPayload(disc270Text, disc270Res, 'cu_script(v270 OPT-4 com_discover)', v270AllowedFalse);
      assert.strictEqual(disc270Res.ok, true, `v2.7.0 OPT-4 com_discover failed: ${JSON.stringify(disc270Res)}`);
      if (disc270Res.quick_hint !== undefined) {
        assert.strictEqual(typeof disc270Res.quick_hint, 'string', 'v2.7.0 OPT-4 quick_hint must be string');
        assert.ok(
          disc270Res.quick_hint.length > 0 && disc270Res.quick_hint.length <= 350,
          `v2.7.0 OPT-4 quick_hint length (${disc270Res.quick_hint.length}) must be 1..350`
        );
      }
      console.log(
        `[OK] v2.7.0 Live OPT-4 (com_discover quick_hint): ok=true, active=${(disc270Res.active_com_servers || []).length}, quick_hint=${disc270Res.quick_hint ? `${disc270Res.quick_hint.length} chars` : 'absent (multi/zero active)'}`
      );

      // --- 8. Unit & Live MCP — Scroll DSL (parseCompactOps), raw_action & screenshot_after ---
      {
        const parsedScrolls = parseCompactOps([
          'scroll down 5',
          'scroll up 3 640 400',
          'scroll left 2 100,200',
          'scroll right'
        ].join('\n'));
        assert.strictEqual(parsedScrolls.length, 4);
        assert.deepStrictEqual(parsedScrolls[0], { action: 'scroll', direction: 'down', amount: 5 });
        assert.deepStrictEqual(parsedScrolls[1], { action: 'scroll', direction: 'up', amount: 3, x: 640, y: 400 });
        assert.deepStrictEqual(parsedScrolls[2], { action: 'scroll', direction: 'left', amount: 2, x: 100, y: 200 });
        assert.deepStrictEqual(parsedScrolls[3], { action: 'scroll', direction: 'right', amount: 1 });

        for (const badScroll of ['scroll', 'scroll diagonal 5', 'scroll down 0', 'scroll down 3 abc def', 'scroll down 3 10 20 30']) {
          assert.throws(
            () => parseCompactOps(badScroll),
            /compact_ops|scroll/i,
            `parseCompactOps("${badScroll}") must throw`
          );
        }

        const singleScrollWorker = toWorkerPayload('cu_run', prepareToolArgs('cu_run', { hwnd: '0x1', action: 'scroll', direction: 'down', amount: 5 }));
        assert.strictEqual(singleScrollWorker.action, 'mouse_wheel');
        assert.strictEqual(singleScrollWorker.raw_action, 'scroll');
        assert.strictEqual(singleScrollWorker.repeat, 5);

        const opsScrollWorker = toWorkerPayload('cu_run', prepareToolArgs('cu_run', { hwnd: '0x1', ops: 'scroll down 5' }));
        assert.strictEqual(opsScrollWorker.steps[0].action, 'mouse_wheel');
        assert.strictEqual(opsScrollWorker.steps[0].raw_action, 'scroll');

        const rawWheelWorker = toWorkerPayload('cu_run', prepareToolArgs('cu_run', { hwnd: '0x1', action: 'mouse_wheel', delta: -120 }));
        assert.strictEqual(rawWheelWorker.action, 'mouse_wheel');
        assert.strictEqual(rawWheelWorker.raw_action, undefined);

        if (RUN_GUI) {
        let scrollCalcHwnd = null;
        try {
          const { data: scOpen } = await mcp.callToolRaw('cu_run', {
            action: 'launch_app',
            command: 'calc.exe',
            reuse_existing: true,
            snapshot_after: false
          });
          assert.strictEqual(scOpen.ok, true, `v2.7.0 scroll test calc launch failed: ${JSON.stringify(scOpen)}`);
          scrollCalcHwnd = scOpen.hwnd;
          ensureBehindUserWindow(scrollCalcHwnd, userFgWin ? userFgWin.hwnd : '0x0');
          await new Promise((r) => setTimeout(r, 250));

          // Single-action scroll with screenshot_after: true on ApplicationFrameWindow (non-PostMessage)
          const { resp: singleResp, data: singleData } = await mcp.callToolRaw('cu_run', {
            hwnd: scrollCalcHwnd,
            action: 'scroll',
            direction: 'down',
            amount: 2,
            screenshot_after: true
          });
          assert.strictEqual(singleData.ok, false, `Single scroll on non-PostMessage calc without fallback must return ok:false: ${JSON.stringify(singleData)}`);
          assert.ok(typeof singleData.recovery_hint === 'string' && singleData.recovery_hint.length > 0, `Single scroll must include recovery_hint: ${JSON.stringify(singleData)}`);
          assert.ok(singleData.screenshot_after && singleData.screenshot_after.ok === true, `Single scroll must include screenshot_after.ok===true: ${JSON.stringify(singleData)}`);
          assert.strictEqual(singleData.screenshot_after.inline_image_included, true, `Single scroll must inline screenshot_after image: ${JSON.stringify(singleData.screenshot_after)}`);
          const singleImgBlock = (singleResp.result.content || []).find((c) => c && c.type === 'image');
          assert.ok(singleImgBlock && typeof singleImgBlock.data === 'string' && singleImgBlock.data.length > 100, 'Single scroll with screenshot_after:true must attach imageBlock in MCP content');

          // Batch ops "scroll down 3" with screenshot_after: true
          const { resp: opsResp, data: opsData } = await mcp.callToolRaw('cu_run', {
            hwnd: scrollCalcHwnd,
            ops: 'scroll down 3',
            screenshot_after: true
          });
          assert.strictEqual(opsData.ok, false, `ops "scroll down 3" on non-PostMessage calc without fallback must return ok:false: ${JSON.stringify(opsData)}`);
          assert.ok(typeof opsData.recovery_hint === 'string' && opsData.recovery_hint.length > 0, `ops scroll must include recovery_hint: ${JSON.stringify(opsData)}`);
          assert.ok(opsData.screenshot_after && opsData.screenshot_after.ok === true, `ops scroll must include screenshot_after.ok===true: ${JSON.stringify(opsData)}`);
          assert.strictEqual(opsData.screenshot_after.inline_image_included, true, `ops scroll must inline screenshot_after image: ${JSON.stringify(opsData.screenshot_after)}`);
          const opsImgBlock = (opsResp.result.content || []).find((c) => c && c.type === 'image');
          assert.ok(opsImgBlock && typeof opsImgBlock.data === 'string' && opsImgBlock.data.length > 100, 'ops "scroll down 3" with screenshot_after:true must attach imageBlock in MCP content');

          console.log(
            `[OK] v2.7.0 Scroll & screenshot_after (Unit + Live MCP): parseCompactOps(scroll), raw_action preservation, non-PostMessage ok=false+recovery_hint & inline imageBlock (single=${singleImgBlock.data.length} b64, ops=${opsImgBlock.data.length} b64) verified`
          );
        } finally {
          if (scrollCalcHwnd) {
            await mcp.callTool('cu_run', { hwnd: scrollCalcHwnd, action: 'close_window', snapshot_after: false }).catch(() => {});
          }
        }
        } else {
          console.log('[SKIP GUI] Skipping v2.7.0 Live Scroll & screenshot_after (Calculator)');
        }
      }
    } finally {
      try {
        fs.rmSync(v270TmpDir, { recursive: true, force: true });
      } catch (_e) {}
    }
  }

  // --- 9. Live WorkerDirectHarness — Tier 3 RECIPE_META (BOZZA -> VERIFICATA) & cu_observe matched_recipes ---
  {
    const workerExe = status.build_meta?.exePath;
    assert.ok(workerExe && fs.existsSync(workerExe), `Worker exe missing for Tier 3 recipe test: ${workerExe}`);
    const tier3TmpRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'cu-tier3-recipes-'));
    const tier3RecipesDir = path.join(tier3TmpRoot, 'config', 'computer_use_recipes');
    fs.mkdirSync(tier3RecipesDir, { recursive: true });
    const draftPath = path.join(tier3RecipesDir, 'test_draft_app.md');
    const writeTier3Recipe = (body, mtimeOffsetMs) => {
      fs.writeFileSync(draftPath, body, 'utf8');
      const t = new Date(Date.now() + mtimeOffsetMs);
      fs.utimesSync(draftPath, t, t);
    };

    writeTier3Recipe(
      [
        '<!-- RECIPE_META',
        'STATO: BOZZA',
        'INTERFACCIA: NO-COM (UIA)',
        'PROCESSI: testdraftproc',
        'ENGINE_REV: 1',
        'ULTIMO_UTILIZZO: Mai utilizzato',
        'CHAT_ID: nessuno',
        '-->',
        '',
        '# Test Draft App',
        '- Bozza iniziale.'
      ].join('\n'),
      0
    );

    const tier3Worker = new WorkerDirectHarness(workerExe, { BACKOFFICE_USER_DIR: tier3TmpRoot });
    const recipeMetaAllowedFalse = new Set(['ok', 'focus_stolen', 'exclude_harness', 'is_primary', 'truncated', 'is_diff']);
    try {
      const r1 = await tier3Worker.call('cu_script', { mode: 'recipe_help', name: 'test_draft_app' });
      assertCompactPayload(JSON.stringify(r1), r1, 'WorkerDirect recipe_help(BOZZA unused)', recipeMetaAllowedFalse);
      assert.strictEqual(r1.ok, true);
      assert.strictEqual(r1.source, 'user_override');
      assert.strictEqual(r1.recipe_status, 'BOZZA');
      assert.strictEqual(r1.recipe_chat_id, undefined, 'Unused BOZZA must omit recipe_chat_id');
      assert.ok(
        typeof r1.recipe_action_hint === 'string' && r1.recipe_action_hint.includes('mark-used'),
        `Unused BOZZA must suggest mark-used: ${JSON.stringify(r1)}`
      );

      const chat1 = '11111111-2222-3333-4444-555555555555';
      writeTier3Recipe(
        [
          '<!-- RECIPE_META',
          'STATO: BOZZA',
          'INTERFACCIA: NO-COM (UIA)',
          'PROCESSI: testdraftproc',
          'ENGINE_REV: 1',
          'ULTIMO_UTILIZZO: 2026-11-25',
          `CHAT_ID: ${chat1}`,
          '-->',
          '',
          '# Test Draft App',
          '- Usata in chat1.'
        ].join('\n'),
        3000
      );

      const r2 = await tier3Worker.call('cu_script', { mode: 'recipe_help', name: 'test_draft_app' });
      assertCompactPayload(JSON.stringify(r2), r2, 'WorkerDirect recipe_help(BOZZA used)', recipeMetaAllowedFalse);
      assert.strictEqual(r2.ok, true);
      assert.strictEqual(r2.recipe_status, 'BOZZA');
      assert.strictEqual(r2.recipe_chat_id, chat1);
      assert.ok(
        typeof r2.recipe_action_hint === 'string' && r2.recipe_action_hint.includes('start-upgrade'),
        `Used BOZZA must suggest start-upgrade: ${JSON.stringify(r2)}`
      );

      writeTier3Recipe(
        [
          '<!-- RECIPE_META',
          'STATO: VERIFICATA',
          'INTERFACCIA: NO-COM (UIA)',
          'PROCESSI: testdraftproc',
          'ENGINE_REV: 1',
          'ULTIMO_UTILIZZO: 2026-11-25',
          `CHAT_ID: ${chat1}`,
          '-->',
          '',
          '# Test Draft App',
          '- Verificata.'
        ].join('\n'),
        6000
      );

      const r3 = await tier3Worker.call('cu_script', { mode: 'recipe_help', name: 'test_draft_app' });
      assertCompactPayload(JSON.stringify(r3), r3, 'WorkerDirect recipe_help(VERIFICATA)', recipeMetaAllowedFalse);
      assert.strictEqual(r3.ok, true);
      assert.strictEqual(r3.recipe_status, 'VERIFICATA');
      assert.strictEqual(r3.recipe_action_hint, undefined, 'VERIFICATA must omit recipe_action_hint');

      const rPs = await tier3Worker.call('cu_script', { mode: 'recipe_help', name: 'photoshop' });
      assertCompactPayload(JSON.stringify(rPs), rPs, 'WorkerDirect recipe_help(photoshop)', recipeMetaAllowedFalse);
      assert.strictEqual(rPs.ok, true);
      assert.strictEqual(rPs.recipe_status, undefined, 'Base recipe without RECIPE_META must not emit recipe_status');

      const obsTier3 = await tier3Worker.call('cu_observe', { exclude_harness: true });
      assertCompactPayload(JSON.stringify(obsTier3), obsTier3, 'WorkerDirect cu_observe(matched_recipes check)', recipeMetaAllowedFalse);
      if (obsTier3.matched_recipes !== undefined) {
        assert.ok(
          Array.isArray(obsTier3.matched_recipes) &&
            obsTier3.matched_recipes.every((m) => typeof m === 'string' && m.length > 0),
          `matched_recipes must be array of non-empty strings: ${JSON.stringify(obsTier3.matched_recipes)}`
        );
      }
      console.log('[OK] Tier 3 RECIPE_META (BOZZA -> VERIFICATA) & cu_observe matched_recipes compactness verified');
    } finally {
      await tier3Worker.close();
      try {
        fs.rmSync(tier3TmpRoot, { recursive: true, force: true });
      } catch (_e) {}
    }
  }

  // --- 10. Live WorkerDirectHarness — P0-1 (@cu-include under \.gemini\config\plugins\computer-use\recipes + adobe_jsx file_path security) & P1-2 (COM_APP_NOT_RUNNING hint) ---
  {
    const workerExe = status.build_meta?.exePath;
    assert.ok(workerExe && fs.existsSync(workerExe), `Worker exe missing for P0-1 regression test: ${workerExe}`);
    const prodSimTmpRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'cu-p01-prod-'));
    const prodConfigDir = path.join(prodSimTmpRoot, '.gemini', 'config');
    const prodPluginRoot = path.join(prodConfigDir, 'plugins', 'computer-use');
    const prodRecipesLib = path.join(prodPluginRoot, 'recipes', 'lib');
    const prodBinDir = path.join(prodPluginRoot, 'bin');
    fs.mkdirSync(prodRecipesLib, { recursive: true });
    fs.mkdirSync(prodBinDir, { recursive: true });

    const prodPsHelper = path.join(prodRecipesLib, 'prod_helper.ps1');
    const prodJsxHelper = path.join(prodRecipesLib, 'ps_helpers.jsx');
    const prodAgentsMd = path.join(prodConfigDir, 'AGENTS.md');
    const prodMcpJson = path.join(prodPluginRoot, 'mcp_config.json');
    const prodBinPs1 = path.join(prodBinDir, 'secret.ps1');

    fs.writeFileSync(prodPsHelper, 'function Get-ProdRecipeVal { return "PROD_RECIPE_OK:77" }\r\n', 'utf8');
    fs.writeFileSync(prodJsxHelper, 'function __prodHelperOk() { return "JSX_HELPER_OK"; }\r\n', 'utf8');
    fs.writeFileSync(prodAgentsMd, '# sensitive global rules\n', 'utf8');
    fs.writeFileSync(prodMcpJson, '{"secret": true}\n', 'utf8');
    fs.writeFileSync(prodBinPs1, '"SHOULD_NEVER_RUN"\r\n', 'utf8');

    const prodWorker = new WorkerDirectHarness(workerExe, { CU_PLUGIN_ROOT: prodPluginRoot });
    try {
      // 10a: Legitimate @cu-include inside <CU_PLUGIN_ROOT>\recipes\lib\ MUST succeed even when path contains \.gemini\config\
      const prodIncPs = await prodWorker.call('cu_script', {
        mode: 'com_eval',
        script: '# @cu-include recipes/lib/prod_helper.ps1\nGet-ProdRecipeVal'
      });
      assert.strictEqual(
        prodIncPs.ok,
        true,
        `P0-1 @cu-include inside \\.gemini\\config\\plugins\\computer-use\\recipes\\ must succeed: ${JSON.stringify(prodIncPs)}`
      );
      assert.ok(
        String(prodIncPs.stdout || '').includes('PROD_RECIPE_OK:77'),
        `P0-1 expected PROD_RECIPE_OK:77 from prod recipes include, got: ${JSON.stringify(prodIncPs)}`
      );

      // 10b: Legitimate adobe_jsx @cu-include recipes/lib/ps_helpers.jsx must pass directive expansion (not INCLUDE_PATH_DENIED/NOT_FOUND)
      const prodIncJsx = await prodWorker.call('cu_script', {
        mode: 'adobe_jsx',
        app: 'photoshop',
        code: '// @cu-include recipes/lib/ps_helpers.jsx\n__prodHelperOk();'
      });
      assert.notStrictEqual(
        prodIncJsx.error_code,
        'INCLUDE_PATH_DENIED',
        `P0-1 adobe_jsx @cu-include recipes/lib/ps_helpers.jsx must NOT be denied: ${JSON.stringify(prodIncJsx)}`
      );
      assert.notStrictEqual(
        prodIncJsx.error_code,
        'INCLUDE_NOT_FOUND',
        `P0-1 adobe_jsx @cu-include recipes/lib/ps_helpers.jsx must be resolved: ${JSON.stringify(prodIncJsx)}`
      );
      if (prodIncJsx.ok === false && prodIncJsx.error_code === 'COM_APP_NOT_RUNNING') {
        assert.ok(
          String(prodIncJsx.recovery_hint || '').includes('launch_app') &&
            String(prodIncJsx.recovery_hint || '').includes('Photoshop.exe') &&
            String(prodIncJsx.recovery_hint || '').includes('snapshot_after:false'),
          `P1-2 COM_APP_NOT_RUNNING recovery_hint must guide launch_app(Photoshop.exe, snapshot_after:false): ${JSON.stringify(prodIncJsx)}`
        );
      }

      // 10c: Sensitive files under \.gemini\config\ outside <pluginRoot>\recipes\ MUST still return INCLUDE_PATH_DENIED
      const blockedIncludeTargets = [
        prodAgentsMd,
        prodMcpJson,
        prodBinPs1,
        'recipes/../../../AGENTS.md',
        'recipes/../bin/secret.ps1'
      ];
      for (const badTarget of blockedIncludeTargets) {
        const denyPs = await prodWorker.call('cu_script', {
          mode: 'com_eval',
          script: `# @cu-include ${badTarget}\n"NOPE"`
        });
        assert.strictEqual(denyPs.ok, false, `P0-1 blocked target '${badTarget}' must fail: ${JSON.stringify(denyPs)}`);
        assert.strictEqual(
          denyPs.error_code,
          'INCLUDE_PATH_DENIED',
          `P0-1 blocked target '${badTarget}' must return INCLUDE_PATH_DENIED, got: ${JSON.stringify(denyPs)}`
        );
      }

      const denyJsxInc = await prodWorker.call('cu_script', {
        mode: 'adobe_jsx',
        app: 'photoshop',
        code: `// @cu-include ${prodAgentsMd}\n"NOPE";`
      });
      assert.strictEqual(denyJsxInc.ok, false);
      assert.strictEqual(
        denyJsxInc.error_code,
        'INCLUDE_PATH_DENIED',
        `P0-1 adobe_jsx @cu-include AGENTS.md must return INCLUDE_PATH_DENIED, got: ${JSON.stringify(denyJsxInc)}`
      );

      // 10d: adobe_jsx file_path security parity with com_eval
      for (const badFilePath of [prodAgentsMd, prodMcpJson, prodBinPs1, 'C:\\Windows\\win.ini']) {
        const denyJsxFile = await prodWorker.call('cu_script', {
          mode: 'adobe_jsx',
          app: 'photoshop',
          file_path: badFilePath
        });
        assert.strictEqual(denyJsxFile.ok, false, `P0-1 adobe_jsx file_path '${badFilePath}' must fail`);
        assert.strictEqual(
          denyJsxFile.error_code,
          'FILE_PATH_DENIED',
          `P0-1 adobe_jsx file_path '${badFilePath}' must return FILE_PATH_DENIED, got: ${JSON.stringify(denyJsxFile)}`
        );
      }

      const allowJsxFile = await prodWorker.call('cu_script', {
        mode: 'adobe_jsx',
        app: 'photoshop',
        file_path: 'recipes/lib/ps_helpers.jsx'
      });
      assert.notStrictEqual(
        allowJsxFile.error_code,
        'FILE_PATH_DENIED',
        `P0-1 adobe_jsx file_path recipes/lib/ps_helpers.jsx must be allowed: ${JSON.stringify(allowJsxFile)}`
      );
      assert.notStrictEqual(
        allowJsxFile.error_code,
        'FILE_NOT_FOUND',
        `P0-1 adobe_jsx file_path recipes/lib/ps_helpers.jsx must resolve: ${JSON.stringify(allowJsxFile)}`
      );

      console.log(
        '[OK] P0-1 & P1-2 Regression (WorkerDirectHarness): \\.gemini\\config\\plugins\\computer-use\\recipes\\ @cu-include allowed, AGENTS.md/mcp_config.json/bin/traversal denied (INCLUDE_PATH_DENIED), adobe_jsx file_path parity & COM_APP_NOT_RUNNING hint verified'
      );
    } finally {
      await prodWorker.close();
      try {
        fs.rmSync(prodSimTmpRoot, { recursive: true, force: true });
      } catch (_e) {}
    }
  }

  // --- 11. Three-Pillars Regression (Lazy atomic_physical lock, SKILL.md maximize/budget, background launch_app) ---
  {
    const pillarsAllowedFalse = new Set(['ok', 'focus_stolen', 'exclude_harness', 'is_primary', 'truncated', 'is_diff']);

    // 11a: Lazy physical lock in atomic_physical:true batch with non-physical steps (sleep_ms / observe)
    const { text: lazyBatchText, data: lazyBatchRes } = await mcp.callToolRaw('cu_run', {
      atomic_physical: true,
      snapshot_after: false,
      steps: [
        { action: 'sleep_ms', ms: 15 },
        { action: 'observe' },
        { action: 'sleep_ms', ms: 10 }
      ]
    });
    assertCompactPayload(lazyBatchText, lazyBatchRes, 'cu_run(atomic_physical lazy non-physical steps)', pillarsAllowedFalse);
    assert.strictEqual(
      lazyBatchRes.ok,
      true,
      `Pillar 3 atomic_physical:true batch with non-physical steps must succeed: ${JSON.stringify(lazyBatchRes)}`
    );
    assert.strictEqual(
      lazyBatchRes.focus_stolen,
      false,
      `Pillar 3 atomic_physical:true batch with non-physical steps must NOT steal focus: ${JSON.stringify(lazyBatchRes)}`
    );
    assert.strictEqual(
      lazyBatchRes.steps_executed,
      3,
      `Pillar 3 expected 3 steps_executed, got: ${JSON.stringify(lazyBatchRes)}`
    );

    // 11b: Lazy physical lock with ops DSL non-physical step
    const { text: lazyOpsText, data: lazyOpsRes } = await mcp.callToolRaw('cu_run', {
      atomic_physical: true,
      snapshot_after: false,
      ops: 'sleep 15'
    });
    assertCompactPayload(lazyOpsText, lazyOpsRes, 'cu_run(atomic_physical lazy ops sleep)', pillarsAllowedFalse);
    assert.strictEqual(lazyOpsRes.ok, true, `Pillar 3 atomic_physical ops sleep failed: ${JSON.stringify(lazyOpsRes)}`);
    assert.strictEqual(lazyOpsRes.focus_stolen, false, `Pillar 3 atomic_physical ops sleep must not steal focus: ${JSON.stringify(lazyOpsRes)}`);

    // 11c: SKILL.md <= 7 KB budget & maximize micro-rule guard
    const skillMdPath = path.resolve(__dirname, '..', '..', '..', 'skills', 'computer-use', 'SKILL.md');
    assert.ok(fs.existsSync(skillMdPath), `SKILL.md missing at ${skillMdPath}`);
    const skillMdBuf = fs.readFileSync(skillMdPath);
    assert.ok(
      skillMdBuf.byteLength <= 7168,
      `SKILL.md (${skillMdBuf.byteLength} bytes) exceeds 7168B budget`
    );
    assert.ok(
      /maximize/i.test(skillMdBuf.toString('utf8')),
      'SKILL.md must contain the maximize micro-rule'
    );

    // 11d: Live GUI background launch_app guard (non-stealing default)
    if (RUN_GUI) {
      let bgCalcHwnd = null;
      try {
        const { data: bgLaunch } = await mcp.callToolRaw('cu_run', {
          action: 'launch_app',
          command: 'calc.exe',
          reuse_existing: true,
          snapshot_after: false
        });
        assert.strictEqual(bgLaunch.ok, true, `Pillar 1 background launch_app(calc.exe) failed: ${JSON.stringify(bgLaunch)}`);
        assert.strictEqual(
          bgLaunch.focus_stolen,
          false,
          `Pillar 1 background launch_app(calc.exe) must NOT steal focus: ${JSON.stringify(bgLaunch)}`
        );
        bgCalcHwnd = bgLaunch.hwnd || null;
      } finally {
        if (bgCalcHwnd) {
          await mcp.callTool('cu_run', { hwnd: bgCalcHwnd, action: 'close_window', snapshot_after: false }).catch(() => {});
        }
      }
    }

    console.log(
      `[OK] Three-Pillars Regression: lazy atomic_physical non-physical batch & ops (focus_stolen=false, steps=3), SKILL.md budget (${skillMdBuf.byteLength}B <= 7168B) & maximize rule${RUN_GUI ? ', live background launch_app' : ''} verified`
    );
  }

  // --- 12. P0-P2 Performance & Inline-First JPEG / screenshot_after Regression ---
  {
    const p2CleanupPaths = [];
    try {
      // 12a: cu_screenshot inline-first JPEG (no intermediate PNG, <= 150000B, >7500B omits MCP image block & writes latest_shot, no base64 leak in text)
      const tShot0 = Date.now();
      const { resp: shotResp, text: shotText, data: shotData } = await mcp.callToolRaw('cu_screenshot', {
        scope: 'virtual_desktop'
      });
      const shotElapsedMs = Date.now() - tShot0;
      if (shotData.file_path) p2CleanupPaths.push(shotData.file_path);

      assert.strictEqual(shotData.ok, true, `P2.1 cu_screenshot failed: ${JSON.stringify(shotData)}`);
      assert.ok(
        typeof shotData.inline_image_bytes === 'number' && shotData.inline_image_bytes > 0 && shotData.inline_image_bytes <= 150000,
        `P2.1 expected inline_image_bytes <= 150000, got: ${shotData.inline_image_bytes}`
      );
      assert.ok(
        typeof shotData.compressed_quality === 'number' && shotData.compressed_quality >= 72,
        `P2.1 expected compressed_quality >= 72, got: ${shotData.compressed_quality}`
      );
      assert.ok(
        shotData.compressed_resized_max_side === undefined || shotData.compressed_resized_max_side >= 1280,
        `P2.1 expected compressed_resized_max_side >= 1280 or undefined, got: ${shotData.compressed_resized_max_side}`
      );
      assert.ok(
        typeof shotData.file_path === 'string' && shotData.file_path.toLowerCase().endsWith('.jpg'),
        `P2.1 expected .jpg file_path, got: ${shotData.file_path}`
      );
      assert.ok(fs.existsSync(shotData.file_path), `P2.1 file_path must exist on disk (not deleted by cleanupTempCompressedFile): ${shotData.file_path}`);
      assert.ok(
        typeof shotData.latest_shot === 'string' && shotData.latest_shot.toLowerCase().endsWith('latest.jpg') && fs.existsSync(shotData.latest_shot),
        `P2.1 latest_shot must exist on disk: ${shotData.latest_shot}`
      );
      assert.ok(
        fs.statSync(shotData.latest_shot).size <= 150000,
        `P2.1 latest_shot size must be <= 150000B, got: ${fs.statSync(shotData.latest_shot).size}`
      );
      assert.ok(!shotText.includes('inline_image_base64'), 'P2.1 inline_image_base64 must be stripped from JSON text payload');
      const shotImgBlocks = (shotResp.result?.content || []).filter((c) => c.type === 'image');
      if (shotData.inline_image_bytes > 7500) {
        assert.strictEqual(shotData.inline_image_included, false, `P2.1 virtual_desktop (>7500B) must set inline_image_included=false: ${JSON.stringify(shotData)}`);
        assert.strictEqual(shotImgBlocks.length, 0, 'P2.1 virtual_desktop (>7500B) must NOT emit MCP image content block');
      } else {
        assert.strictEqual(shotData.inline_image_included, true, `P2.1 tiny virtual_desktop (<=7500B) must set inline_image_included=true: ${JSON.stringify(shotData)}`);
        assert.ok(shotImgBlocks.length === 1 && shotImgBlocks[0].mimeType === 'image/jpeg', 'P2.1 tiny MCP image content block must have mimeType image/jpeg');
      }
      assert.ok(shotElapsedMs < 5000, `P2.1 cu_screenshot unexpectedly slow: ${shotElapsedMs}ms`);

      // 12b: prepareToolArgs / toWorkerPayload defaults for batch screenshot_after vs snapshot_after override
      const prepBatchDefault = prepareToolArgs('cu_run', {
        hwnd: '0x1234',
        screenshot_after: true,
        steps: [{ action: 'sleep_ms', ms: 10 }]
      });
      assert.strictEqual(
        prepBatchDefault.snapshot_after,
        false,
        `P2.2 batch cu_run with screenshot_after:true must default snapshot_after to false, got: ${prepBatchDefault.snapshot_after}`
      );
      const prepBatchOverride = prepareToolArgs('cu_run', {
        hwnd: '0x1234',
        screenshot_after: true,
        snapshot_after: true,
        steps: [{ action: 'sleep_ms', ms: 10 }]
      });
      assert.strictEqual(
        prepBatchOverride.snapshot_after,
        true,
        `P2.2 explicit snapshot_after:true override must be preserved, got: ${prepBatchOverride.snapshot_after}`
      );

      // 12c: toWorkerPayload preserves screenshot_after on single-action BATCH_ONLY_TOP_ACTIONS (sleep_ms)
      const prepSingleSleep = prepareToolArgs('cu_run', {
        hwnd: '0x1234',
        action: 'sleep_ms',
        ms: 10,
        screenshot_after: true
      });
      const workerSingleSleep = toWorkerPayload('cu_run', prepSingleSleep);
      assert.strictEqual(
        workerSingleSleep.screenshot_after,
        true,
        `P2.2 toWorkerPayload must preserve screenshot_after on BATCH_ONLY_TOP_ACTIONS: ${JSON.stringify(workerSingleSleep)}`
      );

      // 12d: Live MCP cu_run batch + single-action with screenshot_after:true on an existing window
      const targetHwndForShot = obs.effective_target_window?.hwnd || parsedZWindows[0]?.hwnd;
      if (targetHwndForShot) {
        const { resp: batchShotResp, text: batchShotText, data: batchShotData } = await mcp.callToolRaw('cu_run', {
          hwnd: targetHwndForShot,
          screenshot_after: true,
          steps: [{ action: 'sleep_ms', ms: 10 }]
        });
        if (batchShotData.screenshot_after?.file_path) p2CleanupPaths.push(batchShotData.screenshot_after.file_path);

        assert.strictEqual(batchShotData.ok, true, `P2.2 live batch cu_run(screenshot_after:true) failed: ${JSON.stringify(batchShotData)}`);
        assert.strictEqual(
          batchShotData.snapshot_after,
          undefined,
          `P2.2 live batch cu_run(screenshot_after:true) must NOT attach heavy snapshot_after by default`
        );
        assert.ok(
          batchShotData.screenshot_after && batchShotData.screenshot_after.ok === true,
          `P2.2 live batch cu_run(screenshot_after:true) must attach screenshot_after: ${JSON.stringify(batchShotData)}`
        );
        assert.ok(!batchShotText.includes('inline_image_base64'), 'P2.2 batch screenshot_after must strip inline_image_base64 from JSON text');
        const batchImgBlocks = (batchShotResp.result?.content || []).filter((c) => c.type === 'image');
        if ((batchShotData.screenshot_after.inline_image_bytes || 0) > 7500) {
          assert.strictEqual(batchShotData.screenshot_after.inline_image_included, false, `P2.2 batch screenshot_after (>7500B) must set inline_image_included=false: ${JSON.stringify(batchShotData.screenshot_after)}`);
          assert.strictEqual(batchImgBlocks.length, 0, 'P2.2 batch screenshot_after (>7500B) must NOT emit MCP image block');
        } else {
          assert.strictEqual(batchShotData.screenshot_after.inline_image_included, true, `P2.2 batch screenshot_after (<=7500B) must inline JPEG: ${JSON.stringify(batchShotData.screenshot_after)}`);
          assert.ok(batchImgBlocks.length === 1 && batchImgBlocks[0].mimeType === 'image/jpeg', 'P2.2 batch MCP image block must be image/jpeg');
        }
        if (batchShotData.screenshot_after.file_path) {
          assert.ok(fs.existsSync(batchShotData.screenshot_after.file_path), 'P2.2 batch screenshot_after file_path must exist on disk');
        }

        // Single-action BATCH_ONLY_TOP_ACTIONS (sleep_ms) with screenshot_after:true
        const { resp: singleShotResp, data: singleShotData } = await mcp.callToolRaw('cu_run', {
          hwnd: targetHwndForShot,
          action: 'sleep_ms',
          ms: 10,
          screenshot_after: true
        });
        if (singleShotData.screenshot_after?.file_path) p2CleanupPaths.push(singleShotData.screenshot_after.file_path);

        assert.strictEqual(singleShotData.ok, true, `P2.2 single-action sleep_ms(screenshot_after:true) failed: ${JSON.stringify(singleShotData)}`);
        assert.ok(
          singleShotData.screenshot_after && singleShotData.screenshot_after.ok === true,
          `P2.2 single-action sleep_ms must preserve screenshot_after: ${JSON.stringify(singleShotData)}`
        );
        const singleImgBlocks = (singleShotResp.result?.content || []).filter((c) => c.type === 'image');
        if ((singleShotData.screenshot_after.inline_image_bytes || 0) > 7500) {
          assert.strictEqual(singleShotData.screenshot_after.inline_image_included, false, 'P2.2 single-action (>7500B) must set inline_image_included=false');
          assert.strictEqual(singleImgBlocks.length, 0, 'P2.2 single-action (>7500B) must NOT emit MCP image block');
        } else {
          assert.strictEqual(singleShotData.screenshot_after.inline_image_included, true, 'P2.2 single-action (<=7500B) must set inline_image_included=true');
          assert.ok(singleImgBlocks.length === 1 && singleImgBlocks[0].mimeType === 'image/jpeg', 'P2.2 single-action MCP image block must be image/jpeg');
        }
      }

      console.log(
        `[OK] P2.1+P2.2 Inline-First JPEG & screenshot_after Regression: cu_screenshot (${shotData.inline_image_bytes}B image/jpeg in ${shotElapsedMs}ms), batch snapshot_after=false default + override, single-action sleep_ms screenshot_after preserved`
      );
    } finally {
      for (const p of p2CleanupPaths) {
        try {
          if (p && fs.existsSync(p)) fs.unlinkSync(p);
        } catch (_e) {}
      }
    }
  }

  // --- 13. F1-F4 Regression (cu_screenshot grid:true <= 150000B image/jpeg, q>=72, max_side>=1280 & window_state focus/activate validation) ---
  {
    const f14CleanupPaths = [];
    try {
      // 13a: F4 — cu_screenshot with grid: true must stay <= 150000B image/jpeg on disk (q>=72, max_side>=1280) with >7500B base64 cut & latest_shot
      const tGrid0 = Date.now();
      const { resp: gridResp, text: gridText, data: gridData } = await mcp.callToolRaw('cu_screenshot', {
        scope: 'virtual_desktop',
        grid: true
      });
      const gridElapsedMs = Date.now() - tGrid0;
      if (gridData.file_path) f14CleanupPaths.push(gridData.file_path);

      assert.strictEqual(gridData.ok, true, `F4 cu_screenshot(grid:true) failed: ${JSON.stringify(gridData)}`);
      assert.ok(
        typeof gridData.inline_image_bytes === 'number' && gridData.inline_image_bytes > 0 && gridData.inline_image_bytes <= 150000,
        `F4 cu_screenshot(grid:true) inline_image_bytes must be <= 150000, got: ${gridData.inline_image_bytes}`
      );
      assert.ok(
        typeof gridData.compressed_quality === 'number' && gridData.compressed_quality >= 72,
        `F4 cu_screenshot(grid:true) compressed_quality must be >= 72, got: ${gridData.compressed_quality}`
      );
      assert.ok(
        gridData.compressed_resized_max_side === undefined || gridData.compressed_resized_max_side >= 1280,
        `F4 cu_screenshot(grid:true) compressed_resized_max_side must be >= 1280 or undefined, got: ${gridData.compressed_resized_max_side}`
      );
      assert.ok(
        typeof gridData.file_path === 'string' && gridData.file_path.toLowerCase().endsWith('.jpg') && fs.existsSync(gridData.file_path),
        `F4 expected existing .jpg file_path, got: ${gridData.file_path}`
      );
      assert.ok(
        typeof gridData.latest_shot === 'string' && gridData.latest_shot.toLowerCase().endsWith('latest.jpg') && fs.existsSync(gridData.latest_shot),
        `F4 expected existing latest_shot, got: ${gridData.latest_shot}`
      );
      assert.ok(
        fs.statSync(gridData.latest_shot).size <= 150000,
        `F4 latest_shot size must be <= 150000B, got: ${fs.statSync(gridData.latest_shot).size}`
      );
      assert.ok(!gridText.includes('inline_image_base64'), 'F4 inline_image_base64 must be stripped from JSON text payload');
      const gridImgBlocks = (gridResp.result?.content || []).filter((c) => c.type === 'image');
      if (gridData.inline_image_bytes > 7500) {
        assert.strictEqual(gridData.inline_image_included, false, `F4 cu_screenshot(grid:true, >7500B) must set inline_image_included=false: ${JSON.stringify(gridData)}`);
        assert.strictEqual(gridImgBlocks.length, 0, 'F4 cu_screenshot(grid:true, >7500B) must NOT emit MCP image block');
      } else {
        assert.strictEqual(gridData.inline_image_included, true, `F4 cu_screenshot(grid:true, <=7500B) must inline JPEG: ${JSON.stringify(gridData)}`);
        assert.ok(gridImgBlocks.length === 1 && gridImgBlocks[0].mimeType === 'image/jpeg', 'F4 MCP image block must be image/jpeg');
      }

      // 13b: F1 — prepareToolArgs / toWorkerPayload validation for window_state focus & activate
      const prepFocus = prepareToolArgs('cu_run', {
        hwnd: '0x1234',
        action: 'window_state',
        state: 'focus'
      });
      const workerFocus = toWorkerPayload('cu_run', prepFocus);
      assert.strictEqual(workerFocus.action, 'window_state', `F1 expected action=window_state, got: ${JSON.stringify(workerFocus)}`);
      assert.strictEqual(workerFocus.state, 'focus', `F1 expected state=focus preserved, got: ${JSON.stringify(workerFocus)}`);

      const prepActivate = prepareToolArgs('cu_run', {
        hwnd: '0x1234',
        action: 'window_state',
        state: 'activate'
      });
      const workerActivate = toWorkerPayload('cu_run', prepActivate);
      assert.strictEqual(workerActivate.action, 'window_state', `F1 expected action=window_state for activate, got: ${JSON.stringify(workerActivate)}`);
      assert.ok(
        workerActivate.state === 'activate' || workerActivate.state === 'focus',
        `F1 expected state=activate|focus, got: ${JSON.stringify(workerActivate)}`
      );

      console.log(
        `[OK] F1-F4 Regression: cu_screenshot(grid:true) returned ${gridData.inline_image_bytes}B image/jpeg (<=150000B, inline=${gridData.inline_image_included}) in ${gridElapsedMs}ms (q=${gridData.compressed_quality ?? 'n/a'}, max_side=${gridData.compressed_resized_max_side ?? 'full'}), window_state focus/activate validation verified`
      );
    } finally {
      for (const p of f14CleanupPaths) {
        try {
          if (p && fs.existsSync(p)) fs.unlinkSync(p);
        } catch (_e) {}
      }
    }
  }

  // --- 14. LatestShot, Anti-Stale, 7.5KB Cut, changed_bbox & viewport_rect Regression ---
  {
    const s14CleanupPaths = [];
    try {
      // 14a: latest_shot present in cu_observe, cu_run, cu_screenshot
      const obsS14 = await mcp.callTool('cu_observe', { include_suite: false });
      assert.strictEqual(obsS14.ok, true);
      assert.ok(
        typeof obsS14.latest_shot === 'string' && obsS14.latest_shot.toLowerCase().endsWith('latest.jpg'),
        `S14 cu_observe must include latest_shot: ${JSON.stringify(obsS14)}`
      );

      const runS14 = await mcp.callTool('cu_run', {
        snapshot_after: false,
        steps: [{ action: 'sleep_ms', ms: 5 }]
      });
      assert.strictEqual(runS14.ok, true);
      assert.ok(
        typeof runS14.latest_shot === 'string' && runS14.latest_shot.toLowerCase().endsWith('latest.jpg'),
        `S14 cu_run must include latest_shot: ${JSON.stringify(runS14)}`
      );

      // 14b: Full-screen cu_screenshot (> 7500B) writes latest.jpg, returns inline_image_included=false and 0 MCP image blocks
      const { resp: fullResp, data: fullData } = await mcp.callToolRaw('cu_screenshot', {
        scope: 'virtual_desktop'
      });
      if (fullData.file_path) s14CleanupPaths.push(fullData.file_path);
      assert.strictEqual(fullData.ok, true);
      assert.ok(
        typeof fullData.latest_shot === 'string' && fullData.latest_shot.toLowerCase().endsWith('latest.jpg') && fs.existsSync(fullData.latest_shot),
        `S14 full-screen cu_screenshot must write latest.jpg: ${JSON.stringify(fullData)}`
      );
      const fullImgBlocks = (fullResp.result?.content || []).filter((c) => c.type === 'image');
      if (fullData.inline_image_bytes > 7500) {
        assert.strictEqual(fullData.inline_image_included, false, 'S14 full-screen (>7500B) must set inline_image_included=false');
        assert.strictEqual(fullImgBlocks.length, 0, 'S14 full-screen (>7500B) must emit 0 MCP image blocks');
      }

      // 14c: Micro-crop (100x80 <= 7500B) returns inline_image_included=true and 1 MCP image block (image/jpeg)
      const { resp: microResp, data: microData } = await mcp.callToolRaw('cu_screenshot', {
        scope: 'virtual_desktop',
        crop: { x: 0, y: 0, w: 100, h: 80 },
        grid: false
      });
      if (microData.file_path) s14CleanupPaths.push(microData.file_path);
      assert.strictEqual(microData.ok, true, `S14 micro-crop failed: ${JSON.stringify(microData)}`);
      assert.ok(
        typeof microData.inline_image_bytes === 'number' && microData.inline_image_bytes > 0 && microData.inline_image_bytes <= 7500,
        `S14 micro-crop (100x80) expected <= 7500B, got: ${microData.inline_image_bytes}`
      );
      assert.strictEqual(microData.inline_image_included, true, `S14 micro-crop (<=7500B) must set inline_image_included=true: ${JSON.stringify(microData)}`);
      const microImgBlocks = (microResp.result?.content || []).filter((c) => c.type === 'image');
      assert.strictEqual(microImgBlocks.length, 1, 'S14 micro-crop must emit exactly 1 MCP image block');
      assert.strictEqual(microImgBlocks[0].mimeType, 'image/jpeg', `S14 micro-crop mimeType must be image/jpeg, got: ${microImgBlocks[0].mimeType}`);
      assert.ok(typeof microImgBlocks[0].data === 'string' && microImgBlocks[0].data.length > 50, 'S14 micro-crop image block must contain base64 data');

      // 14d: SKILL.md <= 7168 B and mentions latest_shot, changed_bbox, viewport_rect
      const skillMdPath14 = path.resolve(__dirname, '..', '..', '..', 'skills', 'computer-use', 'SKILL.md');
      const skillMdBuf14 = fs.readFileSync(skillMdPath14);
      const skillMdText14 = skillMdBuf14.toString('utf8');
      assert.ok(
        skillMdBuf14.byteLength <= 7168,
        `S14 SKILL.md (${skillMdBuf14.byteLength}B) exceeds 7168B budget`
      );
      assert.ok(skillMdText14.includes('latest_shot'), 'S14 SKILL.md must document latest_shot');
      assert.ok(skillMdText14.includes('changed_bbox'), 'S14 SKILL.md must document changed_bbox');
      assert.ok(skillMdText14.includes('viewport_rect'), 'S14 SKILL.md must document viewport_rect');

      console.log(
        `[OK] Section 14 Regression: latest_shot in cu_observe/cu_run/cu_screenshot, full-screen cut (${fullData.inline_image_bytes}B, inline=${fullData.inline_image_included}, blocks=${fullImgBlocks.length}), micro-crop (${microData.inline_image_bytes}B, inline=true, blocks=1), SKILL.md (${skillMdBuf14.byteLength}B <= 7168B) verified`
      );
    } finally {
      for (const p of s14CleanupPaths) {
        try {
          if (p && fs.existsSync(p)) fs.unlinkSync(p);
        } catch (_e) {}
      }
    }
  }

  // --- 15. Micro-leva 2 Regression: snapshot_after:true on window_state, move_window, resize_window, launch_app ---
  {
    // 15a: Unit checks — prepareToolArgs & toWorkerPayload preserve snapshot_after:true on window_state/maximize/move_window/resize_window/launch_app
    const prepMaxSnap = prepareToolArgs('cu_run', {
      hwnd: '0x1234',
      action: 'maximize',
      snapshot_after: true
    });
    const workerMaxSnap = toWorkerPayload('cu_run', prepMaxSnap);
    assert.strictEqual(workerMaxSnap.action, 'window_state', `S15 maximize must map to window_state: ${JSON.stringify(workerMaxSnap)}`);
    assert.strictEqual(workerMaxSnap.state, 'maximize', `S15 maximize must set state=maximize: ${JSON.stringify(workerMaxSnap)}`);
    assert.strictEqual(workerMaxSnap.snapshot_after, true, `S15 maximize must preserve snapshot_after=true: ${JSON.stringify(workerMaxSnap)}`);

    for (const [label, rawArgs] of [
      ['window_state', { hwnd: '0x1234', action: 'window_state', state: 'restore', snapshot_after: true }],
      ['move_window', { hwnd: '0x1234', action: 'move_window', x: 100, y: 100, snapshot_after: true }],
      ['resize_window', { hwnd: '0x1234', action: 'resize_window', width: 900, height: 700, snapshot_after: true }],
      ['launch_app', { action: 'launch_app', command: 'notepad.exe', snapshot_after: true }]
    ]) {
      const prep = prepareToolArgs('cu_run', rawArgs);
      const wp = toWorkerPayload('cu_run', prep);
      assert.strictEqual(
        wp.snapshot_after,
        true,
        `S15 ${label} must preserve snapshot_after=true in toWorkerPayload: ${JSON.stringify(wp)}`
      );
    }

    // 15b: Unit check — buildRunToolContent preserves snapshot_after.viewport_rect & nodes
    const synthWinRes = {
      ok: true,
      action: 'window_state',
      state: 'maximize',
      hwnd: '0x1234',
      snapshot_after: {
        ok: true,
        hwnd: '0x1234',
        snapshot_id: 's99',
        viewport_rect: '8,120,1904,920',
        node_count: 1,
        nodes: ['@s99:btn_ok|Button|OK|10,10,60,24|invoke|']
      }
    };
    const builtContent = buildRunToolContent(synthWinRes);
    const builtParsed = JSON.parse(builtContent[0].text);
    assert.strictEqual(
      builtParsed.snapshot_after?.viewport_rect,
      '8,120,1904,920',
      `S15 buildRunToolContent must preserve snapshot_after.viewport_rect: ${builtContent[0].text}`
    );
    assert.ok(
      Array.isArray(builtParsed.snapshot_after?.nodes) && builtParsed.snapshot_after.nodes.length === 1,
      `S15 buildRunToolContent must preserve snapshot_after.nodes: ${builtContent[0].text}`
    );

    // 15c: Live silent MCP check — window_state (idempotent on existing non-iconic window) with snapshot_after:true
    const obsS15 = await mcp.callTool('cu_observe', { include_suite: false });
    const zLinesS15 = obsS15.windows_z_order || [];
    const safeLineS15 = zLinesS15.find((line) => typeof line === 'string' && !line.includes('MIN'));
    let liveSnapVerified = false;
    let liveSnapNodeCount = 0;
    let liveHasViewport = false;
    if (safeLineS15) {
      const safeWinS15 = parseCompactZWindow(safeLineS15);
      const isAlreadyMax = safeLineS15.includes('MAX');
      const idempotentState = isAlreadyMax ? 'maximize' : 'restore';
      const winSnapRes = await mcp.callTool('cu_run', {
        hwnd: safeWinS15.hwnd,
        action: 'window_state',
        state: idempotentState,
        snapshot_after: true,
        snapshot_after_options: { diff: false, only_interactive: true, compact: true }
      });
      assert.strictEqual(winSnapRes.ok, true, `S15 live window_state(${idempotentState}, snapshot_after:true) failed: ${JSON.stringify(winSnapRes)}`);
      assert.ok(
        winSnapRes.snapshot_after && winSnapRes.snapshot_after.ok === true,
        `S15 live window_state(${idempotentState}) must attach snapshot_after: ${JSON.stringify(winSnapRes)}`
      );
      assert.ok(
        winSnapRes.snapshot_after.window_bounds &&
          typeof winSnapRes.snapshot_after.window_bounds.w === 'number' &&
          winSnapRes.snapshot_after.window_bounds.w > 0 &&
          typeof winSnapRes.snapshot_after.window_bounds.h === 'number' &&
          winSnapRes.snapshot_after.window_bounds.h > 0,
        `S15 snapshot_after must include valid window_bounds: ${JSON.stringify(winSnapRes.snapshot_after)}`
      );
      assert.ok(
        Array.isArray(winSnapRes.snapshot_after.nodes),
        `S15 snapshot_after must include nodes array: ${JSON.stringify(winSnapRes.snapshot_after)}`
      );
      liveSnapVerified = true;
      liveSnapNodeCount = winSnapRes.snapshot_after.node_count || winSnapRes.snapshot_after.nodes.length;
      liveHasViewport = typeof winSnapRes.snapshot_after.viewport_rect === 'string' && winSnapRes.snapshot_after.viewport_rect.length > 0;
    }

    console.log(
      `[OK] Section 15 Regression: snapshot_after:true on window_state/maximize/move_window/resize_window/launch_app, viewport_rect preservation${liveSnapVerified ? `, live window_state snapshot_after (nodes=${liveSnapNodeCount}, viewport_rect=${liveHasViewport})` : ''} verified`
    );
  }

  // --- 16. Headless / Tray Daemon Auto-Detection & Crash Fast-Fail in launch_app (Silent, Zero-Window) ---
  {
    const tmpBase = path.join(os.tmpdir(), `cu_e2e_headless_${process.pid}_${Date.now()}`);
    const bgVbs = `${tmpBase}_bg.vbs`;
    const failVbs = `${tmpBase}_fail.vbs`;
    const guardVbs = `${tmpBase}_guard.vbs`;
    const cleanupPid = (pid) => {
      if (typeof pid === 'number' && pid > 0) {
        try {
          process.kill(pid);
        } catch {
          try {
            spawnSync('taskkill', ['/PID', String(pid), '/F'], { windowsHide: true });
          } catch {}
        }
      }
    };

    // 16a: Silent background daemon (wscript.exe WScript.Sleep 4000) -> ok:true, background_daemon, < 2600ms
    let bgPid = 0;
    try {
      fs.writeFileSync(bgVbs, 'WScript.Sleep 4000\r\n', 'utf8');
      const bgRes = await mcp.callTool('cu_run', {
        action: 'launch_app',
        command: 'wscript.exe',
        args: `"${bgVbs}"`,
        snapshot_after: false
      });
      bgPid = bgRes.pid || 0;
      assert.strictEqual(bgRes.ok, true, `S16a headless background launch must succeed: ${JSON.stringify(bgRes)}`);
      assert.strictEqual(bgRes.has_visible_window, false, `S16a must report has_visible_window=false: ${JSON.stringify(bgRes)}`);
      assert.strictEqual(bgRes.launch_mode, 'background_daemon', `S16a must report launch_mode=background_daemon: ${JSON.stringify(bgRes)}`);
      assert.ok(bgPid > 0, `S16a must report valid pid: ${JSON.stringify(bgRes)}`);
      assert.ok(bgRes.duration_ms < 2600, `S16a must finish well before 5000ms timeout (got ${bgRes.duration_ms}ms): ${JSON.stringify(bgRes)}`);
      console.log(`[OK] S16a Headless background daemon detected in ${bgRes.duration_ms}ms (pid=${bgPid}, mode=${bgRes.launch_mode})`);
    } finally {
      cleanupPid(bgPid);
      try { fs.unlinkSync(bgVbs); } catch {}
    }

    // 16b: Silent crash fast-fail (wscript.exe WScript.Quit 42) -> LAUNCH_APP_EXITED, exit_code=42, < 2000ms
    try {
      fs.writeFileSync(failVbs, 'WScript.Quit 42\r\n', 'utf8');
      const failRes = await mcp.callTool('cu_run', {
        action: 'launch_app',
        command: 'wscript.exe',
        args: `"${failVbs}"`,
        snapshot_after: false
      });
      assert.strictEqual(failRes.ok, false, `S16b crashed launch must fail: ${JSON.stringify(failRes)}`);
      assert.strictEqual(failRes.error_code, 'LAUNCH_APP_EXITED', `S16b must report LAUNCH_APP_EXITED: ${JSON.stringify(failRes)}`);
      assert.strictEqual(failRes.exit_code, 42, `S16b must report exit_code=42: ${JSON.stringify(failRes)}`);
      assert.ok(failRes.duration_ms < 2000, `S16b must fast-fail well before 5000ms (got ${failRes.duration_ms}ms): ${JSON.stringify(failRes)}`);
      console.log(`[OK] S16b Crash fast-fail detected in ${failRes.duration_ms}ms (exit_code=${failRes.exit_code})`);
    } finally {
      try { fs.unlinkSync(failVbs); } catch {}
    }

    // 16c: Guardrail check — title_contains disables headless early-exit (must return LAUNCH_APP_TIMEOUT)
    let guardPid = 0;
    try {
      fs.writeFileSync(guardVbs, 'WScript.Sleep 3000\r\n', 'utf8');
      const guardRes = await mcp.callTool('cu_run', {
        action: 'launch_app',
        command: 'wscript.exe',
        args: `"${guardVbs}"`,
        title_contains: '__CU_NONEXISTENT_TITLE__',
        wait_timeout_ms: 1400,
        snapshot_after: false
      });
      guardPid = guardRes.pid || 0;
      assert.strictEqual(guardRes.ok, false, `S16c title_contains guardrail must not false-positive: ${JSON.stringify(guardRes)}`);
      assert.strictEqual(guardRes.error_code, 'LAUNCH_APP_TIMEOUT', `S16c must report LAUNCH_APP_TIMEOUT: ${JSON.stringify(guardRes)}`);
      console.log(`[OK] S16c Guardrail title_contains preserved LAUNCH_APP_TIMEOUT (${guardRes.duration_ms}ms)`);
    } finally {
      cleanupPid(guardPid);
      try { fs.unlinkSync(guardVbs); } catch {}
    }

    // 16d: Wrapper -> Child daemon tree (e.g., AutoHotkeyUX -> AutoHotkey64, py -> pythonw)
    const parentVbs = `${tmpBase}_parent.vbs`;
    const childVbs = `${tmpBase}_child.vbs`;
    let parentPid = 0;
    try {
      fs.writeFileSync(childVbs, 'WScript.Sleep 4000\r\n', 'utf8');
      fs.writeFileSync(
        parentVbs,
        `CreateObject("WScript.Shell").Run "wscript.exe """ & "${childVbs.replace(/"/g, '""')}" & """", 0, True\r\n`,
        'utf8'
      );
      const wrapRes = await mcp.callTool('cu_run', {
        action: 'launch_app',
        command: 'wscript.exe',
        args: `"${parentVbs}"`,
        snapshot_after: false
      });
      parentPid = wrapRes.pid || 0;
      assert.strictEqual(wrapRes.ok, true, `S16d wrapper->child daemon must succeed: ${JSON.stringify(wrapRes)}`);
      assert.strictEqual(wrapRes.has_visible_window, false, `S16d must report has_visible_window=false: ${JSON.stringify(wrapRes)}`);
      assert.strictEqual(wrapRes.launch_mode, 'background_daemon', `S16d must report launch_mode=background_daemon: ${JSON.stringify(wrapRes)}`);
      assert.ok((wrapRes.child_count || 0) >= 1, `S16d must report child_count>=1: ${JSON.stringify(wrapRes)}`);
      assert.ok(wrapRes.duration_ms < 2800, `S16d must finish well before 5000ms (got ${wrapRes.duration_ms}ms): ${JSON.stringify(wrapRes)}`);
      console.log(`[OK] S16d Wrapper->child daemon detected in ${wrapRes.duration_ms}ms (pid=${parentPid}, child_count=${wrapRes.child_count})`);
    } finally {
      if (parentPid > 0) {
        try { spawnSync('taskkill', ['/PID', String(parentPid), '/T', '/F'], { windowsHide: true }); } catch {}
      }
      try { fs.unlinkSync(parentVbs); } catch {}
      try { fs.unlinkSync(childVbs); } catch {}
    }
  }

  // ==========================================================================
  // Section 17: v2.8.0 CUA-Inspired Enhancements (Doctor, CacheRequest, Anti-Stale, SyntheticPointer L1.5, GhostCursor)
  // ==========================================================================
  {
    console.log('=== [17] Testing v2.8.0 CUA-Inspired Enhancements ===');

    // 17a: Self-service doctor diagnostics inside cu_observe({ include_status: true })
    const docObs = await mcp.callTool('cu_observe', { include_status: true, include_suite: false });
    assert.strictEqual(docObs.ok, true, `S17a cu_observe(include_status) failed: ${JSON.stringify(docObs)}`);
    assert.ok(docObs.doctor && typeof docObs.doctor === 'object', `S17a must include doctor object: ${JSON.stringify(docObs)}`);
    assert.ok(docObs.doctor.health === 'ok' || docObs.doctor.health === 'warn', `S17a doctor.health invalid: ${docObs.doctor.health}`);
    assert.strictEqual(docObs.doctor.uia_cache_request, 'ok', `S17a uia_cache_request must be 'ok': ${JSON.stringify(docObs.doctor)}`);
    assert.strictEqual(docObs.doctor.synthetic_pointer, 'ok', `S17a synthetic_pointer must be 'ok': ${JSON.stringify(docObs.doctor)}`);
    assert.ok(docObs.doctor.stop_overlay === 'running' || docObs.doctor.stop_overlay === 'ready', `S17a stop_overlay must be running/ready: ${JSON.stringify(docObs.doctor)}`);
    assert.ok(docObs.doctor.uipi_elevated_windows === undefined || Array.isArray(docObs.doctor.uipi_elevated_windows), `S17a doctor.uipi_elevated_windows must be omitted or array: ${JSON.stringify(docObs.doctor)}`);
    assert.strictEqual(typeof docObs.doctor.stale_cache_binaries, 'number', `S17a doctor.stale_cache_binaries must be number: ${JSON.stringify(docObs.doctor)}`);
    assert.strictEqual(docObs.status && docObs.status.doctor, undefined, `S17a status.doctor must not duplicate top-level doctor: ${JSON.stringify(docObs.status)}`);
    assert.ok(!docObs.diagnostics || docObs.diagnostics.length === 0, `S17a diagnostics must be empty on per_monitor_v2: ${JSON.stringify(docObs.diagnostics)}`);
    console.log(`[OK] S17a Doctor diagnostics verified: health=${docObs.doctor.health}, uia_cache=${docObs.doctor.uia_cache_request}, synth_ptr=${docObs.doctor.synthetic_pointer}, overlay=${docObs.doctor.stop_overlay}, priv=${docObs.doctor.privilege_level}, uipi=${(docObs.doctor.uipi_elevated_windows || []).length}, stale=${docObs.doctor.stale_cache_binaries}`);

    // 17b: StopOverlay.exe --self-test with GhostCursorForm compiled in
    const ovPath17 = path.resolve(__dirname, '..', 'bin', 'prebuilt', 'StopOverlay.exe');
    const ovRes17 = spawnSync(ovPath17, ['--self-test'], { windowsHide: true, timeout: 10000, encoding: 'utf8' });
    assert.strictEqual(ovRes17.status, 0, `S17b StopOverlay.exe --self-test failed: status=${ovRes17.status}`);
    console.log('[OK] S17b StopOverlay.exe --self-test (with GhostCursorForm) exited 0');

    // 17d: Silent Panic Stop Inter-Call Persistence & Anti-Retry Latch regression
    {
      const workerExe17 = path.resolve(__dirname, '..', 'bin', 'prebuilt', 'ComputerUseWorker.exe');
      const dw17 = new WorkerDirectHarness(workerExe17, { COMPUTER_USE_OVERLAY: '0' });
      try {
        const stopRes = await dw17.call('cu_panic_stop', { source: 'OVERLAY_BUTTON_CLICK' });
        assert.strictEqual(stopRes.ok, true, `S17d cu_panic_stop failed: ${JSON.stringify(stopRes)}`);

        const blocked1 = await dw17.call('cu_run', { action: 'invoke', name: 'DummyTarget' });
        assert.strictEqual(blocked1.ok, false, `S17d first cu_run after stop must abort: ${JSON.stringify(blocked1)}`);
        assert.strictEqual(blocked1.error_code, 'PANIC_STOP_ABORTED', `S17d must return PANIC_STOP_ABORTED: ${JSON.stringify(blocked1)}`);
        assert.strictEqual(blocked1.stopped_by_user, true, `S17d must set stopped_by_user=true: ${JSON.stringify(blocked1)}`);
        assert.strictEqual(blocked1.panic_latched, true, `S17d must set panic_latched=true: ${JSON.stringify(blocked1)}`);

        const blocked2 = await dw17.call('cu_run', { action: 'close_window', hwnd: '0x1' });
        assert.strictEqual(blocked2.ok, false, `S17d second retry cu_run during cooldown must also abort: ${JSON.stringify(blocked2)}`);
        assert.strictEqual(blocked2.error_code, 'PANIC_STOP_ABORTED', `S17d retry must return PANIC_STOP_ABORTED: ${JSON.stringify(blocked2)}`);

        const resetRes = await dw17.call('cu_panic_reset', {});
        assert.strictEqual(resetRes.ok, true, `S17d cu_panic_reset failed: ${JSON.stringify(resetRes)}`);
        console.log('[OK] S17d Panic Stop inter-call persistence & anti-retry sliding latch verified');
      } finally {
        await dw17.close();
      }
    }

    // 17c: Live GUI test for capture_id + STALE_COORDINATES guard + resize + ignore_stale_bounds
    if (RUN_GUI) {
      let npHwnd = null;
      try {
        const launchNp = await mcp.callTool('cu_run', {
          action: 'launch_app',
          command: 'notepad.exe',
          reuse_existing: false,
          snapshot_after: false
        });
        assert.strictEqual(launchNp.ok, true, `S17c launch notepad failed: ${JSON.stringify(launchNp)}`);
        npHwnd = launchNp.hwnd;
        assert.ok(npHwnd, 'S17c launch notepad must return hwnd');

        const shot1 = await mcp.callTool('cu_screenshot', { hwnd: npHwnd, draw_grid: false });
        assert.strictEqual(shot1.ok, true, `S17c screenshot failed: ${JSON.stringify(shot1)}`);
        assert.ok(/^cap_\d+$/.test(shot1.capture_id || ''), `S17c screenshot must return capture_id: ${JSON.stringify(shot1)}`);

        const origW = shot1.window_bounds ? shot1.window_bounds.width : shot1.width;
        const newW = origW > 700 ? 520 : 820;
        const resz = await mcp.callTool('cu_run', {
          hwnd: npHwnd,
          action: 'resize_window',
          width: newW,
          height: 460,
          snapshot_after: false
        });
        assert.strictEqual(resz.ok, true, `S17c resize_window failed: ${JSON.stringify(resz)}`);

        const staleClick = await mcp.callTool('cu_run', {
          hwnd: npHwnd,
          action: 'click_at',
          x: 120,
          y: 120,
          snapshot_after: false
        });
        assert.strictEqual(staleClick.ok, false, `S17c click_at after resize must be blocked: ${JSON.stringify(staleClick)}`);
        assert.strictEqual(staleClick.error_code, 'STALE_COORDINATES', `S17c must return STALE_COORDINATES: ${JSON.stringify(staleClick)}`);

        const bypassClick = await mcp.callTool('cu_run', {
          hwnd: npHwnd,
          action: 'click_at',
          x: 120,
          y: 120,
          ignore_stale_bounds: true,
          snapshot_after: false
        });
        assert.strictEqual(bypassClick.ok, true, `S17c click_at with ignore_stale_bounds:true must succeed: ${JSON.stringify(bypassClick)}`);
        console.log(`[OK] S17c Anti-stale coordinates guard verified (${shot1.capture_id} -> resize -> STALE_COORDINATES -> bypass ok, method=${bypassClick.method_used})`);
      } finally {
        if (npHwnd) {
          await mcp.callTool('cu_run', { hwnd: npHwnd, action: 'close_window', snapshot_after: false }).catch(() => {});
        }
      }
    } else {
      console.log('[SKIP GUI] Skipping S17c live Notepad anti-stale & SyntheticPointer GUI test');
    }
  }

  mcp.close();
  console.log(
    RUN_GUI
      ? '=== ALL COMPUTER-USE v2.7.0 E2E TESTS PASSED ==='
      : '=== ALL COMPUTER-USE v2.7.0 SILENT E2E TESTS PASSED (pass --gui for desktop GUI suite) ==='
  );
}

runTests().catch((err) => {
  console.error('E2E Test Failed:', err);
  process.exit(1);
});
