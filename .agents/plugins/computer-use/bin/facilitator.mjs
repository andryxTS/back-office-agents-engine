/**
 * Computer-Use Generalized Facilitator v4 (v2.7.0)
 * Pure, deterministic, zero-dependency ESM auto-repair gateway for Flash/LLM ingress & egress.
 * Pillar 1: Polymorphic Gateway (camelCase->snake_case, semantic container auto-flattening,
 *           type coercion, standard LLM training vocabulary, Levenshtein did_you_mean & mode guard).
 * Pillar 2: Universal Key Input Canonicalizer (SendKeys, space-padded chords, modifiers+key,
 *           universal key aliases, multi-key sequence preservation).
 */

export const DEFAULT_SHELL_TARGETS = [
  'desktop',
  'taskbar',
  'tray',
  'tray_overflow',
  'start_menu',
  'context_menu',
  'notification_center'
];

export const VALID_SCRIPT_MODES = [
  'com_discover',
  'office_live',
  'adobe_jsx',
  'deeplink',
  'recipe_help',
  'com_inspect',
  'com_eval'
];

export const VALID_INSPECT_MODES = ['snapshot', 'find', 'grid', 'ocr'];

const INSPECT_INTERACTIVE_MODE_ALIASES = new Set([
  'interactive',
  'interactive_only',
  'controls',
  'elements'
]);

const COORD_SPACE_SCREEN_VALUES = new Set(['screen', 'absolute', 'desktop', 'virtual_desktop', 'global']);
const COORD_SPACE_WINDOW_VALUES = new Set(['window', 'relative', 'client', 'window_relative', 'local']);

const ATOMIC_PHYSICAL_CLICK_ACTIONS = new Set([
  'click',
  'click_at',
  'double_click',
  'double_click_at',
  'right_click',
  'right_click_at',
  'middle_click',
  'middle_click_at',
  'mouse_wheel'
]);

export const SEMANTIC_ANCHORS = [
  'center',
  'top_left',
  'top_right',
  'bottom_left',
  'bottom_right',
  'top',
  'bottom',
  'left',
  'right'
];

const SEMANTIC_ANCHOR_ALIASES = {
  center: 'center',
  centre: 'center',
  middle: 'center',
  mid: 'center',
  top_left: 'top_left',
  topleft: 'top_left',
  'top-left': 'top_left',
  upper_left: 'top_left',
  top_right: 'top_right',
  topright: 'top_right',
  'top-right': 'top_right',
  upper_right: 'top_right',
  bottom_left: 'bottom_left',
  bottomleft: 'bottom_left',
  'bottom-left': 'bottom_left',
  lower_left: 'bottom_left',
  bottom_right: 'bottom_right',
  bottomright: 'bottom_right',
  'bottom-right': 'bottom_right',
  lower_right: 'bottom_right',
  top: 'top',
  top_center: 'top',
  'top-center': 'top',
  bottom: 'bottom',
  bottom_center: 'bottom',
  'bottom-center': 'bottom',
  left: 'left',
  left_center: 'left',
  'left-center': 'left',
  right: 'right',
  right_center: 'right',
  'right-center': 'right'
};

const MODIFIER_CANONICAL_MAP = {
  ctrl: 'Ctrl',
  control: 'Ctrl',
  ctl: 'Ctrl',
  alt: 'Alt',
  option: 'Alt',
  opt: 'Alt',
  menu: 'Alt',
  shift: 'Shift',
  win: 'Win',
  windows: 'Win',
  winkey: 'Win',
  meta: 'Win',
  cmd: 'Win',
  command: 'Win',
  super: 'Win'
};

const KEY_ALIAS_MAP = {
  enter: 'Enter',
  return: 'Enter',
  cr: 'Enter',
  esc: 'Esc',
  escape: 'Esc',
  del: 'Delete',
  delete: 'Delete',
  bksp: 'Backspace',
  back: 'Backspace',
  bs: 'Backspace',
  backspace: 'Backspace',
  space: 'Space',
  spacebar: 'Space',
  tab: 'Tab',
  pgup: 'PageUp',
  pageup: 'PageUp',
  page_up: 'PageUp',
  prior: 'PageUp',
  pgdn: 'PageDown',
  pagedown: 'PageDown',
  page_down: 'PageDown',
  next: 'PageDown',
  ins: 'Insert',
  insert: 'Insert',
  home: 'Home',
  end: 'End',
  up: 'Up',
  arrowup: 'Up',
  arrow_up: 'Up',
  down: 'Down',
  arrowdown: 'Down',
  arrow_down: 'Down',
  left: 'Left',
  arrowleft: 'Left',
  arrow_left: 'Left',
  right: 'Right',
  arrowright: 'Right',
  arrow_right: 'Right'
};

const LAUNCH_ACTIONS = new Set(['launch_app', 'launch', 'open', 'start', 'start_app']);

const REF_PREFIX_RE = /^@?[a-z]\d+:/i;
const BARE_SEMANTIC_REF_RE =
  /^(btn|edt|mni|itm|chk|rad|cmb|tab|lst|lnk|txt|img|doc|pan|win|grp|mnu|sli|spn|trv|dat|hdr|prg|tbl)_/i;

const PERCENT_STR_RE = /^[+-]?\d+(?:\.\d+)?\s*%$/;
const PX_NUM_RE = /^([+-]?\d+(?:\.\d+)?)\s*px$/i;
const PLAIN_NUM_RE = /^[+-]?\d+(?:\.\d+)?$/;
const DURATION_MS_RE = /^([+-]?\d+(?:\.\d+)?)\s*ms$/i;
const DURATION_SEC_RE = /^([+-]?\d+(?:\.\d+)?)\s*s(?:ec(?:onds?)?)?$/i;

export const FACILITATOR_ACTION_ALIASES = {
  key: 'physical_type',
  press_key: 'physical_type',
  send_key: 'physical_type',
  hotkey: 'physical_type',
  shortcut: 'physical_type',
  press: 'physical_type',
  key_combo: 'physical_type',
  send_keys: 'physical_type',
  move_resize: 'move_window',
  set_bounds: 'move_window',
  reposition: 'move_window',
  activate: 'window_state',
  bring_to_front: 'window_state',
  dblclick: 'double_click',
  dbl_click: 'double_click',
  doubleclick: 'double_click',
  rightclick: 'right_click',
  context_click: 'right_click',
  move_to: 'mouse_move',
  hover: 'mouse_move',
  mouse_hover: 'mouse_move',
  drag_to: 'drag_and_drop',
  wait_for_selector: 'wait_el',
  wait_for_element: 'wait_el',
  wait_element: 'wait_el',
  wait_for_timeout: 'sleep_ms',
  pause: 'sleep_ms',
  delay: 'sleep_ms'
};

const TYPEWRITE_ALIASES = new Set(['typewrite', 'write_text', 'keyboard_type']);

const COMPACT_OP_VERB_ALIASES = {
  open: 'launch_app',
  start: 'launch_app',
  launch: 'launch_app',
  start_app: 'launch_app',
  quit: 'close',
  exit: 'close',
  close_app: 'close',
  close_window: 'close',
  press: 'keys',
  hotkey: 'keys',
  shortcut: 'keys',
  key: 'keys',
  press_key: 'keys',
  send_key: 'keys',
  key_combo: 'keys',
  fill: 'set',
  write: 'set',
  set_value: 'set',
  input: 'set',
  enter_text: 'set',
  typewrite: 'type',
  write_text: 'type',
  keyboard_type: 'type',
  wait_ms: 'sleep',
  sleep_ms: 'sleep',
  wait_for_timeout: 'sleep',
  pause: 'sleep',
  delay: 'sleep',
  move: 'move_window',
  move_resize: 'move_window',
  set_bounds: 'move_window',
  reposition: 'move_window',
  resize: 'resize_window',
  dblclick: 'double_click',
  dbl_click: 'double_click',
  doubleclick: 'double_click',
  rightclick: 'right_click',
  context_click: 'right_click',
  hover: 'mouse_move',
  move_to: 'mouse_move',
  mouse_hover: 'mouse_move',
  drag_to: 'drag_and_drop',
  wait_for_selector: 'wait_el',
  wait_for_element: 'wait_el',
  wait_element: 'wait_el',
  select: 'invoke'
};

const SCRIPT_MODE_ALIASES = {
  com: 'com_eval',
  powershell: 'com_eval',
  ps: 'com_eval',
  discover: 'com_discover',
  help: 'recipe_help',
  recipe: 'recipe_help',
  recipes: 'recipe_help',
  office: 'office_live',
  jsx: 'adobe_jsx',
  adobe: 'adobe_jsx',
  extendscript: 'adobe_jsx',
  photoshop: 'adobe_jsx',
  illustrator: 'adobe_jsx'
};

const WINDOW_STATE_RESTORE_ALIASES = new Set(['normal', 'restored']);
const WINDOW_STATE_FOCUS_ALIASES = new Set(['focus', 'activate', 'bring_to_front', 'foreground']);
const LAUNCH_COMMAND_ALIASES = ['path', 'target', 'exe', 'program', 'binary', 'app'];
const PHYSICAL_KEY_ACTIONS = new Set([
  'physical_type',
  'hotkey',
  'key_combo',
  'press',
  'shortcut',
  'send_keys',
  'key',
  'press_key',
  'send_key'
]);

