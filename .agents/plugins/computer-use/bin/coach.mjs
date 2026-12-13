/**
 * Computer-Use v2.6.1 Self-Correction Coach & Pending-Dialog State Guard
 * Pure Node ESM, zero external dependencies.
 *
 * Responsibilities:
 *  1. Sliding-window history (max 12 cu_* calls) with canonical call signatures.
 *  2. Progressive 3-level loop-breaker (attempt 1: silent, attempt 2: coach_escalation,
 *     attempt >= 3: loop_detected + strong Decision Ladder tier-switch hint).
 *  3. Pending dialog / unsaved state memory per parent HWND: warns the LLM via
 *     `unresolved_pending_dialog` if it ignores a live modal dialog and targets the
 *     parent window instead, and clears automatically once resolved.
 *  4. Zero payload overhead on healthy turns (adds zero keys when ok && no anomaly).
 */

export const COACH_HISTORY_MAX = 12;

const READ_ONLY_TOOLS = new Set(['cu_observe', 'cu_inspect', 'cu_screenshot']);
const READ_ONLY_RUN_ACTIONS = new Set(['read_value', 'expect', 'wait_el', 'wait_for_window', 'sleep_ms', 'wait']);
const COORD_ACTIONS = new Set([
  'click_at',
  'double_click_at',
  'right_click_at',
  'drag_and_drop',
  'drag',
  'mouse_move',
  'mouse_down',
  'mouse_up',
  'mouse_wheel'
]);
const PHYSICAL_ACTIONS = new Set(['physical_click', 'physical_type']);
const DISMISS_KEYS = new Set(['esc', 'escape', 'enter', 'return', 'alt+f4']);
const TRANSIENT_POPUP_CLASSES = new Set([
  'microsoft.ui.content.popupwindowsitebridge',
  'xaml_windowedpopupclass'
]);
const MENU_ITEM_REF_RE = /^(?:@?s\d+:)?(?:mni|itm)_/i;

/** @type {Array<{ts:number, tool:string, hwnd:string, action:string, targetSig:string, key:string, ok:boolean, errorCode:string, noVisibleChange:boolean, methodHint:string}>} */
const history = [];

/** @type {Map<string, {dialogHwnd:string, dialogHwndKey:string, title:string, buttons:Array<any>, stillUnsaved:boolean, createdAt:number}>} */
const pendingByHwnd = new Map();

/**
 * Normalizes an HWND value into a lowercase hex string key ("0x..."), or "" if absent.
 */
function normalizeHwndKey(raw) {
  if (raw === null || raw === undefined) return '';
  if (typeof raw === 'number') {
    if (Number.isFinite(raw) && Number.isInteger(raw) && raw > 0) {
      return '0x' + raw.toString(16).toLowerCase();
    }
    return '';
  }
  const s = String(raw).trim();
  if (!s) return '';
  if (/^0x[0-9a-f]+$/i.test(s)) {
    return '0x' + s.slice(2).toLowerCase();
  }
  if (/^\d+$/.test(s)) {
    const n = Number(s);
    if (Number.isFinite(n) && n > 0) {
      return '0x' + n.toString(16).toLowerCase();
    }
  }
  return s.toLowerCase();
}

/**
 * Normalizes a ref/ref_id for signature equivalence:
 * strips session prefix `@s<N>:` on semantic refs (e.g. `@s1:btn_ok` -> `btn_ok`)
 * while preserving positional refs (`@s1:e5`) lowercased.
 */
function normalizeRefForSig(rawRef) {
  const s = String(rawRef || '').trim().toLowerCase();
  if (!s) return '';
  if (/^@?s\d+:(?!e\d+$)/i.test(s)) {
    return s.replace(/^@?s\d+:/i, '');
  }
  return s;
}

/**
 * Extracts a canonical target signature from a call or single step object.
 */
