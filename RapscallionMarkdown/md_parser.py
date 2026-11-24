# -*- coding: utf-8 -*-
"""Zero-dependency Markdown parser for Sublime Text 4 (Python 3.8).

Converts Markdown into:
  1. ST4 minihtml (for HtmlSheet side-panel preview with subl: action links & preformatted tables)
  2. Clean HTML5 fragments (for the localhost SSE browser preview)
  3. Standalone HTML5 documents (with CSS and collapsible TOC sidebar)
"""

import html
import json
import re
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote, unquote

from .md_shell import render_standalone_document


_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)(?:\s+#+\s*)?$")
_FENCE_RE = re.compile(r"^([`~]{3,})(.*)$")
_HR_RE = re.compile(r"^(?:[-*_]\s*){3,}$")
_UL_RE = re.compile(r"^(\s*)([-*+])\s+(.*)$")
_OL_RE = re.compile(r"^(\s*)(\d+)\.\s+(.*)$")
_TASK_RE = re.compile(r"^\[([ xX])\](?:\s+(.*))?$")
_BLOCKQUOTE_RE = re.compile(r"^>\s?(.*)$")
_CALLOUT_RE = re.compile(r"^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*(.*)$", re.IGNORECASE)
_TABLE_SEP_RE = re.compile(
    r"^\s*(?:\|(?:\s*:?-{1,}:?\s*\|)+\s*|(?:\s*:?-{1,}:?\s*\|)+\s*:?-{1,}:?\s*)$"
)

# Inline patterns (applied in safe order after escaping or tokenizing code spans)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"([^\"]*)\")?\)")
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)(?:\s+\"([^\"]*)\")?\)")
_BOLD_ITALIC_RE = re.compile(r"(\*\*\*|___)(.+?)\1")
_BOLD_RE = re.compile(r"(\*\*|__)(.+?)\1")
_ITALIC_RE = re.compile(
    r"(?<!\*)\*(?!\*)(?!\s)(.+?)(?<!\s)(?<!\*)\*(?!\*)"
    r"|(?<![A-Za-z0-9_])_(?!_)(?!\s)(.+?)(?<!\s)(?<!_)_(?![A-Za-z0-9_])"
)
_STRIKE_RE = re.compile(r"~~(.+?)~~")
_TOKEN_RESTORE_RE = re.compile(r"\x00TOK(\d+)\x00")
_SCHEME_RE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9+.-]*):")

_ALLOWED_LINK_SCHEMES = {"http", "https", "mailto", "tel"}
_BR_PLACEHOLDER = "\x00BR\x00"


def slugify(text: str) -> str:
    """Create a GitHub-style heading anchor slug."""
    cleaned = re.sub(r"[^\w\s-]", "", text.strip().lower())
    return re.sub(r"[\s]+", "-", cleaned)


def _unique_slug(raw_title: str, slug_counts: Dict[str, int]) -> str:
    base = slugify(raw_title) or "section"
    count = slug_counts.get(base, 0)
    candidate = base if count == 0 else f"{base}-{count}"
    while candidate in slug_counts:
        count += 1
        candidate = f"{base}-{count}"
    slug_counts[base] = count + 1
    if candidate != base:
        slug_counts[candidate] = max(slug_counts.get(candidate, 0), 1)
    return candidate


def _is_table_header(lines: List[str], idx: int) -> bool:
    if idx + 1 >= len(lines):
        return False
    cur = lines[idx].rstrip("\r")
    nxt = lines[idx + 1].rstrip("\r")
    return "|" in cur and "|" in nxt and bool(_TABLE_SEP_RE.match(nxt))


def _sanitize_url(href: str, allow_data_image: bool = False) -> str:
    m = _SCHEME_RE.match(href or "")
    if not m:
        return href
    scheme = m.group(1).lower()
    if scheme in _ALLOWED_LINK_SCHEMES:
        return href
    if allow_data_image and scheme == "data" and href.strip().lower().startswith("data:image/"):
        return href
    return "#blocked"


