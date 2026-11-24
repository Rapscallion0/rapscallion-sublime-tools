import sublime
import sublime_plugin


def _skip_xml_quoted_tag_end(text, pos):
    """Advance from `<tag...` past attributes/quotes to matching `>`, ignoring `>` inside quotes."""
    n = len(text)
    in_quote = None
    i = pos
    while i < n:
        ch = text[i]
        if in_quote is not None:
            if ch == in_quote:
                in_quote = None
        else:
            if ch in ("'", '"'):
                in_quote = ch
            elif ch == ">":
                return i
        i += 1
    return -1


def _scan_xml_tokens(text):
    """Tokenize XML elements as `(kind, name, start, end)` tuples skipping comments/CDATA/PI."""
    tokens = []
    n = len(text)
    i = 0
    while i < n:
        lt = text.find("<", i)
        if lt == -1:
            break
        if text.startswith("<!--", lt):
            end = text.find("-->", lt + 4)
            i = (end + 3) if end != -1 else n
            continue
        if text.startswith("<![CDATA[", lt):
            end = text.find("]]>", lt + 9)
            i = (end + 3) if end != -1 else n
            continue
        if lt + 1 < n and text[lt + 1] in ("?", "!"):
            gt = text.find(">", lt + 2)
            i = (gt + 1) if gt != -1 else n
            continue

        gt = _skip_xml_quoted_tag_end(text, lt + 1)
        if gt == -1:
            break

        inner = text[lt + 1:gt].strip()
        if not inner:
            i = gt + 1
            continue

        is_closing = inner.startswith("/")
        is_self_closing = (not is_closing) and inner.endswith("/")
        body = inner[1:].strip() if is_closing else (inner[:-1].strip() if is_self_closing else inner)
        name = body.split(None, 1)[0] if body else ""
        if name:
            kind = "self" if is_self_closing else ("close" if is_closing else "open")
            tokens.append((kind, name, lt, gt + 1))
        i = gt + 1
    return tokens


def find_matching_xml_tag_offset(text, pt):
    """
    Find the counterpart XML tag offset for cursor position `pt`.
    Handles attributes containing quotes/`>`, nested tags, comments, CDATA, and self-closing tags.
    """
    if not text:
        return None
    tokens = _scan_xml_tokens(text)
    pairs = []
    stack = []
    for tok in tokens:
        kind, name, start, end = tok
        if kind == "self":
            pairs.append((tok, tok))
        elif kind == "open":
            stack.append(tok)
        elif kind == "close":
            for s_idx in range(len(stack) - 1, -1, -1):
                if stack[s_idx][1] == name:
                    opener = stack.pop(s_idx)
                    pairs.append((opener, tok))
                    break

    # Prefer direct tag hit first
    for opener, closer in pairs:
        if opener is closer and opener[2] <= pt <= opener[3]:
            return opener[2] + 1
        if opener[2] <= pt <= opener[3]:
            return closer[2] + 2
        if closer[2] <= pt <= closer[3]:
            return opener[2] + 1

    # Otherwise find innermost enclosing element containing `pt`
    enclosing = [
        (opener, closer)
        for opener, closer in pairs
        if opener is not closer and opener[2] <= pt <= closer[3]
    ]
    if enclosing:
        opener, closer = min(enclosing, key=lambda pair: pair[1][3] - pair[0][2])
        if abs(pt - opener[2]) <= abs(pt - closer[2]):
            return closer[2] + 2
        return opener[2] + 1
    return None


class JumpXmlTagCommand(sublime_plugin.TextCommand):
    def is_enabled(self):
        sel = self.view.sel()
        if not sel:
            return False
        return self.view.match_selector(sel[0].b, "text.xml, embedding.xml")

    def run(self, edit):
        view = self.view
        sel = view.sel()
        if not sel:
            return

        orig_pt = sel[0].b
        if not view.match_selector(orig_pt, "text.xml, embedding.xml"):
            sublime.status_message("[RapscallionTools] Jump XML Tag only applies to XML buffers.")
            return

        text = view.substr(sublime.Region(0, view.size()))
        new_regions = []
        for r in list(sel):
            target = find_matching_xml_tag_offset(text, r.b)
            if target is not None:
                new_regions.append(sublime.Region(target, target))

        if not new_regions:
            sublime.status_message("[RapscallionTools] No matching XML tag found.")
            return

        sel.clear()
        for r in new_regions:
            sel.add(r)
        view.show(new_regions[0].b)