function extractTargetSigFromObject(obj) {
  if (!obj || typeof obj !== 'object') return '';

  const rawRef = obj.ref ?? obj.ref_id;
  if (typeof rawRef === 'string' && rawRef.trim()) {
    return `ref:${normalizeRefForSig(rawRef)}`;
  }

  const rawAid = obj.target_automation_id ?? obj.automation_id ?? obj.target_aid ?? obj.aid;
  if (typeof rawAid === 'string' && rawAid.trim()) {
    return `aid:${rawAid.trim().toLowerCase()}`;
  }

  const rawName = obj.target_name_contains ?? obj.name_contains ?? obj.target ?? obj.name;
  if (typeof rawName === 'string' && rawName.trim()) {
    return `name:${rawName.trim().toLowerCase()}`;
  }

  if (obj.x !== undefined && obj.x !== null && obj.y !== undefined && obj.y !== null) {
    const x1 = String(obj.x).trim().toLowerCase();
    const y1 = String(obj.y).trim().toLowerCase();
    if (obj.x2 !== undefined && obj.x2 !== null && obj.y2 !== undefined && obj.y2 !== null) {
      return `xy:${x1},${y1}->${String(obj.x2).trim().toLowerCase()},${String(obj.y2).trim().toLowerCase()}`;
    }
    return `xy:${x1},${y1}`;
  }

  if (Array.isArray(obj.from) && obj.from.length >= 2 && Array.isArray(obj.to) && obj.to.length >= 2) {
    return `xy:${String(obj.from[0]).toLowerCase()},${String(obj.from[1]).toLowerCase()}->${String(obj.to[0]).toLowerCase()},${String(obj.to[1]).toLowerCase()}`;
  }

  if (typeof obj.anchor === 'string' && obj.anchor.trim()) {
    return `anchor:${obj.anchor.trim().toLowerCase()}`;
  }

  const rawProg = obj.prog_id ?? obj.app;
  if (typeof rawProg === 'string' && rawProg.trim()) {
    return `prog:${rawProg.trim().toLowerCase()}`;
  }

  if (typeof obj.url === 'string' && obj.url.trim()) {
    return `url:${obj.url.trim().toLowerCase()}`;
  }

  if (typeof obj.shell_target === 'string' && obj.shell_target.trim()) {
    return `shell:${obj.shell_target.trim().toLowerCase()}`;
  }

  if (typeof obj.command === 'string' && obj.command.trim()) {
    return `cmd:${obj.command.trim().toLowerCase()}`;
  }

  if (typeof obj.title_contains === 'string' && obj.title_contains.trim()) {
    return `title:${obj.title_contains.trim().toLowerCase()}`;
  }

  if (typeof obj.class_name === 'string' && obj.class_name.trim()) {
    return `class:${obj.class_name.trim().toLowerCase()}`;
  }

  if (Array.isArray(obj.keys) && obj.keys.length > 0) {
    return `keys:${obj.keys.map((k) => String(k).trim().toLowerCase()).join(',')}`;
  }

  if (typeof obj.key === 'string' && obj.key.trim()) {
    return `keys:${obj.key.trim().toLowerCase()}`;
  }

  return '';
}

/**
 * Computes a deterministic, normalized call signature so equivalent retries match.
 * @param {string} toolName
 * @param {object} [args={}]
 * @returns {{ hwnd: string, action: string, targetSig: string, key: string }}
 */