const UIA_CONTROL_TYPES_LOWER = new Set([
  'appbar',
  'button',
  'calendar',
  'checkbox',
  'combobox',
  'custom',
  'datagrid',
  'dataitem',
  'document',
  'edit',
  'group',
  'header',
  'headeritem',
  'hyperlink',
  'image',
  'list',
  'listitem',
  'menu',
  'menubar',
  'menuitem',
  'pane',
  'progressbar',
  'radiobutton',
  'scrollbar',
  'semanticzoom',
  'separator',
  'slider',
  'spinner',
  'splitbutton',
  'statusbar',
  'tab',
  'tabitem',
  'table',
  'text',
  'thumb',
  'titlebar',
  'toolbar',
  'tooltip',
  'tree',
  'treeitem',
  'window'
]);

const DURATION_FIELDS = new Set([
  'timeout_ms',
  'ms',
  'wait_ms',
  'interval_ms',
  'hold_ms',
  'delay_ms',
  'poll_ms',
  'settle_ms',
  'duration_ms',
  'sleep_ms',
  'key_interval_ms',
  'char_delay_ms'
]);

const STRICT_INT_FIELDS = new Set([
  'width',
  'height',
  'w',
  'h',
  'max_depth',
  'max_nodes',
  'max_bytes',
  'max_rows',
  'max_dim',
  'max_triggers',
  'monitor',
  'delta',
  'clicks',
  'repeat',
  'amount',
  'quality',
  'jpeg_quality',
  'slide_index',
  'panic_after_step'
]);

const COORD_FIELDS = new Set([
  'x',
  'y',
  'from_x',
  'from_y',
  'to_x',
  'to_y',
  'start_x',
  'start_y',
  'end_x',
  'end_y',
  'x2',
  'y2',
  'screen_x',
  'screen_y'
]);

const BOOLEAN_FIELDS = new Set([
  'atomic_physical',
  'allow_foreground_fallback',
  'allow_physical_fallback',
  'force_foreground_fallback',
  'use_physical_drag',
  'confirm_foreground_intrusion',
  'snapshot_after',
  'screenshot_after',
  'interactive_only',
  'only_interactive',
  'include_shell',
  'include_untitled',
  'include_suite',
  'include_status',
  'rebuild',
  'reuse_existing',
  'keep_popup_open',
  'wrap_history',
  'full_screen',
  'ocr',
  'diff',
  'force_full',
  'include_ocr',
  'include_words',
  'is_screen_coords',
  'screen_coords',
  'background',
  'wait_for_window',
  'compact',
  'grid',
  'draw_grid',
  'optional',
  'exclude_harness',
  'same_pid',
  'restore_parent_hwnd',
  'replace_all',
  'save',
  'attach_only',
  'exists',
  'enabled',
  'clear_first',
  'press_enter',
  'press_esc',
  'parse_tokens',
  'parse_special_keys',
  'confirm_critical_action'
]);

const SCALAR_STRING_FIELDS = new Set([
  'hwnd',
  'process',
  'title_contains',
  'class_name',
  'url',
  'command',
  'ref',
  'ref_id',
  'shell_target',
  'mode',
  'action',
  'op',
  'app',
  'name',
  'name_contains',
  'target_name_contains',
  'target_role',
  'target_automation_id',
  'automation_id',
  'aid',
  'target_aid',
  'control_type',
  'filter_text',
  'prog_id',
  'parent_ref',
  'state',
  'anchor',
  'from_anchor',
  'to_anchor',
  'button',
  'coord_mode',
  'coord_space',
  'direction',
  'condition',
  'session',
  'scope',
  'reason',
  'file_path'
]);

export const KNOWN_PARAMS_BY_TOOL = {
  cu_observe: [
    'include_shell',
    'include_untitled',
    'include_suite',
    'include_status',
    'rebuild',
    'exclude_harness',
    'session'
  ],
  cu_inspect: [
    'mode',
    'hwnd',
    'shell_target',
    'process',
    'title_contains',
    'class_name',
    'diff',
    'force_full',
    'max_bytes',
    'max_nodes',
    'max_depth',
    'filter_text',
    'filter_types',
    'region',
    'interactive_only',
    'compact',
    'parent_ref',
    'name_contains',
    'control_type',
    'automation_id',
    'target_role',
    'target_name_contains',
    'target_automation_id',
    'max_rows',
    'include_words',
    'include_ocr',
    'ocr',
    'coord_mode',
    'coord_space',
    'is_screen_coords',
    'timeout_ms',
    'session'
  ],
  cu_run: [
    'hwnd',
    'shell_target',
    'process',
    'title_contains',
    'class_name',
    'session',
    'action',
    'ref',
    'ref_id',
    'x',
    'y',
    'x2',
    'y2',
    'from_x',
    'from_y',
    'to_x',
    'to_y',
    'start_x',
    'start_y',
    'end_x',
    'end_y',
    'anchor',
    'from_anchor',
    'to_anchor',
    'points',
    'coord_mode',
    'coord_space',
    'is_screen_coords',
    'width',
    'height',
    'monitor',
    'button',
    'modifiers',
    'hold_ms',
    'clicks',
    'text',
    'value',
    'keys',
    'key',
    'key_interval_ms',
    'char_delay_ms',
    'clear_first',
    'press_enter',
    'press_esc',
    'parse_tokens',
    'parse_special_keys',
    'command',
    'args',
    'reuse_existing',
    'target_role',
    'target_name_contains',
    'target_automation_id',
    'automation_id',
    'name',
    'name_contains',
    'control_type',
    'contains',
    'exists',
    'value_contains',
    'enabled',
    'state',
    'timeout_ms',
    'ms',
    'sleep_ms',
    'delta',
    'direction',
    'amount',
    'repeat',
    'steps',
    'ops',
    'atomic_physical',
    'allow_foreground_fallback',
    'allow_physical_fallback',
    'force_foreground_fallback',
    'use_physical_drag',
    'snapshot_after',
    'snapshot_after_options',
    'screenshot_after',
    'keep_popup_open',
    'confirm_foreground_intrusion',
    'confirm_critical_action',
    'reason',
    'optional',
    'same_pid',
    'restore_parent_hwnd',
    'panic_after_step',
    'background',
    'wait_for_window',
    'return_compressed_if_needed',
    'max_inline_bytes',
    'jpeg_quality'
  ],
  cu_screenshot: [
    'hwnd',
    'shell_target',
    'process',
    'title_contains',
    'class_name',
    'grid',
    'draw_grid',
    'grid_labels',
    'crop',
    'coord_mode',
    'coord_space',
    'is_screen_coords',
    'max_dim',
    'scope',
    'monitor',
    'full_screen',
    'quality',
    'jpeg_quality',
    'max_inline_bytes',
    'return_compressed_if_needed',
    'session'
  ],
  cu_script: [
    'mode',
    'app',
    'op',
    'range',
    'cell',
    'sheet',
    'value',
    'values',
    'formula',
    'text',
    'find',
    'replace',
    'replace_all',
    'bookmark',
    'slide_index',
    'save',
    'code',
    'file_path',
    'wrap_history',
    'history_name',
    'export_jpg_path',
    'url',
    'phone',
    'username',
    'to',
    'subject',
    'body',
    'name',
    'prog_id',
    'filter',
    'attach_only',
    'script',
    'jsx',
    'extendscript',
    'timeout_ms',
    'session'
  ],
  cu_watch: [
    'hwnd',
    'title_contains',
    'shell_target',
    'process',
    'class_name',
    'ref',
    'ref_id',
    'automation_id',
    'target_automation_id',
    'name',
    'name_contains',
    'target_name_contains',
    'control_type',
    'target_role',
    'condition',
    'expected',
    'baseline',
    'timeout_ms',
    'interval_ms',
    'settle_ms',
    'duration_ms',
    'max_triggers',
    'then_ops',
    'then_batch',
    'snapshot_after',
    'session'
  ]
};

// ============================================================================
// Pillar 1.1: Universal camelCase -> snake_case (keys only, string values intact)
// ============================================================================
export function camelToSnake(key) {
  if (typeof key !== 'string' || !key) return key;
  if (!/[A-Z]/.test(key)) return key;
  return key
    .replace(/([A-Z]+)([A-Z][a-z])/g, '$1_$2')
    .replace(/([a-z0-9])([A-Z])/g, '$1_$2')
    .replace(/__+/g, '_')
    .toLowerCase();
}

export function normalizeKeysToSnakeCase(obj) {
  if (Array.isArray(obj)) {
    return obj.map((item) => normalizeKeysToSnakeCase(item));
  }
  if (!obj || typeof obj !== 'object') {
    return obj;
  }

  const out = {};
  const deferred = [];
  for (const [k, v] of Object.entries(obj)) {
    const snake = camelToSnake(k);
    const normVal = normalizeKeysToSnakeCase(v);
    if (snake === k) {
      out[k] = normVal;
    } else {
      deferred.push([snake, normVal]);
    }
  }
  for (const [snake, normVal] of deferred) {
    if (out[snake] === undefined) {
      out[snake] = normVal;
    }
  }
  return out;
}

