# -*- coding: utf-8 -*-
"""Shared HTML5/CSS/JS shell for RapscallionMarkdown browser preview & HTML export.

Provides a single source of truth for the live SSE browser preview (`md_server.py`)
and exported standalone HTML5 documents (`md_parser.py`), keeping live-sync logic
strictly scoped to live mode and standalone Save-HTML logic strictly scoped to export mode.
"""

import html
import re
from typing import Dict

from .md_table_tools import TABLE_INTERACTIVE_CSS, TABLE_INTERACTIVE_JS


_LIVE_ONLY_CSS = r"""
.status-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: #3fb950;
    flex-shrink: 0;
}
.status-dot.disconnected { background: #f85149; }
.active-line-highlight {
    --jump-end-bg: color-mix(in srgb, var(--accent) 10%, transparent);
    background: var(--jump-end-bg);
    border-left: 3px solid var(--accent);
    padding-left: 10px;
    border-radius: 4px;
}
tr.active-line-highlight {
    border-left: none;
    padding-left: 0;
    border-radius: 0;
    background: transparent;
}
tr.active-line-highlight > td,
tr.active-line-highlight > th {
    background: color-mix(in srgb, var(--accent) 14%, transparent);
}
tr.active-line-highlight > td:first-child,
tr.active-line-highlight > th:first-child {
    box-shadow: inset 3px 0 0 var(--accent);
}
"""

