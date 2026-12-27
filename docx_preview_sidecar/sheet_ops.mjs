/**
 * sheet_ops.mjs — Motore dichiarativo unificato per fogli di calcolo (Excel & Google Sheets)
 * Zero dipendenze esterne. Usato da server.mjs per:
 *  - POST /api/sheet/ops (Safe Drafts con ricalcolo immediato e shift riferimenti formula)
 *  - GET  /api/sheet/inspect (metadati compatti: gid, usedRange, headerRow, headerRange, headers)
 *  - Diff baseline <-> draft per push chirurgico su Google Sheets
 */

export function colIndexToLetter(colIdx1) {
    let n = Math.max(1, Math.floor(Number(colIdx1) || 1));
    let out = '';
    while (n > 0) {
        const rem = (n - 1) % 26;
        out = String.fromCharCode(65 + rem) + out;
        n = Math.floor((n - 1) / 26);
    }
    return out;
}

export function colLetterToIndex(colStr) {
    const clean = String(colStr || '').trim().toUpperCase();
    let res = 0;
    for (let i = 0; i < clean.length; i++) {
        const code = clean.charCodeAt(i);
        if (code >= 65 && code <= 90) {
            res = res * 26 + (code - 64);
        }
    }
    return Math.max(1, res);
}

export function parseCoord(coord) {
    if (!coord || typeof coord !== 'string') return null;
    const m = coord.trim().match(/^\$?([A-Za-z]{1,3})\$?(\d+)$/);
    if (!m) return null;
    return {
        col: colLetterToIndex(m[1]),
        row: Math.max(1, parseInt(m[2], 10))
    };
}

export function formatCoord(col1, row1) {
    return `${colIndexToLetter(col1)}${Math.max(1, Math.floor(Number(row1) || 1))}`;
}

export function parseRange(rangeStr) {
    if (!rangeStr || typeof rangeStr !== 'string') return null;
    let clean = rangeStr.trim();
    const bangIdx = clean.lastIndexOf('!');
    if (bangIdx >= 0) {
        clean = clean.slice(bangIdx + 1).trim();
    }
    const parts = clean.split(':').map(s => s.trim()).filter(Boolean);
    if (parts.length === 1) {
        const c = parseCoord(parts[0]);
        if (!c) return null;
        return { startCol: c.col, startRow: c.row, endCol: c.col, endRow: c.row };
    }
    if (parts.length === 2) {
        const c1 = parseCoord(parts[0]);
        const c2 = parseCoord(parts[1]);
        if (!c1 || !c2) return null;
        return {
            startCol: Math.min(c1.col, c2.col),
            startRow: Math.min(c1.row, c2.row),
            endCol: Math.max(c1.col, c2.col),
            endRow: Math.max(c1.row, c2.row)
        };
    }
    return null;
}

/**
 * Trasla i riferimenti relativi in una formula Excel/Sheets preservando:
 *  - stringhe letterali tra doppi apici "..."
 *  - ancoraggi assoluti $A, $1, $A$1
 *  - prefissi foglio ('Ordini'!F3, Foglio1!A1)
 *  - nomi funzione (seguiti da '(')
 */
export function shiftFormulaRefs(formula, deltaCol = 0, deltaRow = 0) {
    if (typeof formula !== 'string' || !formula.startsWith('=')) return formula;
    if (!deltaCol && !deltaRow) return formula;

    const segments = formula.split(/("(?:""|[^"])*")/g);
    const refRe = /((?:'(?:''|[^'])+'|[A-Za-z0-9_]+)!)?(\$?)([A-Za-z]{1,3})(\$?)(\d+)\b/g;

    return segments.map((seg, idx) => {
        // Gli indici dispari sono stringhe tra doppi apici
        if (idx % 2 === 1) return seg;
        return seg.replace(refRe, (match, sheetPrefix, absCol, colLetters, absRow, rowDigits, offset, fullStr) => {
            const nextChar = fullStr[offset + match.length];
            if (nextChar === '(') return match;
            const prevChar = offset > 0 ? fullStr[offset - 1] : '';
            if (prevChar && /[A-Za-z0-9_.]/.test(prevChar) && !sheetPrefix) return match;

            let newCol = colLetterToIndex(colLetters);
            let newRow = parseInt(rowDigits, 10);
            if (!absCol && deltaCol) {
                newCol = Math.max(1, newCol + deltaCol);
            }
            if (!absRow && deltaRow) {
                newRow = Math.max(1, newRow + deltaRow);
            }
            return `${sheetPrefix || ''}${absCol}${colIndexToLetter(newCol)}${absRow}${newRow}`;
        });
    }).join('');
}

function splitTopLevelArgs(argsStr) {
    const args = [];
    let cur = '';
    let depth = 0;
    let inQuotes = false;
    for (let i = 0; i < argsStr.length; i++) {
        const ch = argsStr[i];
        if (ch === '"') {
            inQuotes = !inQuotes;
            cur += ch;
        } else if (!inQuotes) {
            if (ch === '(') {
                depth++;
                cur += ch;
            } else if (ch === ')') {
                depth--;
                cur += ch;
            } else if ((ch === ',' || ch === ';') && depth === 0) {
                args.push(cur.trim());
                cur = '';
            } else {
                cur += ch;
            }
        } else {
            cur += ch;
        }
    }
    if (cur.trim().length > 0 || args.length > 0) {
        args.push(cur.trim());
    }
    return args;
}