// ============================================================================
// Pillar 1.5: Levenshtein Distance, did_you_mean & Unknown Parameter Detection
// ============================================================================
export function levenshteinDistance(a, b) {
  const s = String(a ?? '');
  const t = String(b ?? '');
  if (s === t) return 0;
  const m = s.length;
  const n = t.length;
  if (m === 0) return n;
  if (n === 0) return m;

  let prev = new Array(n + 1);
  let curr = new Array(n + 1);
  for (let j = 0; j <= n; j++) prev[j] = j;

  for (let i = 1; i <= m; i++) {
    curr[0] = i;
    const sc = s.charCodeAt(i - 1);
    for (let j = 1; j <= n; j++) {
      const cost = sc === t.charCodeAt(j - 1) ? 0 : 1;
      const del = prev[j] + 1;
      const ins = curr[j - 1] + 1;
      const sub = prev[j - 1] + cost;
      curr[j] = del < ins ? (del < sub ? del : sub) : ins < sub ? ins : sub;
    }
    const tmp = prev;
    prev = curr;
    curr = tmp;
  }
  return prev[n];
}

export function suggestClosestKey(unknownKey, validKeys, maxDistance = 2) {
  if (typeof unknownKey !== 'string' || !unknownKey.trim() || !Array.isArray(validKeys) || validKeys.length === 0) {
    return [];
  }
  const needle = unknownKey.trim().toLowerCase();
  const scored = [];
  for (const candidate of validKeys) {
    if (typeof candidate !== 'string' || !candidate) continue;
    const candLow = candidate.toLowerCase();
    const dist = levenshteinDistance(needle, candLow);
    if (dist <= maxDistance) {
      scored.push({ candidate, dist, lenDiff: Math.abs(needle.length - candLow.length) });
    }
  }
  scored.sort((x, y) => x.dist - y.dist || x.lenDiff - y.lenDiff || x.candidate.localeCompare(y.candidate));
  return scored.slice(0, 3).map((s) => s.candidate);
}

export function detectUnknownParams(toolName, args, knownKeys = null) {
  if (!args || typeof args !== 'object' || Array.isArray(args)) {
    return { unknown_params: [], suggestions: {}, did_you_mean: [] };
  }
  const validList = Array.isArray(knownKeys) && knownKeys.length > 0
    ? knownKeys
    : (KNOWN_PARAMS_BY_TOOL[toolName] || []);
  if (validList.length === 0) {
    return { unknown_params: [], suggestions: {}, did_you_mean: [] };
  }

  const validSet = new Set(validList);
  const unknownParams = [];
  const suggestions = {};
  const flatDidYouMean = [];

  for (const key of Object.keys(args)) {
    if (args[key] === undefined) continue;
    if (!validSet.has(key)) {
      unknownParams.push(key);
      const closest = suggestClosestKey(key, validList, 2);
      if (closest.length > 0) {
        suggestions[key] = closest;
        for (const c of closest) {
          if (!flatDidYouMean.includes(c)) {
            flatDidYouMean.push(c);
          }
        }
      }
    }
  }

  return {
    unknown_params: unknownParams,
    suggestions,
    did_you_mean: flatDidYouMean.slice(0, 5)
  };
}

// ============================================================================
// Pillar 1.2 & 1.3: Flexible Coordinates, Anchors, Rectangles & Type Coercion
// ============================================================================
export function normalizeSemanticAnchor(val) {
  if (typeof val !== 'string') return null;
  const low = val.trim().toLowerCase().replace(/\s+/g, '_');
  return SEMANTIC_ANCHOR_ALIASES[low] || null;
}

export function parseFlexibleCoordValue(val) {
  if (typeof val === 'number') {
    return Number.isFinite(val) ? Math.trunc(val) : null;
  }
  if (typeof val !== 'string') return null;
  const s = val.trim();
  if (!s) return null;
  if (PERCENT_STR_RE.test(s)) {
    return s.replace(/\s+/g, '');
  }
  const pxMatch = s.match(PX_NUM_RE);
  if (pxMatch) {
    const n = Number(pxMatch[1]);
    return Number.isFinite(n) ? Math.round(n) : null;
  }
  if (PLAIN_NUM_RE.test(s)) {
    const n = Number(s);
    return Number.isFinite(n) ? Math.round(n) : null;
  }
  return null;
}

export function parseFlexiblePoint(val) {
  if (val === null || val === undefined) return null;

  if (typeof val === 'string') {
    const s = val.trim();
    if (!s) return null;
    const anchor = normalizeSemanticAnchor(s);
    if (anchor) {
      return { anchor };
    }
    const commaIdx = s.indexOf(',');
    if (commaIdx > 0 && s.indexOf(',', commaIdx + 1) === -1) {
      const px = parseFlexibleCoordValue(s.slice(0, commaIdx));
      const py = parseFlexibleCoordValue(s.slice(commaIdx + 1));
      if (px !== null && py !== null) {
        return { x: px, y: py };
      }
    }
    return null;
  }

  if (Array.isArray(val) && val.length >= 2) {
    const px = parseFlexibleCoordValue(val[0]);
    const py = parseFlexibleCoordValue(val[1]);
    if (px !== null && py !== null) {
      return { x: px, y: py };
    }
    return null;
  }

  if (typeof val === 'object') {
    if (typeof val.anchor === 'string') {
      const anchor = normalizeSemanticAnchor(val.anchor);
      if (anchor) return { anchor };
    }
    const px = parseFlexibleCoordValue(val.x);
    const py = parseFlexibleCoordValue(val.y);
    if (px !== null && py !== null) {
      return { x: px, y: py };
    }
  }

  return null;
}

export function normalizeFlexibleRect(raw) {
  if (raw === null || raw === undefined) return null;

  if (Array.isArray(raw) && raw.length >= 4) {
    const x = parseFlexibleCoordValue(raw[0]);
    const y = parseFlexibleCoordValue(raw[1]);
    const w = parseFlexibleCoordValue(raw[2]);
    const h = parseFlexibleCoordValue(raw[3]);
    if (x !== null && y !== null && w !== null && h !== null) {
      return { x, y, w, h, width: w, height: h };
    }
    return null;
  }

  if (typeof raw === 'object' && !Array.isArray(raw)) {
    const hasLTRB =
      raw.left !== undefined &&
      raw.top !== undefined &&
      raw.right !== undefined &&
      raw.bottom !== undefined &&
      raw.w === undefined &&
      raw.width === undefined;

    if (hasLTRB) {
      const left = parseFlexibleCoordValue(raw.left);
      const top = parseFlexibleCoordValue(raw.top);
      const right = parseFlexibleCoordValue(raw.right);
      const bottom = parseFlexibleCoordValue(raw.bottom);
      if (
        typeof left === 'number' &&
        typeof top === 'number' &&
        typeof right === 'number' &&
        typeof bottom === 'number'
      ) {
        const w = right - left;
        const h = bottom - top;
        return { x: left, y: top, w, h, width: w, height: h };
      }
    }

    const x = parseFlexibleCoordValue(raw.x ?? raw.left);
    const y = parseFlexibleCoordValue(raw.y ?? raw.top);
    const w = parseFlexibleCoordValue(raw.w ?? raw.width);
    const h = parseFlexibleCoordValue(raw.h ?? raw.height);
    if (x !== null && y !== null && w !== null && h !== null) {
      return { x, y, w, h, width: w, height: h };
    }
  }

  return null;
}

function parseDurationMsValue(val) {
  if (typeof val === 'number') {
    return Number.isFinite(val) ? val : val;
  }
  if (typeof val !== 'string') return val;
  const s = val.trim();
  if (!s) return val;
  const msMatch = s.match(DURATION_MS_RE);
  if (msMatch) {
    const n = Number(msMatch[1]);
    if (Number.isFinite(n)) return Math.round(n);
  }
  const secMatch = s.match(DURATION_SEC_RE);
  if (secMatch) {
    const n = Number(secMatch[1]);
    if (Number.isFinite(n)) return Math.round(n * 1000);
  }
  if (PLAIN_NUM_RE.test(s)) {
    const n = Number(s);
    if (Number.isFinite(n)) return Math.round(n);
  }
  return val;
}

function parseStrictIntValue(val) {
  if (typeof val === 'number') {
    return Number.isFinite(val) ? val : val;
  }
  if (typeof val !== 'string') return val;
  const s = val.trim();
  if (!s) return val;
  const pxMatch = s.match(PX_NUM_RE);
  if (pxMatch) {
    const n = Number(pxMatch[1]);
    if (Number.isFinite(n)) return Math.round(n);
  }
  if (PLAIN_NUM_RE.test(s)) {
    const n = Number(s);
    if (Number.isFinite(n)) return Math.round(n);
  }
  return val;
}

function parseBooleanLooseValue(val) {
  if (typeof val === 'boolean') return val;
  if (val === 1) return true;
  if (val === 0) return false;
  if (typeof val === 'string') {
    const low = val.trim().toLowerCase();
    if (low === 'true' || low === '1' || low === 'yes') return true;
    if (low === 'false' || low === '0' || low === 'no') return false;
  }
  return val;
}

