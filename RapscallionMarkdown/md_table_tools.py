# -*- coding: utf-8 -*-
"""Interactive table sorting, Excel-style header column filter popovers, search,
and filtered CSV/Markdown copy utilities for RapscallionMarkdown browser &
standalone HTML outputs.

Zero external dependencies; exposes `TABLE_INTERACTIVE_CSS` and
`TABLE_INTERACTIVE_JS` shared by `md_server.py` and `md_parser.py`.
"""

TABLE_INTERACTIVE_CSS = r"""
.md-table-container {
    width: fit-content;
    min-width: min(var(--content-max, 880px), 100%);
    max-width: 100%;
    margin: 16px auto;
}
:root[data-width="full"] .md-table-container {
    width: 100%;
}
.md-table-toolbar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    margin-bottom: 8px;
}
.md-table-search {
    flex: 1 1 180px;
    min-width: 140px;
    padding: 5px 10px;
    border: 1px solid var(--border);
    border-radius: 6px;
    background: var(--bg);
    color: var(--fg);
    font-size: 12.5px;
}
.md-table-search:focus {
    outline: none;
    border-color: var(--accent);
}
.md-table-count {
    font-size: 12px;
    color: var(--muted);
    white-space: nowrap;
}
.md-table-btn {
    background: var(--code-bg);
    color: var(--fg);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 4px 9px;
    font-size: 12px;
    cursor: pointer;
    white-space: nowrap;
}
.md-table-btn:hover {
    border-color: var(--accent);
    color: var(--accent);
}
.md-table-btn.active {
    border-color: var(--accent);
    color: var(--accent);
    font-weight: 600;
}
.md-table-scroll {
    max-width: 100%;
    overflow-x: auto;
    border-radius: 6px;
}
.md-table-scroll > table {
    display: table;
    width: 100%;
    margin: 0;
    overflow-x: visible;
    border-collapse: collapse;
}
.md-table-scroll > table td {
    overflow-wrap: break-word;
}
th.raps-sortable {
    padding: 0;
    vertical-align: middle;
    white-space: nowrap;
    user-select: none;
}
.th-inner {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    padding: 7px 8px 7px 10px;
}
.th-sort-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    flex: 1 1 auto;
    min-width: 0;
    cursor: pointer;
    background: transparent;
    border: none;
    color: inherit;
    font: inherit;
    font-weight: 600;
    padding: 0;
    text-align: inherit;
}
th.raps-align-right .th-sort-btn {
    justify-content: flex-end;
}
th.raps-align-center .th-sort-btn {
    justify-content: center;
}
.th-sort-btn:hover {
    color: var(--accent);
}
.th-sort-icon {
    font-size: 11px;
    color: var(--muted);
    opacity: 0.45;
    flex-shrink: 0;
}
th.raps-sortable:hover .th-sort-icon,
.th-sort-icon.active {
    opacity: 1;
}
.th-sort-icon.active {
    color: var(--accent);
}
.th-sort-rank {
    font-size: 9.5px;
    font-weight: 700;
    vertical-align: super;
    margin-left: 1px;
}
.th-filter-btn {
    flex-shrink: 0;
    background: transparent;
    color: var(--muted);
    border: 1px solid transparent;
    border-radius: 4px;
    padding: 1px 5px;
    font-size: 11px;
    line-height: 1.3;
    cursor: pointer;
}
.th-filter-btn:hover {
    color: var(--fg);
    border-color: var(--border);
    background: var(--bg);
}
.th-filter-btn.active {
    color: var(--accent);
    border-color: var(--accent);
    background: var(--bg);
    font-weight: 700;
}
.md-table-empty td {
    text-align: center;
    color: var(--muted);
    padding: 18px 12px;
    font-style: italic;
}
.md-table-empty-reset {
    margin-left: 8px;
    background: var(--code-bg);
    color: var(--accent);
    border: 1px solid var(--border);
    border-radius: 4px;
    padding: 2px 8px;
    font-size: 12px;
    font-style: normal;
    cursor: pointer;
}
.md-filter-popover {
    position: fixed;
    z-index: 1000;
    width: 268px;
    max-width: calc(100vw - 16px);
    background: var(--bg);
    color: var(--fg);
    border: 1px solid var(--border);
    border-radius: 8px;
    box-shadow: 0 8px 26px rgba(0, 0, 0, 0.25);
    padding: 10px;
    font-size: 12.5px;
    line-height: 1.4;
}
.md-fp-title {
    font-weight: 600;
    font-size: 12px;
    color: var(--muted);
    margin-bottom: 6px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
.md-fp-sort-row {
    display: flex;
    gap: 5px;
    margin-bottom: 8px;
}
.md-fp-sort-btn {
    flex: 1;
    background: var(--code-bg);
    color: var(--fg);
    border: 1px solid var(--border);
    border-radius: 5px;
    padding: 4px 6px;
    font-size: 11.5px;
    cursor: pointer;
}
.md-fp-sort-btn:hover,
.md-fp-sort-btn.active {
    border-color: var(--accent);
    color: var(--accent);
}
.md-fp-search {
    width: 100%;
    padding: 5px 8px;
    border: 1px solid var(--border);
    border-radius: 5px;
    background: var(--bg);
    color: var(--fg);
    font-size: 12px;
    margin-bottom: 6px;
}
.md-fp-search:focus {
    outline: none;
    border-color: var(--accent);
}
.md-fp-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 6px;
    font-size: 11.5px;
}
.md-fp-link {
    background: transparent;
    border: none;
    color: var(--accent);
    cursor: pointer;
    padding: 0;
    font-size: 11.5px;
}
.md-fp-link:hover {
    text-decoration: underline;
}
.md-fp-sel-info {
    margin-left: auto;
    color: var(--muted);
    font-size: 11px;
}
.md-fp-list {
    max-height: 215px;
    overflow-y: auto;
    border: 1px solid var(--border);
    border-radius: 5px;
    padding: 4px;
    background: var(--code-bg);
    margin-bottom: 8px;
}
.md-fp-item {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 3px 5px;
    border-radius: 4px;
    cursor: pointer;
    user-select: none;
}
.md-fp-item:hover {
    background: var(--bg);
}
.md-fp-item.zero {
    opacity: 0.55;
}
.md-fp-item input {
    margin: 0;
    cursor: pointer;
    flex-shrink: 0;
}
.md-fp-label {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.md-fp-count {
    font-size: 11px;
    color: var(--muted);
    flex-shrink: 0;
}
.md-fp-cap-hint {
    font-size: 11px;
    color: var(--muted);
    padding: 4px 5px;
    border-top: 1px solid var(--border);
    margin-top: 2px;
}
.md-fp-footer {
    display: flex;
    justify-content: space-between;
    gap: 6px;
}
.md-fp-footer-right {
    display: flex;
    gap: 6px;
}
"""


