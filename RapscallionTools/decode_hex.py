import os
import re
import threading

import sublime
import sublime_plugin

SETTINGS_FILE = "RapscallionTools.sublime-settings"

HEX_PATTERNS = {
    "brace": (
        re.compile(r"((?:\{[0-9a-fA-F]{2}\})+)"),
        re.compile(r"\{([0-9a-fA-F]{2})\}"),
    ),
    "percent": (
        re.compile(r"((?:%[0-9a-fA-F]{2})+)"),
        re.compile(r"%([0-9a-fA-F]{2})"),
    ),
    "escaped": (
        re.compile(r"((?:\\x[0-9a-fA-F]{2})+)"),
        re.compile(r"\\x([0-9a-fA-F]{2})"),
    ),
}

_ALL_GROUP_RE = re.compile(r"((?:\{[0-9a-fA-F]{2}\}|%[0-9a-fA-F]{2}|\\x[0-9a-fA-F]{2})+)")
_ALL_TOKEN_RE = re.compile(r"\{([0-9a-fA-F]{2})\}|%([0-9a-fA-F]{2})|\\x([0-9a-fA-F]{2})")


def _decode_bytes_utf8_with_latin1_fallback(byte_data):
    """Decodes valid multi-byte UTF-8 sequences and falls back byte-by-byte to Latin-1."""
    try:
        return byte_data.decode("utf-8")
    except UnicodeDecodeError:
        pass

    out = []
    i = 0
    n = len(byte_data)
    while i < n:
        b = byte_data[i]
        if b < 0x80:
            out.append(chr(b))
            i += 1
            continue

        seq_len = 0
        if 0xC2 <= b <= 0xDF:
            seq_len = 2
        elif 0xE0 <= b <= 0xEF:
            seq_len = 3
        elif 0xF0 <= b <= 0xF4:
            seq_len = 4

        if seq_len and i + seq_len <= n:
            try:
                out.append(byte_data[i:i + seq_len].decode("utf-8", errors="strict"))
                i += seq_len
                continue
            except UnicodeDecodeError:
                pass

        out.append(byte_data[i:i + 1].decode("latin-1"))
        i += 1

    return "".join(out)


def decode_hex_text(text, pattern_mode="brace"):
    """
    Decodes hex-encoded byte representations within text in a single pass.
    Handles mixed formats safely without double-decoding literal output sequences,
    and performs byte-by-byte UTF-8 recovery with Latin-1 fallback.

    :param text: String containing hex escape sequences.
    :param pattern_mode: 'brace' ({HH}), 'percent' (%HH), 'escaped' (\\xHH), or 'all'.
    :return: Tuple of (decoded_string, total_hex_tokens_replaced).
    """
    if not text:
        return text, 0

    if pattern_mode == "all":
        group_re = _ALL_GROUP_RE

        def _extract_tokens(raw_group):
            tokens = []
            for m in _ALL_TOKEN_RE.finditer(raw_group):
                tokens.append(m.group(1) or m.group(2) or m.group(3))
            return tokens
    elif pattern_mode in HEX_PATTERNS:
        group_re, byte_re = HEX_PATTERNS[pattern_mode]
        _extract_tokens = byte_re.findall
    else:
        return text, 0

    total_count = 0

    def _replace_group(match):
        nonlocal total_count
        raw_group = match.group(1)
        hex_tokens = _extract_tokens(raw_group)
        if not hex_tokens:
            return raw_group
        total_count += len(hex_tokens)
        byte_data = bytes(int(h, 16) for h in hex_tokens)
        return _decode_bytes_utf8_with_latin1_fallback(byte_data)

    decoded = group_re.sub(_replace_group, text)
    return decoded, total_count


class RapscallionApplyDecodedRegionsCommand(sublime_plugin.TextCommand):
    """Applies precomputed decoded replacements on the main thread."""

    def run(self, edit, replacements=None, expected_cc=None):
        if expected_cc is not None and self.view.change_count() != expected_cc:
            sublime.status_message("Rapscallion: Buffer modified during decode; aborted.")
            return
        total_replaced = 0
        for a, b, decoded, count in sorted(replacements or [], key=lambda item: item[0], reverse=True):
            if count > 0:
                self.view.replace(edit, sublime.Region(a, b), decoded)
                total_replaced += count
        sublime.status_message(f"Rapscallion: Decoded {total_replaced} hex character(s)")