def extract_headings(markdown_text: str) -> List[Tuple[int, str, int, str]]:
    """Return list of (level, title, line_number_1based, unique_slug) outside code fences."""
    headings: List[Tuple[int, str, int, str]] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    slug_counts: Dict[str, int] = {}

    for idx, raw_line in enumerate(markdown_text.splitlines(), start=1):
        line = raw_line.rstrip("\r")
        fence_m = _FENCE_RE.match(line.lstrip())
        if fence_m:
            marker = fence_m.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                continue
            elif marker[0] == fence_char and len(marker) >= fence_len and not fence_m.group(2).strip():
                in_fence = False
                continue
        if in_fence:
            continue

        m = _HEADING_RE.match(line)
        if m:
            level = len(m.group(1))
            title = m.group(2).strip()
            headings.append((level, title, idx, _unique_slug(title, slug_counts)))
    return headings


def _render_inline(text: str, mode: str, source_path: Optional[str] = None) -> str:
    """Render inline Markdown (code, images, links, bold, italic, strike, breaks) safely."""
    tokens: List[str] = []

    def stash(html_chunk: str) -> str:
        idx = len(tokens)
        tokens.append(html_chunk)
        return f"\x00TOK{idx}\x00"

    # 1. Extract inline code spans first so inner syntax is never interpreted
    def _code_sub(m: re.Match) -> str:
        escaped = html.escape(m.group(1))
        return stash(f"<code>{escaped}</code>")

    work = _INLINE_CODE_RE.sub(_code_sub, text)
    work = work.replace(_BR_PLACEHOLDER, stash("<br />"))

    # 2. Extract images
    def _img_sub(m: re.Match) -> str:
        alt = html.escape(m.group(1), quote=True)
        src = m.group(2).strip()
        title_attr = f' title="{html.escape(m.group(3), quote=True)}"' if m.group(3) else ""
        if mode == "minihtml":
            label = alt or html.escape(src)
            return stash(f'<span class="md-img-badge">[img: {label}]</span>')
        safe_src = _sanitize_url(src, allow_data_image=True)
        if safe_src == "#blocked":
            src_url = "#blocked"
        elif not safe_src.startswith(("http://", "https://", "data:")):
            # Decode existing %HH once before re-encoding to prevent %2520 double encoding
            src_url = f"/asset?path={quote(unquote(safe_src))}"
        else:
            src_url = html.escape(safe_src, quote=True)
        return stash(f'<img src="{src_url}" alt="{alt}"{title_attr} />')

    work = _IMAGE_RE.sub(_img_sub, work)

    # 3. Extract links
    def _link_sub(m: re.Match) -> str:
        label_raw = m.group(1)
        href_raw = m.group(2).strip()
        title_attr = f' title="{html.escape(m.group(3), quote=True)}"' if m.group(3) else ""
        label_html = _render_inline_formatting_only(html.escape(label_raw))

        if mode == "minihtml":
            args_json = html.escape(json.dumps({"href": href_raw, "source_path": source_path or ""}), quote=True)
            subl_href = f"subl:rapscallion_markdown_open_link {args_json}"
            return stash(f'<a href="{subl_href}"{title_attr}>{label_html}</a>')

        clean_href = _sanitize_url(href_raw, allow_data_image=False)
        safe_href = html.escape(clean_href, quote=True)
        extra = ' target="_blank" rel="noopener"' if clean_href.startswith(("http://", "https://")) else ""
        return stash(f'<a href="{safe_href}"{title_attr}{extra}>{label_html}</a>')

    work = _LINK_RE.sub(_link_sub, work)

    # 4. Escape remaining plain text and apply emphasis
    escaped = html.escape(work)
    formatted = _render_inline_formatting_only(escaped)

    # 5. Restore stashed HTML tokens across nested constructs (e.g. [`code`](url), [![img](a)](b))
    def _restore(m: re.Match) -> str:
        return tokens[int(m.group(1))]

    out = formatted
    for _ in range(5):
        if "\x00TOK" not in out:
            break
        out = _TOKEN_RESTORE_RE.sub(_restore, out)
    return out