_COMMON_CSS = r"""
:root {
    --content-max: 880px;
    --bg: #ffffff;
    --fg: #1f2328;
    --muted: #656d76;
    --border: #d0d7de;
    --code-bg: #f6f8fa;
    --accent: #0969da;
    --quote-bg: #f6f8fa;
    --note: #0969da;
    --tip: #1a7f37;
    --important: #8250df;
    --warning: #9a6700;
    --caution: #cf222e;
}
@media (prefers-color-scheme: dark) {
    :root:not([data-theme="light"]) {
        --bg: #0d1117;
        --fg: #e6edf3;
        --muted: #8b949e;
        --border: #30363d;
        --code-bg: #161b22;
        --accent: #58a6ff;
        --quote-bg: #161b22;
        --note: #58a6ff;
        --tip: #3fb950;
        --important: #a371f7;
        --warning: #d29922;
        --caution: #f85149;
    }
}
:root[data-theme="dark"] {
    --bg: #0d1117;
    --fg: #e6edf3;
    --muted: #8b949e;
    --border: #30363d;
    --code-bg: #161b22;
    --accent: #58a6ff;
    --quote-bg: #161b22;
    --note: #58a6ff;
    --tip: #3fb950;
    --important: #a371f7;
    --warning: #d29922;
    --caution: #f85149;
}
* { box-sizing: border-box; }
body {
    margin: 0;
    background: var(--bg);
    color: var(--fg);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    line-height: 1.65;
}
.topbar {
    position: sticky;
    top: 0;
    z-index: 20;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 10px 20px;
    background: var(--bg);
    border-bottom: 1px solid var(--border);
    font-size: 13px;
}
.topbar-left {
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
}
.doc-title {
    font-weight: 600;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
.topbar-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-shrink: 0;
}
.btn {
    background: var(--code-bg);
    color: var(--fg);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 12px;
    cursor: pointer;
}
.btn:hover { border-color: var(--accent); }
.btn.active { border-color: var(--accent); color: var(--accent); }
.btn[hidden] { display: none; }
.layout { display: flex; align-items: flex-start; }
.toc-panel {
    width: 240px;
    flex-shrink: 0;
    position: sticky;
    top: 44px;
    height: calc(100vh - 44px);
    overflow-y: auto;
    border-right: 1px solid var(--border);
    padding: 16px 12px;
    font-size: 12.5px;
    display: none;
}
.toc-panel.open { display: block; }
.toc-heading {
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    color: var(--muted);
    margin-bottom: 8px;
    letter-spacing: 0.04em;
}
.toc-item {
    display: block;
    color: var(--fg);
    padding: 3px 6px;
    border-radius: 4px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
.toc-item:hover { background: var(--code-bg); color: var(--accent); text-decoration: none; }
.toc-item.active {
    background: color-mix(in srgb, var(--accent) 12%, transparent);
    color: var(--accent);
    font-weight: 600;
    box-shadow: inset 2px 0 0 var(--accent);
}
.toc-item.lvl-2 { padding-left: 14px; }
.toc-item.lvl-3 { padding-left: 24px; }
.toc-item.lvl-4, .toc-item.lvl-5, .toc-item.lvl-6 { padding-left: 34px; }
main {
    flex: 1;
    min-width: 0;
    max-width: none;
    margin: 0;
    padding: 28px 28px 64px;
}
h1, h2, h3, h4, h5, h6 {
    margin-top: 1.5em;
    margin-bottom: 0.5em;
    font-weight: 600;
    line-height: 1.25;
}
h1, h2 {
    padding-bottom: 0.3em;
    border-bottom: 1px solid var(--border);
}
main [id] {
    scroll-margin-top: 60px;
}
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
code {
    font-family: ui-monospace, SFMono-Regular, Consolas, "Liberation Mono", Menlo, monospace;
    font-size: 0.88em;
    background: var(--code-bg);
    padding: 0.15em 0.38em;
    border-radius: 4px;
}
.code-block {
    background: var(--code-bg);
    border: 1px solid var(--border);
    border-radius: 8px;
    margin: 14px 0;
    overflow: hidden;
}
.code-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 6px 12px;
    border-bottom: 1px solid var(--border);
    font-size: 12px;
    color: var(--muted);
}
.copy-btn {
    background: transparent;
    color: var(--muted);
    border: 1px solid var(--border);
    border-radius: 4px;
    padding: 2px 8px;
    font-size: 11px;
    cursor: pointer;
}
.copy-btn:hover { color: var(--fg); border-color: var(--accent); }
.code-block pre {
    margin: 0;
    padding: 12px 14px;
    overflow-x: auto;
    font-size: 13.5px;
    line-height: 1.5;
}
.code-block pre code {
    background: transparent;
    padding: 0;
}
blockquote {
    margin: 14px 0;
    padding: 6px 16px;
    border-left: 4px solid var(--accent);
    background: var(--quote-bg);
    color: var(--muted);
    border-radius: 0 6px 6px 0;
}
.callout {
    margin: 14px 0;
    padding: 10px 14px;
    border-left: 4px solid var(--note);
    background: var(--quote-bg);
    border-radius: 0 6px 6px 0;
}
.callout-tip { border-left-color: var(--tip); }
.callout-important { border-left-color: var(--important); }
.callout-warning { border-left-color: var(--warning); }
.callout-caution { border-left-color: var(--caution); }
.callout-title {
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 0.04em;
    margin-bottom: 4px;
}
table {
    border-collapse: collapse;
    width: 100%;
    margin: 14px 0;
    display: block;
    overflow-x: auto;
}
th, td {
    border: 1px solid var(--border);
    padding: 8px 12px;
}
th {
    background: var(--code-bg);
    font-weight: 600;
}
ul, ol { padding-left: 24px; }
li.task-item {
    list-style: none;
    margin-left: -20px;
}
li.task-done > span {
    text-decoration: line-through;
    color: var(--muted);
}
img {
    max-width: 100%;
    height: auto;
    border-radius: 6px;
}
hr {
    border: none;
    border-top: 1px solid var(--border);
    margin: 24px 0;
}
@keyframes toc-jump-pulse {
    0% {
        background-color: color-mix(in srgb, var(--warning) 28%, transparent);
        box-shadow: -3px 0 0 0 var(--warning), 0 0 0 2px color-mix(in srgb, var(--warning) 28%, transparent);
    }
    35% {
        background-color: color-mix(in srgb, var(--warning) 20%, transparent);
        box-shadow: -3px 0 0 0 var(--warning), 0 0 0 1px color-mix(in srgb, var(--warning) 16%, transparent);
    }
    100% {
        background-color: var(--jump-end-bg, transparent);
        box-shadow: 0 0 0 0 transparent;
    }
}
.toc-jump-flash {
    border-radius: 4px;
    animation: toc-jump-pulse 1.8s ease-out;
}
@media (prefers-reduced-motion: reduce) {
    .toc-jump-flash {
        animation: none;
        background-color: color-mix(in srgb, var(--warning) 22%, transparent);
        box-shadow: -3px 0 0 0 var(--warning);
    }
}
main > :not(.md-table-container):not(table) {
    max-width: var(--content-max);
    margin-left: auto;
    margin-right: auto;
}
main > table {
    width: fit-content;
    min-width: min(var(--content-max), 100%);
    max-width: 100%;
    margin-left: auto;
    margin-right: auto;
}
:root[data-width="full"] main > * {
    max-width: none;
}
:root[data-width="full"] main > table {
    width: 100%;
}
"""