export function computeCallSignature(toolName, args = {}) {
  const tool = String(toolName || '').trim().toLowerCase();
  const safeArgs = args && typeof args === 'object' ? args : {};

  let hwnd = normalizeHwndKey(safeArgs.hwnd);
  const steps = Array.isArray(safeArgs.steps)
    ? safeArgs.steps
    : Array.isArray(safeArgs.ops)
      ? safeArgs.ops
      : null;

  if (!hwnd && steps && steps.length > 0) {
    for (const st of steps) {
      if (st && typeof st === 'object' && st.hwnd) {
        hwnd = normalizeHwndKey(st.hwnd);
        if (hwnd) break;
      }
    }
  }

  let action = '';
  if (tool === 'cu_run') {
    if (typeof safeArgs.action === 'string' && safeArgs.action.trim()) {
      action = safeArgs.action.trim().toLowerCase();
    } else if (steps && steps.length === 1 && steps[0] && typeof steps[0] === 'object') {
      action = String(steps[0].action || steps[0].op || steps[0].type || 'batch').trim().toLowerCase();
    } else if (steps && steps.length > 1) {
      action =
        'batch:' +
        steps
          .slice(0, 4)
          .map((s) => (typeof s === 'string' ? 'invoke' : String(s?.action || s?.op || s?.type || 'step').toLowerCase()))
          .join('>');
    } else if (typeof safeArgs.ops === 'string' && safeArgs.ops.trim()) {
      const firstLine = safeArgs.ops.trim().split(/\r?\n/)[0].trim();
      action = 'ops:' + firstLine.slice(0, 40).toLowerCase();
    } else {
      action = 'run';
    }
  } else if (tool === 'cu_inspect') {
    action = String(safeArgs.mode || 'snapshot').trim().toLowerCase();
  } else if (tool === 'cu_script') {
    action = String(safeArgs.mode || 'com_discover').trim().toLowerCase();
  } else if (tool === 'cu_watch') {
    action = String(safeArgs.condition || safeArgs.until || 'changed').trim().toLowerCase();
  } else if (tool === 'cu_screenshot') {
    action = String(safeArgs.scope || 'screenshot').trim().toLowerCase();
  } else if (tool === 'cu_observe') {
    action = 'observe';
  } else {
    action = String(safeArgs.action || safeArgs.mode || tool || 'call').trim().toLowerCase();
  }

  let targetSig = extractTargetSigFromObject(safeArgs);
  if (!targetSig && steps && steps.length > 0) {
    if (steps.length === 1) {
      targetSig =
        typeof steps[0] === 'string'
          ? `ref:${normalizeRefForSig(steps[0])}`
          : extractTargetSigFromObject(steps[0]);
    } else {
      const stepSigs = steps
        .slice(0, 3)
        .map((st) =>
          typeof st === 'string' ? `ref:${normalizeRefForSig(st)}` : extractTargetSigFromObject(st)
        )
        .filter(Boolean);
      targetSig = stepSigs.join(';');
    }
  }

  const key = `${tool}|${hwnd}|${action}|${targetSig}`;
  return { hwnd, action, targetSig, key };
}

/**
 * Checks whether a call uses physical input (atomic_physical or physical_* action).
 */
function isPhysicalCall(args, sig) {
  const safeArgs = args && typeof args === 'object' ? args : {};
  if (safeArgs.atomic_physical === true || safeArgs.force_foreground_fallback === true) {
    return true;
  }
  if (PHYSICAL_ACTIONS.has(sig.action)) {
    return true;
  }
  const steps = Array.isArray(safeArgs.steps) ? safeArgs.steps : Array.isArray(safeArgs.ops) ? safeArgs.ops : null;
  if (steps && steps.length > 0) {
    return steps.some(
      (st) =>
        st &&
        typeof st === 'object' &&
        (st.atomic_physical === true ||
          st.force_foreground_fallback === true ||
          PHYSICAL_ACTIONS.has(String(st.action || st.op || '').toLowerCase()))
    );
  }
  return false;
}

/**
 * Checks whether a call is coordinate-driven rather than UIA-ref driven.
 */