def _render_inline_formatting_only(escaped_text: str) -> str:
    """Apply bold, italic, and strikethrough on already-escaped text."""
    out = _BOLD_ITALIC_RE.sub(r"<strong><em>\2</em></strong>", escaped_text)
    out = _BOLD_RE.sub(r"<strong>\2</strong>", out)
    out = _ITALIC_RE.sub(
        lambda m: f"<em>{m.group(1) if m.group(1) is not None else m.group(2)}</em>",
        out,
    )
    out = _STRIKE_RE.sub(r"<del>\1</del>", out)
    return out


def _split_table_row(line: str) -> List[str]:
    """Split a Markdown table row outside inline code spans and escaped `\\|` pipes."""
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|") and not stripped.endswith("\\|"):
        stripped = stripped[:-1]

    cells: List[str] = []
    cur: List[str] = []
    in_code = False
    i = 0
    n = len(stripped)
    while i < n:
        ch = stripped[i]
        if ch == "\\" and i + 1 < n and stripped[i + 1] == "|" and not in_code:
            cur.append("|")
            i += 2
            continue
        if ch == "`":
            in_code = not in_code
            cur.append(ch)
        elif ch == "|" and not in_code:
            cells.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
        i += 1
    cells.append("".join(cur).strip())
    return cells


def _parse_alignments(sep_line: str) -> List[str]:
    cells = _split_table_row(sep_line)
    aligns: List[str] = []
    for c in cells:
        c = c.strip()
        if c.startswith(":") and c.endswith(":"):
            aligns.append("center")
        elif c.endswith(":"):
            aligns.append("right")
        else:
            aligns.append("left")
    return aligns


def _format_minihtml_table(headers: List[str], aligns: List[str], rows: List[List[str]]) -> str:
    """Format a table as aligned plain text inside <pre> because ST4 minihtml lacks <table> layout."""
    num_cols = len(headers)
    norm_rows = [[(r[c] if c < len(r) else "") for c in range(num_cols)] for r in rows]
    widths = [max(3, len(headers[c])) for c in range(num_cols)]
    for r in norm_rows:
        for c in range(num_cols):
            widths[c] = max(widths[c], len(r[c]))

    def _fmt_cell(val: str, width: int, align: str) -> str:
        if align == "right":
            return val.rjust(width)
        if align == "center":
            return val.center(width)
        return val.ljust(width)

    def _fmt_row(vals: List[str]) -> str:
        padded = [
            _fmt_cell(vals[c], widths[c], aligns[c] if c < len(aligns) else "left")
            for c in range(num_cols)
        ]
        return "| " + " | ".join(padded) + " |"

    sep_line = "| " + " | ".join("-" * widths[c] for c in range(num_cols)) + " |"
    text_lines = [_fmt_row(headers), sep_line] + [_fmt_row(r) for r in norm_rows]
    return f'<div class="code-block"><pre class="md-table-pre">{html.escape(chr(10).join(text_lines))}</pre></div>'


def _is_active(start_line: int, end_line: int, cursor_line: Optional[int]) -> bool:
    return cursor_line is not None and start_line <= cursor_line <= end_line


def _join_paragraph_lines(raw_lines: List[str]) -> str:
    parts: List[str] = []
    for idx, ln in enumerate(raw_lines):
        if idx < len(raw_lines) - 1:
            if ln.endswith("  "):
                parts.append(ln.rstrip() + _BR_PLACEHOLDER + " ")
            elif ln.endswith("\\") and not ln.endswith("\\\\"):
                parts.append(ln[:-1].rstrip() + _BR_PLACEHOLDER + " ")
            else:
                parts.append(ln.strip() + " ")
        else:
            parts.append(ln.strip())
    return "".join(parts)