_JS_CORE_TEMPLATE = r"""(function() {
    var topbarEl = document.getElementById("topbar");
    var contentEl = document.getElementById("md-content");
    var titleEl = document.getElementById("doc-title");
    var tocBtn = document.getElementById("toc-btn");
    var tocPanel = document.getElementById("toc-panel");
    var tocList = document.getElementById("toc-list");
    var widthBtn = document.getElementById("width-btn");
    var themeBtn = document.getElementById("theme-btn");
__JS_MODE_REFS__
    var fullWidth = false;
    var tocPreferredOpen = __DEFAULT_TOC_OPEN__;
    var hasToc = false;
    var tocHeadings = [];
    var tocItems = [];
    var tocIndexById = {};
    var activeTocIdx = -1;
    var jumpFlashTimer = null;
    var jumpFlashEl = null;
    var scrollSpyLockUntil = 0;
    var scrollSpyRaf = null;
    var SCROLL_SPY_LOCK_MS = 900;
    var themes = ["auto", "light", "dark"];
    var themeIdx = 0;
__JS_MODE_STATE__

    try {
        var savedTheme = localStorage.getItem("raps_md_theme");
        if (savedTheme && themes.indexOf(savedTheme) !== -1) {
            themeIdx = themes.indexOf(savedTheme);
            applyTheme(savedTheme);
        }
        var savedToc = localStorage.getItem("raps_md_toc");
        if (savedToc === "1") {
            tocPreferredOpen = true;
        } else if (savedToc === "0") {
            tocPreferredOpen = false;
        }
        if (localStorage.getItem("raps_md_width") === "full") {
            fullWidth = true;
            applyWidth(true);
        }
__JS_MODE_STORAGE__
    } catch (e) {}

    function applyWidth(isFull) {
        fullWidth = Boolean(isFull);
        if (fullWidth) {
            document.documentElement.setAttribute("data-width", "full");
        } else {
            document.documentElement.removeAttribute("data-width");
        }
        widthBtn.textContent = "Width: " + (fullWidth ? "Full" : "Reading");
        widthBtn.classList.toggle("active", fullWidth);
    }

    function applyTheme(mode) {
        if (mode === "auto") {
            document.documentElement.removeAttribute("data-theme");
        } else {
            document.documentElement.setAttribute("data-theme", mode);
        }
        themeBtn.textContent = "Theme: " + mode.charAt(0).toUpperCase() + mode.slice(1);
    }

    function syncTocVisibility() {
        var showPanel = hasToc && tocPreferredOpen;
        tocBtn.hidden = !hasToc;
        tocPanel.classList.toggle("open", showPanel);
        tocBtn.classList.toggle("active", showPanel);
        tocBtn.setAttribute("aria-expanded", showPanel ? "true" : "false");
    }

    tocBtn.addEventListener("click", function() {
        if (!hasToc) return;
        tocPreferredOpen = !tocPreferredOpen;
        syncTocVisibility();
        try { localStorage.setItem("raps_md_toc", tocPreferredOpen ? "1" : "0"); } catch (e) {}
    });

    widthBtn.addEventListener("click", function() {
        applyWidth(!fullWidth);
        try { localStorage.setItem("raps_md_width", fullWidth ? "full" : "reading"); } catch (e) {}
    });

    themeBtn.addEventListener("click", function() {
        themeIdx = (themeIdx + 1) % themes.length;
        var mode = themes[themeIdx];
        applyTheme(mode);
        try { localStorage.setItem("raps_md_theme", mode); } catch (e) {}
    });

    function clearJumpFlash() {
        if (jumpFlashTimer !== null) {
            clearTimeout(jumpFlashTimer);
            jumpFlashTimer = null;
        }
        if (jumpFlashEl) {
            jumpFlashEl.classList.remove("toc-jump-flash");
            jumpFlashEl = null;
        }
    }

    function flashJumpTarget(target) {
        clearJumpFlash();
        if (!target) return;
        void target.offsetWidth;
        target.classList.add("toc-jump-flash");
        jumpFlashEl = target;
        jumpFlashTimer = setTimeout(function() {
            if (jumpFlashEl === target) {
                target.classList.remove("toc-jump-flash");
                jumpFlashEl = null;
            }
            jumpFlashTimer = null;
        }, 1850);
    }

    function scrollTocItemIntoView(item) {
        if (!item || !tocPanel || !tocPanel.classList.contains("open")) return;
        if (typeof item.getBoundingClientRect !== "function" || typeof tocPanel.getBoundingClientRect !== "function") return;
        var panelRect = tocPanel.getBoundingClientRect();
        var itemRect = item.getBoundingClientRect();
        if (!panelRect || !itemRect || !panelRect.height) return;
        var pad = 12;
        if (itemRect.top < panelRect.top + pad) {
            tocPanel.scrollTop = Math.max(0, tocPanel.scrollTop - ((panelRect.top + pad) - itemRect.top));
        } else if (itemRect.bottom > panelRect.bottom - pad) {
            tocPanel.scrollTop += itemRect.bottom - (panelRect.bottom - pad);
        }
    }

    function setActiveTocIndex(idx, keepVisible) {
        var nextIdx = (typeof idx === "number" && idx >= 0 && idx < tocItems.length) ? idx : -1;
        if (nextIdx === activeTocIdx) {
            if (keepVisible && nextIdx >= 0) {
                scrollTocItemIntoView(tocItems[nextIdx]);
            }
            return;
        }
        if (activeTocIdx >= 0 && tocItems[activeTocIdx]) {
            tocItems[activeTocIdx].classList.remove("active");
            tocItems[activeTocIdx].removeAttribute("aria-current");
        }
        activeTocIdx = nextIdx;
        if (activeTocIdx >= 0) {
            var item = tocItems[activeTocIdx];
            item.classList.add("active");
            item.setAttribute("aria-current", "location");
            if (keepVisible) {
                scrollTocItemIntoView(item);
            }
        }
    }

    function getActivationTopOffset() {
        var barH = 44;
        if (topbarEl && typeof topbarEl.getBoundingClientRect === "function") {
            var r = topbarEl.getBoundingClientRect();
            if (r && r.height > 0) barH = r.height;
        }
        return barH + 24;
    }

    function computeScrollSpyIndex() {
        if (!tocHeadings.length) return -1;
        var topOffset = getActivationTopOffset();
        var docEl = document.documentElement;
        var winH = typeof window.innerHeight === "number" ? window.innerHeight : 0;
        var scrollY = typeof window.scrollY === "number" ? window.scrollY : 0;
        var scrollH = (docEl && typeof docEl.scrollHeight === "number") ? docEl.scrollHeight : 0;
        var maxScroll = Math.max(0, scrollH - winH);

        var activationY = topOffset;
        if (maxScroll > 0 && winH > topOffset) {
            var remaining = Math.max(0, maxScroll - scrollY);
            var tailSpan = Math.min(maxScroll, Math.max(1, winH * 0.65));
            if (remaining < tailSpan) {
                var progress = 1 - (remaining / tailSpan);
                activationY = topOffset + progress * (winH - topOffset);
            }
        }

        var currentIdx = 0;
        for (var i = 0; i < tocHeadings.length; i++) {
            var h = tocHeadings[i];
            if (typeof h.getBoundingClientRect !== "function") continue;
            var rect = h.getBoundingClientRect();
            if (rect.top <= activationY) {
                currentIdx = i;
            }
        }
        return currentIdx;
    }

    function updateScrollSpy() {
        if (!hasToc || Date.now() < scrollSpyLockUntil) return;
        var nextIdx = computeScrollSpyIndex();
        if (nextIdx >= 0 && nextIdx !== activeTocIdx) {
            setActiveTocIndex(nextIdx, true);
        }
    }

    function onWindowScroll() {
        if (!hasToc) return;
        if (typeof window.requestAnimationFrame === "function") {
            if (scrollSpyRaf !== null) return;
            var ranSync = false;
            scrollSpyRaf = window.requestAnimationFrame(function() {
                ranSync = true;
                scrollSpyRaf = null;
                updateScrollSpy();
            });
            if (ranSync) scrollSpyRaf = null;
        } else {
            updateScrollSpy();
        }
    }

    function unlockScrollSpy() {
        scrollSpyLockUntil = 0;
    }

    if (typeof window.addEventListener === "function") {
        window.addEventListener("scroll", onWindowScroll, { passive: true });
        window.addEventListener("wheel", unlockScrollSpy, { passive: true });
        window.addEventListener("touchstart", unlockScrollSpy, { passive: true });
        window.addEventListener("scrollend", unlockScrollSpy, { passive: true });
    }

    function jumpToHeadingIndex(idx) {
        if (typeof idx !== "number" || idx < 0 || idx >= tocHeadings.length) return false;
        var target = tocHeadings[idx];
        if (!target) return false;
        scrollSpyLockUntil = Date.now() + SCROLL_SPY_LOCK_MS;
        target.scrollIntoView({ behavior: "smooth", block: "start" });
        flashJumpTarget(target);
        setActiveTocIndex(idx, true);
        return true;
    }

    function jumpToTarget(targetId) {
        if (!targetId) return false;
        if (Object.prototype.hasOwnProperty.call(tocIndexById, targetId)) {
            return jumpToHeadingIndex(tocIndexById[targetId]);
        }
        var target = document.getElementById(targetId);
        if (!target) return false;
        scrollSpyLockUntil = Date.now() + SCROLL_SPY_LOCK_MS;
        target.scrollIntoView({ behavior: "smooth", block: "start" });
        flashJumpTarget(target);
        return true;
    }

    function rebuildToc(skipActiveSync) {
        var prevActiveId = (activeTocIdx >= 0 && tocHeadings[activeTocIdx]) ? tocHeadings[activeTocIdx].id : null;
        tocList.innerHTML = "";
        tocHeadings = [];
        tocItems = [];
        tocIndexById = {};
        activeTocIdx = -1;
        var heads = contentEl.querySelectorAll("h1, h2, h3, h4, h5, h6");
        heads.forEach(function(h) {
            if (!h.id) return;
            var text = (h.textContent || "").trim();
            if (!text) return;
            var idx = tocHeadings.length;
            var lvl = h.tagName.substring(1);
            var a = document.createElement("a");
            a.className = "toc-item lvl-" + lvl;
            a.href = "#" + h.id;
            a.textContent = text;
            a.addEventListener("click", function(ev) {
                ev.preventDefault();
                jumpToHeadingIndex(idx);
            });
            tocList.appendChild(a);
            tocHeadings.push(h);
            tocItems.push(a);
            if (!Object.prototype.hasOwnProperty.call(tocIndexById, h.id)) {
                tocIndexById[h.id] = idx;
            }
        });
        hasToc = tocHeadings.length > 0;
        syncTocVisibility();
        if (hasToc && !skipActiveSync) {
            if (prevActiveId && Object.prototype.hasOwnProperty.call(tocIndexById, prevActiveId)) {
                setActiveTocIndex(tocIndexById[prevActiveId], false);
            } else {
                setActiveTocIndex(computeScrollSpyIndex(), false);
            }
        }
    }

    function fallbackCopyText(text, onDone) {
        try {
            var ta = document.createElement("textarea");
            ta.value = text;
            ta.setAttribute("readonly", "");
            ta.style.position = "fixed";
            ta.style.opacity = "0";
            ta.style.left = "-9999px";
            document.body.appendChild(ta);
            ta.select();
            var ok = typeof document.execCommand === "function" && document.execCommand("copy");
            document.body.removeChild(ta);
            if (ok && onDone) onDone();
        } catch (e) {}
    }

    function copyTextToClipboard(text, onDone) {
        if (typeof navigator !== "undefined" && navigator && navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
            navigator.clipboard.writeText(text).then(onDone, function() {
                fallbackCopyText(text, onDone);
            });
            return;
        }
        fallbackCopyText(text, onDone);
    }

    function bindInteractions() {
        var copyBtns = contentEl.querySelectorAll(".copy-btn");
        copyBtns.forEach(function(btn) {
            btn.addEventListener("click", function() {
                var block = typeof btn.closest === "function" ? btn.closest(".code-block") : btn.parentNode;
                var code = block && typeof block.querySelector === "function" ? block.querySelector("code") : null;
                if (!code) return;
                var rawCode = typeof code.innerText === "string" ? code.innerText : (code.textContent || "");
                copyTextToClipboard(rawCode, function() {
                    btn.textContent = "Copied!";
                    setTimeout(function() { btn.textContent = "Copy"; }, 1200);
                });
            });
        });

__JS_TASK_BINDING__

        var links = contentEl.querySelectorAll("a[href]");
        links.forEach(function(a) {
            var href = a.getAttribute("href") || "";
            if (href.charAt(0) === "#") {
                a.addEventListener("click", function(ev) {
                    if (jumpToTarget(href.substring(1))) {
                        ev.preventDefault();
                    }
                });
            }
        });

__JS_TABLE_HOOK__
    }

__JS_MODE_TAIL__
    rebuildToc();
    bindInteractions();
__JS_LIVE_SSE__
})();"""