function promoteTargetObject(obj, nested, toolName) {
  if (!nested || typeof nested !== 'object' || Array.isArray(nested)) return;

  const setIfUndef = (k, v) => {
    if (v !== undefined && obj[k] === undefined) {
      obj[k] = v;
    }
  };

  for (const [k, v] of Object.entries(nested)) {
    if (v === undefined) continue;
    if (k === 'hwnd' || k === 'handle' || k === 'window_handle') {
      setIfUndef('hwnd', v);
    } else if (k === 'ref' || k === 'ref_id') {
      setIfUndef(k, v);
    } else if (k === 'role' || k === 'control_type') {
      setIfUndef('target_role', v);
      if (toolName === 'cu_inspect' || toolName === 'cu_watch') {
        setIfUndef('control_type', v);
      }
    } else if (k === 'name' || k === 'text' || k === 'title') {
      setIfUndef('target_name_contains', v);
    } else if (k === 'automation_id' || k === 'id' || k === 'aid' || k === 'target_aid') {
      setIfUndef('target_automation_id', v);
      if (toolName === 'cu_inspect' || toolName === 'cu_watch') {
        setIfUndef('automation_id', v);
      }
    } else if (k === 'x' || k === 'y') {
      setIfUndef(k, v);
    } else if (k === 'anchor') {
      const normA = normalizeSemanticAnchor(v);
      setIfUndef('anchor', normA || v);
    } else if (k === 'position') {
      const pt = parseFlexiblePoint(v);
      if (pt) {
        if (pt.anchor) {
          setIfUndef('anchor', pt.anchor);
        } else {
          setIfUndef('x', pt.x);
          setIfUndef('y', pt.y);
        }
      }
    } else if (k === 'shell_target') {
      setIfUndef('shell_target', v);
    } else if (k === 'process' || k === 'app' || k === 'process_name') {
      setIfUndef('process', v);
    } else {
      setIfUndef(k, v);
    }
  }
}

function promoteWindowObject(obj, winObj) {
  if (!winObj || typeof winObj !== 'object' || Array.isArray(winObj)) return;
  const setIfUndef = (k, v) => {
    if (v !== undefined && obj[k] === undefined) {
      obj[k] = v;
    }
  };
  for (const [k, v] of Object.entries(winObj)) {
    if (v === undefined) continue;
    if (k === 'hwnd' || k === 'handle' || k === 'window_handle') {
      setIfUndef('hwnd', v);
    } else if (k === 'title' || k === 'title_contains' || k === 'window_title') {
      setIfUndef('title_contains', v);
    } else if (k === 'process' || k === 'process_name' || k === 'app') {
      setIfUndef('process', v);
    } else if (k === 'class_name') {
      setIfUndef('class_name', v);
    } else {
      setIfUndef(k, v);
    }
  }
}

export function flattenSemanticContainers(obj, toolName = 'cu_run', opts = {}) {
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) {
    return obj;
  }

  const shellTargetEnum = opts.shellTargetEnum || DEFAULT_SHELL_TARGETS;

  // 1. `options` / `params` containers first so nested containers inside them also flatten
  for (const containerKey of ['options', 'params']) {
    if (obj[containerKey] && typeof obj[containerKey] === 'object' && !Array.isArray(obj[containerKey])) {
      for (const [k, v] of Object.entries(obj[containerKey])) {
        if (v !== undefined && obj[k] === undefined) {
          obj[k] = v;
        }
      }
      delete obj[containerKey];
    }
  }

  // 2. `window` container
  if (obj.window && typeof obj.window === 'object' && !Array.isArray(obj.window)) {
    promoteWindowObject(obj, obj.window);
    delete obj.window;
  }

  const rawAct = obj.action !== undefined ? obj.action : obj.op;
  const rawActLower = typeof rawAct === 'string' ? camelToSnake(rawAct.trim()).toLowerCase() : '';

  // 3. `selector` / `locator` containers (string or object)
  for (const selKey of ['selector', 'locator']) {
    if (obj[selKey] === undefined) continue;
    if (typeof obj[selKey] === 'string' && obj[selKey].trim()) {
      const classified = classifyStringTarget(obj[selKey], rawActLower || toolName, shellTargetEnum);
      if (classified) {
        if (classified.field === 'command' && !obj.command) obj.command = classified.value;
        else if (classified.field === 'shell_target' && obj.shell_target === undefined) obj.shell_target = classified.value;
        else if (classified.field === 'ref' && obj.ref === undefined && obj.ref_id === undefined) obj.ref = classified.value;
        else if (classified.field === 'target_name_contains' && obj.target_name_contains === undefined) {
          obj.target_name_contains = classified.value;
        }
      }
      delete obj[selKey];
    } else if (obj[selKey] && typeof obj[selKey] === 'object' && !Array.isArray(obj[selKey])) {
      promoteTargetObject(obj, obj[selKey], toolName);
      delete obj[selKey];
    }
  }

  // 4. `target` object container (leave string `target` intact for classifyStringTarget / deeplink)
  if (obj.target && typeof obj.target === 'object' && !Array.isArray(obj.target)) {
    promoteTargetObject(obj, obj.target, toolName);
    delete obj.target;
  }

  // 5. `rect` / `bounds` / `bbox` / `box` containers
  for (const rectKey of ['rect', 'bounds', 'bbox', 'box']) {
    if (obj[rectKey] === undefined) continue;
    const normRect = normalizeFlexibleRect(obj[rectKey]);
    if (normRect) {
      if (toolName === 'cu_screenshot') {
        if (obj.crop === undefined) obj.crop = normRect;
        delete obj[rectKey];
      } else if (toolName === 'cu_inspect') {
        if (obj.region === undefined) obj.region = normRect;
        delete obj[rectKey];
      } else if (toolName === 'cu_run') {
        if (obj.x === undefined) obj.x = normRect.x;
        if (obj.y === undefined) obj.y = normRect.y;
        if (obj.width === undefined) obj.width = normRect.width;
        if (obj.height === undefined) obj.height = normRect.height;
        delete obj[rectKey];
      }
    }
  }

  // Also normalize existing `crop` / `region` if provided as array or {left,top,right,bottom}
  if (toolName === 'cu_screenshot' && obj.crop !== undefined) {
    const nc = normalizeFlexibleRect(obj.crop);
    if (nc) obj.crop = nc;
  }
  if (toolName === 'cu_inspect' && obj.region !== undefined) {
    const nr = normalizeFlexibleRect(obj.region);
    if (nr) obj.region = nr;
  }

  // 6. `start` / `from` & `end` / `to` & `point` / `pos` / `coords` / `position` (cu_run / watch steps only!)
  if (toolName === 'cu_run' || toolName === 'cu_watch') {
    for (const startKey of ['from', 'start']) {
      if (obj[startKey] === undefined) continue;
      const fp = parseFlexiblePoint(obj[startKey]);
      if (fp) {
        if (fp.anchor) {
          if (obj.from_anchor === undefined) obj.from_anchor = fp.anchor;
          if (obj.anchor === undefined && obj.to === undefined && obj.end === undefined) {
            obj.anchor = fp.anchor;
          }
        } else {
          if (obj.x === undefined) obj.x = fp.x;
          if (obj.y === undefined) obj.y = fp.y;
          if (obj.from_x === undefined) obj.from_x = fp.x;
          if (obj.from_y === undefined) obj.from_y = fp.y;
        }
        delete obj[startKey];
      }
    }

    for (const endKey of ['to', 'end']) {
      if (obj[endKey] === undefined) continue;
      const tp = parseFlexiblePoint(obj[endKey]);
      if (tp) {
        if (tp.anchor) {
          if (obj.to_anchor === undefined) obj.to_anchor = tp.anchor;
        } else {
          if (obj.to_x === undefined) obj.to_x = tp.x;
          if (obj.to_y === undefined) obj.to_y = tp.y;
        }
        delete obj[endKey];
      }
    }

    for (const ptKey of ['point', 'pos', 'coords', 'position']) {
      if (obj[ptKey] === undefined) continue;
      const pt = parseFlexiblePoint(obj[ptKey]);
      if (pt) {
        if (pt.anchor) {
          if (obj.anchor === undefined) obj.anchor = pt.anchor;
        } else {
          if (obj.x === undefined) obj.x = pt.x;
          if (obj.y === undefined) obj.y = pt.y;
        }
        delete obj[ptKey];
      }
    }
  }

  // 7. Standard LLM training parameter aliases
  if (obj.timeout !== undefined) {
    if (obj.timeout_ms === undefined) obj.timeout_ms = obj.timeout;
    delete obj.timeout;
  }
  for (const hAlias of ['handle', 'window_handle']) {
    if (obj[hAlias] !== undefined) {
      if (obj.hwnd === undefined) obj.hwnd = obj[hAlias];
      delete obj[hAlias];
    }
  }
  if (obj.window_title !== undefined) {
    if (obj.title_contains === undefined) obj.title_contains = obj.window_title;
    delete obj.window_title;
  }
  if (obj.screen_coords !== undefined) {
    if (obj.is_screen_coords === undefined) obj.is_screen_coords = obj.screen_coords;
    delete obj.screen_coords;
  }
  promoteAidAliases(obj, { preferAutomationId: toolName === 'cu_inspect' || toolName === 'cu_watch' });

  return obj;
}

function promoteAidAliases(obj, { preferAutomationId = false } = {}) {
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return obj;
  for (const alias of ['aid', 'target_aid']) {
    if (obj[alias] !== undefined) {
      const raw = obj[alias];
      const val = typeof raw === 'string' ? raw.trim() : raw;
      if (val !== undefined && val !== null && val !== '') {
        if (preferAutomationId) {
          if (obj.automation_id === undefined) obj.automation_id = val;
        } else {
          if (obj.target_automation_id === undefined) obj.target_automation_id = val;
          if (obj.automation_id === undefined) obj.automation_id = val;
        }
      }
      delete obj[alias];
    }
  }
  return obj;
}