function isCoordinateCall(args, sig) {
  const safeArgs = args && typeof args === 'object' ? args : {};
  if (COORD_ACTIONS.has(sig.action)) {
    return true;
  }
  const hasCoords =
    (safeArgs.x !== undefined && safeArgs.x !== null && safeArgs.y !== undefined && safeArgs.y !== null) ||
    (Array.isArray(safeArgs.from) && Array.isArray(safeArgs.to));
  const hasUiaSelector = Boolean(
    safeArgs.ref ||
      safeArgs.ref_id ||
      safeArgs.automation_id ||
      safeArgs.target_automation_id ||
      safeArgs.target_name_contains
  );
  if (hasCoords && !hasUiaSelector) {
    return true;
  }
  const steps = Array.isArray(safeArgs.steps) ? safeArgs.steps : Array.isArray(safeArgs.ops) ? safeArgs.ops : null;
  if (steps && steps.length === 1 && steps[0] && typeof steps[0] === 'object') {
    const stAction = String(steps[0].action || steps[0].op || '').toLowerCase();
    if (COORD_ACTIONS.has(stAction)) return true;
    const stCoords =
      (steps[0].x !== undefined && steps[0].y !== undefined) ||
      (Array.isArray(steps[0].from) && Array.isArray(steps[0].to));
    const stUia = Boolean(steps[0].ref || steps[0].ref_id || steps[0].automation_id || steps[0].target_name_contains);
    if (stCoords && !stUia) return true;
  }
  return false;
}

/**
 * Generates a concise, actionable strategy hint tailored to the failing call context.
 * @param {string} toolName
 * @param {object} args
 * @param {object} response
 * @param {number} attempt
 * @returns {string}
 */
export function buildStrategyHint(toolName, args = {}, response = {}, attempt = 2) {
  const tool = String(toolName || '').trim().toLowerCase();
  const safeArgs = args && typeof args === 'object' ? args : {};
  const safeResp = response && typeof response === 'object' ? response : {};
  const sig = computeCallSignature(tool, safeArgs);
  const errorCode = String(safeResp.error_code || '').trim().toUpperCase();

  let hint = '';

  if (tool === 'cu_script') {
    const mode = sig.action;
    if (mode === 'com_eval' || mode === 'office_live' || mode === 'adobe_jsx' || safeArgs.prog_id) {
      hint =
        'Call cu_script(mode:"recipe_help") for tested COM patterns or cu_script(mode:"com_inspect") to inspect real object members before retrying.';
    } else {
      hint =
        'Call cu_script(mode:"com_discover") or cu_script(mode:"recipe_help") to verify active COM servers and supported recipes.';
    }
  } else if (isCoordinateCall(safeArgs, sig)) {
    hint =
      'Capture cu_screenshot(crop) and a fresh cu_inspect(mode:"snapshot", diff:false) to verify real bounds, or switch to semantic anchors/percentages ("50%") or UIA refs.';
  } else if (tool === 'cu_run' && !isPhysicalCall(safeArgs, sig)) {
    if (
      errorCode === 'ELEMENT_NOT_FOUND' ||
      errorCode === 'REF_NOT_FOUND' ||
      errorCode === 'STALE_REF' ||
      errorCode === 'TARGET_NOT_FOUND'
    ) {
      hint =
        'Call cu_inspect(mode:"snapshot", diff:false) to refresh live refs and controls; if the control is non-UIA/canvas, escalate with atomic_physical: true.';
    } else {
      hint =
        'Escalate to atomic_physical: true (physical input fallback) or call cu_inspect(mode:"snapshot", diff:false) to verify the real UI state.';
    }
  } else if (tool === 'cu_run') {
    hint =
      'Verify active window/dialog state with cu_inspect(mode:"snapshot", diff:false) or cu_screenshot(crop), or switch to Level 0C cu_script(mode:"com_discover").';
  } else if (errorCode === 'WINDOW_NOT_FOUND') {
    hint = 'Call cu_observe() to list currently open HWNDs and titles before retrying.';
  } else {
    hint = 'Refresh live UI state with cu_observe() or cu_inspect(mode:"snapshot", diff:false) using broader filters.';
  }

  if (attempt >= 3) {
    return `Loop detected: stop repeating this call and switch Decision Ladder tier — ${hint}`;
  }
  return hint;
}

/**
 * Checks whether args explicitly target one of the buttons of a pending dialog.
 */