_JS_LIVE_REFS = """    var dotEl = document.getElementById("status-dot");
    var syncBtn = document.getElementById("sync-btn");"""

_JS_LIVE_STATE = """    var syncScroll = true;
    var highlightCursor = true;
    var lastCursorLine = null;
    var lastDocTitle = "";"""

_JS_LIVE_STORAGE = """        var savedSync = localStorage.getItem("raps_md_sync");
        if (savedSync !== null) {
            syncScroll = savedSync === "1";
            updateSyncBtn();
        }"""

_JS_LIVE_TASK_BINDING = """        var checkboxes = contentEl.querySelectorAll(".task-checkbox");
        checkboxes.forEach(function(cb) {
            cb.addEventListener("change", function() {
                var line = parseInt(cb.getAttribute("data-line"), 10);
                if (!line) return;
                fetch("/action/toggle_task", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ line: line })
                });
            });
        });"""

_JS_LIVE_TAIL = """    function updateSyncBtn() {
        syncBtn.textContent = "Sync Scroll: " + (syncScroll ? "On" : "Off");
        syncBtn.classList.toggle("active", syncScroll);
    }

    syncBtn.addEventListener("click", function() {
        syncScroll = !syncScroll;
        updateSyncBtn();
        highlightAndScrollToLine(lastCursorLine, syncScroll);
        try { localStorage.setItem("raps_md_sync", syncScroll ? "1" : "0"); } catch (e) {}
    });

    function findTocIndexForLine(cursorLine) {
        if (!tocHeadings.length || !cursorLine) return -1;
        var bestIdx = -1;
        var bestLine = -1;
        var hasAnyLine = false;
        for (var i = 0; i < tocHeadings.length; i++) {
            var h = tocHeadings[i];
            var ln = parseInt(h.getAttribute("data-line"), 10);
            if (!isNaN(ln)) {
                hasAnyLine = true;
                if (ln <= cursorLine && ln >= bestLine) {
                    bestLine = ln;
                    bestIdx = i;
                }
            }
        }
        if (bestIdx >= 0) return bestIdx;
        return hasAnyLine ? 0 : -1;
    }

    function highlightAndScrollToLine(cursorLine, shouldScroll) {
        var nodes = contentEl.querySelectorAll("[data-line]");
        nodes.forEach(function(node) { node.classList.remove("active-line-highlight"); });
        if (!cursorLine || !syncScroll) return;
        var best = null;
        var bestLine = -1;
        nodes.forEach(function(node) {
            var ln = parseInt(node.getAttribute("data-line"), 10);
            if (ln <= cursorLine && ln >= bestLine) {
                bestLine = ln;
                best = node;
            }
        });
        if (hasToc) {
            var tocIdx = findTocIndexForLine(cursorLine);
            if (tocIdx >= 0) setActiveTocIndex(tocIdx, true);
        }
        if (best) {
            if (highlightCursor) best.classList.add("active-line-highlight");
            if (shouldScroll) {
                scrollSpyLockUntil = Date.now() + SCROLL_SPY_LOCK_MS;
                best.scrollIntoView({ behavior: "smooth", block: "center", inline: "nearest" });
            }
        }
    }
"""