export function coerceFieldTypes(obj, toolName = 'cu_run') {
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) {
    return obj;
  }

  for (const key of Object.keys(obj)) {
    const val = obj[key];
    if (val === undefined || val === null) continue;

    // 1. Single-element array -> scalar string where string expected
    if (
      SCALAR_STRING_FIELDS.has(key) &&
      Array.isArray(val) &&
      val.length === 1 &&
      (typeof val[0] === 'string' || typeof val[0] === 'number')
    ) {
      obj[key] = String(val[0]);
      continue;
    }

    // 2. Duration fields
    if (DURATION_FIELDS.has(key)) {
      obj[key] = parseDurationMsValue(val);
      continue;
    }

    // 3. Coordinate fields (preserve percentage strings & semantic anchors!)
    if (COORD_FIELDS.has(key)) {
      if (typeof val === 'string') {
        const s = val.trim();
        if (PERCENT_STR_RE.test(s)) {
          obj[key] = s.replace(/\s+/g, '');
        } else {
          const anchor = normalizeSemanticAnchor(s);
          if (anchor) {
            obj[key] = anchor;
          } else {
            const parsed = parseFlexibleCoordValue(s);
            if (parsed !== null) obj[key] = parsed;
          }
        }
      }
      continue;
    }

    // 4. Strict integer fields
    if (STRICT_INT_FIELDS.has(key)) {
      obj[key] = parseStrictIntValue(val);
      continue;
    }

    // 4b. `steps`: coerce ONLY if string (numeric step count on drag/move); NEVER touch array of batch steps!
    if (key === 'steps' && typeof val === 'string') {
      obj[key] = parseStrictIntValue(val);
      continue;
    }

    // 5. Boolean flags
    if (BOOLEAN_FIELDS.has(key)) {
      obj[key] = parseBooleanLooseValue(val);
      continue;
    }

    // 6. Anchor normalization
    if (key === 'anchor' || key === 'from_anchor' || key === 'to_anchor') {
      if (typeof val === 'string') {
        const norm = normalizeSemanticAnchor(val);
        if (norm) obj[key] = norm;
      }
      continue;
    }

    // 7. Coerce coordinate values inside `points` array
    if (key === 'points' && Array.isArray(val)) {
      obj[key] = val.map((pt) => {
        if (Array.isArray(pt) && pt.length >= 2) {
          const parsed = parseFlexiblePoint(pt);
          return parsed && !parsed.anchor ? parsed : pt;
        }
        if (typeof pt === 'string') {
          const parsed = parseFlexiblePoint(pt);
          return parsed || pt;
        }
        if (pt && typeof pt === 'object') {
          const copy = { ...pt };
          if (copy.x !== undefined) {
            const px = parseFlexibleCoordValue(copy.x);
            if (px !== null) copy.x = px;
          }
          if (copy.y !== undefined) {
            const py = parseFlexibleCoordValue(copy.y);
            if (py !== null) copy.y = py;
          }
          return copy;
        }
        return pt;
      });
    }
  }

  return obj;
}

// ============================================================================
// Pillar 2: Universal Key Input Canonicalizer
// ============================================================================
function canonicalizeSingleKeyAtom(atom) {
  if (typeof atom !== 'string') return atom;
  const s = atom.trim();
  if (!s) return s;
  if (s === '+') return '+';

  let inner = s;
  if (inner.startsWith('{') && inner.endsWith('}') && inner.length > 2 && !/[{}]/.test(inner.slice(1, -1))) {
    inner = inner.slice(1, -1).trim();
    if (!inner) return s;
  }

  const low = inner.toLowerCase();
  if (MODIFIER_CANONICAL_MAP[low]) {
    return MODIFIER_CANONICAL_MAP[low];
  }
  if (KEY_ALIAS_MAP[low]) {
    return KEY_ALIAS_MAP[low];
  }
  if (/^f([1-9]|1\d|2[0-4])$/i.test(inner)) {
    return 'F' + inner.slice(1);
  }
  return inner;
}

export function canonicalizeKeyToken(tok) {
  if (typeof tok !== 'string') return tok;
  const s = tok.trim();
  if (!s) return tok;
  if (s === '+') return '+';

  // 1. SendKeys prefix notation (^ = Ctrl, % = Alt, + = Shift), e.g. "^s", "^+s", "%{F4}", "^+{F4}"
  const isSendKeysMod =
    s.startsWith('^') ||
    s.startsWith('%') ||
    (s.startsWith('+') && s.length > 1 && !/^\+\s*$/.test(s) && !/^\+\d/.test(s));
  if (isSendKeysMod) {
    const mods = [];
    let idx = 0;
    while (idx < s.length - 1) {
      const ch = s[idx];
      if (ch === '^') {
        if (!mods.includes('Ctrl')) mods.push('Ctrl');
        idx += 1;
      } else if (ch === '%') {
        if (!mods.includes('Alt')) mods.push('Alt');
        idx += 1;
      } else if (ch === '+') {
        if (!mods.includes('Shift')) mods.push('Shift');
        idx += 1;
      } else {
        break;
      }
    }
    const rest = s.slice(idx).trim();
    if (mods.length > 0 && rest.length > 0) {
      const canonRest = canonicalizeSingleKeyAtom(rest);
      if (canonRest) {
        return [...mods, canonRest].join('+');
      }
    }
  }

  // 2. Standalone brace token, e.g. "{ENTER}", "{TAB}", "{BS}", "{F4}"
  if (s.startsWith('{') && s.endsWith('}') && s.length > 2 && !/[{}]/.test(s.slice(1, -1))) {
    return canonicalizeSingleKeyAtom(s);
  }

  // 3. Chord string with '+' (with optional spaces around '+'), e.g. "Ctrl + Shift + S", "alt + f4", "Ctrl++"
  if (s.includes('+')) {
    let trailingPlus = false;
    let work = s;
    if (/\+\s*\+$/.test(work)) {
      trailingPlus = true;
      work = work.replace(/\+\s*\+$/, '');
    }
    const rawParts = work
      .split('+')
      .map((p) => p.trim())
      .filter(Boolean);
    if (trailingPlus) {
      rawParts.push('+');
    }
    if (rawParts.length >= 2) {
      return rawParts.map((part) => canonicalizeSingleKeyAtom(part)).join('+');
    }
  }

  // 4. Space-separated modifier chord without '+', e.g. "ctrl shift s" or "control a"
  if (/\s/.test(s)) {
    const spaceParts = s.split(/\s+/).filter(Boolean);
    if (spaceParts.length >= 2) {
      const collapsed = collapseModifierKeyArray(spaceParts);
      if (collapsed.length === 1) {
        return collapsed[0];
      }
    }
  }

  // 5. Single key atom alias normalization
  return canonicalizeSingleKeyAtom(s);
}

/**
 * Collapses a modifier-prefixed key array (e.g. ["ctrl", "shift", "s"]) into a single
 * chord string inside an array (e.g. ["Ctrl+Shift+s"]).
 * Does NOT collapse non-modifier sequences (["Enter", "Tab"]), pre-combined chords (["Ctrl+a", "Delete"]),
 * multi-key sequences with trailing keys (["Ctrl", "a", "Delete"]), or modifier-only arrays (["Ctrl", "Shift"]).
 */
export function collapseModifierKeyArray(keys) {
  if (!Array.isArray(keys) || keys.length < 2) {
    return keys;
  }

  const trimmed = [];
  for (const item of keys) {
    if (typeof item !== 'string') {
      return keys;
    }
    const t = item.trim();
    if (!t || (t.includes('+') && t !== '+')) {
      return keys;
    }
    trimmed.push(t);
  }

  const normalizedMods = [];
  for (let i = 0; i < trimmed.length - 1; i++) {
    const canon = MODIFIER_CANONICAL_MAP[trimmed[i].toLowerCase()];
    if (!canon) {
      return keys;
    }
    normalizedMods.push(canon);
  }

  const last = trimmed[trimmed.length - 1];
  if (MODIFIER_CANONICAL_MAP[last.toLowerCase()]) {
    return keys;
  }

  const canonLast = canonicalizeSingleKeyAtom(last);
  return [`${normalizedMods.join('+')}+${canonLast}`];
}

function normalizeModifierList(rawMods) {
  const arr = Array.isArray(rawMods)
    ? rawMods
    : (typeof rawMods === 'string' && rawMods.trim() ? rawMods.split(/[\s,+]+/).filter(Boolean) : []);
  const out = [];
  for (const m of arr) {
    if (typeof m !== 'string') continue;
    const canon = MODIFIER_CANONICAL_MAP[m.trim().toLowerCase()];
    if (canon && !out.includes(canon)) {
      out.push(canon);
    }
  }
  return out;
}

function prefixChordWithModifiers(token, mods) {
  if (!mods || mods.length === 0 || typeof token !== 'string' || !token) return token;
  const existing = token.includes('+') ? token.split('+') : [token];
  const baseKey = existing[existing.length - 1];
  const existingMods = existing.slice(0, -1);
  const mergedMods = [...mods];
  for (const em of existingMods) {
    if (!mergedMods.includes(em)) mergedMods.push(em);
  }
  return [...mergedMods, baseKey].join('+');
}

