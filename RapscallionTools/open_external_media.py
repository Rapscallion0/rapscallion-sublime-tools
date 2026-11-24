import datetime
import html
import os
import subprocess
import sys
import urllib.parse

import sublime
import sublime_plugin

SETTINGS_FILE = "RapscallionTools.sublime-settings"

ACTIVE_MEDIA_VIEWS = {}      # (window_id, norm_path) -> view_id
PERSISTENT_PHANTOMS = {}     # view_id -> PhantomSet
APP_NAME_CACHE = {}          # ext -> app_name
PENDING_MEDIA_LAUNCHES = set()  # {(window_id, norm_path)}


def plugin_unloaded():
    ACTIVE_MEDIA_VIEWS.clear()
    PERSISTENT_PHANTOMS.clear()
    APP_NAME_CACHE.clear()
    PENDING_MEDIA_LAUNCHES.clear()


def get_setting(key, default=None):
    return sublime.load_settings(SETTINGS_FILE).get(key, default)


def _normalize_ext(ext):
    if not isinstance(ext, str):
        return ""
    clean = ext.strip().lower()
    if clean and not clean.startswith("."):
        clean = "." + clean
    return clean


def _get_override_command(ext):
    overrides = get_setting("external_app_overrides", {})
    if not isinstance(overrides, dict):
        return None
    target_ext = _normalize_ext(ext)
    if not target_ext:
        return None
    for k, val in overrides.items():
        if _normalize_ext(k) == target_ext and val:
            if isinstance(val, str):
                return [val]
            if isinstance(val, list) and val and all(isinstance(x, str) for x in val):
                return list(val)
    return None


def get_windows_app_name(ext):
    try:
        import winreg
        user_choice_path = rf"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\{ext}\UserChoice"
        prog_id = None
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, user_choice_path) as key:
                prog_id, _ = winreg.QueryValueEx(key, "ProgId")
        except OSError:
            pass

        if not prog_id:
            try:
                with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, ext) as key:
                    val = winreg.QueryValue(key, "")
                    if isinstance(val, str):
                        prog_id = val
            except OSError:
                pass

        if not prog_id:
            return None

        shell_open_path = rf"{prog_id}\shell\open\command"
        raw_cmd = None
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, shell_open_path) as key:
                val = winreg.QueryValue(key, "")
                if isinstance(val, str):
                    raw_cmd = val
        except OSError:
            pass

        if raw_cmd:
            raw_cmd = raw_cmd.strip()
            exe = raw_cmd[1:].split('"', 1)[0] if raw_cmd.startswith('"') else raw_cmd.split()[0]
            base_exe = os.path.splitext(os.path.basename(exe))[0]
            if base_exe.lower() not in ("openwith", "cmd", "explorer", "rundll32"):
                return base_exe.capitalize()

        if "AppX" in prog_id or "Microsoft." in prog_id:
            for part in prog_id.split("."):
                if part.lower() not in ("appx", "microsoft", "windows", "default"):
                    return part.capitalize()
    except Exception:
        pass
    return None


def detect_default_app(file_path):
    ext = _normalize_ext(os.path.splitext(file_path)[1])
    override_cmd = _get_override_command(ext)
    if override_cmd:
        return os.path.splitext(os.path.basename(override_cmd[0]))[0].capitalize()

    if ext in APP_NAME_CACHE:
        return APP_NAME_CACHE[ext]

    detected = None
    try:
        if sys.platform.startswith("win"):
            detected = get_windows_app_name(ext)
            if detected and detected.lower() in ("windows", "system", "unknown"):
                detected = None
        elif sys.platform.startswith("darwin"):
            safe_path = (
                file_path.replace("\r", "")
                .replace("\n", "")
                .replace("\\", "\\\\")
                .replace('"', '\\"')
            )
            script = (
                f'tell application "Finder" to set app_path to application file id '
                f'(default application of (POSIX file "{safe_path}" as alias)) as text\n'
                f"POSIX path of app_path"
            )
            out = (
                subprocess.check_output(["osascript", "-e", script], stderr=subprocess.DEVNULL, timeout=3)
                .decode("utf-8", "ignore")
                .strip()
            )
            if out:
                app_name = os.path.basename(out.rstrip("/")).replace(".app", "")
                if app_name.lower() not in ("finder", "system"):
                    detected = app_name
        else:
            mime = (
                subprocess.check_output(["xdg-mime", "query", "filetype", file_path], stderr=subprocess.DEVNULL, timeout=3)
                .decode("utf-8", "ignore")
                .strip()
            )
            if mime:
                desktop = (
                    subprocess.check_output(["xdg-mime", "query", "default", mime], stderr=subprocess.DEVNULL, timeout=3)
                    .decode("utf-8", "ignore")
                    .strip()
                )
                if desktop:
                    detected = desktop.replace(".desktop", "").capitalize()
    except Exception:
        pass

    APP_NAME_CACHE[ext] = detected
    return detected


