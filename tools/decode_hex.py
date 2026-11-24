#!/usr/bin/env python3
"""
Standalone Hex Character Decoding Utility
Decodes hex-escaped byte sequences ({HH}, %HH, \\xHH) in text files, piped streams,
or the system clipboard.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile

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


def _decode_bytes_utf8_with_latin1_fallback(byte_data: bytes) -> str:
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


def decode_hex_text(text: str, pattern_mode: str = "brace"):
    """
    Decodes hex-encoded byte representations within text in a single pass.
    Handles mixed formats without double-decoding literal output sequences,
    and performs byte-by-byte UTF-8 recovery with Latin-1 fallback.

    :param text: String containing hex escape sequences.
    :param pattern_mode: 'brace' ({HH}), 'percent' (%HH), 'escaped' (\\xHH), or 'all'.
    :return: Tuple of (decoded_string, total_hex_tokens_replaced).
    """
    if not text:
        return text, 0

    if pattern_mode == "all":
        group_re = _ALL_GROUP_RE

        def _extract_tokens(raw_group: str):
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


def get_clipboard() -> str:
    """Retrieves UTF-8 text from the system clipboard."""
    if sys.platform.startswith("win"):
        try:
            ps_cmd = (
                "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
                "$c = Get-Clipboard -Raw; if ($null -ne $c) { [Console]::Out.Write($c) }"
            )
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=True,
            )
            return res.stdout.decode("utf-8", errors="replace")
        except (subprocess.SubprocessError, OSError) as e:
            sys.stderr.write(f"Error reading clipboard: {e}\n")
            return ""
    else:
        for cmd in (
            ["pbpaste"],
            ["wl-paste", "--no-newline"],
            ["xclip", "-selection", "clipboard", "-o"],
            ["xsel", "--clipboard", "--output"],
        ):
            try:
                res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
                return res.stdout.decode("utf-8", errors="replace")
            except FileNotFoundError:
                continue
            except subprocess.SubprocessError:
                continue
    return ""


def set_clipboard(text: str) -> bool:
    """Copies UTF-8 text to the system clipboard. Returns True on success."""
    raw_bytes = text.encode("utf-8")
    if sys.platform.startswith("win"):
        try:
            ps_cmd = (
                "[Console]::InputEncoding = [System.Text.Encoding]::UTF8; "
                "[Console]::In.ReadToEnd() | Set-Clipboard"
            )
            subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                input=raw_bytes,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=True,
            )
            return True
        except (subprocess.SubprocessError, OSError) as e:
            sys.stderr.write(f"Error setting clipboard: {e}\n")
            return False
    else:
        for cmd in (
            ["pbcopy"],
            ["wl-copy"],
            ["xclip", "-selection", "clipboard"],
            ["xsel", "--clipboard", "--input"],
        ):
            try:
                subprocess.run(
                    cmd,
                    input=raw_bytes,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    check=True,
                )
                return True
            except FileNotFoundError:
                continue
            except subprocess.SubprocessError:
                continue
    sys.stderr.write("Error setting clipboard: no supported clipboard utility found.\n")
    return False


def _write_stdout_safe(text: str):
    try:
        sys.stdout.write(text)
    except UnicodeEncodeError:
        sys.stdout.buffer.write(text.encode("utf-8", errors="replace"))


def _write_atomic(dest_path: str, lines_iter, encoding: str, make_backup: bool = False):
    dest_dir = os.path.dirname(os.path.abspath(dest_path)) or "."
    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(prefix=".decode_hex_", suffix=".tmp", dir=dest_dir)
        with os.fdopen(fd, "w", encoding=encoding) as out_f:
            for chunk in lines_iter:
                out_f.write(chunk)
        if make_backup:
            shutil.copy2(dest_path, dest_path + ".bak")
        os.replace(tmp_path, dest_path)
    except Exception:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


def main():
    parser = argparse.ArgumentParser(
        description="Decode hex-encoded characters (e.g. {3A} -> :, %20 -> space, \\x2E -> .)"
    )
    parser.add_argument(
        "files",
        nargs="*",
        help="Input file path(s). If omitted and not reading from clipboard, reads from stdin.",
    )
    parser.add_argument(
        "-p",
        "--pattern",
        choices=["brace", "percent", "escaped", "all"],
        default="brace",
        help="Pattern to decode: 'brace' ({HH}), 'percent' (%%HH), 'escaped' (\\xHH), or 'all' (default: brace)",
    )
    parser.add_argument("-o", "--output", help="Output file path (default: print to stdout)")
    parser.add_argument("-i", "--in-place", action="store_true", help="Modify input files in-place atomically")
    parser.add_argument("--backup", action="store_true", help="Create a .bak backup before modifying files in-place")
    parser.add_argument("-c", "--clipboard", action="store_true", help="Read input from the system clipboard")
    parser.add_argument("--clipboard-out", action="store_true", help="Copy decoded result to the system clipboard")
    parser.add_argument("--encoding", default="utf-8", help="File text encoding (default: utf-8)")
    parser.add_argument(
        "--errors",
        choices=["strict", "replace", "ignore"],
        default="strict",
        help="Decode error handler when reading files (default: strict)",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Print operation summary to stderr")

    args = parser.parse_args()

    # Case 1: Clipboard Input
    if args.clipboard:
        content = get_clipboard()
        if not content:
            sys.stderr.write("Clipboard is empty or could not be read.\n")
            sys.exit(1)
        decoded, count = decode_hex_text(content, pattern_mode=args.pattern)
        if args.verbose:
            sys.stderr.write(f"Decoded {count} hex character(s) from clipboard.\n")

        if args.clipboard_out:
            if not set_clipboard(decoded):
                sys.exit(1)
            if args.verbose:
                sys.stderr.write("Copied decoded result to clipboard.\n")

        if args.output:
            with open(args.output, "w", encoding="utf-8") as f:
                f.write(decoded)
        elif not args.clipboard_out:
            _write_stdout_safe(decoded)
        return

    # Case 2: File Inputs
    if args.files:
        processed_files = 0
        failed_files = 0
        total_replaced = 0
        output_chunks = []

        for file_path in args.files:
            if not os.path.exists(file_path):
                sys.stderr.write(f"Error: File not found: {file_path}\n")
                failed_files += 1
                continue
            if os.path.isdir(file_path):
                sys.stderr.write(f"Error: Path is a directory, not a file: {file_path}\n")
                failed_files += 1
                continue

            try:
                if args.in_place:
                    file_count = 0

                    def _decoded_file_lines():
                        nonlocal file_count
                        with open(file_path, "r", encoding=args.encoding, errors=args.errors) as src:
                            for line in src:
                                dec, c = decode_hex_text(line, pattern_mode=args.pattern)
                                file_count += c
                                yield dec

                    # Materialize check cleanly via atomic temp stream
                    _write_atomic(file_path, _decoded_file_lines(), args.encoding, make_backup=args.backup)
                    total_replaced += file_count
                    processed_files += 1
                    if args.verbose:
                        sys.stderr.write(f"[{file_path}] Decoded {file_count} hex tokens in-place.\n")
                elif args.output or args.clipboard_out:
                    with open(file_path, "r", encoding=args.encoding, errors=args.errors) as f:
                        file_chunks = []
                        for line in f:
                            dec, c = decode_hex_text(line, pattern_mode=args.pattern)
                            total_replaced += c
                            file_chunks.append(dec)
                    output_chunks.append("".join(file_chunks))
                    processed_files += 1
                else:
                    with open(file_path, "r", encoding=args.encoding, errors=args.errors) as f:
                        for line in f:
                            dec, c = decode_hex_text(line, pattern_mode=args.pattern)
                            total_replaced += c
                            _write_stdout_safe(dec)
                    processed_files += 1
            except (OSError, UnicodeDecodeError) as e:
                sys.stderr.write(f"Error processing {file_path}: {e}\n")
                failed_files += 1
                continue

        if output_chunks and (args.output or args.clipboard_out):
            combined = "".join(output_chunks)
            if args.output:
                with open(args.output, "w", encoding="utf-8") as f:
                    f.write(combined)
                if args.verbose:
                    sys.stderr.write(f"Saved decoded content to {args.output} ({total_replaced} tokens).\n")
            if args.clipboard_out:
                if not set_clipboard(combined):
                    sys.exit(1)

        if args.verbose:
            sys.stderr.write(
                f"Total: Processed {processed_files} file(s), failed {failed_files}, decoded {total_replaced} hex tokens.\n"
            )
        if failed_files > 0:
            sys.exit(1)
        return

    # Case 3: Stdin Stream Input
    if not sys.stdin.isatty():
        total_replaced = 0
        if args.output or args.clipboard_out:
            chunks = []
            for line in sys.stdin:
                dec, c = decode_hex_text(line, pattern_mode=args.pattern)
                total_replaced += c
                chunks.append(dec)
            combined = "".join(chunks)
            if args.clipboard_out and not set_clipboard(combined):
                sys.exit(1)
            if args.output:
                with open(args.output, "w", encoding="utf-8") as f:
                    f.write(combined)
            elif not args.clipboard_out:
                _write_stdout_safe(combined)
        else:
            for line in sys.stdin:
                dec, c = decode_hex_text(line, pattern_mode=args.pattern)
                total_replaced += c
                _write_stdout_safe(dec)
        if args.verbose:
            sys.stderr.write(f"Decoded {total_replaced} hex tokens from stdin.\n")
        return

    parser.print_help(sys.stderr)
    sys.exit(1)


if __name__ == "__main__":
    main()