def _render_blocks(
    markdown_text: str,
    mode: str,
    source_path: Optional[str] = None,
    cursor_line: Optional[int] = None,
    line_offset: int = 0,
    slug_counts: Optional[Dict[str, int]] = None,
) -> str:
    """Parse Markdown lines into HTML blocks for 'minihtml', 'browser', or 'standalone'."""
    lines = markdown_text.splitlines()
    n = len(lines)
    i = 0
    out: List[str] = []
    if slug_counts is None:
        slug_counts = {}

    while i < n:
        line = lines[i].rstrip("\r")
        stripped = line.strip()

        # Blank line
        if not stripped:
            i += 1
            continue

        # Fenced code block
        fence_m = _FENCE_RE.match(line.lstrip())
        if fence_m:
            marker = fence_m.group(1)
            fence_char = marker[0]
            fence_len = len(marker)
            lang = fence_m.group(2).strip().split()[0] if fence_m.group(2).strip() else ""
            start_line = line_offset + i + 1
            i += 1
            code_lines: List[str] = []
            while i < n:
                cur = lines[i].rstrip("\r")
                close_m = _FENCE_RE.match(cur.lstrip())
                if (
                    close_m
                    and close_m.group(1)[0] == fence_char
                    and len(close_m.group(1)) >= fence_len
                    and not close_m.group(2).strip()
                ):
                    i += 1
                    break
                code_lines.append(cur)
                i += 1

            code_escaped = html.escape("\n".join(code_lines))
            lang_escaped = html.escape(lang)
            end_line = line_offset + i
            active_cls = " active-block" if (mode == "minihtml" and _is_active(start_line, end_line, cursor_line)) else ""
            if mode == "minihtml":
                badge = f'<div class="code-lang">{lang_escaped}</div>' if lang_escaped else ""
                out.append(f'<div class="code-block{active_cls}">{badge}<pre><code>{code_escaped}</code></pre></div>')
            else:
                lang_cls = f' class="language-{lang_escaped}"' if lang_escaped else ""
                badge = f'<span class="code-lang">{lang_escaped}</span>' if lang_escaped else '<span class="code-lang">text</span>'
                copy_btn = '<button class="copy-btn" type="button">Copy</button>'
                out.append(
                    f'<div class="code-block" data-line="{start_line}">'
                    f'<div class="code-header">{badge}{copy_btn}</div>'
                    f'<pre><code{lang_cls}>{code_escaped}</code></pre></div>'
                )
            continue

        # Heading
        head_m = _HEADING_RE.match(line)
        if head_m:
            level = len(head_m.group(1))
            raw_title = head_m.group(2).strip()
            line_num = line_offset + i + 1
            slug = html.escape(_unique_slug(raw_title, slug_counts), quote=True)
            title_html = _render_inline(raw_title, mode, source_path)
            if mode == "minihtml":
                args_json = html.escape(json.dumps({"line": line_num}), quote=True)
                jump_href = f"subl:rapscallion_markdown_jump_line {args_json}"
                active_cls = ' class="active-block"' if _is_active(line_num, line_num, cursor_line) else ""
                out.append(f'<h{level} id="{slug}"{active_cls}><a class="heading-link" href="{jump_href}">{title_html}</a></h{level}>')
            else:
                out.append(f'<h{level} id="{slug}" data-line="{line_num}">{title_html}</h{level}>')
            i += 1
            continue

        # Horizontal rule
        if _HR_RE.match(stripped):
            out.append("<hr />")
            i += 1
            continue

        # Table (header + separator row)
        if _is_table_header(lines, i):
            start_line = line_offset + i + 1
            headers = _split_table_row(line)
            aligns = _parse_alignments(lines[i + 1].rstrip("\r"))
            i += 2
            rows: List[Tuple[int, List[str]]] = []
            while i < n:
                rline = lines[i].rstrip("\r")
                if not rline.strip() or "|" not in rline:
                    break
                rows.append((line_offset + i + 1, _split_table_row(rline)))
                i += 1

            if mode == "minihtml":
                out.append(_format_minihtml_table(headers, aligns, [r for _, r in rows]))
            else:
                tbl: List[str] = [f'<table data-line="{start_line}">']
                tbl.append(f'<thead><tr data-line="{start_line}">')
                for idx_c, hcell in enumerate(headers):
                    align = aligns[idx_c] if idx_c < len(aligns) else "left"
                    tbl.append(f'<th style="text-align:{align}">{_render_inline(hcell, mode, source_path)}</th>')
                tbl.append("</tr></thead><tbody>")
                for row_line, row in rows:
                    tbl.append(f'<tr data-line="{row_line}">')
                    for idx_c in range(len(headers)):
                        val = row[idx_c] if idx_c < len(row) else ""
                        align = aligns[idx_c] if idx_c < len(aligns) else "left"
                        tbl.append(f'<td style="text-align:{align}">{_render_inline(val, mode, source_path)}</td>')
                    tbl.append("</tr>")
                tbl.append("</tbody></table>")
                out.append("".join(tbl))
            continue

        # Blockquote / Callout
        if _BLOCKQUOTE_RE.match(line):
            bq_base_offset = line_offset + i
            start_line = bq_base_offset + 1
            bq_lines: List[str] = []
            while i < n:
                cur = lines[i].rstrip("\r")
                bm = _BLOCKQUOTE_RE.match(cur)
                if not bm:
                    break
                bq_lines.append(bm.group(1))
                i += 1

            callout_m = _CALLOUT_RE.match(bq_lines[0].strip()) if bq_lines else None
            end_line = line_offset + i
            active_cls = " active-block" if (mode == "minihtml" and _is_active(start_line, end_line, cursor_line)) else ""
            if callout_m:
                kind = callout_m.group(1).upper()
                first_rest = callout_m.group(2).strip()
                body_lines = ([first_rest] if first_rest else []) + bq_lines[1:]
                body_offset = bq_base_offset if first_rest else (bq_base_offset + 1)
                body_html = _render_blocks(
                    "\n".join(body_lines),
                    mode,
                    source_path=source_path,
                    cursor_line=None,
                    line_offset=body_offset,
                    slug_counts=slug_counts,
                )
                kind_lower = kind.lower()
                out.append(
                    f'<div class="callout callout-{kind_lower}{active_cls}" data-line="{start_line}">'
                    f'<div class="callout-title">{html.escape(kind)}</div>'
                    f'<div class="callout-body">{body_html}</div></div>'
                )
            else:
                inner_html = _render_blocks(
                    "\n".join(bq_lines),
                    mode,
                    source_path=source_path,
                    cursor_line=None,
                    line_offset=bq_base_offset,
                    slug_counts=slug_counts,
                )
                if mode == "minihtml":
                    cls_attr = ' class="active-block"' if active_cls else ""
                    out.append(f"<blockquote{cls_attr}>{inner_html}</blockquote>")
                else:
                    out.append(f'<blockquote data-line="{start_line}">{inner_html}</blockquote>')
            continue

        # Unordered or Ordered List
        ul_m = _UL_RE.match(line)
        ol_m = _OL_RE.match(line)
        if ul_m or ol_m:
            list_html, i = _parse_list(lines, i, mode, source_path, cursor_line, line_offset=line_offset)
            out.append(list_html)
            continue

        # Paragraph (collect contiguous non-block lines)
        start_line = line_offset + i + 1
        para_lines: List[str] = [line]
        i += 1
        while i < n:
            nxt = lines[i].rstrip("\r")
            nxt_s = nxt.strip()
            if (
                not nxt_s
                or _HEADING_RE.match(nxt)
                or _FENCE_RE.match(nxt.lstrip())
                or _HR_RE.match(nxt_s)
                or _BLOCKQUOTE_RE.match(nxt)
                or _UL_RE.match(nxt)
                or _OL_RE.match(nxt)
                or _is_table_header(lines, i)
            ):
                break
            para_lines.append(nxt)
            i += 1

        end_line = line_offset + i
        para_text = _join_paragraph_lines(para_lines)
        if mode == "minihtml":
            cls_attr = ' class="active-block"' if _is_active(start_line, end_line, cursor_line) else ""
            out.append(f"<p{cls_attr}>{_render_inline(para_text, mode, source_path)}</p>")
        else:
            out.append(f'<p data-line="{start_line}">{_render_inline(para_text, mode, source_path)}</p>')

    return "\n".join(out)