function resolveSheetByName(allSheets, rawName, fallbackSheet) {
    if (!rawName) return fallbackSheet;
    const clean = String(rawName).trim().replace(/^'|'$/g, '').replace(/''/g, "'");
    if (!Array.isArray(allSheets)) return fallbackSheet;
    return allSheets.find(s => s && String(s.name || s.title || '').toLowerCase() === clean.toLowerCase()) || fallbackSheet;
}

function parseNumericValue(val) {
    if (typeof val === 'number' && Number.isFinite(val)) return val;
    if (typeof val === 'boolean') return val ? 1 : 0;
    if (val === null || val === undefined || val === '') return null;
    const s = String(val).trim();
    if (/^-?\d+(\.\d+)?$/.test(s)) {
        const n = parseFloat(s);
        return Number.isFinite(n) ? n : null;
    }
    return null;
}

export function evaluateFormula(formulaStr, sheet, allSheets = null, visited = new Set()) {
    if (typeof formulaStr !== 'string' || !formulaStr.trim().startsWith('=')) return formulaStr;
    const sheetsArr = Array.isArray(allSheets) ? allSheets : [sheet];
    const sheetKeyPrefix = `${String(sheet?.name || '')}!`;

    function getCellRaw(targetSheet, coord) {
        if (!targetSheet || !targetSheet.cells) return null;
        const cUp = String(coord).replace(/\$/g, '').toUpperCase();
        const visitKey = `${String(targetSheet.name || '')}!${cUp}`;
        if (visited.has(visitKey)) return 0;
        const cell = targetSheet.cells[cUp];
        if (!cell) return null;
        if (cell.f && String(cell.f).trim().startsWith('=')) {
            visited.add(visitKey);
            const res = evaluateFormula(cell.f, targetSheet, sheetsArr, visited);
            visited.delete(visitKey);
            return res;
        }
        return cell.v !== undefined ? cell.v : null;
    }

    function getRangeNumbers(token) {
        const nums = [];
        let targetSheet = sheet;
        let rangePart = String(token || '').trim();
        const bangIdx = rangePart.lastIndexOf('!');
        if (bangIdx >= 0) {
            targetSheet = resolveSheetByName(sheetsArr, rangePart.slice(0, bangIdx), sheet);
            rangePart = rangePart.slice(bangIdx + 1).trim();
        }
        const rng = parseRange(rangePart);
        if (!rng) return nums;
        for (let r = rng.startRow; r <= rng.endRow; r++) {
            for (let c = rng.startCol; c <= rng.endCol; c++) {
                const raw = getCellRaw(targetSheet, formatCoord(c, r));
                const n = parseNumericValue(raw);
                if (n !== null) nums.push(n);
            }
        }
        return nums;
    }

    function evalExpr(expr) {
        let e = String(expr || '').trim();
        if (!e) return 0;
        if (e.length >= 2 && e.startsWith('"') && e.endsWith('"') && (e.match(/"/g) || []).length === 2) {
            return e.slice(1, -1);
        }

        // Strip matching outer parentheses
        if (e.startsWith('(') && e.endsWith(')')) {
            let depth = 0;
            let wrapsAll = true;
            for (let i = 0; i < e.length; i++) {
                if (e[i] === '(') depth++;
                else if (e[i] === ')') {
                    depth--;
                    if (depth === 0 && i < e.length - 1) {
                        wrapsAll = false;
                        break;
                    }
                }
            }
            if (wrapsAll) return evalExpr(e.slice(1, -1));
        }

        // IF / SE
        const mIf = e.match(/^(IF|SE)\s*\(([\s\S]*)\)$/i);
        if (mIf) {
            const args = splitTopLevelArgs(mIf[2]);
            if (args.length >= 2) {
                const condStr = args[0];
                let condVal = false;
                const ops = ['>=', '<=', '<>', '!=', '=', '>', '<'];
                let matchedOp = null;
                for (const op of ops) {
                    const idx = condStr.indexOf(op);
                    if (idx >= 0) {
                        matchedOp = op;
                        const lv = evalExpr(condStr.slice(0, idx));
                        const rv = evalExpr(condStr.slice(idx + op.length));
                        const ln = parseNumericValue(lv);
                        const rn = parseNumericValue(rv);
                        if (op === '=') condVal = (ln !== null && rn !== null) ? ln === rn : String(lv) === String(rv);
                        else if (op === '<>' || op === '!=') condVal = (ln !== null && rn !== null) ? ln !== rn : String(lv) !== String(rv);
                        else if (op === '>') condVal = Number(lv) > Number(rv);
                        else if (op === '<') condVal = Number(lv) < Number(rv);
                        else if (op === '>=') condVal = Number(lv) >= Number(rv);
                        else if (op === '<=') condVal = Number(lv) <= Number(rv);
                        break;
                    }
                }
                if (!matchedOp) condVal = Boolean(evalExpr(condStr));
                if (condVal) return evalExpr(args[1]);
                return args.length >= 3 ? evalExpr(args[2]) : false;
            }
        }

        // Replace innermost functions iteratively
        const fnRe = /\b(SUM|SOMMA|AVERAGE|MEDIA|COUNT|CONTA|MIN|MAX|ABS|ROUND)\s*\(([^()]*)\)/gi;
        let prev = null;
        let cur = e;
        let guard = 0;
        while (prev !== cur && guard++ < 25) {
            prev = cur;
            cur = cur.replace(fnRe, (_, fnRaw, inner) => {
                const fn = fnRaw.toUpperCase();
                if (fn === 'SUM' || fn === 'SOMMA') {
                    const parts = splitTopLevelArgs(inner);
                    let total = 0;
                    for (const p of parts) {
                        if (p.includes(':') || /!?\$?[A-Za-z]{1,3}\$?\d+/.test(p)) {
                            for (const n of getRangeNumbers(p)) total += n;
                        } else {
                            const nv = parseNumericValue(evalExpr(p));
                            if (nv !== null) total += nv;
                        }
                    }
                    return String(Math.round(total * 1e6) / 1e6);
                }
                if (fn === 'AVERAGE' || fn === 'MEDIA') {
                    const parts = splitTopLevelArgs(inner);
                    const ns = [];
                    for (const p of parts) {
                        if (p.includes(':') || /!?\$?[A-Za-z]{1,3}\$?\d+/.test(p)) {
                            ns.push(...getRangeNumbers(p));
                        } else {
                            const nv = parseNumericValue(evalExpr(p));
                            if (nv !== null) ns.push(nv);
                        }
                    }
                    return ns.length ? String(Math.round((ns.reduce((a, b) => a + b, 0) / ns.length) * 1e6) / 1e6) : '0';
                }
                if (fn === 'COUNT' || fn === 'CONTA') {
                    const parts = splitTopLevelArgs(inner);
                    let cnt = 0;
                    for (const p of parts) {
                        cnt += getRangeNumbers(p).length;
                    }
                    return String(cnt);
                }
                if (fn === 'MIN') {
                    const ns = splitTopLevelArgs(inner).flatMap(p => getRangeNumbers(p));
                    return ns.length ? String(Math.min(...ns)) : '0';
                }
                if (fn === 'MAX') {
                    const ns = splitTopLevelArgs(inner).flatMap(p => getRangeNumbers(p));
                    return ns.length ? String(Math.max(...ns)) : '0';
                }
                if (fn === 'ABS') {
                    const nv = parseNumericValue(evalExpr(inner));
                    return String(nv !== null ? Math.abs(nv) : 0);
                }
                if (fn === 'ROUND') {
                    const rArgs = splitTopLevelArgs(inner);
                    const nv = parseNumericValue(evalExpr(rArgs[0] || '0')) || 0;
                    const dec = Math.max(0, Math.min(10, Math.floor(parseNumericValue(evalExpr(rArgs[1] || '0')) || 0)));
                    const f = Math.pow(10, dec);
                    return String(Math.round(nv * f) / f);
                }
                return '0';
            });
        }

        // Replace cell references (with optional sheet prefix)
        const cellRefRe = /((?:'(?:''|[^'])+'|[A-Za-z0-9_]+)!)?\$?([A-Za-z]{1,3})\$?(\d+)\b/g;
        cur = cur.replace(cellRefRe, (match, shPref, colL, rowD) => {
            const targetSheet = shPref ? resolveSheetByName(sheetsArr, shPref.slice(0, -1), sheet) : sheet;
            const raw = getCellRaw(targetSheet, `${colL}${rowD}`);
            if (raw === null || raw === undefined || raw === '') return '0';
            const n = parseNumericValue(raw);
            if (n !== null) return String(n);
            return JSON.stringify(String(raw));
        });

        if (/^[0-9.+\-*/()\s]+$/.test(cur)) {
            try {
                // eslint-disable-next-line no-new-func
                const val = Function(`"use strict"; return (${cur});`)();
                if (typeof val === 'number' && Number.isFinite(val)) {
                    return Math.round(val * 1e6) / 1e6;
                }
                return '#ERR!';
            } catch (_) {
                return '#ERR!';
            }
        }
        return formulaStr;
    }

    try {
        return evalExpr(formulaStr.trim().slice(1));
    } catch (_) {
        return '#ERR!';
    }
}

export function recalculateSheet(sheet, allSheets = null) {
    if (!sheet || !sheet.cells) return sheet;
    const sheetsArr = Array.isArray(allSheets) ? allSheets : [sheet];
    for (const [coord, cell] of Object.entries(sheet.cells)) {
        if (cell && typeof cell === 'object' && cell.f && String(cell.f).trim().startsWith('=')) {
            const res = evaluateFormula(cell.f, sheet, sheetsArr, new Set([`${String(sheet.name || '')}!${coord}`]));
            cell.v = res;
            delete cell.formatted;
            if (typeof res === 'number' && Number.isFinite(res)) {
                cell.t = 'n';
            } else if (typeof res === 'boolean') {
                cell.t = 'b';
            } else {
                cell.t = 's';
            }
        }
    }
    return sheet;
}

function normalizeHex(hex) {
    if (hex === null) return null;
    if (typeof hex !== 'string') return undefined;
    const clean = hex.trim().replace(/^#/, '').toUpperCase();
    if (!clean) return null;
    if (/^[0-9A-F]{3}$/.test(clean)) {
        return clean.split('').map(c => c + c).join('');
    }
    if (/^[0-9A-F]{6}$/.test(clean)) return clean;
    return undefined;
}

function cloneCell(c) {
    if (!c || typeof c !== 'object') return null;
    return JSON.parse(JSON.stringify(c));
}

function ensureSheetCellsMap(sheet) {
    if (!sheet.cells || typeof sheet.cells !== 'object') {
        sheet.cells = {};
    }
    return sheet.cells;
}

function recalcBounds(sheet) {
    let maxR = 1;
    let maxC = 1;
    const cells = sheet.cells || {};
    for (const [coord, cell] of Object.entries(cells)) {
        if (!cell) continue;
        const rc = parseCoord(coord);
        if (!rc) continue;
        const hasContent = (cell.v !== undefined && cell.v !== null && cell.v !== '') ||
            Boolean(cell.f) || Boolean(cell.bold) || Boolean(cell.italic) ||
            Boolean(cell.underline) || Boolean(cell.bg) || Boolean(cell.color);
        if (!hasContent) continue;
        if (rc.row > maxR) maxR = rc.row;
        if (rc.col > maxC) maxC = rc.col;
    }
    sheet.max_row = Math.max(maxR, 1);
    sheet.max_col = Math.max(maxC, 1);
    sheet.rows = sheet.max_row;
    sheet.cols = sheet.max_col;
}

function applyRawValueToCell(cell, rawVal) {
    delete cell.formatted;
    if (rawVal === null || rawVal === undefined || rawVal === '') {
        delete cell.f;
        cell.v = '';
        cell.t = 's';
        return;
    }
    if (typeof rawVal === 'number' && Number.isFinite(rawVal)) {
        delete cell.f;
        cell.v = rawVal;
        cell.t = 'n';
        return;
    }
    if (typeof rawVal === 'boolean') {
        delete cell.f;
        cell.v = rawVal;
        cell.t = 'b';
        return;
    }
    const str = String(rawVal);
    if (str.trim().startsWith('=')) {
        cell.f = str.trim();
        cell.v = str.trim();
        cell.t = 's';
        return;
    }
    delete cell.f;
    if (/^-?\d+(\.\d+)?$/.test(str.trim())) {
        cell.v = parseFloat(str.trim());
        cell.t = 'n';
    } else {
        cell.v = str;
        cell.t = 's';
    }
}

const STYLE_KEYS = ['bold', 'italic', 'underline', 'strike', 'color', 'bg', 'align', 'num_format', 'wrap_text'];

function applyStylePatch(cell, patch) {
    let changed = false;
    for (const k of STYLE_KEYS) {
        if (!(k in patch) || patch[k] === undefined) continue;
        let nextVal = patch[k];
        if (k === 'color' || k === 'bg') {
            nextVal = normalizeHex(nextVal);
            if (nextVal === undefined) continue;
            if (nextVal === null) {
                if (k in cell) {
                    delete cell[k];
                    changed = true;
                }
                continue;
            }
        } else if (k === 'bold' || k === 'italic' || k === 'underline' || k === 'strike' || k === 'wrap_text') {
            nextVal = Boolean(nextVal);
        } else if (k === 'align') {
            nextVal = String(nextVal).toLowerCase();
            if (!['left', 'center', 'right', 'justify'].includes(nextVal)) continue;
        } else if (k === 'num_format') {
            if (nextVal === null || nextVal === '') {
                if (k in cell) {
                    delete cell[k];
                    changed = true;
                }
                continue;
            }
            nextVal = String(nextVal);
        }
        if (cell[k] !== nextVal) {
            cell[k] = nextVal;
            changed = true;
        }
    }
    return changed;
}

function resolveTargetSheet(sheets, spec, defaultSheetName) {
    if (typeof spec === 'number' && Number.isInteger(spec) && spec >= 0 && spec < sheets.length) {
        return sheets[spec];
    }
    const nameCandidate = (typeof spec === 'string' && spec.trim()) ? spec.trim() : (defaultSheetName ? String(defaultSheetName).trim() : '');
    if (nameCandidate) {
        const hit = sheets.find(s => s && String(s.name || s.title || '').toLowerCase() === nameCandidate.toLowerCase());
        if (!hit) {
            throw new Error(`Foglio non trovato: '${nameCandidate}' (disponibili: ${sheets.map(s => s.name).join(', ')})`);
        }
        return hit;
    }
    if (!sheets.length) {
        throw new Error('Nessun foglio presente nel documento');
    }
    return sheets[0];
}

function shiftSheetRows(sheet, atRow1, count, isInsert) {
    const cells = ensureSheetCellsMap(sheet);
    const nextCells = {};
    const delta = isInsert ? count : -count;
    for (const [coord, cell] of Object.entries(cells)) {
        const rc = parseCoord(coord);
        if (!rc) continue;
        if (!isInsert && rc.row >= atRow1 && rc.row < atRow1 + count) {
            continue;
        }
        let targetRow = rc.row;
        if (rc.row >= atRow1 + (isInsert ? 0 : count)) {
            targetRow = rc.row + delta;
        }
        const nextCell = cloneCell(cell);
        if (nextCell && nextCell.f) {
            nextCell.f = shiftFormulaRefs(nextCell.f, 0, delta);
        }
        nextCells[formatCoord(rc.col, targetRow)] = nextCell;
    }
    sheet.cells = nextCells;
}

function shiftSheetCols(sheet, atCol1, count, isInsert) {
    const cells = ensureSheetCellsMap(sheet);
    const nextCells = {};
    const delta = isInsert ? count : -count;
    for (const [coord, cell] of Object.entries(cells)) {
        const rc = parseCoord(coord);
        if (!rc) continue;
        if (!isInsert && rc.col >= atCol1 && rc.col < atCol1 + count) {
            continue;
        }
        let targetCol = rc.col;
        if (rc.col >= atCol1 + (isInsert ? 0 : count)) {
            targetCol = rc.col + delta;
        }
        const nextCell = cloneCell(cell);
        if (nextCell && nextCell.f) {
            nextCell.f = shiftFormulaRefs(nextCell.f, delta, 0);
        }
        nextCells[formatCoord(targetCol, rc.row)] = nextCell;
    }
    sheet.cells = nextCells;
}

/**
 * Applica un elenco ordinato di operazioni dichiarative a una copia clonata del workbook.
 */
export function applyOpsToWorkbookData(workbookData, ops, defaultSheetName = null) {
    if (!workbookData || !Array.isArray(workbookData.sheets)) {
        return { ok: false, error: 'Dati workbook non validi o vuoti' };
    }
    if (!Array.isArray(ops) || ops.length === 0) {
        return { ok: false, error: 'Elenco operazioni vuoto' };
    }

    const data = JSON.parse(JSON.stringify(workbookData));
    const sheets = data.sheets;
    const touchedSet = new Set();
    const appliedOps = [];
    const opLabels = [];
    let totalChanges = 0;

    try {
        for (const rawOp of ops) {
            if (!rawOp || typeof rawOp !== 'object') continue;
            const opType = String(rawOp.op || rawOp.type || '').trim().toLowerCase();
            if (!opType) throw new Error('Operazione priva di campo "op"');

            if (opType === 'add_sheet') {
                const newName = String(rawOp.name || rawOp.title || `Foglio${sheets.length + 1}`).trim();
                if (!sheets.some(s => String(s.name || '').toLowerCase() === newName.toLowerCase())) {
                    const maxGid = sheets.reduce((m, s) => Math.max(m, Number(s.gid ?? s.sheetId ?? 0)), 0);
                    sheets.push({
                        name: newName,
                        title: newName,
                        gid: maxGid + 1,
                        sheetId: maxGid + 1,
                        max_row: 1,
                        max_col: 1,
                        cells: {},
                        col_widths: {}
                    });
                    touchedSet.add(newName);
                    totalChanges++;
                    appliedOps.push({ op: 'add_sheet', sheet: newName });
                    opLabels.push('add_sheet');
                }
                continue;
            }

            const sheet = resolveTargetSheet(sheets, rawOp.sheet, defaultSheetName);
            const shName = String(sheet.name || sheet.title || 'Sheet1');
            const cells = ensureSheetCellsMap(sheet);

            if (opType === 'rename_sheet') {
                const newName = String(rawOp.newName || rawOp.name || '').trim();
                if (!newName) throw new Error('rename_sheet richiede "newName"');
                sheet.name = newName;
                sheet.title = newName;
                touchedSet.add(newName);
                totalChanges++;
                appliedOps.push({ op: 'rename_sheet', from: shName, to: newName });
                opLabels.push('rename_sheet');
                continue;
            }

            if (opType === 'set_cells') {
                const map = rawOp.cells;
                if (!map || typeof map !== 'object') throw new Error('set_cells richiede oggetto "cells"');
                let cnt = 0;
                for (const [rawCoord, val] of Object.entries(map)) {
                    const rc = parseCoord(rawCoord);
                    if (!rc) continue;
                    const coord = formatCoord(rc.col, rc.row);
                    if (!cells[coord]) {
                        cells[coord] = { v: '', t: 's', bold: false, italic: false, align: 'left' };
                    }
                    const cell = cells[coord];
                    if (val && typeof val === 'object' && !Array.isArray(val)) {
                        if ('f' in val && val.f) {
                            cell.f = String(val.f).trim();
                            cell.v = cell.f;
                            delete cell.formatted;
                        } else if ('v' in val) {
                            applyRawValueToCell(cell, val.v);
                        }
                        applyStylePatch(cell, val);
                    } else {
                        applyRawValueToCell(cell, val);
                    }
                    cnt++;
                }
                touchedSet.add(shName);
                totalChanges += cnt;
                appliedOps.push({ op: 'set_cells', sheet: shName, count: cnt });
                opLabels.push('set_cells');
                continue;
            }

            if (opType === 'write_range') {
                const startRc = parseCoord(rawOp.start || 'A1');
                const values = rawOp.values;
                if (!startRc || !Array.isArray(values)) throw new Error('write_range richiede "start" e "values" (matrice 2D)');
                let cnt = 0;
                for (let rOff = 0; rOff < values.length; rOff++) {
                    const rowArr = values[rOff];
                    if (!Array.isArray(rowArr)) continue;
                    for (let cOff = 0; cOff < rowArr.length; cOff++) {
                        const coord = formatCoord(startRc.col + cOff, startRc.row + rOff);
                        if (!cells[coord]) {
                            cells[coord] = { v: '', t: 's', bold: false, italic: false, align: 'left' };
                        }
                        applyRawValueToCell(cells[coord], rowArr[cOff]);
                        cnt++;
                    }
                }
                touchedSet.add(shName);
                totalChanges += cnt;
                appliedOps.push({ op: 'write_range', sheet: shName, start: rawOp.start || 'A1', count: cnt });
                opLabels.push('write_range');
                continue;
            }

            if (opType === 'copy_paste' || opType === 'propagate_formula') {
                const srcRng = parseRange(rawOp.from || rawOp.source);
                const dstRng = parseRange(rawOp.to || rawOp.destination);
                if (!srcRng || !dstRng) throw new Error(`${opType} richiede "from" e "to" validi`);
                const mode = String(rawOp.mode || 'all').toLowerCase();
                const srcW = srcRng.endCol - srcRng.startCol + 1;
                const srcH = srcRng.endRow - srcRng.startRow + 1;
                let cnt = 0;

                for (let r = dstRng.startRow; r <= dstRng.endRow; r++) {
                    for (let c = dstRng.startCol; c <= dstRng.endCol; c++) {
                        const sRow = srcRng.startRow + ((r - dstRng.startRow) % srcH);
                        const sCol = srcRng.startCol + ((c - dstRng.startCol) % srcW);
                        const srcCoord = formatCoord(sCol, sRow);
                        const dstCoord = formatCoord(c, r);
                        const srcCell = cells[srcCoord];
                        if (!srcCell) continue;
                        const dCol = c - sCol;
                        const dRow = r - sRow;

                        if (mode === 'all') {
                            const cloned = cloneCell(srcCell);
                            if (cloned.f && String(cloned.f).trim().startsWith('=')) {
                                cloned.f = shiftFormulaRefs(cloned.f, dCol, dRow);
                                delete cloned.formatted;
                            }
                            cells[dstCoord] = cloned;
                        } else if (mode === 'formula') {
                            if (!cells[dstCoord]) {
                                cells[dstCoord] = { v: '', t: 's', bold: false, italic: false, align: srcCell.align || 'right' };
                            }
                            delete cells[dstCoord].formatted;
                            if (srcCell.f && String(srcCell.f).trim().startsWith('=')) {
                                cells[dstCoord].f = shiftFormulaRefs(srcCell.f, dCol, dRow);
                            } else {
                                delete cells[dstCoord].f;
                                cells[dstCoord].v = srcCell.v;
                                cells[dstCoord].t = srcCell.t || 's';
                            }
                        } else if (mode === 'value') {
                            if (!cells[dstCoord]) {
                                cells[dstCoord] = { v: '', t: 's', bold: false, italic: false, align: srcCell.align || 'left' };
                            }
                            delete cells[dstCoord].formatted;
                            delete cells[dstCoord].f;
                            cells[dstCoord].v = srcCell.v;
                            cells[dstCoord].t = srcCell.t || 's';
                        } else if (mode === 'format') {
                            if (!cells[dstCoord]) {
                                cells[dstCoord] = { v: '', t: 's', bold: false, italic: false, align: 'left' };
                            }
                            const patch = {};
                            for (const k of STYLE_KEYS) {
                                if (k in srcCell) patch[k] = srcCell[k];
                            }
                            applyStylePatch(cells[dstCoord], patch);
                        }
                        cnt++;
                    }
                }
                touchedSet.add(shName);
                totalChanges += cnt;
                appliedOps.push({ op: opType, sheet: shName, from: rawOp.from || rawOp.source, to: rawOp.to || rawOp.destination, count: cnt });
                opLabels.push(opType);
                continue;
            }

            if (opType === 'format_range') {
                const rng = parseRange(rawOp.range);
                if (!rng) throw new Error('format_range richiede "range" valido');
                const patch = (rawOp.format && typeof rawOp.format === 'object') ? { ...rawOp.format, ...rawOp } : rawOp;
                let cnt = 0;
                for (let r = rng.startRow; r <= rng.endRow; r++) {
                    for (let c = rng.startCol; c <= rng.endCol; c++) {
                        const coord = formatCoord(c, r);
                        if (!cells[coord]) {
                            cells[coord] = { v: '', t: 's', bold: false, italic: false, align: 'left' };
                        }
                        if (applyStylePatch(cells[coord], patch)) cnt++;
                    }
                }
                touchedSet.add(shName);
                totalChanges += cnt;
                appliedOps.push({ op: 'format_range', sheet: shName, range: rawOp.range, count: cnt });
                opLabels.push('format_range');
                continue;
            }

            if (opType === 'clear_range') {
                const rng = parseRange(rawOp.range);
                if (!rng) throw new Error('clear_range richiede "range" valido');
                const mode = String(rawOp.mode || 'values').toLowerCase();
                let cnt = 0;
                for (let r = rng.startRow; r <= rng.endRow; r++) {
                    for (let c = rng.startCol; c <= rng.endCol; c++) {
                        const coord = formatCoord(c, r);
                        if (!cells[coord]) continue;
                        if (mode === 'all') {
                            delete cells[coord];
                            cnt++;
                        } else if (mode === 'formats') {
                            for (const k of STYLE_KEYS) delete cells[coord][k];
                            cnt++;
                        } else {
                            delete cells[coord].f;
                            delete cells[coord].formatted;
                            cells[coord].v = '';
                            cells[coord].t = 's';
                            cnt++;
                        }
                    }
                }
                touchedSet.add(shName);
                totalChanges += cnt;
                appliedOps.push({ op: 'clear_range', sheet: shName, range: rawOp.range, mode, count: cnt });
                opLabels.push('clear_range');
                continue;
            }

            if (opType === 'insert_rows' || opType === 'delete_rows') {
                const atRow = Math.max(1, parseInt(rawOp.at || rawOp.row || 1, 10));
                const count = Math.max(1, parseInt(rawOp.count || 1, 10));
                shiftSheetRows(sheet, atRow, count, opType === 'insert_rows');
                touchedSet.add(shName);
                totalChanges += count;
                appliedOps.push({ op: opType, sheet: shName, at: atRow, count });
                opLabels.push(opType);
                continue;
            }

            if (opType === 'insert_cols' || opType === 'delete_cols') {
                const rawAt = rawOp.at ?? rawOp.col ?? 1;
                const atCol = typeof rawAt === 'number' ? Math.max(1, Math.floor(rawAt)) : (/^\d+$/.test(String(rawAt)) ? parseInt(rawAt, 10) : colLetterToIndex(rawAt));
                const count = Math.max(1, parseInt(rawOp.count || 1, 10));
                shiftSheetCols(sheet, atCol, count, opType === 'insert_cols');
                touchedSet.add(shName);
                totalChanges += count;
                appliedOps.push({ op: opType, sheet: shName, at: atCol, count });
                opLabels.push(opType);
                continue;
            }

            if (opType === 'find_replace') {
                const needle = rawOp.find !== undefined ? String(rawOp.find) : '';
                if (!needle) throw new Error('find_replace richiede "find"');
                const replacement = rawOp.replace !== undefined ? String(rawOp.replace) : '';
                const caseSensitive = Boolean(rawOp.caseSensitive);
                const targetSheets = rawOp.allSheets ? sheets : [sheet];
                const reFlags = caseSensitive ? 'g' : 'gi';
                const escaped = needle.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
                const re = new RegExp(escaped, reFlags);
                let cnt = 0;

                for (const ts of targetSheets) {
                    const tc = ensureSheetCellsMap(ts);
                    let shTouched = false;
                    for (const cell of Object.values(tc)) {
                        if (!cell || cell.f) continue;
                        if (typeof cell.v === 'string' && re.test(cell.v)) {
                            re.lastIndex = 0;
                            cell.v = cell.v.replace(re, replacement);
                            delete cell.formatted;
                            cnt++;
                            shTouched = true;
                        }
                    }
                    if (shTouched) touchedSet.add(String(ts.name || ts.title || 'Sheet1'));
                }
                totalChanges += cnt;
                appliedOps.push({ op: 'find_replace', count: cnt });
                opLabels.push('find_replace');
                continue;
            }

            throw new Error(`Operazione non supportata: '${opType}'`);
        }

        // Ricalcolo e aggiornamento limiti sui fogli modificati
        for (const s of sheets) {
            const sn = String(s.name || s.title || '');
            if (touchedSet.has(sn)) {
                recalculateSheet(s, sheets);
                recalcBounds(s);
            }
        }

        const uniqueLabels = [...new Set(opLabels)];
        return {
            ok: true,
            data,
            applied: appliedOps,
            changes: totalChanges,
            touchedSheets: [...touchedSet],
            label: uniqueLabels.join(', ') || 'modifica'
        };
    } catch (err) {
        return { ok: false, error: err.message || String(err) };
    }
}

export function computeSheetMetadata(sheet) {
    if (!sheet || typeof sheet !== 'object') return null;
    const cells = sheet.cells || {};
    let maxRow = 1;
    let maxCol = 1;
    const rowNonEmptyCounts = new Map();

    for (const [coord, cell] of Object.entries(cells)) {
        if (!cell) continue;
        const rc = parseCoord(coord);
        if (!rc) continue;
        const hasVal = (cell.v !== undefined && cell.v !== null && String(cell.v).trim() !== '') || Boolean(cell.f);
        if (hasVal) {
            if (rc.row > maxRow) maxRow = rc.row;
            if (rc.col > maxCol) maxCol = rc.col;
            if (rc.row <= 3) {
                rowNonEmptyCounts.set(rc.row, (rowNonEmptyCounts.get(rc.row) || 0) + 1);
            }
        }
    }

    let headerRow = 1;
    let bestCount = -1;
    for (const r of [1, 2, 3]) {
        const cnt = rowNonEmptyCounts.get(r) || 0;
        if (cnt > bestCount) {
            bestCount = cnt;
            headerRow = r;
        }
    }

    let headerEndCol = 0;
    const headers = [];
    for (let c = 1; c <= Math.min(maxCol, 30); c++) {
        const cell = cells[formatCoord(c, headerRow)];
        const txt = cell && cell.v !== undefined && cell.v !== null ? String(cell.v).replace(/\s+/g, ' ').trim() : '';
        if (txt) {
            headerEndCol = c;
            headers.push(txt.slice(0, 80));
        } else {
            headers.push('');
        }
    }
    const trimmedHeaders = headers.slice(0, headerEndCol);
    const headerRange = headerEndCol > 0 ? `A${headerRow}:${colIndexToLetter(headerEndCol)}${headerRow}` : '';
    const usedRange = `A1:${colIndexToLetter(maxCol)}${maxRow}`;

    return {
        name: String(sheet.name || sheet.title || 'Sheet1'),
        gid: sheet.gid !== undefined ? sheet.gid : (sheet.sheetId !== undefined ? sheet.sheetId : null),
        max_row: maxRow,
        max_col: maxCol,
        usedRange,
        headerRow,
        headerRange,
        headers: trimmedHeaders
    };
}

export function inspectWorkbookData(workbookData, { sheet = null, range = null, summary = false } = {}) {
    if (!workbookData || !Array.isArray(workbookData.sheets)) {
        return { ok: false, error: 'Dati workbook non validi' };
    }
    const sheetsMeta = workbookData.sheets.map(s => computeSheetMetadata(s)).filter(Boolean);
    const out = {
        ok: true,
        title: workbookData.title || workbookData.name || workbookData.filename || '',
        sheets: sheetsMeta
    };

    if (summary && !range && !sheet) {
        return out;
    }

    const targetSheet = sheet
        ? workbookData.sheets.find(s => String(s.name || s.title || '').toLowerCase() === String(sheet).toLowerCase())
        : workbookData.sheets[0];

    if (targetSheet) {
        const cells = targetSheet.cells || {};
        const meta = computeSheetMetadata(targetSheet);
        const effRange = range || meta?.usedRange || 'A1:A1';
        const rng = parseRange(effRange);
        const inspectedCells = {};
        if (rng) {
            const maxR = Math.min(rng.endRow, rng.startRow + 99);
            const maxC = Math.min(rng.endCol, rng.startCol + 29);
            for (let r = rng.startRow; r <= maxR; r++) {
                for (let c = rng.startCol; c <= maxC; c++) {
                    const coord = formatCoord(c, r);
                    if (cells[coord]) {
                        inspectedCells[coord] = cells[coord];
                    }
                }
            }
        }
        out.inspected = {
            sheet: targetSheet.name || targetSheet.title,
            gid: targetSheet.gid !== undefined ? targetSheet.gid : (targetSheet.sheetId !== undefined ? targetSheet.sheetId : null),
            range: effRange,
            cells: inspectedCells
        };
    }
    return out;
}

function normalizedCellKey(cell) {
    if (!cell || typeof cell !== 'object') return '';
    return JSON.stringify({
        v: cell.v === undefined || cell.v === null ? '' : cell.v,
        f: cell.f || '',
        bold: Boolean(cell.bold),
        italic: Boolean(cell.italic),
        underline: Boolean(cell.underline),
        strike: Boolean(cell.strike),
        color: cell.color ? String(cell.color).replace(/^#/, '').toUpperCase() : '',
        bg: cell.bg ? String(cell.bg).replace(/^#/, '').toUpperCase() : '',
        align: cell.align || '',
        num_format: cell.num_format || ''
    });
}

export function computeWorkbookDiff(baseData, currData) {
    const baseSheets = new Map();
    for (const s of (baseData?.sheets || [])) {
        baseSheets.set(String(s.name || s.title || ''), s.cells || {});
    }
    const dirtySheets = [];
    let changedCount = 0;
    const seen = new Set();

    for (const s of (currData?.sheets || [])) {
        const name = String(s.name || s.title || '');
        seen.add(name);
        if (!baseSheets.has(name)) {
            dirtySheets.push(name);
            changedCount += Object.keys(s.cells || {}).length || 1;
            continue;
        }
        const bCells = baseSheets.get(name);
        const cCells = s.cells || {};
        const coords = new Set([...Object.keys(bCells), ...Object.keys(cCells)]);
        let shDiff = 0;
        for (const coord of coords) {
            if (normalizedCellKey(bCells[coord]) !== normalizedCellKey(cCells[coord])) {
                shDiff++;
            }
        }
        if (shDiff > 0) {
            dirtySheets.push(name);
            changedCount += shDiff;
        }
    }

    for (const name of baseSheets.keys()) {
        if (!seen.has(name)) {
            dirtySheets.push(name);
            changedCount++;
        }
    }

    return {
        dirtySheets,
        changedCount,
        identical: dirtySheets.length === 0 && changedCount === 0
    };
}