TABLE_INTERACTIVE_JS = r"""
(function(root) {
    "use strict";

    var MAX_POPOVER_OPTIONS = 300;
    var textCollator = (typeof Intl !== "undefined" && typeof Intl.Collator === "function")
        ? new Intl.Collator(undefined, { numeric: true, sensitivity: "base" })
        : null;

    var activePopover = null;
    var docEventsBound = false;

    function _parseNumber(raw) {
        if (raw === null || raw === undefined) return null;
        var s = String(raw).trim();
        if (!s) return null;
        var neg = false;
        if (s.length >= 3 && s.charAt(0) === "(" && s.charAt(s.length - 1) === ")") {
            neg = true;
            s = s.slice(1, -1).trim();
        }
        if (s.charAt(0) === "-") {
            neg = !neg;
            s = s.slice(1).trim();
        } else if (s.charAt(0) === "+") {
            s = s.slice(1).trim();
        }
        if (/^[\$\u20AC\u00A3\u00A5]/.test(s)) {
            s = s.slice(1).trim();
            if (s.charAt(0) === "-") {
                neg = !neg;
                s = s.slice(1).trim();
            } else if (s.charAt(0) === "+") {
                s = s.slice(1).trim();
            }
        }
        if (s.length > 0 && s.charAt(s.length - 1) === "%") {
            s = s.slice(0, -1).trim();
        }
        if (!s || /\s/.test(s)) return null;
        if (!/^(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d*)?$|^\.\d+$/.test(s)) {
            return null;
        }
        var num = Number(s.replace(/,/g, ""));
        if (!isFinite(num)) return null;
        return neg ? -num : num;
    }

    function _validCalendarDate(y, m, d, hh, mm, ss) {
        if (m < 1 || m > 12 || d < 1 || d > 31) return null;
        if (hh < 0 || hh > 23 || mm < 0 || mm > 59 || ss < 0 || ss > 59) return null;
        var dt = new Date(Date.UTC(y, m - 1, d, hh, mm, ss));
        if (dt.getUTCFullYear() !== y || (dt.getUTCMonth() + 1) !== m || dt.getUTCDate() !== d) {
            return null;
        }
        return dt.getTime();
    }

    function _parseDate(raw) {
        if (raw === null || raw === undefined) return null;
        var s = String(raw).trim();
        if (!s) return null;

        var mIso = s.match(/^(\d{4})[-\/](\d{1,2})[-\/](\d{1,2})(?:[T\s]+(\d{1,2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$/);
        if (mIso) {
            var y = parseInt(mIso[1], 10);
            var mo = parseInt(mIso[2], 10);
            var d = parseInt(mIso[3], 10);
            var hh = mIso[4] !== undefined ? parseInt(mIso[4], 10) : 0;
            var mi = mIso[5] !== undefined ? parseInt(mIso[5], 10) : 0;
            var se = mIso[6] !== undefined ? parseInt(mIso[6], 10) : 0;
            var baseTs = _validCalendarDate(y, mo, d, hh, mi, se);
            if (baseTs === null) return null;
            if (mIso[7]) {
                var parsed = Date.parse(s.replace(/\//g, "-"));
                if (!isNaN(parsed)) return parsed;
            }
            return baseTs;
        }

        var mUs = s.match(/^(\d{1,2})\/(\d{1,2})\/(\d{2,4})(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\s*(AM|PM))?)?$/i);
        if (mUs) {
            var mo2 = parseInt(mUs[1], 10);
            var d2 = parseInt(mUs[2], 10);
            var y2 = parseInt(mUs[3], 10);
            if (mUs[3].length === 2) {
                y2 = y2 < 70 ? 2000 + y2 : 1900 + y2;
            }
            var hh2 = mUs[4] !== undefined ? parseInt(mUs[4], 10) : 0;
            var mi2 = mUs[5] !== undefined ? parseInt(mUs[5], 10) : 0;
            var se2 = mUs[6] !== undefined ? parseInt(mUs[6], 10) : 0;
            if (mUs[7]) {
                var ap = mUs[7].toUpperCase();
                if (hh2 < 1 || hh2 > 12) return null;
                if (ap === "PM" && hh2 < 12) hh2 += 12;
                if (ap === "AM" && hh2 === 12) hh2 = 0;
            }
            return _validCalendarDate(y2, mo2, d2, hh2, mi2, se2);
        }

        return null;
    }

    function _detectColumnType(values) {
        var nonEmpty = 0;
        var numCount = 0;
        var dateCount = 0;
        for (var i = 0; i < values.length; i++) {
            var v = String(values[i] == null ? "" : values[i]).trim();
            if (!v) continue;
            nonEmpty++;
            if (_parseNumber(v) !== null) numCount++;
            else if (_parseDate(v) !== null) dateCount++;
        }
        if (nonEmpty === 0) return "text";
        if (numCount / nonEmpty >= 0.8) return "number";
        if (dateCount / nonEmpty >= 0.8) return "date";
        return "text";
    }

    function _naturalCompare(a, b) {
        if (textCollator) return textCollator.compare(a, b);
        var al = a.toLowerCase();
        var bl = b.toLowerCase();
        return al < bl ? -1 : (al > bl ? 1 : 0);
    }

    function _compareCells(aRaw, bRaw, colType, dir) {
        var a = String(aRaw == null ? "" : aRaw).trim();
        var b = String(bRaw == null ? "" : bRaw).trim();
        if (a === "" && b === "") return 0;
        if (a === "") return 1;
        if (b === "") return -1;

        var sign = dir === "desc" ? -1 : 1;
        if (colType === "number") {
            var na = _parseNumber(a);
            var nb = _parseNumber(b);
            if (na !== null && nb !== null) {
                if (na !== nb) return (na < nb ? -1 : 1) * sign;
                return 0;
            }
            if (na !== null) return -1;
            if (nb !== null) return 1;
        } else if (colType === "date") {
            var da = _parseDate(a);
            var db = _parseDate(b);
            if (da !== null && db !== null) {
                if (da !== db) return (da < db ? -1 : 1) * sign;
                return 0;
            }
            if (da !== null) return -1;
            if (db !== null) return 1;
        }
        return _naturalCompare(a, b) * sign;
    }

    function _matchesQuery(cellText, query) {
        var q = String(query == null ? "" : query).trim().toLowerCase();
        if (!q) return true;
        var hay = String(cellText == null ? "" : cellText).toLowerCase();
        var branches = q.split("|");
        var hasValidBranch = false;
        for (var i = 0; i < branches.length; i++) {
            var br = branches[i].trim();
            if (!br) continue;
            hasValidBranch = true;
            var tokens = br.split(/\s+/);
            var hasNeg = false;
            for (var k = 0; k < tokens.length; k++) {
                if (tokens[k].charAt(0) === "!" && tokens[k].length > 1) {
                    hasNeg = true;
                    break;
                }
            }
            if (!hasNeg) {
                if (hay.indexOf(br) !== -1) return true;
            } else {
                var allOk = true;
                for (var t = 0; t < tokens.length; t++) {
                    var tok = tokens[t];
                    if (!tok) continue;
                    if (tok.charAt(0) === "!" && tok.length > 1) {
                        if (hay.indexOf(tok.slice(1)) !== -1) {
                            allOk = false;
                            break;
                        }
                    } else if (hay.indexOf(tok) === -1) {
                        allOk = false;
                        break;
                    }
                }
                if (allOk) return true;
            }
        }
        return !hasValidBranch;
    }

    function _csvEscape(val) {
        var s = String(val == null ? "" : val);
        if (/[",\r\n]/.test(s)) {
            return '"' + s.replace(/"/g, '""') + '"';
        }
        return s;
    }

    function _serializeCsv(headers, rows) {
        var lines = [];
        lines.push(headers.map(_csvEscape).join(","));
        for (var i = 0; i < rows.length; i++) {
            var row = rows[i];
            var out = [];
            for (var c = 0; c < headers.length; c++) {
                out.push(_csvEscape(c < row.length ? row[c] : ""));
            }
            lines.push(out.join(","));
        }
        return lines.join("\n");
    }

    function _mdEscapeCell(val) {
        return String(val == null ? "" : val)
            .replace(/\|/g, "\\|")
            .replace(/\r?\n/g, "<br>");
    }

    function _padCell(s, width, align) {
        var gap = width - s.length;
        if (gap <= 0) return s;
        if (align === "right") return new Array(gap + 1).join(" ") + s;
        if (align === "center") {
            var leftPad = Math.floor(gap / 2);
            var rightPad = gap - leftPad;
            return new Array(leftPad + 1).join(" ") + s + new Array(rightPad + 1).join(" ");
        }
        return s + new Array(gap + 1).join(" ");
    }

    function _serializeMarkdown(headers, aligns, rows) {
        var numCols = headers.length;
        var normHeaders = [];
        var widths = [];
        for (var c = 0; c < numCols; c++) {
            var h = _mdEscapeCell(headers[c]);
            normHeaders.push(h);
            widths.push(Math.max(3, h.length));
        }
        var normRows = [];
        for (var r = 0; r < rows.length; r++) {
            var rowOut = [];
            for (var col = 0; col < numCols; col++) {
                var cell = _mdEscapeCell(col < rows[r].length ? rows[r][col] : "");
                rowOut.push(cell);
                if (cell.length > widths[col]) widths[col] = cell.length;
            }
            normRows.push(rowOut);
        }
        var formatLine = function(vals) {
            var parts = [];
            for (var idx = 0; idx < numCols; idx++) {
                parts.push(_padCell(vals[idx], widths[idx], aligns[idx] || "left"));
            }
            return "| " + parts.join(" | ") + " |";
        };
        var sepParts = [];
        for (var j = 0; j < numCols; j++) {
            var al = aligns[j] || "left";
            var w = widths[j];
            if (al === "center") {
                sepParts.push(":" + new Array(Math.max(2, w - 1)).join("-") + ":");
            } else if (al === "right") {
                sepParts.push(new Array(Math.max(2, w)).join("-") + ":");
            } else {
                sepParts.push(new Array(w + 1).join("-"));
            }
        }
        var lines = [formatLine(normHeaders), "| " + sepParts.join(" | ") + " |"];
        for (var k = 0; k < normRows.length; k++) {
            lines.push(formatLine(normRows[k]));
        }
        return lines.join("\n");
    }

    function _copyText(text, onDone) {
        if (typeof navigator !== "undefined" && navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text).then(onDone, function() {
                _copyTextFallback(text, onDone);
            });
            return;
        }
        _copyTextFallback(text, onDone);
    }

    function _copyTextFallback(text, onDone) {
        if (typeof document === "undefined") return;
        var ta = document.createElement("textarea");
        ta.value = text;
        ta.setAttribute("readonly", "");
        ta.style.position = "fixed";
        ta.style.left = "-9999px";
        document.body.appendChild(ta);
        ta.select();
        try {
            document.execCommand("copy");
            if (onDone) onDone();
        } catch (e) {}
        document.body.removeChild(ta);
    }

    function closePopover() {
        if (activePopover && activePopover.parentNode) {
            activePopover.parentNode.removeChild(activePopover);
        }
        activePopover = null;
    }

    function _ensureGlobalEvents() {
        if (docEventsBound || typeof document === "undefined") return;
        docEventsBound = true;
        document.addEventListener("mousedown", function(ev) {
            if (!activePopover) return;
            var t = ev.target;
            if (activePopover.contains(t)) return;
            if (t && typeof t.closest === "function" && t.closest(".th-filter-btn")) return;
            closePopover();
        });
        document.addEventListener("keydown", function(ev) {
            if (ev.key === "Escape" && activePopover) {
                closePopover();
            }
        });
        if (typeof window !== "undefined") {
            window.addEventListener("resize", closePopover);
        }
    }

    function enhanceAll(rootEl, stateStore) {
        if (!rootEl || typeof document === "undefined") return;
        _ensureGlobalEvents();
        closePopover();

        var tables = rootEl.querySelectorAll("table");
        for (var idx = 0; idx < tables.length; idx++) {
            enhanceTable(tables[idx], idx, stateStore || null);
        }
    }

    function enhanceTable(table, tableIdx, stateStore) {
        if (!table || table.getAttribute("data-raps-enhanced") === "1") return;
        var thead = table.querySelector("thead");
        var tbody = table.querySelector("tbody");
        if (!thead || !tbody) return;

        var thList = thead.querySelectorAll("tr th");
        var bodyRows = tbody.querySelectorAll("tr");
        if (!thList.length || !bodyRows.length) return;

        table.setAttribute("data-raps-enhanced", "1");

        var headers = [];
        var aligns = [];
        var numCols = thList.length;
        for (var c = 0; c < numCols; c++) {
            headers.push((thList[c].textContent || "").trim());
            aligns.push((thList[c].style && thList[c].style.textAlign) ? thList[c].style.textAlign : "left");
        }

        var rowModels = [];
        for (var r = 0; r < bodyRows.length; r++) {
            var tr = bodyRows[r];
            var tds = tr.querySelectorAll("td, th");
            var vals = [];
            for (var ci = 0; ci < numCols; ci++) {
                vals.push(ci < tds.length ? (tds[ci].textContent || "").trim() : "");
            }
            rowModels.push({ origIndex: r, tr: tr, values: vals });
        }

        var colTypes = [];
        var distinctByCol = [];
        for (var col = 0; col < numCols; col++) {
            var colVals = [];
            var seen = Object.create(null);
            for (var r2 = 0; r2 < rowModels.length; r2++) {
                var val = rowModels[r2].values[col];
                colVals.push(val);
                if (!seen[val]) seen[val] = true;
            }
            var detected = _detectColumnType(colVals);
            colTypes.push(detected);
            var distinct = Object.keys(seen);
            distinct.sort(function(a, b) {
                return _compareCells(a, b, detected, "asc");
            });
            distinctByCol.push(distinct);
        }

        var stateKey = tableIdx + "::" + headers.join("\x1f");
        var state = (stateStore && stateStore[stateKey]) ? stateStore[stateKey] : {
            sorts: [],
            colFilters: {},
            globalQuery: ""
        };
        if (stateStore) stateStore[stateKey] = state;

        // Build wrapper & toolbar
        var container = document.createElement("div");
        container.className = "md-table-container";

        var toolbar = document.createElement("div");
        toolbar.className = "md-table-toolbar";

        var searchInput = document.createElement("input");
        searchInput.type = "search";
        searchInput.className = "md-table-search";
        searchInput.placeholder = "Filter rows (supports !negate, a|b)...";
        searchInput.value = state.globalQuery || "";

        var countSpan = document.createElement("span");
        countSpan.className = "md-table-count";

        var copyCsvBtn = document.createElement("button");
        copyCsvBtn.type = "button";
        copyCsvBtn.className = "md-table-btn";
        copyCsvBtn.textContent = "Copy CSV";

        var copyMdBtn = document.createElement("button");
        copyMdBtn.type = "button";
        copyMdBtn.className = "md-table-btn";
        copyMdBtn.textContent = "Copy MD";

        var resetBtn = document.createElement("button");
        resetBtn.type = "button";
        resetBtn.className = "md-table-btn md-table-reset";
        resetBtn.textContent = "Reset";

        toolbar.appendChild(searchInput);
        toolbar.appendChild(countSpan);
        toolbar.appendChild(copyCsvBtn);
        toolbar.appendChild(copyMdBtn);
        toolbar.appendChild(resetBtn);

        var scrollWrap = document.createElement("div");
        scrollWrap.className = "md-table-scroll";

        if (table.parentNode) {
            table.parentNode.insertBefore(container, table);
        }
        container.appendChild(toolbar);
        container.appendChild(scrollWrap);
        scrollWrap.appendChild(table);

        var emptyRow = document.createElement("tr");
        emptyRow.className = "md-table-empty";
        var emptyTd = document.createElement("td");
        emptyTd.colSpan = numCols;
        emptyTd.appendChild(document.createTextNode("No matching rows"));
        var emptyResetBtn = document.createElement("button");
        emptyResetBtn.type = "button";
        emptyResetBtn.className = "md-table-empty-reset";
        emptyResetBtn.textContent = "Reset filters";
        emptyTd.appendChild(emptyResetBtn);
        emptyRow.appendChild(emptyTd);

        var headerUI = [];
        for (var hIdx = 0; hIdx < numCols; hIdx++) {
            (function(cIdx) {
                var th = thList[cIdx];
                th.classList.add("raps-sortable");
                th.classList.add("raps-align-" + (aligns[cIdx] || "left"));

                var inner = document.createElement("div");
                inner.className = "th-inner";

                var sortBtn = document.createElement("button");
                sortBtn.type = "button";
                sortBtn.className = "th-sort-btn";
                sortBtn.title = "Click to sort (Shift+Click for multi-column sort)";

                var labelSpan = document.createElement("span");
                labelSpan.className = "th-label";
                while (th.firstChild) {
                    labelSpan.appendChild(th.firstChild);
                }

                var sortIcon = document.createElement("span");
                sortIcon.className = "th-sort-icon";
                sortIcon.textContent = "\u21C5";

                sortBtn.appendChild(labelSpan);
                sortBtn.appendChild(sortIcon);

                var filterBtn = document.createElement("button");
                filterBtn.type = "button";
                filterBtn.className = "th-filter-btn";
                filterBtn.title = "Filter & sort column";
                filterBtn.textContent = "\u25BE";

                inner.appendChild(sortBtn);
                inner.appendChild(filterBtn);
                th.appendChild(inner);

                sortBtn.addEventListener("click", function(ev) {
                    if (ev.target && typeof ev.target.closest === "function" && ev.target.closest("a")) {
                        return;
                    }
                    closePopover();
                    cycleSort(cIdx, ev.shiftKey);
                });

                filterBtn.addEventListener("click", function(ev) {
                    ev.stopPropagation();
                    openFilterPopover(cIdx, filterBtn);
                });

                headerUI.push({ th: th, sortIcon: sortIcon, filterBtn: filterBtn });
            })(hIdx);
        }

        function rowPassesColumn(row, cIdx) {
            var f = state.colFilters[cIdx];
            if (!f || !f.excluded || f.excluded.size === 0) return true;
            return !f.excluded.has(row.values[cIdx]);
        }

        function rowPassesGlobal(row) {
            if (!state.globalQuery || !state.globalQuery.trim()) return true;
            return _matchesQuery(row.values.join(" "), state.globalQuery);
        }

        function rowPassesAllExcept(row, skipColIdx) {
            if (!rowPassesGlobal(row)) return false;
            for (var c = 0; c < numCols; c++) {
                if (c === skipColIdx) continue;
                if (!rowPassesColumn(row, c)) return false;
            }
            return true;
        }

        var visibleModels = [];

        function render() {
            var activeSorts = state.sorts || [];
            var sorted = rowModels.slice();
            if (activeSorts.length > 0) {
                sorted.sort(function(ra, rb) {
                    for (var s = 0; s < activeSorts.length; s++) {
                        var item = activeSorts[s];
                        var cmp = _compareCells(ra.values[item.col], rb.values[item.col], colTypes[item.col], item.dir);
                        if (cmp !== 0) return cmp;
                    }
                    return ra.origIndex - rb.origIndex;
                });
            }

            visibleModels = [];
            while (tbody.firstChild) {
                tbody.removeChild(tbody.firstChild);
            }
            for (var i = 0; i < sorted.length; i++) {
                var rm = sorted[i];
                if (rowPassesAllExcept(rm, -1)) {
                    visibleModels.push(rm);
                    tbody.appendChild(rm.tr);
                }
            }
            if (visibleModels.length === 0) {
                tbody.appendChild(emptyRow);
            }

            var hasFilter = Boolean(state.globalQuery && state.globalQuery.trim());
            for (var c = 0; c < numCols; c++) {
                var ui = headerUI[c];
                var sortPos = -1;
                var sortDir = null;
                for (var s2 = 0; s2 < activeSorts.length; s2++) {
                    if (activeSorts[s2].col === c) {
                        sortPos = s2;
                        sortDir = activeSorts[s2].dir;
                        break;
                    }
                }
                while (ui.sortIcon.firstChild) {
                    ui.sortIcon.removeChild(ui.sortIcon.firstChild);
                }
                if (sortDir === "asc") {
                    ui.sortIcon.textContent = "\u25B2";
                    ui.sortIcon.classList.add("active");
                    ui.th.setAttribute("aria-sort", "ascending");
                } else if (sortDir === "desc") {
                    ui.sortIcon.textContent = "\u25BC";
                    ui.sortIcon.classList.add("active");
                    ui.th.setAttribute("aria-sort", "descending");
                } else {
                    ui.sortIcon.textContent = "\u21C5";
                    ui.sortIcon.classList.remove("active");
                    ui.th.setAttribute("aria-sort", "none");
                }
                if (sortPos !== -1 && activeSorts.length > 1) {
                    var rankEl = document.createElement("span");
                    rankEl.className = "th-sort-rank";
                    rankEl.textContent = String(sortPos + 1);
                    ui.sortIcon.appendChild(rankEl);
                }

                var colFiltered = Boolean(state.colFilters[c] && state.colFilters[c].excluded && state.colFilters[c].excluded.size > 0);
                if (colFiltered) hasFilter = true;
                ui.filterBtn.classList.toggle("active", colFiltered);
            }

            var total = rowModels.length;
            var shown = visibleModels.length;
            countSpan.textContent = (shown === total)
                ? (total + (total === 1 ? " row" : " rows"))
                : ("Showing " + shown + " / " + total + " rows");

            var anyActive = hasFilter || activeSorts.length > 0;
            resetBtn.classList.toggle("active", anyActive);
            resetBtn.style.display = anyActive ? "" : "none";
        }

        function cycleSort(cIdx, isShift) {
            var existingIdx = -1;
            for (var i = 0; i < state.sorts.length; i++) {
                if (state.sorts[i].col === cIdx) {
                    existingIdx = i;
                    break;
                }
            }
            var curDir = existingIdx !== -1 ? state.sorts[existingIdx].dir : null;
            var nextDir = curDir === null ? "asc" : (curDir === "asc" ? "desc" : null);

            if (isShift) {
                if (nextDir === null) {
                    if (existingIdx !== -1) state.sorts.splice(existingIdx, 1);
                } else if (existingIdx !== -1) {
                    state.sorts[existingIdx].dir = nextDir;
                } else {
                    state.sorts.push({ col: cIdx, dir: nextDir });
                }
            } else {
                state.sorts = nextDir ? [{ col: cIdx, dir: nextDir }] : [];
            }
            render();
        }

        function setSortExplicit(cIdx, dir) {
            state.sorts = dir ? [{ col: cIdx, dir: dir }] : [];
            render();
        }

        function resetAll() {
            closePopover();
            state.sorts = [];
            state.colFilters = {};
            state.globalQuery = "";
            searchInput.value = "";
            render();
        }

        function openFilterPopover(cIdx, anchorBtn) {
            var wasSame = activePopover && activePopover._rapsKey === (stateKey + "#" + cIdx);
            closePopover();
            if (wasSame) return;

            var pop = document.createElement("div");
            pop.className = "md-filter-popover";
            pop._rapsKey = stateKey + "#" + cIdx;

            var title = document.createElement("div");
            title.className = "md-fp-title";
            title.textContent = headers[cIdx] || ("Column " + (cIdx + 1));
            pop.appendChild(title);

            // Quick sort row
            var sortRow = document.createElement("div");
            sortRow.className = "md-fp-sort-row";
            var curSortDir = null;
            for (var si = 0; si < state.sorts.length; si++) {
                if (state.sorts[si].col === cIdx) {
                    curSortDir = state.sorts[si].dir;
                    break;
                }
            }

            var mkSortBtn = function(label, dirVal) {
                var b = document.createElement("button");
                b.type = "button";
                b.className = "md-fp-sort-btn";
                b.textContent = label;
                if ((dirVal === "asc" && curSortDir === "asc") || (dirVal === "desc" && curSortDir === "desc")) {
                    b.classList.add("active");
                }
                b.addEventListener("click", function() {
                    setSortExplicit(cIdx, dirVal);
                    closePopover();
                });
                return b;
            };
            sortRow.appendChild(mkSortBtn("Sort \u25B2", "asc"));
            sortRow.appendChild(mkSortBtn("Sort \u25BC", "desc"));
            sortRow.appendChild(mkSortBtn("Clear", null));
            pop.appendChild(sortRow);

            // Compute cross-filtered distinct counts
            var crossCounts = Object.create(null);
            for (var r = 0; r < rowModels.length; r++) {
                var rm = rowModels[r];
                if (rowPassesAllExcept(rm, cIdx)) {
                    var v = rm.values[cIdx];
                    crossCounts[v] = (crossCounts[v] || 0) + 1;
                }
            }

            var distinctVals = distinctByCol[cIdx];
            var curExcluded = (state.colFilters[cIdx] && state.colFilters[cIdx].excluded)
                ? state.colFilters[cIdx].excluded
                : new Set();
            var draftSelected = new Set();
            for (var dv = 0; dv < distinctVals.length; dv++) {
                if (!curExcluded.has(distinctVals[dv])) {
                    draftSelected.add(distinctVals[dv]);
                }
            }

            var fpSearch = document.createElement("input");
            fpSearch.type = "search";
            fpSearch.className = "md-fp-search";
            fpSearch.placeholder = "Search values (!negate, a|b)...";
            pop.appendChild(fpSearch);

            var actions = document.createElement("div");
            actions.className = "md-fp-actions";
            var selAllBtn = document.createElement("button");
            selAllBtn.type = "button";
            selAllBtn.className = "md-fp-link";
            selAllBtn.textContent = "Select All";
            var clrBtn = document.createElement("button");
            clrBtn.type = "button";
            clrBtn.className = "md-fp-link";
            clrBtn.textContent = "Clear";
            var invBtn = document.createElement("button");
            invBtn.type = "button";
            invBtn.className = "md-fp-link";
            invBtn.textContent = "Invert";
            var selInfo = document.createElement("span");
            selInfo.className = "md-fp-sel-info";

            actions.appendChild(selAllBtn);
            actions.appendChild(clrBtn);
            actions.appendChild(invBtn);
            actions.appendChild(selInfo);
            pop.appendChild(actions);

            var listEl = document.createElement("div");
            listEl.className = "md-fp-list";
            pop.appendChild(listEl);

            var visibleMatchingVals = [];

            function updateSelInfo() {
                selInfo.textContent = draftSelected.size + "/" + distinctVals.length;
            }

            function renderChecklist() {
                var q = fpSearch.value || "";
                visibleMatchingVals = [];
                while (listEl.firstChild) listEl.removeChild(listEl.firstChild);

                for (var i = 0; i < distinctVals.length; i++) {
                    var val = distinctVals[i];
                    var displayLabel = val === "" ? "(Blank)" : val;
                    if (_matchesQuery(displayLabel, q)) {
                        visibleMatchingVals.push(val);
                    }
                }

                if (visibleMatchingVals.length === 0) {
                    var noItem = document.createElement("div");
                    noItem.className = "md-fp-cap-hint";
                    noItem.textContent = "No matching values";
                    listEl.appendChild(noItem);
                    updateSelInfo();
                    return;
                }

                var renderCount = Math.min(visibleMatchingVals.length, MAX_POPOVER_OPTIONS);
                for (var j = 0; j < renderCount; j++) {
                    (function(val) {
                        var cnt = crossCounts[val] || 0;
                        var item = document.createElement("label");
                        item.className = "md-fp-item" + (cnt === 0 ? " zero" : "");
                        var cb = document.createElement("input");
                        cb.type = "checkbox";
                        cb.checked = draftSelected.has(val);
                        cb.addEventListener("change", function() {
                            if (cb.checked) draftSelected.add(val);
                            else draftSelected.delete(val);
                            updateSelInfo();
                        });
                        var lbl = document.createElement("span");
                        lbl.className = "md-fp-label";
                        lbl.textContent = val === "" ? "(Blank)" : val;
                        lbl.title = lbl.textContent;
                        var cntEl = document.createElement("span");
                        cntEl.className = "md-fp-count";
                        cntEl.textContent = "(" + cnt + ")";

                        item.appendChild(cb);
                        item.appendChild(lbl);
                        item.appendChild(cntEl);
                        listEl.appendChild(item);
                    })(visibleMatchingVals[j]);
                }

                if (visibleMatchingVals.length > MAX_POPOVER_OPTIONS) {
                    var hint = document.createElement("div");
                    hint.className = "md-fp-cap-hint";
                    hint.textContent = "Showing " + MAX_POPOVER_OPTIONS + " of " + visibleMatchingVals.length + " values — refine search";
                    listEl.appendChild(hint);
                }
                updateSelInfo();
            }

            function commitSelectionAndClose() {
                var excluded = new Set();
                for (var i = 0; i < distinctVals.length; i++) {
                    if (!draftSelected.has(distinctVals[i])) {
                        excluded.add(distinctVals[i]);
                    }
                }
                if (excluded.size === 0) {
                    delete state.colFilters[cIdx];
                } else {
                    state.colFilters[cIdx] = { excluded: excluded };
                }
                closePopover();
                render();
            }

            selAllBtn.addEventListener("click", function() {
                for (var i = 0; i < visibleMatchingVals.length; i++) {
                    draftSelected.add(visibleMatchingVals[i]);
                }
                renderChecklist();
            });

            clrBtn.addEventListener("click", function() {
                for (var i = 0; i < visibleMatchingVals.length; i++) {
                    draftSelected.delete(visibleMatchingVals[i]);
                }
                renderChecklist();
            });

            invBtn.addEventListener("click", function() {
                for (var i = 0; i < visibleMatchingVals.length; i++) {
                    var v = visibleMatchingVals[i];
                    if (draftSelected.has(v)) draftSelected.delete(v);
                    else draftSelected.add(v);
                }
                renderChecklist();
            });

            fpSearch.addEventListener("input", renderChecklist);
            fpSearch.addEventListener("keydown", function(ev) {
                if (ev.key === "Enter") {
                    ev.preventDefault();
                    if ((fpSearch.value || "").trim()) {
                        draftSelected.clear();
                        for (var i = 0; i < visibleMatchingVals.length; i++) {
                            draftSelected.add(visibleMatchingVals[i]);
                        }
                    }
                    commitSelectionAndClose();
                } else if (ev.key === "Escape") {
                    closePopover();
                }
            });

            var footer = document.createElement("div");
            footer.className = "md-fp-footer";

            var resetColBtn = document.createElement("button");
            resetColBtn.type = "button";
            resetColBtn.className = "md-table-btn";
            resetColBtn.textContent = "Reset Column";
            resetColBtn.addEventListener("click", function() {
                delete state.colFilters[cIdx];
                closePopover();
                render();
            });

            var rightFoot = document.createElement("div");
            rightFoot.className = "md-fp-footer-right";

            var cancelBtn = document.createElement("button");
            cancelBtn.type = "button";
            cancelBtn.className = "md-table-btn";
            cancelBtn.textContent = "Cancel";
            cancelBtn.addEventListener("click", closePopover);

            var applyBtn = document.createElement("button");
            applyBtn.type = "button";
            applyBtn.className = "md-table-btn active";
            applyBtn.textContent = "Apply";
            applyBtn.addEventListener("click", commitSelectionAndClose);

            rightFoot.appendChild(cancelBtn);
            rightFoot.appendChild(applyBtn);
            footer.appendChild(resetColBtn);
            footer.appendChild(rightFoot);
            pop.appendChild(footer);

            document.body.appendChild(pop);
            activePopover = pop;
            renderChecklist();

            // Anchor popover to button, clamped inside viewport
            var rect = anchorBtn.getBoundingClientRect();
            var popW = pop.offsetWidth || 268;
            var popH = pop.offsetHeight || 320;
            var left = Math.min(rect.left, window.innerWidth - popW - 10);
            left = Math.max(8, left);
            var top = rect.bottom + 4;
            if (top + popH > window.innerHeight - 8 && rect.top - popH - 4 > 8) {
                top = rect.top - popH - 4;
            }
            pop.style.left = left + "px";
            pop.style.top = top + "px";
            fpSearch.focus();
        }

        searchInput.addEventListener("input", function() {
            state.globalQuery = searchInput.value || "";
            render();
        });
        searchInput.addEventListener("keydown", function(ev) {
            if (ev.key === "Escape") {
                state.globalQuery = "";
                searchInput.value = "";
                render();
                searchInput.blur();
            }
        });

        resetBtn.addEventListener("click", resetAll);
        emptyResetBtn.addEventListener("click", resetAll);

        copyCsvBtn.addEventListener("click", function() {
            var rows = visibleModels.map(function(rm) { return rm.values; });
            var csvText = _serializeCsv(headers, rows);
            _copyText(csvText, function() {
                copyCsvBtn.textContent = "Copied CSV!";
                setTimeout(function() { copyCsvBtn.textContent = "Copy CSV"; }, 1200);
            });
        });

        copyMdBtn.addEventListener("click", function() {
            var rows = visibleModels.map(function(rm) { return rm.values; });
            var mdText = _serializeMarkdown(headers, aligns, rows);
            _copyText(mdText, function() {
                copyMdBtn.textContent = "Copied MD!";
                setTimeout(function() { copyMdBtn.textContent = "Copy MD"; }, 1200);
            });
        });

        render();
    }

    var api = {
        enhanceAll: enhanceAll,
        enhanceTable: enhanceTable,
        closePopover: closePopover,
        _parseNumber: _parseNumber,
        _parseDate: _parseDate,
        _detectColumnType: _detectColumnType,
        _compareCells: _compareCells,
        _matchesQuery: _matchesQuery,
        _serializeCsv: _serializeCsv,
        _serializeMarkdown: _serializeMarkdown
    };

    root.RapsTableTools = api;
    if (typeof module !== "undefined" && module.exports) {
        module.exports = api;
    }
})(typeof window !== "undefined" ? window : globalThis);
"""