def _append_nested_to_item(item_html: str, nested_html: str) -> str:
    if item_html.endswith("</div>"):
        return item_html[:-6] + "\n" + nested_html + "</div>"
    if item_html.endswith("</li>"):
        return item_html[:-5] + "\n" + nested_html + "</li>"
    return item_html + nested_html


def _parse_list(
    lines: List[str],
    start_idx: int,
    mode: str,
    source_path: Optional[str],
    cursor_line: Optional[int] = None,
    line_offset: int = 0,
) -> Tuple[str, int]:
    """Parse flat or nested Markdown lists (including task checkboxes)."""
    n = len(lines)
    first_line = lines[start_idx].rstrip("\r")
    first_ul = _UL_RE.match(first_line)
    first_ol = _OL_RE.match(first_line)
    base_indent = len((first_ul or first_ol).group(1))
    tag = "ul" if first_ul else "ol"

    raw_items: List[Tuple[bool, str]] = []  # (is_task, html)
    i = start_idx

    while i < n:
        cur = lines[i].rstrip("\r")
        if not cur.strip():
            j = i + 1
            while j < n and not lines[j].strip():
                j += 1
            if j < n:
                nm_u = _UL_RE.match(lines[j].rstrip("\r"))
                nm_o = _OL_RE.match(lines[j].rstrip("\r"))
                if (nm_u and len(nm_u.group(1)) >= base_indent) or (nm_o and len(nm_o.group(1)) >= base_indent):
                    i = j
                    continue
            break

        m_u = _UL_RE.match(cur)
        m_o = _OL_RE.match(cur)
        m = m_u or m_o
        if not m:
            break

        indent = len(m.group(1))
        if indent < base_indent:
            break
        if indent > base_indent:
            nested_html, i = _parse_list(lines, i, mode, source_path, cursor_line, line_offset=line_offset)
            if raw_items:
                is_t, prev_html = raw_items[-1]
                raw_items[-1] = (is_t, _append_nested_to_item(prev_html, nested_html))
            else:
                if mode == "minihtml":
                    raw_items.append((False, f"<div>{nested_html}</div>"))
                else:
                    raw_items.append((False, f"<li>{nested_html}</li>"))
            continue

        cur_tag = "ul" if m_u else "ol"
        if cur_tag != tag:
            break

        line_num = line_offset + i + 1
        item_text = m.group(3)
        task_m = _TASK_RE.match(item_text)
        active_cls = " active-block" if (mode == "minihtml" and _is_active(line_num, line_num, cursor_line)) else ""
        if task_m:
            checked = task_m.group(1).lower() == "x"
            task_body_text = task_m.group(2) or ""
            body = _render_inline(task_body_text, mode, source_path)
            if mode == "minihtml":
                args_json = html.escape(json.dumps({"line": line_num}), quote=True)
                toggle_href = f"subl:rapscallion_markdown_toggle_task_from_sheet {args_json}"
                box = "[x]" if checked else "[ ]"
                cls = "task-done" if checked else "task-open"
                raw_items.append((
                    True,
                    f'<div class="task-item {cls}{active_cls}">'
                    f'<a class="task-box" href="{toggle_href}">{box}</a> {body}</div>',
                ))
            else:
                chk_attr = " checked" if checked else ""
                cls = "task-item task-done" if checked else "task-item"
                raw_items.append((
                    True,
                    f'<li class="{cls}" data-line="{line_num}">'
                    f'<input type="checkbox" class="task-checkbox" data-line="{line_num}"{chk_attr} /> '
                    f'<span>{body}</span></li>',
                ))
        else:
            if mode == "minihtml":
                cls_attr = ' class="active-block"' if active_cls else ""
                raw_items.append((False, f"<li{cls_attr}>{_render_inline(item_text, mode, source_path)}</li>"))
            else:
                raw_items.append((False, f'<li data-line="{line_num}">{_render_inline(item_text, mode, source_path)}</li>'))
        i += 1

    if mode == "minihtml" and any(is_t for is_t, _ in raw_items):
        fixed_items = []
        for is_t, item_html in raw_items:
            if not is_t and item_html.startswith("<li"):
                inner = re.sub(r"^<li([^>]*)>", r"<div\1>", item_html, count=1)
                if inner.endswith("</li>"):
                    inner = inner[:-5] + "</div>"
                fixed_items.append(inner)
            else:
                fixed_items.append(item_html)
        return '<div class="task-list">\n' + "\n".join(fixed_items) + "\n</div>", i

    rendered_items = [item_html for _, item_html in raw_items]
    return f"<{tag}>\n" + "\n".join(rendered_items) + f"\n</{tag}>", i


