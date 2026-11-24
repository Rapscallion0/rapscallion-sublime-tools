# -*- coding: utf-8 -*-
"""Unit tests for RapscallionMarkdown parser and localhost SSE server."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request

PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKSPACE_DIR = os.path.dirname(PKG_DIR)
if WORKSPACE_DIR not in sys.path:
    sys.path.insert(0, WORKSPACE_DIR)

from RapscallionMarkdown.md_parser import (  # noqa: E402
    extract_headings,
    render_browser_fragment,
    render_minihtml,
    render_standalone_html,
)
from RapscallionMarkdown.md_server import MarkdownPreviewServer  # noqa: E402
from RapscallionMarkdown.md_table_tools import TABLE_INTERACTIVE_JS  # noqa: E402


class TestMarkdownParser(unittest.TestCase):
    def test_headings_and_unique_slugs(self):
        md = "# Hello World\n```python\n# not a heading\n```\n## Sub Section!\n## Sub Section!\n"
        headings = extract_headings(md)
        self.assertEqual(
            headings,
            [
                (1, "Hello World", 1, "hello-world"),
                (2, "Sub Section!", 5, "sub-section"),
                (2, "Sub Section!", 6, "sub-section-1"),
            ],
        )

    def test_unique_slug_avoids_literal_suffix_collisions(self):
        import re as _re
        cases = [
            ("# Header\n# Header\n# Header 1\n", ["header", "header-1", "header-1-1"]),
            ("# Header\n# Header 1\n# Header\n", ["header", "header-1", "header-2"]),
            ("# Header 1\n# Header\n# Header\n", ["header-1", "header", "header-2"]),
            ("# ???\n# Section 1\n# !!!\n", ["section", "section-1", "section-2"]),
        ]
        for md, expected_slugs in cases:
            headings = extract_headings(md)
            slugs = [h[3] for h in headings]
            self.assertEqual(slugs, expected_slugs)
            self.assertEqual(len(set(slugs)), len(slugs))
            frag = render_browser_fragment(md)
            html_ids = _re.findall(r'<h[1-6]\s+id="([^"]+)"', frag)
            self.assertEqual(html_ids, slugs)

    def test_minihtml_nested_tasks_tables_and_valid_css(self):
        md = (
            "# Title <script>alert(1)</script>\n\n"
            "- [ ] Parent task\n"
            "  - [x] Nested task\n"
            "  - Plain nested\n"
            "- [ ] \n\n"
            "| A | B |\n"
            "| - | -: |\n"
            "| x | y |\n"
        )
        out = render_minihtml(md, source_path="notes.md", title="notes.md")
        self.assertNotIn("<script>alert(1)</script>", out)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", out)
        self.assertNotIn("color-mix(", out)
        self.assertNotIn("</li>\n<div", out)
        self.assertIn("md-table-pre", out)
        self.assertNotIn("<table", out)

    def test_inline_nested_tokens_snake_case_breaks_and_url_safety(self):
        md = (
            "Check snake_case_identifier and *italic* and _emph_.\n\n"
            "Link [`code_link`](https://example.com) and [![alt](my%20pic.png)](https://x.test).\n\n"
            "Bad [xss](javascript:alert(1)).\n\n"
            "Line1  \nLine2\n\n"
            "Line3\\\nLine4\n\n"
            "| Col1 | Col2 |\n"
            "| - | - |\n"
            "| `a|b` | c\\|d |\n"
        )
        frag = render_browser_fragment(md)
        self.assertNotIn("\x00TOK", frag)
        self.assertIn("snake_case_identifier", frag)
        self.assertIn("<em>italic</em>", frag)
        self.assertIn("<em>emph</em>", frag)
        self.assertIn("<code>code_link</code>", frag)
        self.assertIn('/asset?path=my%20pic.png', frag)
        self.assertNotIn("javascript:alert", frag)
        self.assertIn("Line1<br /> Line2", frag)
        self.assertIn("Line3<br /> Line4", frag)
        self.assertIn("<code>a|b</code>", frag)
        self.assertIn("c|d", frag)

    def test_blockquote_line_offset_and_standalone_html(self):
        md = "# Top\n\nIntro paragraph\n| H |\n| - |\n| V |\n\n> ## Inner Heading\n> | B |\n> | - |\n> | R1 |\n> | R2 |\n\n## Second\n"
        frag = render_browser_fragment(md)
        self.assertIn('<table data-line="4">', frag)
        self.assertIn('<thead><tr data-line="4">', frag)
        self.assertIn('<tr data-line="6">', frag)
        self.assertIn('<h2 id="inner-heading" data-line="8">', frag)
        self.assertIn('<table data-line="9">', frag)
        self.assertIn('<thead><tr data-line="9">', frag)
        self.assertIn('<tr data-line="11">', frag)
        self.assertIn('<tr data-line="12">', frag)

        doc = render_standalone_html(md, title="Standalone")
        self.assertIn("<!DOCTYPE html>", doc)
        self.assertIn("toc-sidebar", doc)
        self.assertIn("#top", doc)
        self.assertIn("#second", doc)


def _run_shell_node_harness(test_case, page_html, body_js, expected_token):
    node_bin = shutil.which("node")
    if not node_bin:
        test_case.skipTest("Node.js not installed in PATH")

    script_section = page_html.split("<script>", 1)[1].split("</script>", 1)[0]
    if TABLE_INTERACTIVE_JS in script_section:
        shell_js = script_section.replace(TABLE_INTERACTIVE_JS, "", 1).strip()
    else:
        shell_js = script_section.strip()
    test_case.assertTrue(shell_js.startswith("(function()"))

    with tempfile.TemporaryDirectory() as tmpdir:
        shell_path = os.path.join(tmpdir, "shell.js")
        harness_path = os.path.join(tmpdir, "shell_harness.js")
        with open(shell_path, "w", encoding="utf-8") as fh:
            fh.write(shell_js)

        preamble_js = r"""
const assert = require("assert");
const fs = require("fs");
const path = require("path");

function makeClassList(initial) {
    const set = new Set(initial || []);
    return {
        _set: set,
        add(c) { set.add(c); },
        remove(c) { set.delete(c); },
        contains(c) { return set.has(c); },
        toggle(c, force) {
            if (arguments.length >= 2) {
                if (force) set.add(c);
                else set.delete(c);
                return Boolean(force);
            }
            if (set.has(c)) {
                set.delete(c);
                return false;
            }
            set.add(c);
            return true;
        },
    };
}