def launch_external(file_path):
    ext = os.path.splitext(file_path)[1].lower()
    override_cmd = _get_override_command(ext)

    if override_cmd:
        try:
            subprocess.Popen(override_cmd + [file_path])
            return
        except Exception as exc:
            print(f"[RapscallionTools] Custom override launch failed: {exc}")

    try:
        if sys.platform.startswith("win"):
            os.startfile(file_path)
        elif sys.platform.startswith("darwin"):
            subprocess.Popen(["open", file_path])
        else:
            subprocess.Popen(["xdg-open", file_path])
    except Exception as exc:
        print(f"[RapscallionTools] Launch failed: {exc}")


def format_file_size(size_bytes):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size_bytes < 1024.0:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024.0
    return f"{size_bytes:.1f} PB"


def on_phantom_click(href):
    if href.startswith("action:reopen?path="):
        target_path = urllib.parse.unquote(href.split("?path=", 1)[1])

        def _reopen():
            if os.path.exists(target_path):
                launch_external(target_path)

        sublime.set_timeout_async(_reopen, 0)
    elif href.startswith("action:reveal?path="):
        target_path = urllib.parse.unquote(href.split("?path=", 1)[1])

        def _reveal():
            folder = os.path.dirname(target_path)
            if os.path.isdir(folder):
                try:
                    if sys.platform.startswith("win"):
                        norm_target = os.path.normpath(target_path)
                        subprocess.Popen(["explorer", f"/select,{norm_target}"])
                    elif sys.platform.startswith("darwin"):
                        subprocess.Popen(["open", "-R", target_path])
                    else:
                        subprocess.Popen(["xdg-open", folder])
                except Exception as exc:
                    print(f"[RapscallionTools] Reveal failed: {exc}")

        sublime.set_timeout_async(_reveal, 0)
    elif href.startswith("action:copy?path="):
        target_path = urllib.parse.unquote(href.split("?path=", 1)[1])
        sublime.set_clipboard(target_path)
        sublime.status_message("[RapscallionTools] Copied path to clipboard")


def _read_media_metadata(file_path):
    file_size = "Unknown"
    modified_time = "Unknown"
    try:
        if os.path.exists(file_path):
            st = os.stat(file_path)
            file_size = format_file_size(st.st_size)
            modified_time = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %I:%M %p")
    except OSError:
        pass
    return file_size, modified_time