_JS_LIVE_SSE = """
    var es = new EventSource("/events");
    es.onopen = function() {
        dotEl.classList.remove("disconnected");
        dotEl.title = "Connected to Sublime Text";
    };
    es.onerror = function() {
        dotEl.classList.add("disconnected");
        dotEl.title = "Disconnected from Sublime Text";
    };
    es.onmessage = function(ev) {
        try {
            var payload = JSON.parse(ev.data);
            if (typeof payload.sync_scroll === "boolean") {
                try {
                    if (localStorage.getItem("raps_md_sync") === null) {
                        syncScroll = payload.sync_scroll;
                        updateSyncBtn();
                    }
                } catch (e) {
                    syncScroll = payload.sync_scroll;
                    updateSyncBtn();
                }
            }
            if (typeof payload.highlight_cursor === "boolean") {
                highlightCursor = payload.highlight_cursor;
            }
            if (typeof payload.table_controls === "boolean") {
                tableControls = payload.table_controls;
            }
            if (payload.type === "cursor") {
                var moved = payload.cursor_line !== lastCursorLine;
                lastCursorLine = payload.cursor_line;
                highlightAndScrollToLine(payload.cursor_line, moved);
                return;
            }
            var docChanged = Boolean(payload.title && lastDocTitle && payload.title !== lastDocTitle);
            if (payload.title) {
                lastDocTitle = payload.title;
                titleEl.textContent = payload.title;
                document.title = payload.title + " - Rapscallion Markdown";
            }
            if (typeof payload.html === "string") {
                if (window.RapsTableTools) window.RapsTableTools.closePopover();
                clearJumpFlash();
                if (docChanged) {
                    activeTocIdx = -1;
                    tocPanel.scrollTop = 0;
                }
                contentEl.innerHTML = payload.html;
                rebuildToc(Boolean(syncScroll && payload.cursor_line));
                bindInteractions();
            }
            if (payload.cursor_line) {
                var moved2 = docChanged || payload.cursor_line !== lastCursorLine;
                lastCursorLine = payload.cursor_line;
                highlightAndScrollToLine(payload.cursor_line, !payload.initial && moved2);
            }
        } catch (e) {}
    };"""