function makeEl(id, extra) {
    const opts = extra || {};
    const attrs = Object.assign({}, opts.attrs || {});
    const listeners = {};
    let _innerHTML = "";
    let _headingNodes = [];
    let _dataLineNodes = [];
    let _linkNodes = [];
    let _checkboxNodes = [];
    let _taskPairs = [];
    let _nodesById = {};
    const el = {
        id,
        tagName: opts.tagName || String(id || "").toUpperCase(),
        hidden: Boolean(opts.hidden),
        classList: makeClassList(opts.classes),
        children: [],
        style: {},
        textContent: opts.textContent || "",
        title: "",
        href: opts.href || "",
        download: "",
        checked: Boolean(opts.checked),
        parentNode: null,
        offsetWidth: 100,
        rectTop: typeof opts.rectTop === "number" ? opts.rectTop : 0,
        rectBottom: typeof opts.rectBottom === "number" ? opts.rectBottom : (typeof opts.rectTop === "number" ? opts.rectTop + 24 : 24),
        rectHeight: typeof opts.rectHeight === "number" ? opts.rectHeight : 24,
        scrollHeight: typeof opts.scrollHeight === "number" ? opts.scrollHeight : 0,
        scrollTop: 0,
        scrollCount: 0,
        scrollIntoView() { el.scrollCount += 1; },
        getBoundingClientRect() { return { top: el.rectTop, bottom: el.rectBottom, height: el.rectHeight }; },
        _nodesById: _nodesById,
        _simulateTableWrap() {
            _innerHTML = _innerHTML.replace(/<table[\s\S]*?<\/table>/gi, (m) => '<div class="md-table-container">' + m + "</div>");
        },
        get innerHTML() {
            if (!_taskPairs.length) return _innerHTML;
            let out = _innerHTML;
            for (const tp of _taskPairs) {
                const liCls = Array.from(tp.liEl.classList._set).join(" ");
                const liRest = tp.liAttrsRest ? " " + tp.liAttrsRest : "";
                const chk = tp.cbEl.getAttribute("checked") !== null ? " checked" : "";
                const rebuilt = `<li class="${liCls}"${liRest}><input ${tp.inputAttrsBase}${chk} />${tp.restHtml}</li>`;
                out = out.replace(tp.fullMatch, rebuilt);
            }
            return out;
        },
        set innerHTML(val) {
            _innerHTML = String(val);
            if (_innerHTML === "") el.children = [];
            _headingNodes = [];
            _dataLineNodes = [];
            _linkNodes = [];
            _checkboxNodes = [];
            _taskPairs = [];
            _nodesById = {};
            el._nodesById = _nodesById;

            const dlEntries = [];
            const headingIndices = new Set();
            const hRe = /<h([1-6])([^>]*)>([\s\S]*?)<\/h\1>/gi;
            let hm;
            while ((hm = hRe.exec(_innerHTML)) !== null) {
                const idMatch = hm[2].match(/\bid=["']([^"']*)["']/i);
                const dlMatch = hm[2].match(/\bdata-line=["'](\d+)["']/i);
                const hId = idMatch ? idMatch[1] : "";
                const hAttrs = {};
                if (dlMatch) hAttrs["data-line"] = dlMatch[1];
                const hNode = makeEl(hId, {
                    tagName: "H" + hm[1],
                    textContent: hm[3].replace(/<[^>]*>/g, ""),
                    attrs: hAttrs,
                });
                _headingNodes.push(hNode);
                if (hId && !Object.prototype.hasOwnProperty.call(_nodesById, hId)) {
                    _nodesById[hId] = hNode;
                }
                if (dlMatch) {
                    headingIndices.add(hm.index);
                    dlEntries.push({ idx: hm.index, node: hNode });
                }
            }

            const dlRe = /<([a-z0-9]+)([^>]*\bdata-line=["'](\d+)["'][^>]*)>/gi;
            let dm;
            while ((dm = dlRe.exec(_innerHTML)) !== null) {
                if (!headingIndices.has(dm.index)) {
                    const idMatch = dm[2].match(/\bid=["']([^"']*)["']/i);
                    const dId = idMatch ? idMatch[1] : dm[1];
                    const dNode = makeEl(dId, {
                        tagName: dm[1].toUpperCase(),
                        attrs: { "data-line": dm[3] },
                    });
                    if (idMatch && dId && !Object.prototype.hasOwnProperty.call(_nodesById, dId)) {
                        _nodesById[dId] = dNode;
                    }
                    dlEntries.push({ idx: dm.index, node: dNode });
                }
            }
            dlEntries.sort((a, b) => a.idx - b.idx);
            _dataLineNodes = dlEntries.map((entry) => entry.node);

            const aRe = /<a([^>]*\bhref=["']([^"']*)["'][^>]*)>([\s\S]*?)<\/a>/gi;
            let am;
            while ((am = aRe.exec(_innerHTML)) !== null) {
                _linkNodes.push(makeEl("a", {
                    tagName: "A",
                    textContent: am[3].replace(/<[^>]*>/g, ""),
                    attrs: { href: am[2] },
                }));
            }

            const taskRe = /<li\b([^>]*)>\s*<input\b([^>]*\btask-checkbox[^>]*)>([\s\S]*?)<\/li>/gi;
            let tm;
            while ((tm = taskRe.exec(_innerHTML)) !== null) {
                const clsMatch = tm[1].match(/\bclass=["']([^"']*)["']/i);
                const liEl = makeEl("li", {
                    tagName: "LI",
                    classes: clsMatch ? clsMatch[1].split(/\s+/).filter(Boolean) : [],
                });
                const isChecked = /\bchecked\b/i.test(tm[2]);
                const cbAttrs = {};
                if (isChecked) cbAttrs.checked = "";
                const dlMatchCb = tm[2].match(/\bdata-line=["'](\d+)["']/i);
                if (dlMatchCb) cbAttrs["data-line"] = dlMatchCb[1];
                const cbEl = makeEl("input", {
                    tagName: "INPUT",
                    classes: ["task-checkbox"],
                    attrs: cbAttrs,
                    checked: isChecked,
                });
                cbEl.parentNode = liEl;
                cbEl.closest = (sel) => (sel === "li" || sel === "li.task-item") ? liEl : null;
                _checkboxNodes.push(cbEl);
                _taskPairs.push({
                    fullMatch: tm[0],
                    liAttrsRest: tm[1].replace(/\bclass=["'][^"']*["']/i, "").trim(),
                    inputAttrsBase: tm[2].replace(/\s*\/\s*$/, "").replace(/\s+\bchecked(?:=["'][^"']*["'])?/gi, "").trim(),
                    restHtml: tm[3],
                    liEl,
                    cbEl,
                });
            }
        },
        setAttribute(k, v) { attrs[k] = String(v); },
        getAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k) ? attrs[k] : null; },
        removeAttribute(k) { delete attrs[k]; },
        addEventListener(ev, fn) {
            if (!listeners[ev]) listeners[ev] = [];
            listeners[ev].push(fn);
        },
        appendChild(child) {
            child.parentNode = el;
            el.children.push(child);
        },
        removeChild(child) {
            const idx = el.children.indexOf(child);
            if (idx !== -1) el.children.splice(idx, 1);
        },
        trigger(ev) {
            (listeners[ev] || []).forEach((fn) => fn({ preventDefault() {} }));
        },
        click() {
            if (el.tagName === "A" && el.download && typeof global.__onTestDownload === "function") {
                global.__onTestDownload(el.download, el.href);
            }
            (listeners.click || []).forEach((fn) => fn({ preventDefault() {} }));
        },
        querySelectorAll(sel) {
            if (sel === "h1, h2, h3, h4, h5, h6") {
                return _headingNodes;
            }
            if (sel === "[data-line]") {
                return _dataLineNodes;
            }
            if (sel === "a[href]") {
                return _linkNodes;
            }
            if (sel === ".task-checkbox") {
                return _checkboxNodes;
            }
            return [];
        },
    };
    if (Object.prototype.hasOwnProperty.call(opts, "innerHTML")) {
        el.innerHTML = opts.innerHTML;
    }
    return el;
}

const shellSrc = fs.readFileSync(path.join(__dirname, "shell.js"), "utf8");

function bootPreview(initialHtml, initialStorage, bootOpts) {
    const bOpts = bootOpts || {};
    const isStandalone = Boolean(bOpts.standalone);
    const hasTocLinks = Boolean(bOpts.hasTocLinks);
    const elements = {
        "topbar": makeEl("topbar", { rectTop: 0, rectBottom: 44, rectHeight: 44 }),
        "md-content": makeEl("md-content", { innerHTML: initialHtml }),
        "doc-title": makeEl("doc-title", { textContent: bOpts.docTitle || "" }),
        "toc-btn": makeEl("toc-btn", { hidden: !hasTocLinks, classes: hasTocLinks ? ["btn", "active"] : ["btn"] }),
        "toc-panel": makeEl("toc-panel", { classes: hasTocLinks ? ["toc-panel", "toc-sidebar", "open"] : ["toc-panel"] }),
        "toc-list": makeEl("toc-list"),
        "width-btn": makeEl("width-btn", { classes: ["btn"] }),
        "theme-btn": makeEl("theme-btn", { classes: ["btn"] }),
    };
    if (isStandalone) {
        elements["save-btn"] = makeEl("save-btn", { hidden: true, classes: ["btn"], textContent: "Save HTML" });
    } else {
        elements["status-dot"] = makeEl("status-dot", { classes: ["status-dot"] });
        elements["sync-btn"] = makeEl("sync-btn", { classes: ["btn", "active"] });
    }

    let now = 10000;
    let nextTimerId = 1;
    const timers = new Map();
    global.Date.now = () => now;
    global.setTimeout = (fn, delay) => {
        const tid = nextTimerId++;
        timers.set(tid, { at: now + Math.max(0, delay || 0), fn });
        return tid;
    };
    global.clearTimeout = (tid) => {
        timers.delete(tid);
    };

    function advanceTime(ms) {
        const target = now + ms;
        while (true) {
            let soonestId = null;
            let soonest = null;
            for (const [tid, entry] of timers.entries()) {
                if (entry.at <= target && (!soonest || entry.at < soonest.at || (entry.at === soonest.at && tid < soonestId))) {
                    soonestId = tid;
                    soonest = entry;
                }
            }
            if (!soonest) break;
            now = soonest.at;
            timers.delete(soonestId);
            soonest.fn();
        }
        now = target;
    }

    const windowListeners = {};
    const storageData = Object.assign({}, initialStorage || {});
    global.localStorage = {
        getItem(k) { return Object.prototype.hasOwnProperty.call(storageData, k) ? storageData[k] : null; },
        setItem(k, v) { storageData[k] = String(v); },
    };
    global.window = global;
    global.addEventListener = (ev, fn) => {
        if (!windowListeners[ev]) windowListeners[ev] = [];
        windowListeners[ev].push(fn);
    };
    global.innerHeight = 600;
    global.scrollY = 0;
    global.requestAnimationFrame = (cb) => {
        cb();
        return 1;
    };
    const blobStore = {};
    let blobSeq = 1;
    let lastDownload = null;
    global.Blob = function(parts, opts) {
        this.text = parts.join("");
        this.type = opts && opts.type;
    };
    global.URL = {
        createObjectURL(blob) {
            const u = "blob:test/" + (blobSeq++);
            blobStore[u] = blob;
            return u;
        },
        revokeObjectURL() {},
    };
    global.__onTestDownload = (filename, url) => {
        lastDownload = { filename, html: blobStore[url] ? blobStore[url].text : "" };
    };
    global.showSaveFilePicker = undefined;

    const docEl = makeEl("html", { scrollHeight: 2000 });
    docEl.cloneNode = function() {
        const cloneContent = makeEl("md-content", { innerHTML: elements["md-content"].innerHTML });
        const cloneSave = elements["save-btn"]
            ? makeEl("save-btn", {
                hidden: elements["save-btn"].hidden,
                classes: Array.from(elements["save-btn"].classList._set),
                textContent: elements["save-btn"].textContent,
            })
            : null;
        return {
            removeAttribute() {},
            querySelector(sel) {
                if (sel === "#md-content") return cloneContent;
                if (sel === "#save-btn") return cloneSave;
                return null;
            },
            querySelectorAll() { return []; },
            get outerHTML() {
                const saveHtml = cloneSave
                    ? `<button id="save-btn" class="${Array.from(cloneSave.classList._set).join(" ")}">${cloneSave.textContent}</button>`
                    : "";
                return `<html><head></head><body>${saveHtml}<main id="md-content">${cloneContent.innerHTML}</main></body></html>`;
            },
        };
    };

    const bodyEl = makeEl("body");
    global.document = {
        title: "",
        body: bodyEl,
        documentElement: docEl,
        getElementById(id) {
            return elements[id] || elements["md-content"]._nodesById[id] || null;
        },
        createElement(tag) { return makeEl(tag); },
    };
    function FakeEventSource() {
        FakeEventSource.last = this;
    }
    FakeEventSource.last = null;
    global.EventSource = FakeEventSource;

    (0, eval)(shellSrc);
    const es = FakeEventSource.last;
    if (!isStandalone) {
        assert.ok(es && typeof es.onmessage === "function");
    }
    return {
        elements,
        docEl,
        localStorage: global.localStorage,
        es,
        advanceTime,
        getLastDownload() { return lastDownload; },
        triggerWindowEvent(ev) {
            (windowListeners[ev] || []).forEach((fn) => fn());
        },
        triggerScroll() {
            (windowListeners.scroll || []).forEach((fn) => fn());
        },
    };
}
"""
        with open(harness_path, "w", encoding="utf-8") as fh:
            fh.write(preamble_js + "\n" + body_js)

        res = subprocess.run(
            [node_bin, harness_path],
            cwd=tmpdir,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        test_case.assertEqual(res.returncode, 0, msg=res.stderr)
        test_case.assertIn(expected_token, res.stdout)


class TestMarkdownServer(unittest.TestCase):
    def test_server_serves_index_security_cursor_and_assets(self):
        srv = MarkdownPreviewServer()
        toggled = []
        srv.set_toggle_task_callback(lambda line, path, vid: toggled.append((line, path, vid)))

        with tempfile.TemporaryDirectory() as tmpdir:
            img_path = os.path.join(tmpdir, "my pic.txt")
            with open(img_path, "wb") as f:
                f.write(b"hello-asset")

            md_path = os.path.join(tmpdir, "doc.md")
            url = srv.start()
            try:
                # Title containing __INITIAL_HTML__ should never trigger double substitution
                srv.publish(
                    html_fragment="<h1>Live</h1>",
                    title="__INITIAL_HTML__",
                    source_path=md_path,
                    cursor_line=3,
                    allowed_roots=[tmpdir],
                    view_id=42,
                )

                with urllib.request.urlopen(url, timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                    body = resp.read().decode("utf-8")
                    self.assertEqual(body.count("<h1>Live</h1>"), 1)
                    self.assertIn("__INITIAL_HTML__", body)

                srv.publish_cursor(cursor_line=9, sync_scroll=False, highlight_cursor=True)

                with urllib.request.urlopen(url + "asset?path=my%20pic.txt", timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(resp.read(), b"hello-asset")

                # Path traversal must be rejected
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(url + "asset?path=../../Windows/win.ini", timeout=3)
                self.assertEqual(ctx.exception.code, 404)

                # Untrusted Origin rejected (403)
                bad_req = urllib.request.Request(
                    url + "action/toggle_task",
                    data=json.dumps({"line": 7}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as bad_ctx:
                    urllib.request.urlopen(bad_req, timeout=3)
                self.assertEqual(bad_ctx.exception.code, 403)

                # Trusted POST delivers view_id
                req = urllib.request.Request(
                    url + "action/toggle_task",
                    data=json.dumps({"line": 7}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                self.assertEqual(toggled, [(7, md_path, 42)])

                # Live server honors table_controls flag and responsive width toggle
                with urllib.request.urlopen(url, timeout=3) as resp:
                    html_on = resp.read().decode("utf-8")
                    self.assertIn("RapsTableTools", html_on)
                    self.assertIn("var tableControls = true;", html_on)
                    self.assertIn("--content-max: 880px;", html_on)
                    self.assertIn("fit-content", html_on)
                    self.assertIn("min-width: 0;", html_on)
                    self.assertIn('id="width-btn"', html_on)
                    self.assertIn("raps_md_width", html_on)

                srv.publish(
                    html_fragment="<h1>Live</h1>",
                    title="Test",
                    source_path=md_path,
                    table_controls=False,
                )
                with urllib.request.urlopen(url, timeout=3) as resp:
                    html_off = resp.read().decode("utf-8")
                    self.assertIn("var tableControls = false;", html_off)
            finally:
                srv.stop()

    def _fetch_shell_html(self, html_fragment, title="Preview Test"):
        srv = MarkdownPreviewServer()
        url = srv.start()
        try:
            srv.publish(html_fragment=html_fragment, title=title)
            with urllib.request.urlopen(url, timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                return resp.read().decode("utf-8")
        finally:
            srv.stop()

    def _run_shell_node_harness(self, page_html, body_js, expected_token):
        _run_shell_node_harness(self, page_html, body_js, expected_token)

    def test_empty_toc_hides_panel_and_button_preserving_preference(self):
        page_html = self._fetch_shell_html("<p>No headings here</p>", title="Plain Note")
        self.assertIn('<button id="toc-btn" class="btn" type="button" hidden>TOC</button>', page_html)
        self.assertIn(".btn[hidden] { display: none; }", page_html)
        self.assertIn("function syncTocVisibility()", page_html)

        body_js = r"""
const { elements, localStorage, es } = bootPreview("<p>No headings here</p>", { raps_md_toc: "1" });
const tocBtn = elements["toc-btn"];
const tocPanel = elements["toc-panel"];
const tocList = elements["toc-list"];

// 1. Initial load with raps_md_toc="1" and no headings
assert.strictEqual(tocBtn.hidden, true);
assert.strictEqual(tocBtn.classList.contains("active"), false);
assert.strictEqual(tocBtn.getAttribute("aria-expanded"), "false");
assert.strictEqual(tocPanel.classList.contains("open"), false);
assert.strictEqual(localStorage.getItem("raps_md_toc"), "1");

// Clicking hidden/disabled TOC while empty is a no-op
tocBtn.click();
assert.strictEqual(tocPanel.classList.contains("open"), false);
assert.strictEqual(localStorage.getItem("raps_md_toc"), "1");

// 2. SSE update adds headings -> button reveals & sidebar opens automatically
es.onmessage({ data: JSON.stringify({ type: "full", html: '<h1 id="intro">Intro</h1><h2 id="sub">Sub</h2>' }) });
assert.strictEqual(tocBtn.hidden, false);
assert.strictEqual(tocBtn.classList.contains("active"), true);
assert.strictEqual(tocBtn.getAttribute("aria-expanded"), "true");
assert.strictEqual(tocPanel.classList.contains("open"), true);
assert.strictEqual(tocList.children.length, 2);

// 3. Clicking TOC closes panel and updates localStorage to "0"
tocBtn.click();
assert.strictEqual(tocBtn.hidden, false);
assert.strictEqual(tocBtn.classList.contains("active"), false);
assert.strictEqual(tocBtn.getAttribute("aria-expanded"), "false");
assert.strictEqual(tocPanel.classList.contains("open"), false);
assert.strictEqual(localStorage.getItem("raps_md_toc"), "0");

// 4. Removing then restoring headings while preference is "0"
es.onmessage({ data: JSON.stringify({ type: "full", html: "<p>Still no headings</p>" }) });
assert.strictEqual(tocBtn.hidden, true);
assert.strictEqual(tocPanel.classList.contains("open"), false);

es.onmessage({ data: JSON.stringify({ type: "full", html: '<h1 id="back">Back</h1>' }) });
assert.strictEqual(tocBtn.hidden, false);
assert.strictEqual(tocBtn.classList.contains("active"), false);
assert.strictEqual(tocPanel.classList.contains("open"), false);

// 5. Re-open TOC ("1"), send blank/id-less headings, then restore valid heading
tocBtn.click();
assert.strictEqual(localStorage.getItem("raps_md_toc"), "1");
assert.strictEqual(tocPanel.classList.contains("open"), true);

es.onmessage({ data: JSON.stringify({ type: "full", html: '<h1 id="empty">   </h1><h2>No ID</h2>' }) });
assert.strictEqual(tocBtn.hidden, true);
assert.strictEqual(tocPanel.classList.contains("open"), false);
assert.strictEqual(tocList.children.length, 0);
assert.strictEqual(localStorage.getItem("raps_md_toc"), "1");

es.onmessage({ data: JSON.stringify({ type: "full", html: '<h1 id="real">Real Heading</h1>' }) });
assert.strictEqual(tocBtn.hidden, false);
assert.strictEqual(tocPanel.classList.contains("open"), true);
assert.strictEqual(tocBtn.classList.contains("active"), true);
assert.strictEqual(tocList.children.length, 1);

console.log("TOC_JS_OK");
"""
        self._run_shell_node_harness(page_html, body_js, "TOC_JS_OK")

    def test_sync_scroll_off_clears_and_suppresses_line_highlight(self):
        initial_html = '<p data-line="1">Line 1</p><p data-line="5">Line 5</p>'
        page_html = self._fetch_shell_html(initial_html, title="Sync Scroll Test")

        body_js = r"""
const rt1 = bootPreview('<p data-line="1">Line 1</p><p data-line="5">Line 5</p>', {});
const content1 = rt1.elements["md-content"];
const syncBtn1 = rt1.elements["sync-btn"];

function getNodes(content) {
    return content.querySelectorAll("[data-line]");
}

function anyHighlighted(content) {
    return getNodes(content).some((n) => n.classList.contains("active-line-highlight"));
}

// 1. Initial state (Sync Scroll: On) -> cursor SSE highlights line 5 and scrolls
rt1.es.onmessage({ data: JSON.stringify({ type: "cursor", cursor_line: 5, highlight_cursor: true, sync_scroll: true }) });
let nodes1 = getNodes(content1);
assert.strictEqual(nodes1[0].classList.contains("active-line-highlight"), false);
assert.strictEqual(nodes1[1].classList.contains("active-line-highlight"), true);
assert.strictEqual(nodes1[1].scrollCount, 1);

// 2. Click Sync Scroll Off -> immediately clears highlight without scrolling
syncBtn1.click();
assert.strictEqual(syncBtn1.textContent, "Sync Scroll: Off");
assert.strictEqual(rt1.localStorage.getItem("raps_md_sync"), "0");
assert.strictEqual(anyHighlighted(content1), false);
assert.strictEqual(nodes1[1].scrollCount, 1);

// 3. Cursor SSE and full SSE while Off -> no highlight and no scroll
rt1.es.onmessage({ data: JSON.stringify({ type: "cursor", cursor_line: 1, highlight_cursor: true, sync_scroll: true }) });
assert.strictEqual(anyHighlighted(content1), false);
assert.strictEqual(nodes1[0].scrollCount, 0);
assert.strictEqual(nodes1[1].scrollCount, 1);

rt1.es.onmessage({
    data: JSON.stringify({
        type: "full",
        html: '<p data-line="1">A</p><p data-line="3">B</p>',
        cursor_line: 3,
        highlight_cursor: true,
    }),
});
let nodes2 = getNodes(content1);
assert.strictEqual(anyHighlighted(content1), false);
assert.strictEqual(nodes2[0].scrollCount, 0);
assert.strictEqual(nodes2[1].scrollCount, 0);

// 4. Click Sync Scroll On -> immediately highlights line 3 and scrolls
syncBtn1.click();
assert.strictEqual(syncBtn1.textContent, "Sync Scroll: On");
assert.strictEqual(rt1.localStorage.getItem("raps_md_sync"), "1");
assert.strictEqual(nodes2[0].classList.contains("active-line-highlight"), false);
assert.strictEqual(nodes2[1].classList.contains("active-line-highlight"), true);
assert.strictEqual(nodes2[1].scrollCount, 1);

// 5. Startup with raps_md_sync="0" and initial SSE -> line 1 is not highlighted
const rt2 = bootPreview('<p data-line="1">One</p>', { raps_md_sync: "0" });
rt2.es.onmessage({
    data: JSON.stringify({
        initial: true,
        html: '<p data-line="1">One</p>',
        cursor_line: 1,
        highlight_cursor: true,
    }),
});
const nodes3 = getNodes(rt2.elements["md-content"]);
assert.strictEqual(rt2.elements["sync-btn"].textContent, "Sync Scroll: Off");
assert.strictEqual(nodes3[0].classList.contains("active-line-highlight"), false);
assert.strictEqual(nodes3[0].scrollCount, 0);

console.log("SYNC_SCROLL_HIGHLIGHT_OK");
"""
        self._run_shell_node_harness(page_html, body_js, "SYNC_SCROLL_HIGHLIGHT_OK")

    def test_toc_jump_flash_and_scrollspy(self):
        doc_html = (
            '<h1 id="sec-1" data-line="1">Section 1</h1>'
            '<p data-line="2"><a href="#sec-3">Jump 3</a></p>'
            '<h2 id="sec-2" data-line="10">Section 2</h2>'
            '<h2 id="sec-3" data-line="20">Section 3</h2>'
        )
        page_html = self._fetch_shell_html(doc_html, title="TOC Jump Flash")

        self.assertIn("main [id]", page_html)
        self.assertIn("scroll-margin-top: 60px;", page_html)
        self.assertIn("@keyframes toc-jump-pulse", page_html)
        self.assertIn(".toc-jump-flash", page_html)
        self.assertIn("--jump-end-bg", page_html)
        self.assertIn("prefers-reduced-motion", page_html)
        self.assertIn(".toc-item.active", page_html)

        body_js = r"""
const docHtml = '<h1 id="sec-1" data-line="1">Section 1</h1><p data-line="2"><a href="#sec-3">Jump 3</a></p><h2 id="sec-2" data-line="10">Section 2</h2><h2 id="sec-3" data-line="20">Section 3</h2>';
const rt = bootPreview(docHtml, { raps_md_toc: "1" });
const content = rt.elements["md-content"];
const tocList = rt.elements["toc-list"];

function headings() {
    const heads = content.querySelectorAll("h1, h2, h3, h4, h5, h6");
    return { s1: heads[0], s2: heads[1], s3: heads[2] };
}

function tocItems() {
    return { t1: tocList.children[0], t2: tocList.children[1], t3: tocList.children[2] };
}

// 1. Sync cursor to line 1 (#sec-1 active-line-highlight); click #sec-2 in TOC
rt.es.onmessage({ data: JSON.stringify({ type: "cursor", cursor_line: 1, highlight_cursor: true, sync_scroll: true }) });
let h = headings();
let t = tocItems();
assert.strictEqual(h.s1.classList.contains("active-line-highlight"), true);

t.t2.click();
assert.strictEqual(h.s2.scrollCount, 1);
assert.strictEqual(h.s2.classList.contains("toc-jump-flash"), true);
assert.strictEqual(h.s1.classList.contains("active-line-highlight"), true);
assert.strictEqual(t.t2.classList.contains("active"), true);
assert.strictEqual(t.t2.getAttribute("aria-current"), "location");

// Flash clears after timeout while editor sync highlight and active TOC item stay intact
rt.advanceTime(1850);
assert.strictEqual(h.s2.classList.contains("toc-jump-flash"), false);
assert.strictEqual(h.s1.classList.contains("active-line-highlight"), true);
assert.strictEqual(t.t2.classList.contains("active"), true);

// 2. Clicking the already editor-synced heading (#sec-1) layers flash cleanly without removing sync highlight
t.t1.click();
assert.strictEqual(h.s1.classList.contains("active-line-highlight"), true);
assert.strictEqual(h.s1.classList.contains("toc-jump-flash"), true);
assert.strictEqual(t.t1.classList.contains("active"), true);
assert.strictEqual(t.t2.classList.contains("active"), false);
rt.advanceTime(1850);
assert.strictEqual(h.s1.classList.contains("toc-jump-flash"), false);
assert.strictEqual(h.s1.classList.contains("active-line-highlight"), true);

// 3. Rapid target switching clears prior flash immediately
t.t2.click();
assert.strictEqual(h.s2.classList.contains("toc-jump-flash"), true);
t.t3.click();
assert.strictEqual(h.s2.classList.contains("toc-jump-flash"), false);
assert.strictEqual(h.s3.classList.contains("toc-jump-flash"), true);
assert.strictEqual(t.t3.classList.contains("active"), true);
rt.advanceTime(1850);
assert.strictEqual(h.s3.classList.contains("toc-jump-flash"), false);

// 4. In-document #anchor link click triggers same jump flash & TOC activation
const anchorLink = content.querySelectorAll("a[href]")[0];
const s3ScrollBefore = h.s3.scrollCount;
anchorLink.click();
assert.strictEqual(h.s3.scrollCount, s3ScrollBefore + 1);
assert.strictEqual(h.s3.classList.contains("toc-jump-flash"), true);
assert.strictEqual(t.t3.classList.contains("active"), true);

// 5. ScrollSpy lock suppresses intermediate scroll events, then updates after lock expires & at bottom
h.s1.rectTop = 20;
h.s2.rectTop = 300;
h.s3.rectTop = 900;
rt.triggerScroll();
assert.strictEqual(t.t3.classList.contains("active"), true);

rt.advanceTime(950);
h.s1.rectTop = -120;
h.s2.rectTop = 40;
h.s3.rectTop = 450;
rt.triggerScroll();
assert.strictEqual(t.t2.classList.contains("active"), true);
assert.strictEqual(t.t3.classList.contains("active"), false);

global.scrollY = 1400;
global.innerHeight = 600;
rt.triggerScroll();
assert.strictEqual(t.t3.classList.contains("active"), true);
assert.strictEqual(t.t2.classList.contains("active"), false);

// 6. Full SSE update clears active flash cleanly and preserves active TOC ID when heading remains
global.scrollY = 0;
t.t2.click();
assert.strictEqual(h.s2.classList.contains("toc-jump-flash"), true);
rt.es.onmessage({ data: JSON.stringify({ type: "full", html: docHtml }) });
h = headings();
t = tocItems();
assert.strictEqual(h.s2.classList.contains("toc-jump-flash"), false);
assert.strictEqual(t.t2.classList.contains("active"), true);
rt.advanceTime(2000);

console.log("TOC_JUMP_SPY_OK");
"""
        self._run_shell_node_harness(page_html, body_js, "TOC_JUMP_SPY_OK")

    def test_cursor_sync_keeps_toc_stable_across_scrolls_and_file_switches(self):
        doc_a = (
            '<h1 id="sec-1" data-line="1">Section 1</h1>'
            '<p data-line="3">Intro text</p>'
            '<h2 id="sec-2" data-line="10">Section 2</h2>'
            '<p data-line="14">Body in section 2</p>'
            '<h2 id="sec-3" data-line="20">Section 3</h2>'
            '<p data-line="25">Body in section 3</p>'
        )
        page_html = self._fetch_shell_html(doc_a, title="doc_a.md")

        body_js = r"""
const docA = '<h1 id="sec-1" data-line="1">Section 1</h1><p data-line="3">Intro text</p><h2 id="sec-2" data-line="10">Section 2</h2><p data-line="14">Body in section 2</p><h2 id="sec-3" data-line="20">Section 3</h2><p data-line="25">Body in section 3</p>';
const docB = '<h1 id="b-one" data-line="1">Doc B One</h1><p data-line="4">Para B</p><h2 id="b-two" data-line="12">Doc B Two</h2>';

const rt = bootPreview(docA, { raps_md_toc: "1" });
const content = rt.elements["md-content"];
const tocPanel = rt.elements["toc-panel"];
const tocList = rt.elements["toc-list"];

function headings() {
    return content.querySelectorAll("h1, h2, h3, h4, h5, h6");
}

function tocItems() {
    return tocList.children;
}

// Configure TOC panel bounds for container-only scroll verification
tocPanel.rectTop = 44;
tocPanel.rectBottom = 244;
tocPanel.rectHeight = 200;
tocPanel.scrollTop = 0;

// 1. Cursor SSE on line 14 (paragraph inside #sec-2) syncs TOC to #sec-2 without calling item.scrollIntoView
rt.es.onmessage({ data: JSON.stringify({ type: "cursor", cursor_line: 14, highlight_cursor: true, sync_scroll: true }) });
let heads = headings();
let items = tocItems();
let dlNodes = content.querySelectorAll("[data-line]");
assert.strictEqual(dlNodes[3].classList.contains("active-line-highlight"), true);
assert.strictEqual(items[1].classList.contains("active"), true);
assert.strictEqual(items[0].classList.contains("active"), false);
assert.strictEqual(items[2].classList.contains("active"), false);
assert.strictEqual(items[1].scrollCount, 0);

// 2. Intermediate scroll events during cursor-sync smooth scroll do NOT jump TOC away from #sec-2
heads[0].rectTop = 10;
heads[1].rectTop = 300;
heads[2].rectTop = 700;
global.scrollY = 1400;
global.innerHeight = 600;
rt.triggerScroll();
assert.strictEqual(items[1].classList.contains("active"), true);
assert.strictEqual(items[0].classList.contains("active"), false);
assert.strictEqual(items[2].classList.contains("active"), false);

// 3. Firing wheel unlocks ScrollSpy immediately so manual scroll updates TOC
global.scrollY = 200;
heads[0].rectTop = 20;
heads[1].rectTop = 300;
heads[2].rectTop = 700;
rt.triggerWindowEvent("wheel");
rt.triggerScroll();
assert.strictEqual(items[0].classList.contains("active"), true);
assert.strictEqual(items[1].classList.contains("active"), false);

// 4. Container-only TOC scrolling: inside bounds keeps scrollTop=0; below bounds advances scrollTop cleanly
items[1].rectTop = 100;
items[1].rectBottom = 124;
rt.es.onmessage({ data: JSON.stringify({ type: "cursor", cursor_line: 14, highlight_cursor: true, sync_scroll: true }) });
assert.strictEqual(tocPanel.scrollTop, 0);
assert.strictEqual(items[1].scrollCount, 0);

items[2].rectTop = 260;
items[2].rectBottom = 284;
rt.es.onmessage({ data: JSON.stringify({ type: "cursor", cursor_line: 25, highlight_cursor: true, sync_scroll: true }) });
assert.strictEqual(tocPanel.scrollTop, 52);
assert.strictEqual(items[2].scrollCount, 0);

// 5. File switch (doc_a.md -> doc_b.md) sharing cursor_line=1 resets tocPanel.scrollTop, activates Doc B heading, and scrolls
rt.es.onmessage({ data: JSON.stringify({ type: "full", title: "doc_a.md", html: docA, cursor_line: 1 }) });
tocPanel.scrollTop = 48;
rt.es.onmessage({ data: JSON.stringify({ type: "full", title: "doc_b.md", html: docB, cursor_line: 1 }) });
const bHeads = headings();
const bItems = tocItems();
assert.strictEqual(tocPanel.scrollTop, 0);
assert.strictEqual(bItems[0].classList.contains("active"), true);
assert.strictEqual(bItems[0].href, "#b-one");
assert.strictEqual(bItems[0].textContent, "Doc B One");
assert.strictEqual(bHeads[0].classList.contains("active-line-highlight"), true);
assert.strictEqual(bHeads[0].scrollCount, 1);

console.log("CURSOR_SYNC_TOC_STABLE_OK");
"""
        self._run_shell_node_harness(page_html, body_js, "CURSOR_SYNC_TOC_STABLE_OK")

    def test_scrollspy_monotonic_bottom_progression_and_duplicate_id_resilience(self):
        doc_html = (
            '<h1 id="h-0" data-line="1">H0</h1>'
            '<h1 id="h-1" data-line="20">H1</h1>'
            '<h1 id="h-2" data-line="40">H2</h1>'
            '<h1 id="h-3" data-line="60">H3</h1>'
            '<h1 id="h-4" data-line="80">H4</h1>'
            '<h1 id="h-5" data-line="100">H5</h1>'
        )
        page_html = self._fetch_shell_html(doc_html, title="Bottom ScrollSpy")

        body_js = r"""
const doc6 = '<h1 id="h-0" data-line="1">H0</h1><h1 id="h-1" data-line="20">H1</h1><h1 id="h-2" data-line="40">H2</h1><h1 id="h-3" data-line="60">H3</h1><h1 id="h-4" data-line="80">H4</h1><h1 id="h-5" data-line="100">H5</h1>';
const rt = bootPreview(doc6, { raps_md_toc: "1" });
const content = rt.elements["md-content"];
const tocList = rt.elements["toc-list"];
const topbar = rt.elements["topbar"];

function activeIdx() {
    for (let i = 0; i < tocList.children.length; i++) {
        if (tocList.children[i].classList.contains("active")) return i;
    }
    return -1;
}

// 1. Smooth bottom-zone progression (no last -> 4th-last cliff)
global.innerHeight = 800;
rt.docEl.scrollHeight = 3000; // maxScroll = 2200, tailSpan = 520, topOffset = 68
const docYs = [70, 800, 1850, 2450, 2650, 2850];
function setScrollY(y) {
    global.scrollY = y;
    const heads = content.querySelectorAll("h1, h2, h3, h4, h5, h6");
    for (let i = 0; i < heads.length; i++) {
        heads[i].rectTop = docYs[i] - y;
    }
    rt.triggerScroll();
}

const downVisited = [];
for (let y = 1800; y <= 2200; y += 100) {
    setScrollY(y);
    downVisited.push(activeIdx());
}
for (let i = 1; i < downVisited.length; i++) {
    assert.ok(downVisited[i] >= downVisited[i - 1], "Downward scroll went backwards: " + JSON.stringify(downVisited));
}
assert.strictEqual(downVisited[0], 2);
assert.strictEqual(downVisited[downVisited.length - 1], 5);

const upVisited = [];
for (let y = 2200; y >= 1800; y -= 100) {
    setScrollY(y);
    upVisited.push(activeIdx());
}
for (let i = 1; i < upVisited.length; i++) {
    assert.ok(upVisited[i] <= upVisited[i - 1], "Upward scroll went forwards: " + JSON.stringify(upVisited));
    assert.ok(upVisited[i - 1] - upVisited[i] <= 1, "Upward wheel step jumped >1 heading: " + JSON.stringify(upVisited));
}
assert.strictEqual(upVisited[0], 5);
assert.strictEqual(upVisited[upVisited.length - 1], 2);

// 2. Dynamic topbar height (barH=80 -> topOffset=104)
topbar.rectHeight = 80;
global.scrollY = 200;
const heads = content.querySelectorAll("h1, h2, h3, h4, h5, h6");
heads[0].rectTop = -300;
heads[1].rectTop = 95;
heads[2].rectTop = 120;
heads[3].rectTop = 500;
heads[4].rectTop = 900;
heads[5].rectTop = 1300;
rt.triggerScroll();
assert.strictEqual(activeIdx(), 1);

// 3. Duplicate-ID defense in depth: raw HTML with colliding heading IDs stays strictly monotonic
const dupHtml = '<h1 id="header">Header</h1><h1 id="header-1">Header 1</h1><h1 id="header-1">Header</h1><h1 id="header-2">Header 2</h1>';
const rtDup = bootPreview(dupHtml, { raps_md_toc: "1" });
const dHeads = rtDup.elements["md-content"].querySelectorAll("h1, h2, h3, h4, h5, h6");
const dItems = rtDup.elements["toc-list"].children;
global.innerHeight = 800;
rtDup.docEl.scrollHeight = 4000;
global.scrollY = 0;

function activeDupIdx() {
    for (let i = 0; i < dItems.length; i++) {
        if (dItems[i].classList.contains("active")) return i;
    }
    return -1;
}

const dPositions = [
    [20, 400, 800, 1200],
    [-200, 20, 400, 800],
    [-600, -200, 20, 400],
    [-1000, -600, -200, 20],
];
const dupSeq = [];
for (const tops of dPositions) {
    for (let i = 0; i < 4; i++) dHeads[i].rectTop = tops[i];
    rtDup.triggerScroll();
    dupSeq.push(activeDupIdx());
}
assert.deepStrictEqual(dupSeq, [0, 1, 2, 3]);

// Clicking TOC item #2 scrolls heading #2 directly even though heading #1 shares id="header-1"
dItems[2].click();
assert.strictEqual(dHeads[2].scrollCount, 1);
assert.strictEqual(dHeads[1].scrollCount, 0);
assert.strictEqual(activeDupIdx(), 2);

console.log("SCROLLSPY_MONOTONIC_DUP_OK");
"""
        self._run_shell_node_harness(page_html, body_js, "SCROLLSPY_MONOTONIC_DUP_OK")

    def test_table_row_cursor_sync_highlights_and_scrolls_row_not_table(self):
        md = (
            "# Table Demo\n\n"
            "| Name | Val |\n"
            "| :--- | ---: |\n"
            "| Alpha | 1 |\n"
            "| Beta | 2 |\n"
            "| Gamma | 3 |\n"
        )
        frag = render_browser_fragment(md)
        self.assertIn('<table data-line="3">', frag)
        self.assertIn('<thead><tr data-line="3">', frag)
        self.assertIn('<tr data-line="5">', frag)
        self.assertIn('<tr data-line="6">', frag)
        self.assertIn('<tr data-line="7">', frag)

        page_html = self._fetch_shell_html(frag, title="Table Row Sync")
        self.assertIn("tr.active-line-highlight", page_html)

        reversed_frag = (
            '<h1 id="table-demo" data-line="1">Table Demo</h1>'
            '<table data-line="3"><thead><tr data-line="3"><th>Name</th><th>Val</th></tr></thead>'
            '<tbody><tr data-line="7"><td>Gamma</td><td>3</td></tr>'
            '<tr data-line="5"><td>Alpha</td><td>1</td></tr>'
            '<tr data-line="6"><td>Beta</td><td>2</td></tr></tbody></table>'
        )

        body_js = f"""
const tableHtml = {json.dumps(frag)};
const reversedHtml = {json.dumps(reversed_frag)};
const rt = bootPreview(tableHtml, {{}});
const content = rt.elements["md-content"];

function byTag(tag) {{
    return content.querySelectorAll("[data-line]").filter((n) => n.tagName === tag);
}}

// 1. Cursor SSE on line 6 (row 2) -> highlights & scrolls <tr data-line="6">, NOT <table>
rt.es.onmessage({{ data: JSON.stringify({{ type: "cursor", cursor_line: 6, highlight_cursor: true, sync_scroll: true }}) }});
let tbls = byTag("TABLE");
let rows = byTag("TR");
assert.strictEqual(tbls.length, 1);
assert.strictEqual(rows.length, 4);
assert.strictEqual(tbls[0].classList.contains("active-line-highlight"), false);
assert.strictEqual(tbls[0].scrollCount, 0);
assert.strictEqual(rows[0].classList.contains("active-line-highlight"), false);
assert.strictEqual(rows[1].classList.contains("active-line-highlight"), false);
assert.strictEqual(rows[2].classList.contains("active-line-highlight"), true);
assert.strictEqual(rows[2].scrollCount, 1);
assert.strictEqual(rows[3].classList.contains("active-line-highlight"), false);

// 2. Cursor SSE on line 3 (header) and line 4 (separator) -> highlights <thead><tr data-line="3">, NOT <table>
rt.es.onmessage({{ data: JSON.stringify({{ type: "cursor", cursor_line: 3, highlight_cursor: true, sync_scroll: true }}) }});
assert.strictEqual(tbls[0].classList.contains("active-line-highlight"), false);
assert.strictEqual(rows[0].classList.contains("active-line-highlight"), true);
assert.strictEqual(rows[0].scrollCount, 1);
assert.strictEqual(rows[2].classList.contains("active-line-highlight"), false);

rt.es.onmessage({{ data: JSON.stringify({{ type: "cursor", cursor_line: 4, highlight_cursor: true, sync_scroll: true }}) }});
assert.strictEqual(tbls[0].classList.contains("active-line-highlight"), false);
assert.strictEqual(rows[0].classList.contains("active-line-highlight"), true);

// 3. Cursor SSE on line 7 (row 3) -> clears row 2/header, highlights & scrolls <tr data-line="7">
rt.es.onmessage({{ data: JSON.stringify({{ type: "cursor", cursor_line: 7, highlight_cursor: true, sync_scroll: true }}) }});
assert.strictEqual(rows[0].classList.contains("active-line-highlight"), false);
assert.strictEqual(rows[2].classList.contains("active-line-highlight"), false);
assert.strictEqual(rows[3].classList.contains("active-line-highlight"), true);
assert.strictEqual(rows[3].scrollCount, 1);
assert.strictEqual(tbls[0].scrollCount, 0);

// 4. Reversed/sorted rows in DOM -> cursor SSE on line 5 still highlights & scrolls <tr data-line="5">
const rtRev = bootPreview(reversedHtml, {{}});
rtRev.es.onmessage({{ data: JSON.stringify({{ type: "cursor", cursor_line: 5, highlight_cursor: true, sync_scroll: true }}) }});
const revRows = rtRev.elements["md-content"].querySelectorAll("[data-line]").filter((n) => n.tagName === "TR");
assert.strictEqual(revRows[2].getAttribute("data-line"), "5");
assert.strictEqual(revRows[2].classList.contains("active-line-highlight"), true);
assert.strictEqual(revRows[2].scrollCount, 1);
assert.strictEqual(revRows[1].classList.contains("active-line-highlight"), false);

console.log("TABLE_ROW_SYNC_OK");
"""
        self._run_shell_node_harness(page_html, body_js, "TABLE_ROW_SYNC_OK")


class TestInteractiveTableTools(unittest.TestCase):
    def test_standalone_and_minihtml_table_controls_flag(self):
        md = (
            "| Col | Amount | Date |\n"
            "| :--- | ---: | :---: |\n"
            "| F2 | $1,200.50 | 2026-11-20 |\n"
            "| F10 | ($45.00) | 2026-11-01 |\n"
        )
        doc_on = render_standalone_html(md, title="Grid Demo")
        self.assertIn("RapsTableTools", doc_on)
        self.assertIn(".md-filter-popover", doc_on)
        self.assertIn("Copy CSV", doc_on)
        self.assertIn("<script>", doc_on)
        self.assertIn("--content-max: 880px;", doc_on)
        self.assertIn("fit-content", doc_on)
        self.assertIn("min-width: 0;", doc_on)

        doc_off = render_standalone_html(md, title="Grid Demo", interactive_tables=False)
        self.assertNotIn("RapsTableTools", doc_off)
        self.assertNotIn(".md-filter-popover", doc_off)
        self.assertNotIn("Copy CSV", doc_off)
        self.assertIn("fit-content", doc_off)
        self.assertIn('id="toc-btn"', doc_off)
        self.assertIn('id="theme-btn"', doc_off)
        self.assertIn('id="width-btn"', doc_off)

        mini = render_minihtml(md, title="Grid Demo")
        self.assertIn("md-table-pre", mini)
        self.assertNotIn("<script", mini)

    def test_standalone_html_feature_parity_and_save_tasks(self):
        md = (
            "# Demo Doc\n\n"
            "> [!TIP]\n"
            "> Helpful hint\n\n"
            "```python\nprint('hi')\n```\n\n"
            "## Tasks\n\n"
            "- [ ] First task\n"
            "- [x] Second task\n\n"
            "| Name | Score |\n"
            "| :--- | ---: |\n"
            "| Alpha | 10 |\n"
        )
        doc = render_standalone_html(md, title="Demo Doc")
        for expected in (
            'id="topbar"',
            'id="toc-btn"',
            'id="width-btn"',
            'id="theme-btn"',
            'id="save-btn"',
            'class="copy-btn"',
            "--warning:",
            "callout-tip",
            ".toc-jump-flash",
            "computeScrollSpyIndex",
        ):
            self.assertIn(expected, doc)
        for forbidden in (
            'id="sync-btn"',
            'id="status-dot"',
            "EventSource",
            "/action/toggle_task",
            " disabled",
        ):
            self.assertNotIn(forbidden, doc)

        main_html = doc.split('<main id="md-content">', 1)[1].split("</main>", 1)[0]
        plain_doc = render_standalone_html("Just plain text.\n", title="Plain")

        body_js = f"""
const mainHtml = {json.dumps(main_html)};

// 1. Heading-less, task-less standalone doc hides TOC & Save buttons
const rtEmpty = bootPreview("<p>Just plain text.</p>", {{}}, {{ standalone: true, hasTocLinks: false, docTitle: "Plain" }});
assert.strictEqual(rtEmpty.elements["toc-btn"].hidden, true);
assert.strictEqual(rtEmpty.elements["toc-panel"].classList.contains("open"), false);
assert.strictEqual(rtEmpty.elements["save-btn"].hidden, true);

// 2. Standalone doc with headings + tasks opens TOC by default and reveals Save HTML
const rt = bootPreview(mainHtml, {{}}, {{ standalone: true, hasTocLinks: true, docTitle: "Demo Doc" }});
const tocBtn = rt.elements["toc-btn"];
const tocPanel = rt.elements["toc-panel"];
const tocList = rt.elements["toc-list"];
const saveBtn = rt.elements["save-btn"];
const widthBtn = rt.elements["width-btn"];
const themeBtn = rt.elements["theme-btn"];
const content = rt.elements["md-content"];

assert.strictEqual(tocBtn.hidden, false);
assert.strictEqual(tocPanel.classList.contains("open"), true);
assert.strictEqual(tocList.children.length, 2);
assert.strictEqual(saveBtn.hidden, false);
assert.strictEqual(saveBtn.textContent, "Save HTML");

// 3. Width & Theme toggles
widthBtn.click();
assert.strictEqual(rt.docEl.getAttribute("data-width"), "full");
assert.strictEqual(widthBtn.textContent, "Width: Full");
themeBtn.click();
assert.strictEqual(rt.docEl.getAttribute("data-theme"), "light");
assert.strictEqual(themeBtn.textContent, "Theme: Light");

// 4. TOC jump flash works and clears after timeout
const heads = content.querySelectorAll("h1, h2, h3, h4, h5, h6");
tocList.children[1].click();
assert.strictEqual(heads[1].scrollCount, 1);
assert.strictEqual(heads[1].classList.contains("toc-jump-flash"), true);
rt.advanceTime(1850);
assert.strictEqual(heads[1].classList.contains("toc-jump-flash"), false);

// 5. Toggling task checkbox updates task-done + dirty Save HTML, and Save writes clean un-wrapped HTML
content._simulateTableWrap();
assert.ok(content.innerHTML.includes("md-table-container"));

const cbs = content.querySelectorAll(".task-checkbox");
assert.strictEqual(cbs.length, 2);
assert.strictEqual(cbs[0].checked, false);
assert.strictEqual(cbs[1].checked, true);

cbs[0].checked = true;
cbs[0].trigger("change");
assert.strictEqual(cbs[0].parentNode.classList.contains("task-done"), true);
assert.strictEqual(saveBtn.textContent, "Save HTML \\u2022");
assert.strictEqual(saveBtn.classList.contains("active"), true);

saveBtn.click();
const dl1 = rt.getLastDownload();
assert.ok(dl1 && dl1.filename === "Demo Doc.html");
assert.ok(dl1.html.startsWith("<!DOCTYPE html>\\n"));
assert.ok(dl1.html.includes('class="task-item task-done" data-line="12"><input type="checkbox" class="task-checkbox" data-line="12" checked />'));
assert.ok(dl1.html.includes("Save HTML"));
assert.ok(!dl1.html.includes("Save HTML \\u2022"));
assert.ok(dl1.html.includes("<table"));
assert.ok(!dl1.html.includes("md-table-container"));

rt.advanceTime(1400);
assert.strictEqual(saveBtn.textContent, "Save HTML");
assert.strictEqual(saveBtn.classList.contains("active"), false);

// Unchecking and saving again removes checked & task-done
cbs[0].checked = false;
cbs[0].trigger("change");
saveBtn.click();
const dl2 = rt.getLastDownload();
assert.ok(dl2.html.includes('class="task-item" data-line="12"><input type="checkbox" class="task-checkbox" data-line="12" />'));

console.log("STANDALONE_PARITY_OK");
"""
        _run_shell_node_harness(self, doc, body_js, "STANDALONE_PARITY_OK")
        self.assertIn("Just plain text.", plain_doc)

    def test_js_sort_filter_and_serializers_via_node(self):
        self.assertNotIn("</script", TABLE_INTERACTIVE_JS.lower())
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("Node.js not installed in PATH")

        with tempfile.TemporaryDirectory() as tmpdir:
            js_path = os.path.join(tmpdir, "table_tools.js")
            harness_path = os.path.join(tmpdir, "harness.js")
            with open(js_path, "w", encoding="utf-8") as fh:
                fh.write(TABLE_INTERACTIVE_JS)

            harness_src = r"""
const assert = require("assert");
const t = require("./table_tools.js");

assert.strictEqual(t._parseNumber("$1,234.50"), 1234.5);
assert.strictEqual(t._parseNumber("($45.00)"), -45);
assert.strictEqual(t._parseNumber("33.3%"), 33.3);
assert.strictEqual(t._parseNumber("2025244 00:01:57"), null);
assert.strictEqual(t._parseNumber("v1.2"), null);

assert.ok(t._parseDate("2026-11-23") < t._parseDate("2026-12-01"));
assert.ok(t._parseDate("01/15/2026 02:30 PM") > t._parseDate("01/15/2026 09:00 AM"));
assert.strictEqual(t._parseDate("2026-02-30"), null);
assert.strictEqual(t._parseDate("12345"), null);

assert.strictEqual(t._detectColumnType(["$10", "($5.50)", "20%", ""]), "number");
assert.strictEqual(t._detectColumnType(["2026-01-01", "2026-01-02", ""]), "date");
assert.strictEqual(t._detectColumnType(["F2", "F10", "Alpha"]), "text");

// Numeric & natural sort with blanks always last in both asc & desc
assert.ok(t._compareCells("$20.00", "$100.00", "number", "asc") < 0);
assert.ok(t._compareCells("($5.00)", "$10.00", "number", "asc") < 0);
assert.ok(t._compareCells("", "$10.00", "number", "asc") > 0);
assert.ok(t._compareCells("", "$10.00", "number", "desc") > 0);
assert.ok(t._compareCells("F2", "F10", "text", "asc") < 0);

// Search expressions (!negate, a|b, multi-word literal)
assert.strictEqual(t._matchesQuery("Approved purchase", "approved"), true);
assert.strictEqual(t._matchesQuery("New York Store", "new york"), true);
assert.strictEqual(t._matchesQuery("Connection timeout error", "error !timeout"), false);
assert.strictEqual(t._matchesQuery("Auth failed error", "error !timeout"), true);
assert.strictEqual(t._matchesQuery("Texas", "california|texas"), true);
assert.strictEqual(t._matchesQuery("Nevada", "california|texas"), false);

// CSV & Markdown serialization
const csv = t._serializeCsv(["Item", "Amt"], [['A, "1"', "$10"], ["B", "$20"]]);
assert.strictEqual(csv, 'Item,Amt\n"A, ""1""' + '",$10\nB,$20');
const md = t._serializeMarkdown(["Col", "Val"], ["left", "right"], [["A|B", "5"]]);
assert.ok(md.includes("| A\\|B |   5 |"));
console.log("JS_OK");
"""
            with open(harness_path, "w", encoding="utf-8") as fh:
                fh.write(harness_src)

            res = subprocess.run(
                [node_bin, harness_path],
                cwd=tmpdir,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            self.assertIn("JS_OK", res.stdout)


if __name__ == "__main__":
    unittest.main()