def build_card_html(file_path, app_name, file_size="Unknown", modified_time="Unknown"):
    launched_time = datetime.datetime.now().strftime("%I:%M:%S %p")
    file_name_only = os.path.basename(file_path)
    ext = os.path.splitext(file_name_only)[1].upper().replace(".", "")
    encoded_path = urllib.parse.quote(file_path)

    safe_app_name = html.escape(app_name) if app_name else ""
    safe_file_name = html.escape(file_name_only)
    safe_file_path = html.escape(file_path)
    safe_ext = html.escape(ext)
    safe_size = html.escape(str(file_size))
    safe_modified = html.escape(str(modified_time))
    safe_launched = html.escape(launched_time)

    if safe_app_name:
        subtitle_text = f"Opened in <b>{safe_app_name}</b>"
        app_row = f"""
            <div class="meta-row">
                <div class="meta-label">EXTERNAL APP</div>
                <div class="meta-value"><b>{safe_app_name}</b></div>
            </div>
        """
        button_text = f"Re-open in {safe_app_name}"
    else:
        subtitle_text = "Opened in external viewer"
        app_row = ""
        button_text = "Re-open in External App"

    return f"""
    <body id="rapscallion-media-preview">
        <style>
            body {{
                background-color: var(--background);
                color: var(--foreground);
                font-family: system-ui, -apple-system, blinkmacsystemfont, "Segoe UI", roboto, sans-serif;
                padding: 24px;
            }}
            .card {{
                background-color: color(var(--background) blend(var(--foreground) 95%));
                border: 1px solid color(var(--foreground) blend(var(--background) 14%));
                border-radius: 6px;
                padding: 20px;
            }}
            .badge {{
                background-color: var(--accent);
                color: #ffffff;
                padding: 2px 8px;
                border-radius: 4px;
                font-size: 11px;
                font-weight: bold;
            }}
            .title {{
                font-size: 18px;
                font-weight: bold;
                margin-top: 10px;
                margin-bottom: 2px;
                color: var(--foreground);
            }}
            .subtitle {{
                font-size: 12px;
                color: color(var(--foreground) blend(var(--background) 60%));
                margin-bottom: 16px;
            }}
            .meta-list {{
                margin-top: 10px;
                margin-bottom: 18px;
                border-top: 1px solid color(var(--foreground) blend(var(--background) 12%));
            }}
            .meta-row {{
                padding: 8px 0;
                border-bottom: 1px solid color(var(--foreground) blend(var(--background) 10%));
            }}
            .meta-label {{
                font-size: 11px;
                font-weight: bold;
                color: color(var(--foreground) blend(var(--background) 55%));
                margin-bottom: 2px;
            }}
            .meta-value {{
                font-size: 13px;
                color: var(--foreground);
            }}
            .actions {{
                margin-top: 16px;
            }}
            .btn {{
                display: inline-block;
                padding: 7px 14px;
                background-color: var(--accent);
                color: #ffffff;
                text-decoration: none;
                border-radius: 4px;
                font-size: 12px;
                font-weight: bold;
                margin-right: 8px;
            }}
            .btn-secondary {{
                display: inline-block;
                padding: 7px 12px;
                background-color: color(var(--foreground) blend(var(--background) 12%));
                color: var(--foreground);
                text-decoration: none;
                border-radius: 4px;
                font-size: 12px;
                margin-right: 8px;
            }}
        </style>

        <div class="card">
            <div><span class="badge">{safe_ext} MEDIA</span></div>
            <div class="title">{safe_file_name}</div>
            <div class="subtitle">{subtitle_text}</div>

            <div class="meta-list">
                {app_row}
                <div class="meta-row">
                    <div class="meta-label">FILE SIZE</div>
                    <div class="meta-value">{safe_size}</div>
                </div>
                <div class="meta-row">
                    <div class="meta-label">LAST MODIFIED</div>
                    <div class="meta-value">{safe_modified}</div>
                </div>
                <div class="meta-row">
                    <div class="meta-label">LAUNCHED AT</div>
                    <div class="meta-value">{safe_launched}</div>
                </div>
                <div class="meta-row">
                    <div class="meta-label">FULL PATH</div>
                    <div class="meta-value">{safe_file_path}</div>
                </div>
            </div>

            <div class="actions">
                <a class="btn" href="action:reopen?path={encoded_path}">{button_text}</a>
                <a class="btn-secondary" href="action:reveal?path={encoded_path}">Open Folder</a>
                <a class="btn-secondary" href="action:copy?path={encoded_path}">Copy Path</a>
            </div>
        </div>
    </body>
    """


def _create_preview_tab(window, file_path, norm_path):
    if not window or not window.is_valid():
        return None
    file_name_only = os.path.basename(file_path)
    key = (window.id(), norm_path)

    scratch = window.new_file()
    scratch.set_name(f"Preview: {file_name_only}")
    scratch.set_scratch(True)
    scratch.set_read_only(True)
    scratch.settings().set("gutter", False)
    scratch.settings().set("line_numbers", False)
    scratch.settings().set("word_wrap", False)
    scratch.settings().set("rapscallion_bound_path", norm_path)

    ACTIVE_MEDIA_VIEWS[key] = scratch.id()

    p_set = sublime.PhantomSet(scratch, "rapscallion_media_phantom")
    phantom = sublime.Phantom(
        sublime.Region(0, 0),
        build_card_html(file_path, None),
        sublime.LAYOUT_BLOCK,
        on_phantom_click,
    )
    p_set.update([phantom])
    PERSISTENT_PHANTOMS[scratch.id()] = p_set
    window.focus_view(scratch)
    return scratch


def _update_preview_tab(scratch, file_path, app_name, file_size, modified_time):
    if not scratch or not scratch.is_valid():
        return
    p_set = PERSISTENT_PHANTOMS.get(scratch.id())
    if p_set is None:
        p_set = sublime.PhantomSet(scratch, "rapscallion_media_phantom")
        PERSISTENT_PHANTOMS[scratch.id()] = p_set
    html_body = build_card_html(file_path, app_name, file_size=file_size, modified_time=modified_time)
    p_set.update([sublime.Phantom(sublime.Region(0, 0), html_body, sublime.LAYOUT_BLOCK, on_phantom_click)])