function isTargetingDialogButton(args, pendingEntry) {
  if (!args || typeof args !== 'object' || !pendingEntry) return false;
  const buttons = Array.isArray(pendingEntry.buttons) ? pendingEntry.buttons : [];
  if (buttons.length === 0) return false;

  const btnRefs = new Set();
  const btnNames = new Set();
  for (const b of buttons) {
    if (!b || typeof b !== 'object') continue;
    if (typeof b.ref_id === 'string' && b.ref_id.trim()) {
      btnRefs.add(b.ref_id.trim().toLowerCase());
      btnRefs.add(normalizeRefForSig(b.ref_id));
    }
    if (typeof b.ref === 'string' && b.ref.trim()) {
      btnRefs.add(b.ref.trim().toLowerCase());
      btnRefs.add(normalizeRefForSig(b.ref));
    }
    if (typeof b.name === 'string' && b.name.trim()) {
      btnNames.add(b.name.trim().toLowerCase());
    }
  }

  const checkObj = (o) => {
    if (!o || typeof o !== 'object') return false;
    for (const rk of ['ref', 'ref_id']) {
      if (typeof o[rk] === 'string' && o[rk].trim()) {
        const raw = o[rk].trim().toLowerCase();
        if (btnRefs.has(raw) || btnRefs.has(normalizeRefForSig(raw))) {
          return true;
        }
      }
    }
    for (const nk of ['target', 'target_name_contains', 'name', 'name_contains']) {
      if (typeof o[nk] === 'string' && o[nk].trim()) {
        const nm = o[nk].trim().toLowerCase();
        if (btnNames.has(nm)) return true;
        for (const bn of btnNames) {
          if (bn.includes(nm) || nm.includes(bn)) return true;
        }
      }
    }
    return false;
  };

  if (checkObj(args)) return true;
  const steps = Array.isArray(args.steps) ? args.steps : Array.isArray(args.ops) ? args.ops : null;
  if (steps) {
    for (const st of steps) {
      if (typeof st === 'string') {
        const raw = st.trim().toLowerCase();
        if (btnRefs.has(raw) || btnRefs.has(normalizeRefForSig(raw))) return true;
      } else if (checkObj(st)) {
        return true;
      }
    }
  }
  return false;
}

/**
 * Checks whether args represent a dialog-dismissing key press (Esc / Enter / Alt+F4).
 */
function isDialogDismissKey(args) {
  if (!args || typeof args !== 'object') return false;
  const checkKeys = (o) => {
    if (!o || typeof o !== 'object') return false;
    if (typeof o.key === 'string' && DISMISS_KEYS.has(o.key.trim().toLowerCase())) return true;
    if (Array.isArray(o.keys) && o.keys.length > 0) {
      return o.keys.some((k) => DISMISS_KEYS.has(String(k || '').trim().toLowerCase()));
    }
    return false;
  };
  if (checkKeys(args)) return true;
  const steps = Array.isArray(args.steps) ? args.steps : Array.isArray(args.ops) ? args.ops : null;
  if (steps && steps.length === 1 && checkKeys(steps[0])) return true;
  return false;
}

/**
 * Checks whether a blocking_dialog descriptor is a transient dropdown/flyout popup
 * without decision buttons (e.g. Win11 XAML Host popup menu).
 */
function isTransientMenuPopup(dlg) {
  if (!dlg || typeof dlg !== 'object') return false;
  const cls = typeof dlg.class_name === 'string' ? dlg.class_name.trim().toLowerCase() : '';
  if (!TRANSIENT_POPUP_CLASSES.has(cls)) return false;
  const buttons = compactDialogButtons(dlg.buttons);
  return buttons.length === 0;
}

/**
 * Checks whether args click/invoke a menu item or list item ref (`mni_` / `itm_`).
 */
function isTargetingMenuItemRef(args) {
  if (!args || typeof args !== 'object') return false;
  const checkRef = (val) => typeof val === 'string' && MENU_ITEM_REF_RE.test(val.trim());
  const checkObj = (o) => {
    if (!o || typeof o !== 'object') return false;
    return checkRef(o.ref) || checkRef(o.ref_id);
  };
  if (checkObj(args)) return true;
  const steps = Array.isArray(args.steps) ? args.steps : Array.isArray(args.ops) ? args.ops : null;
  if (steps) {
    for (const st of steps) {
      if (typeof st === 'string' && checkRef(st)) return true;
      if (checkObj(st)) return true;
    }
  }
  return false;
}