class RapscallionDecodeHexCommand(sublime_plugin.TextCommand):
    """
    Decodes hex-escaped characters in the active buffer.
    - If regions are selected, decodes only selected regions.
    - If no regions are selected, decodes the entire buffer.
    - If to_new_tab is True, outputs the decoded text into an unsaved scratch tab.
    - If to_new_tab is False, replaces text in-place only when hex tokens are found.
    """

    def is_enabled(self, to_new_tab=False, pattern=None):
        if not self.view or self.view.size() <= 0:
            return False
        if not to_new_tab and self.view.is_read_only():
            return False
        return True

    def run(self, edit, to_new_tab=False, pattern=None):
        settings = sublime.load_settings(SETTINGS_FILE)
        active_pattern = pattern if pattern is not None else settings.get("hex_decode_default_pattern", "brace")

        entire_view_region = sublime.Region(0, self.view.size())
        selections = [r for r in self.view.sel() if not r.empty()]
        if not to_new_tab and self.view.is_read_only():
            sublime.status_message("Rapscallion: Buffer is read-only.")
            return

        if to_new_tab:
            if selections:
                source_text = "\n".join(self.view.substr(r) for r in selections)
            else:
                source_text = self.view.substr(entire_view_region)

            orig_name = os.path.basename(self.view.file_name() or "") or self.view.name() or "Buffer"
            orig_syntax = self.view.settings().get("syntax")
            window = self.view.window() or sublime.active_window()
            if not window:
                return

            def _open_result(decoded_text, count):
                if not window.is_valid():
                    return
                new_view = window.new_file()
                new_view.set_name(f"Decoded - {orig_name}")
                new_view.set_scratch(True)
                if orig_syntax:
                    new_view.assign_syntax(orig_syntax)
                new_view.run_command("append", {"characters": decoded_text})
                sublime.status_message(f"Rapscallion: Decoded {count} hex character(s) to new tab")

            if len(source_text) > 1024 * 1024:
                def _worker_tab():
                    dec, cnt = decode_hex_text(source_text, pattern_mode=active_pattern)
                    sublime.set_timeout(lambda: _open_result(dec, cnt), 0)

                threading.Thread(target=_worker_tab, daemon=True).start()
            else:
                decoded_text, count = decode_hex_text(source_text, pattern_mode=active_pattern)
                _open_result(decoded_text, count)
        else:
            target_regions = selections if selections else [entire_view_region]
            total_len = sum(r.size() for r in target_regions)

            if total_len > 1024 * 1024:
                expected_cc = self.view.change_count()
                captured = [(r.begin(), r.end(), self.view.substr(r)) for r in target_regions]
                view = self.view

                def _worker_inplace():
                    reps = []
                    total_cnt = 0
                    for a, b, text in captured:
                        dec, cnt = decode_hex_text(text, pattern_mode=active_pattern)
                        if cnt > 0:
                            reps.append((a, b, dec, cnt))
                            total_cnt += cnt

                    def _apply():
                        if not view.is_valid():
                            return
                        if total_cnt == 0:
                            sublime.status_message("Rapscallion: No hex characters found.")
                            return
                        view.run_command(
                            "rapscallion_apply_decoded_regions",
                            {"replacements": reps, "expected_cc": expected_cc},
                        )

                    sublime.set_timeout(_apply, 0)

                threading.Thread(target=_worker_inplace, daemon=True).start()
            else:
                total_replaced = 0
                for region in sorted(target_regions, key=lambda r: r.begin(), reverse=True):
                    original = self.view.substr(region)
                    decoded, count = decode_hex_text(original, pattern_mode=active_pattern)
                    if count > 0:
                        total_replaced += count
                        self.view.replace(edit, region, decoded)

                if total_replaced == 0:
                    sublime.status_message("Rapscallion: No hex characters found.")
                else:
                    sublime.status_message(f"Rapscallion: Decoded {total_replaced} hex character(s)")