def render_minihtml(
    markdown_text: str,
    source_path: Optional[str] = None,
    title: str = "Markdown Preview",
    cursor_line: Optional[int] = None,
) -> str:
    """Render complete ST4 minihtml document using theme CSS variables."""
    body = _render_blocks(markdown_text, mode="minihtml", source_path=source_path, cursor_line=cursor_line)
    safe_title = html.escape(title)
    if not body.strip():
        body = '<p class="empty-hint"><em>Empty Markdown document. Start typing to preview.</em></p>'

    return f"""<html>
<head>
<style>
body {{
    font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
    font-size: 1.0rem;
    line-height: 1.55;
    margin: 0;
    padding: 14px 18px;
    color: var(--foreground);
    background-color: var(--background);
}}
.md-header {{
    font-size: 0.85rem;
    color: color(var(--foreground) alpha(0.65));
    border-bottom: 1px solid color(var(--foreground) alpha(0.18));
    padding-bottom: 6px;
    margin-bottom: 12px;
}}
h1, h2, h3, h4, h5, h6 {{
    margin-top: 1.1rem;
    margin-bottom: 0.45rem;
    font-weight: 600;
    color: var(--bluish);
}}
h1 {{ font-size: 1.55rem; border-bottom: 1px solid color(var(--foreground) alpha(0.18)); padding-bottom: 4px; }}
h2 {{ font-size: 1.3rem; }}
h3 {{ font-size: 1.12rem; color: var(--cyanish); }}
a {{ color: var(--bluish); text-decoration: none; }}
a.heading-link {{ color: inherit; }}
p {{ margin: 0.55rem 0; }}
code {{
    font-family: Consolas, "Courier New", monospace;
    font-size: 0.92em;
    background-color: color(var(--background) blend(var(--foreground) 90%));
    padding: 1px 4px;
    border-radius: 3px;
}}
.code-block {{
    background-color: color(var(--background) blend(var(--foreground) 93%));
    border: 1px solid color(var(--foreground) alpha(0.16));
    border-radius: 5px;
    padding: 8px 10px;
    margin: 8px 0;
}}
.code-lang {{
    font-size: 0.78rem;
    color: var(--yellowish);
    margin-bottom: 4px;
}}
pre {{
    margin: 0;
    font-family: Consolas, "Courier New", monospace;
    font-size: 0.9em;
}}
pre code {{
    background-color: transparent;
    padding: 0;
}}
.md-table-pre {{
    line-height: 1.4;
}}
blockquote {{
    margin: 8px 0;
    padding: 4px 12px;
    border-left: 3px solid var(--bluish);
    color: color(var(--foreground) alpha(0.82));
    background-color: color(var(--background) blend(var(--bluish) 94%));
}}
.callout {{
    margin: 8px 0;
    padding: 8px 12px;
    border-left: 3px solid var(--bluish);
    background-color: color(var(--background) blend(var(--bluish) 92%));
    border-radius: 3px;
}}
.callout-tip {{ border-left-color: var(--greenish); background-color: color(var(--background) blend(var(--greenish) 92%)); }}
.callout-important {{ border-left-color: var(--purplish); background-color: color(var(--background) blend(var(--purplish) 92%)); }}
.callout-warning {{ border-left-color: var(--yellowish); background-color: color(var(--background) blend(var(--yellowish) 92%)); }}
.callout-caution {{ border-left-color: var(--redish); background-color: color(var(--background) blend(var(--redish) 92%)); }}
.callout-title {{ font-weight: bold; font-size: 0.85rem; margin-bottom: 2px; }}
ul, ol {{ margin: 6px 0; padding-left: 20px; }}
li {{ margin: 3px 0; }}
.task-list {{ margin: 6px 0; padding-left: 6px; }}
.task-list .task-list {{ margin-left: 16px; }}
.task-item {{ margin: 4px 0; }}
a.task-box {{
    font-family: Consolas, monospace;
    font-weight: bold;
    color: var(--greenish);
    background-color: color(var(--background) blend(var(--greenish) 88%));
    padding: 0 4px;
    border-radius: 3px;
}}
.task-open a.task-box {{
    color: var(--yellowish);
    background-color: color(var(--background) blend(var(--yellowish) 88%));
}}
.task-done {{ color: color(var(--foreground) alpha(0.55)); }}
hr {{
    border: none;
    border-top: 1px solid color(var(--foreground) alpha(0.22));
    margin: 12px 0;
}}
.md-img-badge {{
    color: var(--yellowish);
    font-family: Consolas, monospace;
    font-size: 0.88em;
}}
.active-block {{
    background-color: color(var(--background) blend(var(--bluish) 88%));
    border-left: 3px solid var(--bluish);
    padding-left: 8px;
    border-radius: 3px;
}}
</style>
</head>
<body>
<div class="md-header">{safe_title}</div>
{body}
</body>
</html>"""


def render_browser_fragment(markdown_text: str, source_path: Optional[str] = None) -> str:
    """Render clean HTML5 body fragment for SSE browser updates and static export."""
    body = _render_blocks(markdown_text, mode="browser", source_path=source_path)
    if not body.strip():
        return '<p class="empty-hint"><em>Empty Markdown document. Start typing in Sublime Text to preview.</em></p>'
    return body


def render_standalone_html(
    markdown_text: str,
    title: str = "Markdown Document",
    source_path: Optional[str] = None,
    interactive_tables: bool = True,
) -> str:
    """Render a self-contained static HTML5 document with full preview parity (minus live sync)."""
    body = _render_blocks(markdown_text, mode="standalone", source_path=source_path)
    if not body.strip():
        body = "<p><em>Empty Markdown document.</em></p>"

    headings = extract_headings(markdown_text)
    toc_links = "".join(
        f'<a class="toc-item lvl-{lvl}" href="#{html.escape(slug, quote=True)}">{html.escape(hd)}</a>'
        for lvl, hd, _, slug in headings
    )
    return render_standalone_document(
        body_html=body,
        title=title,
        toc_links_html=toc_links,
        interactive_tables=interactive_tables,
    )