/**
 * Checks whether `response.spawned_windows` contains a newly opened window/dialog
 * distinct from both the previous pending dialog and the parent window.
 */
function hasSpawnedNewDialogOrWindow(response, prePendingHwndKey, callHwndKey) {
  if (!Array.isArray(response?.spawned_windows) || response.spawned_windows.length === 0) {
    return false;
  }
  for (const w of response.spawned_windows) {
    if (!w || typeof w !== 'object') continue;
    const wHwndKey = normalizeHwndKey(w.hwnd);
    if (!wHwndKey) continue;
    if (wHwndKey !== prePendingHwndKey && wHwndKey !== callHwndKey) {
      return true;
    }
  }
  return false;
}

/**
 * Checks if a call targets a parent window that currently has an unresolved pending dialog
 * without addressing that dialog.
 * @param {string} toolName
 * @param {object} [args={}]
 * @returns {object|null}
 */
export function inspectPreCallPendingState(toolName, args = {}) {
  if (pendingByHwnd.size === 0) return null;
  const tool = String(toolName || '').trim().toLowerCase();
  if (READ_ONLY_TOOLS.has(tool)) return null;

  const safeArgs = args && typeof args === 'object' ? args : {};
  const sig = computeCallSignature(tool, safeArgs);

  if (tool === 'cu_run' && (READ_ONLY_RUN_ACTIONS.has(sig.action) || sig.action === 'launch_app')) {
    return null;
  }

  const targetHwndKey = sig.hwnd;
  if (!targetHwndKey) return null;

  const entry = pendingByHwnd.get(targetHwndKey);
  if (!entry) return null;

  // If the call explicitly targets a dialog button or sends Esc/Enter on an in-window dialog, allow silently.
  if (isTargetingDialogButton(safeArgs, entry)) {
    return null;
  }
  if ((!entry.dialogHwndKey || entry.dialogHwndKey === targetHwndKey) && isDialogDismissKey(safeArgs)) {
    return null;
  }
  // If the tracked entry was a popup without decision buttons and the call clicks a menu/list item ref (mni_/itm_), allow silently.
  const hasButtons = Array.isArray(entry.buttons) && entry.buttons.length > 0;
  if (!hasButtons && isTargetingMenuItemRef(safeArgs)) {
    return null;
  }

  const out = {};
  if (entry.dialogHwnd) out.hwnd = entry.dialogHwnd;
  if (entry.title) out.title = entry.title;
  if (Array.isArray(entry.buttons) && entry.buttons.length > 0) out.buttons = entry.buttons;
  if (entry.stillUnsaved) out.still_unsaved = true;
  out.hint = entry.dialogHwnd
    ? `Pending dialog ${entry.dialogHwnd}${entry.title ? ` ("${entry.title}")` : ''} is blocking this window: resolve it first by invoking one of its buttons or dismissing it.`
    : 'A pending confirmation/save dialog is blocking this window: resolve it before continuing.';
  return out;
}

/**
 * Compacts dialog buttons array (strips empty/null properties, caps at 6 entries).
 */
function compactDialogButtons(rawButtons) {
  if (!Array.isArray(rawButtons) || rawButtons.length === 0) return [];
  const out = [];
  for (const b of rawButtons.slice(0, 6)) {
    if (!b || typeof b !== 'object') {
      if (typeof b === 'string' && b.trim()) out.push(b.trim());
      continue;
    }
    const clean = {};
    if (typeof b.name === 'string' && b.name.trim()) clean.name = b.name.trim();
    if (typeof b.ref_id === 'string' && b.ref_id.trim()) clean.ref_id = b.ref_id.trim();
    else if (typeof b.ref === 'string' && b.ref.trim()) clean.ref_id = b.ref.trim();
    if (typeof b.automation_id === 'string' && b.automation_id.trim()) clean.automation_id = b.automation_id.trim();
    if (Object.keys(clean).length > 0) out.push(clean);
  }
  return out;
}