/**
 * Universal Key Input Canonicalizer.
 * Accepts string, string[], or an object containing keys/key/hotkey/shortcut/combo (+ optional modifiers),
 * and returns a canonical Array<string> of key tokens/chords.
 */
export function canonicalizeKeyInput(input) {
  if (input === null || input === undefined) {
    return [];
  }

  if (typeof input === 'string') {
    const trimmed = input.trim();
    return trimmed ? [canonicalizeKeyToken(trimmed)] : [];
  }

  if (Array.isArray(input)) {
    const rawItems = input
      .filter((k) => typeof k === 'string' && k.trim().length > 0)
      .map((k) => canonicalizeKeyToken(k));
    if (rawItems.length === 0) return [];
    return collapseModifierKeyArray(rawItems);
  }

  if (typeof input === 'object') {
    const rawVal =
      input.keys !== undefined
        ? input.keys
        : input.hotkey !== undefined
          ? input.hotkey
          : input.shortcut !== undefined
            ? input.shortcut
            : input.combo !== undefined
              ? input.combo
              : input.key;
    const base = canonicalizeKeyInput(rawVal);
    if (base.length === 0) return [];
    const mods = normalizeModifierList(input.modifiers);
    if (mods.length > 0) {
      return base.map((tok) => prefixChordWithModifiers(tok, mods));
    }
    return base;
  }

  return [];
}

export function applyKeyInputCanonicalization(step, { isKeyAction = false } = {}) {
  if (!step || typeof step !== 'object' || Array.isArray(step)) return step;

  const hasExplicitKeyField =
    step.keys !== undefined ||
    step.hotkey !== undefined ||
    step.shortcut !== undefined ||
    step.combo !== undefined ||
    (isKeyAction && step.key !== undefined);

  if (!hasExplicitKeyField) {
    return step;
  }

  const rawAct = typeof step.action === 'string' ? step.action.trim().toLowerCase() : '';
  const consumeModifiers = isKeyAction || PHYSICAL_KEY_ACTIONS.has(rawAct) || step.hotkey !== undefined || step.shortcut !== undefined || step.combo !== undefined;

  const canonical = canonicalizeKeyInput({
    keys: step.keys,
    key: isKeyAction || step.keys === undefined ? step.key : undefined,
    hotkey: step.hotkey,
    shortcut: step.shortcut,
    combo: step.combo,
    modifiers: consumeModifiers ? step.modifiers : undefined
  });

  if (canonical.length > 0) {
    step.keys = canonical;
  }

  delete step.hotkey;
  delete step.shortcut;
  delete step.combo;
  if (isKeyAction || step.keys !== undefined) {
    delete step.key;
  }
  if (consumeModifiers && canonical.length > 0) {
    delete step.modifiers;
  }

  return step;
}

/**
 * Formats an array of CLI arguments for `launch_app` into a properly quoted CLI string,
 * preventing PowerShell/C# `System.Collections.ArrayList` serialization bugs.
 */