def spawn_preview_tab(window, file_path, app_name=None, file_size="Unknown", modified_time="Unknown"):
    scratch = _create_preview_tab(window, file_path, os.path.normcase(os.path.abspath(file_path)))
    if scratch:
        _update_preview_tab(scratch, file_path, app_name, file_size, modified_time)
    return scratch


def _is_transient_view(view, window):
    sheet = view.sheet() if hasattr(view, "sheet") else None
    if sheet and hasattr(sheet, "is_transient") and sheet.is_transient():
        return True
    if window and hasattr(window, "transient_view_in_group"):
        try:
            if window.transient_view_in_group(window.active_group()) == view:
                return True
        except Exception:
            pass
    return False


def _matches_media_extension(file_path, extensions):
    if not isinstance(extensions, list) or not file_path:
        return False
    lower_name = file_path.lower()
    valid_exts = []
    for raw in extensions:
        if isinstance(raw, str):
            ext = raw.strip().lower()
            if ext and not ext.startswith("."):
                ext = "." + ext
            if ext and len(ext) > 1:
                valid_exts.append(ext)
    return any(lower_name.endswith(ext) for ext in valid_exts)


class RapscallionOpenExternalMediaListener(sublime_plugin.EventListener):
    def on_activated(self, view):
        try:
            if not view or not view.is_valid():
                return
            if not get_setting("open_external_media_enabled", True):
                return

            file_path = view.file_name()
            if not file_path:
                return
            if view.settings().get("rapscallion_bound_path"):
                return

            extensions = get_setting("external_media_extensions", [])
            if not _matches_media_extension(file_path, extensions):
                return

            window = view.window() or sublime.active_window()
            if not window or not window.is_valid():
                return

            if get_setting("ignore_transient_media_previews", True) and _is_transient_view(view, window):
                return

            norm_path = os.path.normcase(os.path.abspath(file_path))
            key = (window.id(), norm_path)

            if key in ACTIVE_MEDIA_VIEWS:
                target_id = ACTIVE_MEDIA_VIEWS[key]
                for v in window.views():
                    if v.id() == target_id and v.is_valid():
                        window.focus_view(v)
                        if view.id() != v.id() and view.is_valid():
                            view.set_scratch(True)
                            view.close()
                        if get_setting("relaunch_if_already_open", False):
                            sublime.set_timeout_async(lambda: launch_external(file_path), 0)
                        return
                del ACTIVE_MEDIA_VIEWS[key]

            if key in PENDING_MEDIA_LAUNCHES:
                if view.is_valid():
                    view.set_scratch(True)
                    view.close()
                return

            PENDING_MEDIA_LAUNCHES.add(key)
            # Create the placeholder scratch tab BEFORE closing the original view
            scratch = _create_preview_tab(window, file_path, norm_path)
            if view.is_valid() and (not scratch or view.id() != scratch.id()):
                view.set_scratch(True)
                view.close()

            def _launch_and_update():
                try:
                    launch_external(file_path)
                    app_name = detect_default_app(file_path)
                    file_size, modified_time = _read_media_metadata(file_path)
                    sublime.set_timeout(
                        lambda: _update_preview_tab(scratch, file_path, app_name, file_size, modified_time),
                        0,
                    )
                finally:
                    sublime.set_timeout(lambda: PENDING_MEDIA_LAUNCHES.discard(key), 0)

            sublime.set_timeout_async(_launch_and_update, 0)
        except Exception as e:
            print(f"[RapscallionTools] Error in media preview on_activated: {e}")

    def on_pre_close(self, view):
        try:
            vid = view.id()
            PERSISTENT_PHANTOMS.pop(vid, None)

            bound_path = view.settings().get("rapscallion_bound_path")
            window = view.window()
            if bound_path and window:
                key = (window.id(), bound_path)
                ACTIVE_MEDIA_VIEWS.pop(key, None)
                PENDING_MEDIA_LAUNCHES.discard(key)
            else:
                for key, registered_vid in list(ACTIVE_MEDIA_VIEWS.items()):
                    if registered_vid == vid:
                        del ACTIVE_MEDIA_VIEWS[key]
                        PENDING_MEDIA_LAUNCHES.discard(key)
                        break
        except Exception as e:
            print(f"[RapscallionTools] Error in media preview on_pre_close: {e}")