_JS_STANDALONE_REFS = """    var saveBtn = document.getElementById("save-btn");
    var rawMainHtml = contentEl.innerHTML;"""

_JS_STANDALONE_STATE = """    var tasksDirty = false;
    var saveFileHandle = null;"""

_JS_STANDALONE_TASK_BINDING = """        var checkboxes = contentEl.querySelectorAll(".task-checkbox");
        if (saveBtn) {
            saveBtn.hidden = checkboxes.length === 0;
        }
        checkboxes.forEach(function(cb) {
            cb.addEventListener("change", function() {
                var li = typeof cb.closest === "function" ? cb.closest("li") : cb.parentNode;
                if (li && li.classList) {
                    li.classList.toggle("task-done", Boolean(cb.checked));
                }
                tasksDirty = true;
                updateSaveBtn();
            });
        });"""

_JS_STANDALONE_TAIL = r"""    function updateSaveBtn() {
        if (!saveBtn) return;
        saveBtn.textContent = tasksDirty ? "Save HTML \u2022" : "Save HTML";
        saveBtn.classList.toggle("active", tasksDirty);
    }

    function getSuggestedFilename() {
        try {
            var pathname = (typeof window.location !== "undefined" && window.location && window.location.pathname) ? window.location.pathname : "";
            var parts = pathname.split("/");
            var last = parts[parts.length - 1] || "";
            if (last && /\.(html?|xhtml)$/i.test(last)) {
                return decodeURIComponent(last);
            }
        } catch (e) {}
        var base = ((titleEl && titleEl.textContent) ? titleEl.textContent : "markdown_export").trim();
        base = base.replace(/\.(md|markdown)$/i, "").replace(/[\\/:*?"<>|]+/g, "_") || "markdown_export";
        return base + ".html";
    }

    function serializeStandaloneHtml() {
        var docRoot = document.documentElement;
        if (!docRoot || typeof docRoot.cloneNode !== "function") return "";

        var tmp = document.createElement("div");
        tmp.innerHTML = rawMainHtml;
        var liveBoxes = contentEl.querySelectorAll(".task-checkbox");
        var cleanBoxes = tmp.querySelectorAll(".task-checkbox");
        var count = Math.min(liveBoxes.length, cleanBoxes.length);
        for (var i = 0; i < count; i++) {
            var isChecked = Boolean(liveBoxes[i].checked);
            cleanBoxes[i].checked = isChecked;
            if (isChecked) {
                cleanBoxes[i].setAttribute("checked", "");
            } else {
                cleanBoxes[i].removeAttribute("checked");
            }
            var li = typeof cleanBoxes[i].closest === "function" ? cleanBoxes[i].closest("li") : cleanBoxes[i].parentNode;
            if (li && li.classList) {
                li.classList.toggle("task-done", isChecked);
            }
        }

        var docClone = docRoot.cloneNode(true);
        if (typeof docClone.removeAttribute === "function") {
            docClone.removeAttribute("data-theme");
            docClone.removeAttribute("data-width");
        }
        if (typeof docClone.querySelector === "function") {
            var cloneContent = docClone.querySelector("#md-content");
            if (cloneContent) cloneContent.innerHTML = tmp.innerHTML;
            var cloneSave = docClone.querySelector("#save-btn");
            if (cloneSave) {
                cloneSave.textContent = "Save HTML";
                cloneSave.classList.remove("active");
            }
        }
        if (typeof docClone.querySelectorAll === "function") {
__JS_SAVE_TABLE_CLEANUP__            docClone.querySelectorAll(".toc-jump-flash").forEach(function(el) {
                el.classList.remove("toc-jump-flash");
            });
            docClone.querySelectorAll("#toc-list a").forEach(function(a) {
                a.classList.remove("active");
                a.removeAttribute("aria-current");
            });
        }
        return "<!DOCTYPE html>\n" + (docClone.outerHTML || "");
    }

    function downloadHtmlBlob(htmlText, filename) {
        var blob = new Blob([htmlText], { type: "text/html;charset=utf-8" });
        var url = URL.createObjectURL(blob);
        var a = document.createElement("a");
        a.href = url;
        a.download = filename;
        a.style.display = "none";
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        setTimeout(function() { URL.revokeObjectURL(url); }, 1000);
    }

    function markSavedFeedback() {
        tasksDirty = false;
        if (!saveBtn) return;
        saveBtn.textContent = "Saved!";
        saveBtn.classList.remove("active");
        setTimeout(function() { updateSaveBtn(); }, 1400);
    }

    function saveStandaloneHtml() {
        var htmlText = serializeStandaloneHtml();
        if (!htmlText) return;
        var filename = getSuggestedFilename();
        if (typeof window.showSaveFilePicker === "function") {
            var pickerPromise = saveFileHandle
                ? Promise.resolve(saveFileHandle)
                : window.showSaveFilePicker({
                    suggestedName: filename,
                    types: [{ description: "HTML Document", accept: { "text/html": [".html", ".htm"] } }]
                });
            pickerPromise.then(function(handle) {
                saveFileHandle = handle;
                return handle.createWritable();
            }).then(function(writable) {
                return writable.write(htmlText).then(function() {
                    return writable.close();
                });
            }).then(function() {
                markSavedFeedback();
            }, function(err) {
                if (err && err.name === "AbortError") return;
                saveFileHandle = null;
                downloadHtmlBlob(htmlText, filename);
                markSavedFeedback();
            });
            return;
        }
        downloadHtmlBlob(htmlText, filename);
        markSavedFeedback();
    }

    if (saveBtn) {
        saveBtn.addEventListener("click", saveStandaloneHtml);
    }
"""