/**
 * Extracts the post-action window title from `response.title_changed` (object or "before -> after" string).
 */
function extractTitleAfter(titleChanged) {
  if (!titleChanged) return '';
  if (typeof titleChanged === 'object' && typeof titleChanged.after === 'string') {
    return titleChanged.after.trim();
  }
  if (typeof titleChanged === 'string' && titleChanged.includes('->')) {
    const idx = titleChanged.lastIndexOf('->');
    return titleChanged.slice(idx + 2).trim();
  }
  return '';
}

/**
 * Records a completed tool outcome into the sliding window, updates pending dialog state,
 * and enriches `response` ONLY when an anomaly is present (zero overhead on healthy turns).
 *
 * @param {string} toolName
 * @param {object} args
 * @param {object} response
 * @returns {object}
 */
export function recordAndEnrichOutcome(toolName, args = {}, response = {}) {
  if (!response || typeof response !== 'object') {
    return response;
  }

  const tool = String(toolName || '').trim().toLowerCase();
  const safeArgs = args && typeof args === 'object' ? args : {};
  const sig = computeCallSignature(tool, safeArgs);

  // 1. Inspect pre-call pending dialog state BEFORE updating pendingByHwnd
  const prePending = inspectPreCallPendingState(tool, safeArgs);

  const callHwndKey = sig.hwnd || normalizeHwndKey(response.hwnd);
  const effectiveKey = `${tool}|${callHwndKey}|${sig.action}|${sig.targetSig}`;

  // 2. Update pendingByHwnd state machine
  const isNewOrOngoingPending =
    response.pending_dialog_action === true || response.still_unsaved === true;

  const dlg =
    (response.blocking_dialog && typeof response.blocking_dialog === 'object' && response.blocking_dialog) ||
    (Array.isArray(response.active_dialogs) && response.active_dialogs.length > 0 && response.active_dialogs[0]) ||
    null;
  const isTransientPopup = isTransientMenuPopup(dlg);
  const rawDialogHwnd = dlg && dlg.hwnd ? String(dlg.hwnd).trim() : '';
  const newDialogHwndKey = normalizeHwndKey(rawDialogHwnd);

  if (isNewOrOngoingPending && !isTransientPopup) {
    const parentHwndKey = normalizeHwndKey(
      safeArgs.hwnd || response.parent_hwnd || response.hwnd
    );
    if (parentHwndKey) {
      const dlgTitle = dlg && typeof dlg.title === 'string' ? dlg.title.trim() : '';
      const dlgButtons = compactDialogButtons(dlg?.buttons);
      const existing = pendingByHwnd.get(parentHwndKey);
      const isSameDialog =
        !newDialogHwndKey || !existing?.dialogHwndKey || newDialogHwndKey === existing.dialogHwndKey;

      pendingByHwnd.set(parentHwndKey, {
        dialogHwnd: rawDialogHwnd || (isSameDialog ? existing?.dialogHwnd : '') || '',
        dialogHwndKey: newDialogHwndKey || (isSameDialog ? existing?.dialogHwndKey : '') || '',
        title: dlgTitle || (isSameDialog ? existing?.title : '') || '',
        buttons: dlgButtons.length > 0 ? dlgButtons : (isSameDialog ? existing?.buttons || [] : []),
        stillUnsaved: response.still_unsaved === true || Boolean(isSameDialog && existing?.stillUnsaved),
        createdAt: Date.now()
      });
    }
  } else if (!isNewOrOngoingPending) {
    // Check resolution conditions
    // (a) Direct successful action on a tracked dialogHwnd
    if (response.ok === true && callHwndKey) {
      for (const [parentKey, entry] of Array.from(pendingByHwnd.entries())) {
        if (entry.dialogHwndKey && entry.dialogHwndKey === callHwndKey) {
          pendingByHwnd.delete(parentKey);
        }
      }
      // Or direct button invocation / dismiss key on the parent window itself (e.g. in-window XAML ContentDialog)
      const parentEntry = pendingByHwnd.get(callHwndKey);
      if (parentEntry && (isTargetingDialogButton(safeArgs, parentEntry) || isDialogDismissKey(safeArgs))) {
        pendingByHwnd.delete(callHwndKey);
      }
    }

    // (b) Window closed cleanly
    if (response.window_closed === true && response.window_still_open !== true && callHwndKey) {
      pendingByHwnd.delete(callHwndKey);
      for (const [parentKey, entry] of Array.from(pendingByHwnd.entries())) {
        if (entry.dialogHwndKey === callHwndKey) {
          pendingByHwnd.delete(parentKey);
        }
      }
    }

    // (c) Save completed (title_changed.after without leading/trailing '*')
    const titleAfter = extractTitleAfter(response.title_changed);
    if (titleAfter && !/^\*|\*$/.test(titleAfter) && callHwndKey) {
      pendingByHwnd.delete(callHwndKey);
    }
  }

  // Attach unresolved_pending_dialog ONLY if the call ignored an active pending dialog and did NOT transition to a new dialog
  if (prePending && callHwndKey && pendingByHwnd.has(callHwndKey)) {
    const prePendingHwndKey = normalizeHwndKey(prePending.hwnd);
    const transitionedToNewDialog =
      Boolean(newDialogHwndKey && !isTransientPopup && (!prePendingHwndKey || newDialogHwndKey !== prePendingHwndKey)) ||
      hasSpawnedNewDialogOrWindow(response, prePendingHwndKey, callHwndKey);
    if (!transitionedToNewDialog) {
      response.unresolved_pending_dialog = prePending;
    }
  }

  // 3. Sliding window history + 3-level progressive loop-breaker
  const isFailureOrNoOp = response.ok === false || response.no_visible_change === true;
  history.push({
    ts: Date.now(),
    tool,
    hwnd: callHwndKey,
    action: sig.action,
    targetSig: sig.targetSig,
    key: effectiveKey,
    ok: response.ok !== false,
    errorCode: typeof response.error_code === 'string' ? response.error_code : '',
    noVisibleChange: response.no_visible_change === true,
    methodHint: typeof response.method_used === 'string' ? response.method_used : ''
  });
  if (history.length > COACH_HISTORY_MAX) {
    history.splice(0, history.length - COACH_HISTORY_MAX);
  }

  if (isFailureOrNoOp) {
    let failStreak = 0;
    for (let i = history.length - 1; i >= 0; i--) {
      const rec = history[i];
      if (rec.key !== effectiveKey) continue;
      if (!rec.ok || rec.noVisibleChange) {
        failStreak++;
      } else {
        // A successful call with effect on this same signature breaks the failure streak
        break;
      }
    }

    if (failStreak === 2) {
      response.coach_escalation = {
        attempt: 2,
        strategy_hint: buildStrategyHint(tool, safeArgs, response, 2)
      };
    } else if (failStreak >= 3) {
      response.loop_detected = true;
      response.coach_escalation = {
        attempt: failStreak,
        strategy_hint: buildStrategyHint(tool, safeArgs, response, failStreak)
      };
    }
  }

  return response;
}

/**
 * Resets all stateful Coach tracking (sliding history and pending dialog map).
 */
export function resetCoachState() {
  history.length = 0;
  pendingByHwnd.clear();
}

/**
 * Returns a read-only snapshot of Coach internal state for diagnostics and unit tests.
 */
export function getCoachSnapshot() {
  return {
    history: history.map((h) => ({ ...h })),
    pendingByHwnd: Object.fromEntries(
      Array.from(pendingByHwnd.entries()).map(([k, v]) => [k, { ...v }])
    )
  };
}