export function formatLaunchArgs(args) {
  if (!Array.isArray(args)) {
    return args;
  }
  const parts = [];
  for (const item of args) {
    if (item === null || item === undefined) {
      continue;
    }
    const s = String(item);
    if (s.length === 0) {
      parts.push('""');
      continue;
    }
    if (s.length >= 2 && s.startsWith('"') && s.endsWith('"')) {
      parts.push(s);
      continue;
    }
    if (/[\s"]/.test(s)) {
      const escaped = s.replace(/(\\*)"/g, '$1$1\\"').replace(/(\\+)$/, '$1$1');
      parts.push(`"${escaped}"`);
    } else {
      parts.push(s);
    }
  }
  return parts.join(' ');
}

/**
 * Classifies a string `target` field based on action and token pattern so it never
 * falls back blindly to `shell_target`.
 */
export function classifyStringTarget(target, action, shellTargetEnum = DEFAULT_SHELL_TARGETS) {
  if (typeof target !== 'string') {
    return null;
  }
  const trimmed = target.trim();
  if (!trimmed) {
    return null;
  }

  const actLow = typeof action === 'string' ? camelToSnake(action.trim()).toLowerCase() : '';
  if (LAUNCH_ACTIONS.has(actLow)) {
    return { field: 'command', value: trimmed };
  }

  const shellSet = new Set(
    (Array.isArray(shellTargetEnum) && shellTargetEnum.length > 0 ? shellTargetEnum : DEFAULT_SHELL_TARGETS).map(
      (s) => String(s).trim().toLowerCase()
    )
  );
  const low = trimmed.toLowerCase();
  if (shellSet.has(low)) {
    return { field: 'shell_target', value: low };
  }

  if (REF_PREFIX_RE.test(trimmed) || BARE_SEMANTIC_REF_RE.test(trimmed)) {
    return { field: 'ref', value: trimmed };
  }

  return { field: 'target_name_contains', value: trimmed };
}

/**
 * Normalizes command verbs in the compact DSL `ops` string (including camelCase LLM verbs).
 */
export function normalizeCompactOpVerb(verb) {
  if (typeof verb !== 'string') {
    return '';
  }
  const snake = camelToSnake(verb.trim()).toLowerCase();
  return COMPACT_OP_VERB_ALIASES[snake] || snake;
}

function hasBasicElementSelectors(obj) {
  if (!obj || typeof obj !== 'object') return false;
  return Boolean(
    (typeof obj.ref === 'string' && obj.ref.trim()) ||
      (typeof obj.ref_id === 'string' && obj.ref_id.trim()) ||
      (typeof obj.automation_id === 'string' && obj.automation_id.trim()) ||
      (typeof obj.target_automation_id === 'string' && obj.target_automation_id.trim()) ||
      (typeof obj.name === 'string' && obj.name.trim()) ||
      (typeof obj.control_type === 'string' && obj.control_type.trim()) ||
      (typeof obj.contains === 'string' && obj.contains.trim()) ||
      (typeof obj.target_role === 'string' && obj.target_role.trim()) ||
      (typeof obj.target_name_contains === 'string' && obj.target_name_contains.trim())
  );
}

function hasCoordOrAnchor(obj) {
  if (!obj || typeof obj !== 'object') return false;
  return Boolean(
    (obj.x !== undefined && obj.y !== undefined) ||
      (typeof obj.anchor === 'string' && obj.anchor.trim())
  );
}

function normalizeCoordSpaceField(obj) {
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return obj;
  if (obj.coord_space !== undefined) {
    if (typeof obj.coord_space === 'string' && obj.coord_space.trim()) {
      const cs = camelToSnake(obj.coord_space.trim()).toLowerCase();
      if (COORD_SPACE_SCREEN_VALUES.has(cs)) {
        if (obj.coord_mode === undefined) obj.coord_mode = 'screen';
        if (obj.is_screen_coords === undefined) obj.is_screen_coords = true;
      } else if (COORD_SPACE_WINDOW_VALUES.has(cs)) {
        if (obj.coord_mode === undefined) obj.coord_mode = 'window';
        if (obj.is_screen_coords === undefined) obj.is_screen_coords = false;
      } else if (obj.coord_mode === undefined) {
        obj.coord_mode = cs;
      }
    }
    delete obj.coord_space;
  }
  return obj;
}

/**
 * Auto-repairs a single `cu_run` step object (or top-level `cu_run` args object) in place.
 * Pure & deterministic: handles action aliases (including LLM training vocabulary),
 * window_state aliases, universal key canonicalization, `launch_app` command/args normalization,
 * `coord_space` normalization, `scroll(direction, amount)`, per-step `atomic_physical` clicks,
 * and smart string `target` routing.
 */
export function facilitateRunStep(step, opts = {}) {
  if (!step || typeof step !== 'object' || Array.isArray(step)) {
    return step;
  }

  normalizeCoordSpaceField(step);
  promoteAidAliases(step, { preferAutomationId: false });

  // 0. Promote `step.type` -> `step.action` when `action`/`op` are absent (v2.5.2),
  //    excluding pure UIA ControlType names (e.g. "Button", "Edit", "MenuItem").
  if (
    step.action === undefined &&
    step.op === undefined &&
    typeof step.type === 'string' &&
    step.type.trim() !== ''
  ) {
    const trimmedType = step.type.trim();
    if (!UIA_CONTROL_TYPES_LOWER.has(trimmedType.toLowerCase())) {
      step.action = trimmedType;
      delete step.type;
    }
  }

  const shellTargetEnum = opts.shellTargetEnum || DEFAULT_SHELL_TARGETS;
  const rawAct = step.action !== undefined ? step.action : step.op;
  const rawActLower = typeof rawAct === 'string' ? camelToSnake(rawAct.trim()).toLowerCase() : '';

  // 1. Smart string `target` classification (replaces blind fallback to shell_target)
  if (typeof step.target === 'string' && step.target.trim()) {
    const classified = classifyStringTarget(step.target, rawActLower, shellTargetEnum);
    if (classified) {
      if (classified.field === 'command') {
        if (step.command === undefined || (typeof step.command === 'string' && !step.command.trim())) {
          step.command = classified.value;
        }
      } else if (classified.field === 'shell_target') {
        if (step.shell_target === undefined) {
          step.shell_target = classified.value;
        }
      } else if (classified.field === 'ref') {
        if (step.ref === undefined && step.ref_id === undefined) {
          step.ref = classified.value;
        }
      } else if (classified.field === 'target_name_contains') {
        if (step.target_name_contains === undefined) {
          step.target_name_contains = classified.value;
        }
      }
      delete step.target;
    }
  }

  // 2. Action aliases (v2.4.0 + v2.5.0 LLM training vocabulary)
  let effectiveAct = rawActLower;
  if (TYPEWRITE_ALIASES.has(rawActLower)) {
    effectiveAct = step.atomic_physical === true || !hasBasicElementSelectors(step) ? 'physical_type' : 'type_text';
    step.action = effectiveAct;
    delete step.op;
  } else if (FACILITATOR_ACTION_ALIASES[rawActLower]) {
    effectiveAct = FACILITATOR_ACTION_ALIASES[rawActLower];
    if (effectiveAct === 'double_click' && hasCoordOrAnchor(step) && !hasBasicElementSelectors(step)) {
      effectiveAct = 'double_click_at';
    } else if (effectiveAct === 'right_click' && hasCoordOrAnchor(step) && !hasBasicElementSelectors(step)) {
      effectiveAct = 'right_click_at';
    }
    step.action = effectiveAct;
    delete step.op;
    if ((rawActLower === 'activate' || rawActLower === 'bring_to_front') && step.state === undefined) {
      step.state = 'focus';
    }
    if (effectiveAct === 'sleep_ms' && step.ms === undefined && step.timeout_ms !== undefined) {
      step.ms = step.timeout_ms;
      delete step.timeout_ms;
    }
  } else if (rawActLower === 'focus' && !hasBasicElementSelectors(step)) {
    effectiveAct = 'window_state';
    step.action = 'window_state';
    delete step.op;
    if (step.state === undefined) {
      step.state = 'focus';
    }
  } else if (LAUNCH_ACTIONS.has(rawActLower)) {
    effectiveAct = 'launch_app';
  } else if (typeof rawAct === 'string' && rawAct.trim() && rawActLower !== rawAct.trim().toLowerCase()) {
    // Normalize camelCase action even if canonical after snake_case (e.g. doubleClick -> double_click)
    step.action = rawActLower;
    delete step.op;
  }

  // 3. `window_state` state aliases
  if (effectiveAct === 'window_state' && typeof step.state === 'string') {
    const stLow = step.state.trim().toLowerCase();
    if (WINDOW_STATE_FOCUS_ALIASES.has(stLow)) {
      step.state = 'focus';
    } else if (WINDOW_STATE_RESTORE_ALIASES.has(stLow)) {
      step.state = 'restore';
    }
  }

  // 4. `launch_app` command aliases & args array formatting
  if (effectiveAct === 'launch_app') {
    for (const alias of LAUNCH_COMMAND_ALIASES) {
      if (step[alias] !== undefined) {
        if (
          (step.command === undefined || (typeof step.command === 'string' && !step.command.trim())) &&
          typeof step[alias] === 'string' &&
          step[alias].trim()
        ) {
          step.command = step[alias].trim();
        }
        delete step[alias];
      }
    }
    if (Array.isArray(step.args)) {
      step.args = formatLaunchArgs(step.args);
    }
  }

  // 5. Key canonicalization (Pillar 2): physical_type / hotkey / press / shortcut / combo / modifiers+key
  const isKeyAct = PHYSICAL_KEY_ACTIONS.has(effectiveAct) || PHYSICAL_KEY_ACTIONS.has(rawActLower);
  if (isKeyAct || step.hotkey !== undefined || step.shortcut !== undefined || step.combo !== undefined) {
    applyKeyInputCanonicalization(step, { isKeyAction: true });
  } else if ((effectiveAct === 'key_down' || effectiveAct === 'key_up') && typeof step.key === 'string' && step.key.trim()) {
    step.key = canonicalizeSingleKeyAtom(step.key);
  }

  // 5b. `set_value` text -> value normalization (v2.5.2)
  if (
    (effectiveAct === 'set_value' ||
      rawActLower === 'fill' ||
      rawActLower === 'write' ||
      rawActLower === 'input' ||
      rawActLower === 'enter_text') &&
    step.value === undefined &&
    step.text !== undefined
  ) {
    step.value = step.text;
  }

  // 6. Scroll normalization (v2.5.1): preserve lowercase direction & copy amount -> repeat
  if (effectiveAct === 'scroll' || effectiveAct === 'scroll_to' || effectiveAct === 'mouse_wheel') {
    if (typeof step.direction === 'string' && step.direction.trim()) {
      step.direction = step.direction.trim().toLowerCase();
    }
    if (step.amount !== undefined) {
      step.amount = parseStrictIntValue(step.amount);
      if (step.repeat === undefined) {
        step.repeat = step.amount;
      }
    }
  }

  // 7. Per-step `atomic_physical: true` on click/wheel actions (v2.5.1): force physical foreground fallback
  //    NEVER apply to `invoke` so UIA background invoke remains untouched for backward compatibility.
  if (
    step.atomic_physical === true &&
    ATOMIC_PHYSICAL_CLICK_ACTIONS.has(effectiveAct) &&
    step.force_foreground_fallback === undefined
  ) {
    step.force_foreground_fallback = true;
  }

  return step;
}

/**
 * Auto-repairs top-level `cu_run` args, including numeric sleep items inside `ops` arrays
 * (e.g. `ops: [2000]` -> `ops: [{ action: "sleep", ms: 2000 }]`) and per-step facilitation.
 */
export function facilitateRunArgs(args, opts = {}) {
  if (!args || typeof args !== 'object' || Array.isArray(args)) {
    return args;
  }

  facilitateRunStep(args, opts);

  if (Array.isArray(args.ops)) {
    args.ops = args.ops.map((item) => {
      if (typeof item === 'number' && Number.isFinite(item) && item > 0) {
        return { action: 'sleep', ms: Math.round(item) };
      }
      if (item && typeof item === 'object' && !Array.isArray(item)) {
        return facilitateRunStep(item, opts);
      }
      return item;
    });
  }

  if (Array.isArray(args.steps)) {
    args.steps = args.steps.map((item) =>
      item && typeof item === 'object' && !Array.isArray(item) ? facilitateRunStep(item, opts) : item
    );
  }

  return args;
}

/**
 * Auto-repairs `cu_inspect` parameters (`mode:"interactive"`, `coord_space`, `app`/`process_name`,
 * `depth`, `query`/`search`/`text`, `filter`, target promotions).
 */
export function facilitateInspectArgs(args, opts = {}) {
  if (!args || typeof args !== 'object' || Array.isArray(args)) {
    return args;
  }

  normalizeCoordSpaceField(args);
  promoteAidAliases(args, { preferAutomationId: true });

  if (typeof args.mode === 'string' && args.mode.trim()) {
    const modeNorm = camelToSnake(args.mode.trim()).toLowerCase();
    if (INSPECT_INTERACTIVE_MODE_ALIASES.has(modeNorm)) {
      args.mode = 'snapshot';
      if (args.interactive_only === undefined && args.only_interactive === undefined) {
        args.interactive_only = true;
      }
    }
  }

  const shellTargetEnum = opts.shellTargetEnum || DEFAULT_SHELL_TARGETS;

  if (args.app !== undefined) {
    if (args.process === undefined && typeof args.app === 'string' && args.app.trim()) {
      args.process = args.app.trim();
    }
    delete args.app;
  }
  if (args.process_name !== undefined) {
    if (args.process === undefined && typeof args.process_name === 'string' && args.process_name.trim()) {
      args.process = args.process_name.trim();
    }
    delete args.process_name;
  }

  if (args.depth !== undefined) {
    if (args.max_depth === undefined) {
      args.max_depth = parseStrictIntValue(args.depth);
    }
    delete args.depth;
  }

  for (const textAlias of ['query', 'search', 'text']) {
    if (args[textAlias] !== undefined) {
      if (args.filter_text === undefined && typeof args[textAlias] === 'string' && args[textAlias].trim()) {
        args.filter_text = args[textAlias].trim();
      }
      delete args[textAlias];
    }
  }

  if (typeof args.target === 'string' && args.target.trim()) {
    const classified = classifyStringTarget(args.target, 'inspect', shellTargetEnum);
    if (classified && classified.field === 'shell_target') {
      if (args.shell_target === undefined) {
        args.shell_target = classified.value;
      }
      delete args.target;
    }
  }

  if (typeof args.filter === 'string') {
    const fLow = args.filter.trim().toLowerCase();
    if (fLow === 'interactive') {
      if (args.interactive_only === undefined) {
        args.interactive_only = true;
      }
      delete args.filter;
    } else if (fLow === 'all') {
      delete args.filter;
    }
  } else if (args.filter && typeof args.filter === 'object' && !Array.isArray(args.filter)) {
    const f = args.filter;
    const roleVal = f.role ?? f.control_type ?? f.type;
    if (typeof roleVal === 'string' && roleVal.trim()) {
      const rTrim = roleVal.trim();
      if (args.filter_types === undefined) {
        args.filter_types = [rTrim];
      }
      if (args.control_type === undefined) {
        args.control_type = rTrim;
      }
    } else if (Array.isArray(roleVal)) {
      const cleanedRoles = roleVal.map((x) => String(x || '').trim()).filter(Boolean);
      if (cleanedRoles.length > 0) {
        if (args.filter_types === undefined) {
          args.filter_types = cleanedRoles;
        }
        if (args.control_type === undefined) {
          args.control_type = cleanedRoles[0];
        }
      }
    }

    const nameVal = f.name ?? f.text ?? f.query ?? f.name_contains;
    if (typeof nameVal === 'string' && nameVal.trim() && args.filter_text === undefined) {
      args.filter_text = nameVal.trim();
    }

    const aidVal = f.automation_id ?? f.aid ?? f.target_aid;
    if (typeof aidVal === 'string' && aidVal.trim() && args.automation_id === undefined) {
      args.automation_id = aidVal.trim();
    }

    delete args.filter;
  }

  // Promote target_* fields from flattened target/selector/locator objects
  if (args.target_automation_id && args.automation_id === undefined) {
    args.automation_id = args.target_automation_id;
  }
  if (args.target_role && args.control_type === undefined) {
    args.control_type = args.target_role;
  }
  if (args.target_name_contains) {
    const effectiveMode = typeof args.mode === 'string' ? args.mode.trim().toLowerCase() : 'snapshot';
    if (effectiveMode === 'find' && args.name_contains === undefined) {
      args.name_contains = args.target_name_contains;
    } else if (args.filter_text === undefined) {
      args.filter_text = args.target_name_contains;
    }
  }

  return args;
}

/**
 * Auto-repairs `cu_script` parameters (`action`/`op_mode` -> `mode`, mode aliases,
 * Levenshtein <= 1 unique mode typo auto-repair, `com_eval` `code`/`progid`,
 * `deeplink` `uri`/`target`/`link` & app inference, `recipe_help` `app` -> `name`).
 */
export function facilitateScriptArgs(args) {
  if (!args || typeof args !== 'object' || Array.isArray(args)) {
    return args;
  }

  if (args.mode === undefined || (typeof args.mode === 'string' && !args.mode.trim())) {
    if (typeof args.action === 'string' && args.action.trim()) {
      args.mode = args.action.trim();
      delete args.action;
    } else if (typeof args.op_mode === 'string' && args.op_mode.trim()) {
      args.mode = args.op_mode.trim();
      delete args.op_mode;
    }
  } else {
    delete args.op_mode;
  }

  let origModeLower = '';
  if (typeof args.mode === 'string' && args.mode.trim()) {
    const mLow = camelToSnake(args.mode.trim()).toLowerCase();
    origModeLower = mLow;
    let resolved = SCRIPT_MODE_ALIASES[mLow] || mLow;
    if (!VALID_SCRIPT_MODES.includes(resolved)) {
      const dist1 = VALID_SCRIPT_MODES.filter((m) => levenshteinDistance(resolved, m) <= 1);
      if (dist1.length === 1) {
        resolved = dist1[0];
      }
    }
    args.mode = resolved;
  }

  const mode = typeof args.mode === 'string' ? args.mode : '';

  if (mode === 'com_eval' || mode === 'adobe_jsx') {
    if (typeof args.file_path === 'string') {
      args.file_path = args.file_path.trim();
    }
    for (const pathAlias of ['script_path', 'path']) {
      if (args[pathAlias] !== undefined) {
        if (
          (args.file_path === undefined || (typeof args.file_path === 'string' && !args.file_path.trim())) &&
          typeof args[pathAlias] === 'string' &&
          args[pathAlias].trim()
        ) {
          args.file_path = args[pathAlias].trim();
        }
        delete args[pathAlias];
      }
    }
  }

  if (mode === 'com_eval') {
    if (
      (args.script === undefined || (typeof args.script === 'string' && !args.script.trim())) &&
      typeof args.code === 'string' &&
      args.code.trim()
    ) {
      args.script = args.code;
      delete args.code;
    }
    if (
      (args.prog_id === undefined || (typeof args.prog_id === 'string' && !args.prog_id.trim())) &&
      typeof args.progid === 'string' &&
      args.progid.trim()
    ) {
      args.prog_id = args.progid.trim();
      delete args.progid;
    }
  } else if (mode === 'adobe_jsx') {
    if (args.app === undefined || (typeof args.app === 'string' && !args.app.trim())) {
      if (origModeLower === 'photoshop' || origModeLower === 'ps') {
        args.app = 'photoshop';
      } else if (origModeLower === 'illustrator' || origModeLower === 'ai') {
        args.app = 'illustrator';
      }
    }
    for (const codeAlias of ['script', 'jsx', 'extendscript']) {
      if (args[codeAlias] !== undefined) {
        if (
          (args.code === undefined || (typeof args.code === 'string' && !args.code.trim())) &&
          typeof args[codeAlias] === 'string' &&
          args[codeAlias].trim()
        ) {
          args.code = args[codeAlias];
        }
        delete args[codeAlias];
      }
    }
    if (typeof args.app === 'string' && args.app.trim()) {
      const appLow = args.app.trim().toLowerCase();
      if (appLow === 'ps' || appLow === 'adobe photoshop' || appLow === 'photoshop.application') {
        args.app = 'photoshop';
      } else if (appLow === 'ai' || appLow === 'adobe illustrator' || appLow === 'illustrator.application') {
        args.app = 'illustrator';
      }
    }
  } else if (mode === 'deeplink') {
    for (const urlAlias of ['uri', 'target', 'link']) {
      if (args[urlAlias] !== undefined) {
        if (
          (args.url === undefined || (typeof args.url === 'string' && !args.url.trim())) &&
          typeof args[urlAlias] === 'string' &&
          args[urlAlias].trim()
        ) {
          args.url = args[urlAlias].trim();
        }
        delete args[urlAlias];
      }
    }
    const hasUrl = typeof args.url === 'string' && args.url.trim().length > 0;
    const hasApp = typeof args.app === 'string' && args.app.trim().length > 0;
    if (!hasUrl && !hasApp) {
      if (
        (typeof args.to === 'string' && args.to.trim()) ||
        (typeof args.subject === 'string' && args.subject.trim())
      ) {
        args.app = 'mailto';
      } else if (typeof args.phone === 'string' && args.phone.trim()) {
        args.app = 'whatsapp';
      } else if (typeof args.username === 'string' && args.username.trim()) {
        args.app = 'telegram';
      }
    }
  } else if (mode === 'recipe_help') {
    if (
      (args.name === undefined || (typeof args.name === 'string' && !args.name.trim())) &&
      typeof args.app === 'string' &&
      args.app.trim()
    ) {
      args.name = args.app.trim();
      delete args.app;
    }
  }

  return args;
}

/**
 * Unified Polymorphic Gateway entry point for all 6 MCP tools.
 * Runs: camelCase->snake_case -> semantic container flattening -> type coercion.
 */
export function facilitateToolArgs(toolName, rawArgs, opts = {}) {
  const base = rawArgs && typeof rawArgs === 'object' && !Array.isArray(rawArgs) ? rawArgs : {};
  const snake = normalizeKeysToSnakeCase(base);
  flattenSemanticContainers(snake, toolName, opts);
  coerceFieldTypes(snake, toolName);
  normalizeCoordSpaceField(snake);
  return snake;
}

function decodeClixmlText(raw) {
  return raw
    .replace(/_x000D__x000A_/gi, '\n')
    .replace(/_x000D_/gi, '')
    .replace(/_x000A_/gi, '\n')
    .replace(/_x0009_/gi, '\t')
    .replace(/_x([0-9a-fA-F]{4})_/g, (_, hex) => String.fromCharCode(parseInt(hex, 16)))
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&apos;/g, "'")
    .replace(/&amp;/g, '&');
}

/**
 * Strips PowerShell `#< CLIXML` progress noise from stderr while preserving readable
 * error/warning text if present. Returns `""` when only progress/metadata XML existed.
 */
export function cleanClixmlStderr(stderr) {
  if (typeof stderr !== 'string' || !stderr) {
    return '';
  }
  if (!stderr.includes('#< CLIXML') && !stderr.includes('<Objs')) {
    return stderr.trim();
  }

  const withoutHeader = stderr.replace(/#<\s*CLIXML\s*/gi, '');
  const replaced = withoutHeader.replace(/<Objs\b[^>]*>[\s\S]*?<\/Objs>/gi, (block) => {
    const messages = [];
    const sRegex = /<S\s+S="(?:Error|Warning)"[^>]*>([\s\S]*?)<\/S>/gi;
    let m;
    while ((m = sRegex.exec(block)) !== null) {
      const decoded = decodeClixmlText(m[1]).trim();
      if (decoded) {
        messages.push(decoded);
      }
    }
    return messages.join('\n');
  });

  return replaced
    .replace(/\r\n/g, '\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

/**
 * Defensive egress cleanup for `cu_script` worker results: strips CLIXML from `stderr`
 * and deletes `stderr` key if it becomes empty so compact payload invariants always hold.
 */
export function cleanScriptResponseEgress(workerResult) {
  if (!workerResult || typeof workerResult !== 'object' || Array.isArray(workerResult)) {
    return workerResult;
  }
  if (typeof workerResult.stderr === 'string') {
    const cleaned = cleanClixmlStderr(workerResult.stderr);
    if (cleaned) {
      workerResult.stderr = cleaned;
    } else {
      delete workerResult.stderr;
    }
  }
  return workerResult;
}