_JS_TABLE_HOOK = """        if (window.RapsTableTools) {
            window.RapsTableTools.closePopover();
            if (tableControls) {
                window.RapsTableTools.enhanceAll(contentEl, tableStateStore);
            }
        }"""

_HTML_SHELL_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>__PAGE_TITLE__</title>
<style>
__CSS_BODY__
</style>
</head>
<body>
<div id="topbar" class="topbar">
    <div class="topbar-left">
        __TOPBAR_STATUS_DOT__<span id="doc-title" class="doc-title">__DOC_TITLE__</span>
    </div>
    <div class="topbar-actions">
        __TOPBAR_SAVE_BTN__<button id="toc-btn" class="btn__TOC_BTN_ACTIVE__" type="button"__TOC_BTN_HIDDEN__>TOC</button>
        <button id="width-btn" class="btn" type="button" title="Toggle reading width vs full window width">Width: Reading</button>
        __TOPBAR_SYNC_BTN__<button id="theme-btn" class="btn" type="button">Theme: Auto</button>
    </div>
</div>
<div class="layout">
    <nav id="toc-panel" class="__TOC_PANEL_CLASS__">
        <div class="toc-heading">Table of Contents</div>
        <div id="toc-list">__TOC_LINKS__</div>
    </nav>
    <main id="md-content">__MAIN_HTML__</main>
</div>
<script>
__TABLE_JS____SHELL_JS__
</script>
</body>
</html>
"""

_JS_PLACEHOLDER_RE = re.compile(
    r"__JS_MODE_REFS__|__DEFAULT_TOC_OPEN__|__JS_MODE_STATE__|__JS_MODE_STORAGE__|"
    r"__JS_TASK_BINDING__|__JS_TABLE_HOOK__|__JS_MODE_TAIL__|__JS_LIVE_SSE__"
)

_HTML_PLACEHOLDER_RE = re.compile(
    r"__PAGE_TITLE__|__CSS_BODY__|__TOPBAR_STATUS_DOT__|__DOC_TITLE__|"
    r"__TOPBAR_SAVE_BTN__|__TOC_BTN_ACTIVE__|__TOC_BTN_HIDDEN__|"
    r"__TOPBAR_SYNC_BTN__|__TOC_PANEL_CLASS__|__TOC_LINKS__|__MAIN_HTML__|"
    r"__TABLE_JS__|__SHELL_JS__"
)


def _build_css(live_mode: bool, include_table_assets: bool) -> str:
    parts = [_COMMON_CSS.strip("\n")]
    if live_mode:
        parts.append(_LIVE_ONLY_CSS.strip("\n"))
    if include_table_assets:
        parts.append(TABLE_INTERACTIVE_CSS.strip("\n"))
    return "\n".join(parts)


def _build_js(
    live_mode: bool,
    include_table_assets: bool,
    default_toc_open: bool,
    initial_table_controls_expr: str,
) -> str:
    table_state = (
        f"    var tableControls = {initial_table_controls_expr};\n"
        f"    var tableStateStore = {{}};"
        if include_table_assets
        else ""
    )
    mode_state = _JS_LIVE_STATE if live_mode else _JS_STANDALONE_STATE
    if table_state:
        mode_state = table_state + "\n" + mode_state

    tokens: Dict[str, str] = {
        "__JS_MODE_REFS__": _JS_LIVE_REFS if live_mode else _JS_STANDALONE_REFS,
        "__DEFAULT_TOC_OPEN__": "true" if default_toc_open else "false",
        "__JS_MODE_STATE__": mode_state,
        "__JS_MODE_STORAGE__": _JS_LIVE_STORAGE if live_mode else "",
        "__JS_TASK_BINDING__": _JS_LIVE_TASK_BINDING if live_mode else _JS_STANDALONE_TASK_BINDING,
        "__JS_TABLE_HOOK__": _JS_TABLE_HOOK if include_table_assets else "",
        "__JS_MODE_TAIL__": _JS_LIVE_TAIL if live_mode else _JS_STANDALONE_TAIL,
        "__JS_LIVE_SSE__": _JS_LIVE_SSE if live_mode else "",
    }
    js_src = _JS_PLACEHOLDER_RE.sub(lambda m: tokens[m.group(0)], _JS_CORE_TEMPLATE)
    table_cleanup = (
        '            docClone.querySelectorAll(".md-filter-popover").forEach(function(p) {\n'
        '                if (p.parentNode) p.parentNode.removeChild(p);\n'
        '            });\n'
        if include_table_assets
        else ""
    )
    return js_src.replace("__JS_SAVE_TABLE_CLEANUP__", table_cleanup)


def build_live_shell_template() -> str:
    """Return the live preview HTML shell with server-side initial placeholders."""
    tokens: Dict[str, str] = {
        "__PAGE_TITLE__": "Rapscallion Markdown Preview",
        "__CSS_BODY__": _build_css(live_mode=True, include_table_assets=True),
        "__TOPBAR_STATUS_DOT__": '<span id="status-dot" class="status-dot" title="Connected to Sublime Text"></span>\n        ',
        "__DOC_TITLE__": "__INITIAL_TITLE__",
        "__TOPBAR_SAVE_BTN__": "",
        "__TOC_BTN_ACTIVE__": "",
        "__TOC_BTN_HIDDEN__": " hidden",
        "__TOPBAR_SYNC_BTN__": '<button id="sync-btn" class="btn active" type="button">Sync Scroll: On</button>\n        ',
        "__TOC_PANEL_CLASS__": "toc-panel",
        "__TOC_LINKS__": "",
        "__MAIN_HTML__": "__INITIAL_HTML__",
        "__TABLE_JS__": TABLE_INTERACTIVE_JS + "\n",
        "__SHELL_JS__": _build_js(
            live_mode=True,
            include_table_assets=True,
            default_toc_open=False,
            initial_table_controls_expr="__INITIAL_TABLE_CONTROLS__",
        ),
    }
    return _HTML_PLACEHOLDER_RE.sub(lambda m: tokens[m.group(0)], _HTML_SHELL_TEMPLATE)


def render_standalone_document(
    body_html: str,
    title: str = "Markdown Document",
    toc_links_html: str = "",
    interactive_tables: bool = True,
) -> str:
    """Render a self-contained HTML5 export sharing preview features without live sync."""
    safe_title = html.escape(title)
    has_toc = bool(toc_links_html)
    tokens: Dict[str, str] = {
        "__PAGE_TITLE__": safe_title,
        "__CSS_BODY__": _build_css(live_mode=False, include_table_assets=interactive_tables),
        "__TOPBAR_STATUS_DOT__": "",
        "__DOC_TITLE__": safe_title,
        "__TOPBAR_SAVE_BTN__": (
            '<button id="save-btn" class="btn" type="button" hidden '
            'title="Save updated task checkboxes back to an HTML file">Save HTML</button>\n        '
        ),
        "__TOC_BTN_ACTIVE__": " active" if has_toc else "",
        "__TOC_BTN_HIDDEN__": "" if has_toc else " hidden",
        "__TOPBAR_SYNC_BTN__": "",
        "__TOC_PANEL_CLASS__": "toc-panel toc-sidebar open" if has_toc else "toc-panel toc-sidebar",
        "__TOC_LINKS__": toc_links_html,
        "__MAIN_HTML__": body_html,
        "__TABLE_JS__": (TABLE_INTERACTIVE_JS + "\n") if interactive_tables else "",
        "__SHELL_JS__": _build_js(
            live_mode=False,
            include_table_assets=interactive_tables,
            default_toc_open=True,
            initial_table_controls_expr=("true" if interactive_tables else "false"),
        ),
    }
    return _HTML_PLACEHOLDER_RE.sub(lambda m: tokens[m.group(0)], _HTML_SHELL_TEMPLATE)
