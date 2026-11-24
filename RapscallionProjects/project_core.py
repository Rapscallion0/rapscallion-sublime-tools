# -*- coding: utf-8 -*-
"""Pure Python 3.8 core logic for RapscallionProjects.

Handles path normalization, slug disambiguation, Whitelist/Blacklist rule
evaluation, .sublime-project JSON templates, pure-Python Git helpers, and
registry data operations without any direct UI side effects.
"""

from datetime import datetime
import fnmatch
import hashlib
import json
import os
import re
import tempfile


SETTINGS_FILE = "RapscallionProjects.sublime-settings"
LOOSE_PROJECT_FILENAME = "_Loose-Files.sublime-project"
DEFAULT_LOCAL_SUBFOLDER = ".sublime/project"
LOCAL_SEARCH_SUBFOLDERS = (".sublime/project", ".sublime", "")
RAPSCALLION_FILES_KEY = "rapscallion_files"
RAPSCALLION_META_KEY = "rapscallion_meta"

RAPSCALLION_VIRTUAL_VIEW_KEYS = (
    "is_rapscallion_zip_view",
    "is_rapscallion_template_buffer",
    "is_sil_sql_panel",
    "is_rapscallion_media_preview",
)

_JSONC_COMMENT_RE = re.compile(r'("(?:\\.|[^"\\])*")|(/\*[\s\S]*?\*/)|(//[^\r\n]*)')
_TRAILING_COMMA_RE = re.compile(r",(\s*[}\]])")
_SLUG_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")
_HEX_40_RE = re.compile(r"^[0-9a-fA-F]{40}$")

DEFAULT_TEMPLATES = {
    "default": {
        "folder_exclude_patterns": [".git", ".svn", ".hg", "__pycache__", ".DS_Store"],
        "file_exclude_patterns": ["*.pyc", "*.pyo", "Thumbs.db"],
        "settings": {},
        "build_systems": [],
    },
    "python": {
        "folder_exclude_patterns": [
            ".git", ".venv", "venv", "__pycache__",
            ".pytest_cache", ".mypy_cache", "*.egg-info", "dist", "build",
        ],
        "file_exclude_patterns": ["*.pyc", "*.pyo"],
        "settings": {
            "tab_size": 4,
            "translate_tabs_to_spaces": True,
            "rulers": [88, 100],
            "trim_trailing_white_space_on_save": True,
        },
        "build_systems": [],
    },
    "node": {
        "folder_exclude_patterns": [".git", "node_modules", "dist", ".next", "coverage"],
        "file_exclude_patterns": [],
        "settings": {
            "tab_size": 2,
            "translate_tabs_to_spaces": True,
            "trim_trailing_white_space_on_save": True,
        },
        "build_systems": [],
    },
    "ticket": {
        "folder_exclude_patterns": [".git", "__pycache__"],
        "file_exclude_patterns": ["Thumbs.db"],
        "settings": {},
        "build_systems": [],
    },
}


def strip_json_comments(text):
    """Strip // and /* */ comments and trailing commas from JSONC text."""
    if not text:
        return ""
    cleaned = _JSONC_COMMENT_RE.sub(lambda m: m.group(1) if m.group(1) else "", text)
    return _TRAILING_COMMA_RE.sub(r"\1", cleaned)


def parse_jsonc(text, default=None):
    """Parse JSONC text safely, returning `default` on failure."""
    try:
        return json.loads(strip_json_comments(text))
    except Exception:
        return default


def now_iso():
    """Return local ISO-8601 timestamp string without microseconds."""
    return datetime.now().replace(microsecond=0).isoformat()


# ==============================================================================
# Path & Slug Utilities
# ==============================================================================

def expand_path(path):
    """Expand environment variables and user home directory in a path string."""
    if not path or not isinstance(path, str):
        return ""
    return os.path.expandvars(os.path.expanduser(path.strip()))


def normalize_path(path):
    """Return a canonical case-normalized absolute path for comparisons."""
    expanded = expand_path(path)
    if not expanded:
        return ""
    try:
        resolved = os.path.realpath(expanded)
    except OSError:
        resolved = expanded
    return os.path.normcase(os.path.abspath(resolved))


def display_path(path):
    """Return a cleaned absolute path preserving original casing where possible."""
    expanded = expand_path(path)
    if not expanded:
        return ""
    return os.path.normpath(os.path.abspath(expanded))


def posix_path(path):
    """Convert path separators to forward slashes."""
    if not path:
        return ""
    return str(path).replace("\\", "/")


def is_path_within(path, prefix):
    """Return True if `path` equals `prefix` or is nested inside `prefix`."""
    norm_path = normalize_path(path)
    norm_prefix = normalize_path(prefix)
    if not norm_path or not norm_prefix:
        return False
    if norm_path == norm_prefix:
        return True
    sep_prefix = norm_prefix if norm_prefix.endswith(os.sep) else (norm_prefix + os.sep)
    return norm_path.startswith(sep_prefix)


def path_depth_relative(path, prefix):
    """Return directory depth of `path` beneath `prefix`, or -1 if outside.

    Returns 0 for exact match, 1 for direct child, >1 for deeper descendant.
    """
    norm_path = normalize_path(path)
    norm_prefix = normalize_path(prefix)
    if not norm_path or not norm_prefix:
        return -1
    if norm_path == norm_prefix:
        return 0
    if not is_path_within(norm_path, norm_prefix):
        return -1
    try:
        rel = os.path.relpath(norm_path, norm_prefix)
    except ValueError:
        return -1
    if not rel or rel == ".":
        return 0
    parts = [p for p in rel.replace("\\", "/").split("/") if p and p != "."]
    return len(parts)


def compute_relative_folder_path(folder_path, project_dir):
    """Compute a portable relative folder path for Local .sublime-project files."""
    abs_folder = display_path(folder_path)
    abs_proj_dir = display_path(project_dir)
    if not abs_folder or not abs_proj_dir:
        return posix_path(abs_folder)
    try:
        rel = os.path.relpath(abs_folder, abs_proj_dir)
        return posix_path(rel)
    except ValueError:
        return posix_path(abs_folder)


def resolve_project_folder_path(raw_path, project_file):
    """Resolve a folder entry from a .sublime-project file to an absolute path."""
    if not raw_path or not isinstance(raw_path, str):
        return ""
    expanded = expand_path(raw_path)
    if os.path.isabs(expanded):
        return display_path(expanded)
    base_dir = os.path.dirname(display_path(project_file)) if project_file else os.getcwd()
    return display_path(os.path.join(base_dir, expanded))


def default_folder_display_name(folder_path):
    """Derive a human-friendly project name from a folder path."""
    cleaned = display_path(folder_path).rstrip("\\/")
    base = os.path.basename(cleaned) if cleaned else ""
    if base:
        return base
    drive, _ = os.path.splitdrive(cleaned)
    return drive.rstrip("\\:") or "Project"


def slugify_name(name):
    """Convert a project name into a safe filename stem."""
    raw = str(name or "").strip()
    if not raw:
        return "project"
    slug = _SLUG_SAFE_RE.sub("-", raw).strip(".-_")
    return slug or "project"


def workspace_path_for_project(project_file):
    """Return companion .sublime-workspace path for a .sublime-project path."""
    if not project_file:
        return ""
    lower = project_file.lower()
    if lower.endswith(".sublime-project"):
        return project_file[:-len(".sublime-project")] + ".sublime-workspace"
    return project_file + ".sublime-workspace"


def build_unique_project_filename(base_name, folder_path, existing_files_norm, dest_dir, scope="global"):
    """Build a collision-free .sublime-project path inside `dest_dir`."""
    existing = set(normalize_path(p) for p in (existing_files_norm or []) if p)
    stem = slugify_name(base_name)
    candidate = os.path.join(dest_dir, stem + ".sublime-project")
    if normalize_path(candidate) not in existing and not os.path.exists(candidate):
        return display_path(candidate)

    if scope == "global" and folder_path:
        parent_name = os.path.basename(os.path.dirname(display_path(folder_path).rstrip("\\/")))
        if parent_name:
            parent_stem = slugify_name(f"{parent_name}-{base_name}")
            parent_cand = os.path.join(dest_dir, parent_stem + ".sublime-project")
            if normalize_path(parent_cand) not in existing and not os.path.exists(parent_cand):
                return display_path(parent_cand)

    seed = normalize_path(folder_path or base_name) or base_name
    short_hash = hashlib.sha1(seed.encode("utf-8", errors="replace")).hexdigest()[:6]
    hashed_cand = os.path.join(dest_dir, f"{stem}-{short_hash}.sublime-project")
    if normalize_path(hashed_cand) not in existing and not os.path.exists(hashed_cand):
        return display_path(hashed_cand)

    idx = 2
    while True:
        numbered = os.path.join(dest_dir, f"{stem}-{short_hash}-{idx}.sublime-project")
        if normalize_path(numbered) not in existing and not os.path.exists(numbered):
            return display_path(numbered)
        idx += 1


# ==============================================================================
# Whitelist / Blacklist Rule Engine
# ==============================================================================

def get_builtin_blacklist_entries():
    """Return built-in system blacklist rules to avoid polluting temp/system dirs."""
    entries = []
    seen = set()

    def _add_path(p, label):
        norm = normalize_path(p)
        if norm and norm not in seen:
            seen.add(norm)
            entries.append({"id": f"builtin_{label}", "path": p, "match_mode": "any", "builtin": True})

    for env_key in ("TEMP", "TMP", "TMPDIR"):
        val = os.environ.get(env_key)
        if val:
            _add_path(val, env_key.lower())

    try:
        _add_path(tempfile.gettempdir(), "tempdir")
    except Exception:
        pass

    if os.name == "nt":
        win_dir = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
        _add_path(win_dir, "windows")
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            _add_path(os.path.join(local_app, "Temp"), "localappdata_temp")
        entries.append({"id": "builtin_recycle_bin", "pattern": "*$RECYCLE.BIN*", "builtin": True})
    else:
        _add_path("/tmp", "tmp")
        _add_path("/var/tmp", "var_tmp")

    entries.append({"id": "builtin_node_modules", "pattern": "*/node_modules*", "builtin": True})
    entries.append({"id": "builtin_git_dir", "pattern": "*/.git*", "builtin": True})
    entries.append({"id": "builtin_rapscallion_zip", "pattern": "*RapscallionZip*", "builtin": True})
    return entries


def normalize_rule(raw_rule, list_type="global_whitelist"):
    """Normalize a string or dict rule entry into a canonical rule dictionary."""
    if isinstance(raw_rule, str):
        path_val = raw_rule.strip()
        if not path_val:
            return None
        return {
            "id": hashlib.sha1(f"{list_type}:{path_val}".encode("utf-8")).hexdigest()[:10],
            "path": path_val,
            "pattern": "",
            "match_mode": "any",
            "local_subfolder": "",
            "template": "",
            "group": "",
            "tags": [],
            "enabled": True,
            "builtin": False,
        }
    if not isinstance(raw_rule, dict):
        return None
    if raw_rule.get("enabled", True) is False:
        return None
    path_val = str(raw_rule.get("path") or raw_rule.get("path_prefix") or "").strip()
    pattern_val = str(raw_rule.get("pattern") or "").strip()
    if not path_val and not pattern_val:
        return None
    mode = str(raw_rule.get("match_mode") or "any").strip().lower()
    if mode not in ("any", "children", "direct_children", "exact"):
        mode = "any"
    tags = raw_rule.get("tags")
    if not isinstance(tags, list):
        tags = []
    rule_id = str(raw_rule.get("id") or "").strip()
    if not rule_id:
        seed = f"{list_type}:{path_val}:{pattern_val}:{mode}"
        rule_id = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:10]
    return {
        "id": rule_id,
        "path": path_val,
        "pattern": pattern_val,
        "match_mode": mode,
        "local_subfolder": str(raw_rule.get("local_subfolder") or "").strip(),
        "template": str(raw_rule.get("template") or "").strip(),
        "group": str(raw_rule.get("group") or "").strip(),
        "tags": [str(t).strip() for t in tags if str(t).strip()],
        "enabled": True,
        "builtin": bool(raw_rule.get("builtin", False)),
    }


def match_rule(folder_path, rule, is_blacklist=False):
    """Evaluate a normalized rule against `folder_path`.

    Returns `(matched: bool, specificity: int)`. Higher specificity wins.
    """
    if not folder_path or not rule:
        return False, -1

    norm_folder = normalize_path(folder_path)
    if not norm_folder:
        return False, -1

    rule_path = rule.get("path") or ""
    if rule_path:
        norm_rule = normalize_path(rule_path)
        depth = path_depth_relative(norm_folder, norm_rule)
        if depth < 0:
            return False, -1
        mode = rule.get("match_mode", "any")
        if mode == "exact" and depth != 0:
            return False, -1
        if mode == "children" and depth < 1:
            return False, -1
        if mode == "direct_children" and depth != 1:
            return False, -1
        # Specificity ranks by normalized prefix length; mode acts only as a same-path tie-breaker
        if mode == "exact":
            bonus = 100000
        elif mode == "direct_children":
            bonus = 2
        elif mode == "children":
            bonus = 1
        else:
            bonus = 0
        return True, len(norm_rule) + bonus

    pattern = rule.get("pattern") or ""
    if pattern:
        fwd_folder = posix_path(norm_folder)
        pattern_bonus = 50000 if is_blacklist else 0
        if pattern.startswith("re:"):
            expr = pattern[3:]
            try:
                if re.search(expr, fwd_folder, re.IGNORECASE if os.name == "nt" else 0):
                    return True, pattern_bonus + len(expr)
            except re.error:
                return False, -1
            return False, -1

        pat_norm = posix_path(pattern.lower() if os.name == "nt" else pattern)
        target = fwd_folder.lower() if os.name == "nt" else fwd_folder
        if fnmatch.fnmatch(target, pat_norm) or fnmatch.fnmatch(os.path.basename(target), pat_norm):
            return True, pattern_bonus + len(pat_norm)

    return False, -1


def is_path_blacklisted(target_path, settings_dict):
    """Return `(True, rule)` if `target_path` matches user or built-in blacklist."""
    if not target_path:
        return False, None
    rules = []
    if settings_dict.get("enable_builtin_blacklist", True):
        for b in get_builtin_blacklist_entries():
            nr = normalize_rule(b, "blacklist_rules")
            if nr:
                rules.append(nr)
    for raw in settings_dict.get("blacklist_rules", []) or []:
        nr = normalize_rule(raw, "blacklist_rules")
        if nr:
            rules.append(nr)

    best_spec = -1
    best_rule = None
    for rule in rules:
        matched, spec = match_rule(target_path, rule, is_blacklist=True)
        if matched and spec > best_spec:
            best_spec = spec
            best_rule = rule
    return (best_rule is not None), best_rule


def evaluate_folder_policy(folder_path, settings_dict, has_git=False):
    """Evaluate Whitelist / Blacklist rules and fallback policy for `folder_path`."""
    candidates = []
    trace = []

    def _collect(raw_list, list_type, action, priority_rank):
        is_bl = (action == "ignore")
        for raw in raw_list or []:
            nr = normalize_rule(raw, list_type)
            if not nr:
                continue
            matched, spec = match_rule(folder_path, nr, is_blacklist=is_bl)
            if matched:
                candidates.append((spec, priority_rank, action, list_type, nr))
                trace.append(
                    f"MATCH [{list_type}] spec={spec} mode={nr['match_mode']} "
                    f"target={nr['path'] or nr['pattern']}"
                )

    if settings_dict.get("enable_builtin_blacklist", True):
        _collect(get_builtin_blacklist_entries(), "builtin_blacklist", "ignore", 3)
    _collect(settings_dict.get("blacklist_rules", []), "blacklist_rules", "ignore", 3)
    _collect(settings_dict.get("local_whitelist", []), "local_whitelist", "local", 2)
    _collect(settings_dict.get("global_whitelist", []), "global_whitelist", "global", 1)

    if candidates:
        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        _, _, action, list_type, best_rule = candidates[0]
        return {
            "action": action,
            "matched_rule": best_rule,
            "list_type": list_type,
            "reason": f"matched_{list_type}",
            "trace": trace,
        }

    has_any_whitelist = bool(
        (settings_dict.get("local_whitelist") or [])
        or (settings_dict.get("global_whitelist") or [])
    )
    if settings_dict.get("whitelist_strict_mode", False) and has_any_whitelist:
        trace.append("NO_MATCH + whitelist_strict_mode=True -> ignore")
        return {
            "action": "ignore",
            "matched_rule": None,
            "list_type": "",
            "reason": "strict_whitelist_unmatched",
            "trace": trace,
        }

    if has_git and settings_dict.get("git_repo_prefer_global", True):
        trace.append("NO_MATCH + git_repo_prefer_global=True -> global")
        return {
            "action": "global",
            "matched_rule": None,
            "list_type": "",
            "reason": "git_repo_prefer_global",
            "trace": trace,
        }

    fallback = str(settings_dict.get("unmatched_folder_policy") or "global").strip().lower()
    if fallback not in ("global", "local", "prompt", "ignore"):
        fallback = "global"
    trace.append(f"NO_MATCH -> unmatched_folder_policy={fallback}")
    return {
        "action": fallback,
        "matched_rule": None,
        "list_type": "",
        "reason": "unmatched_folder_policy",
        "trace": trace,
    }


# ==============================================================================
# Templates & .sublime-project JSON Builders
# ==============================================================================

def detect_template_for_folder(folder_path, settings_dict, rule=None):
    """Choose the template name for `folder_path` based on rule, markers, or default."""
    templates = settings_dict.get("templates")
    if not isinstance(templates, dict):
        templates = DEFAULT_TEMPLATES

    if rule and rule.get("template"):
        t = rule["template"]
        if t in templates or t in DEFAULT_TEMPLATES:
            return t

    if folder_path and settings_dict.get("auto_detect_template", True):
        if any(os.path.exists(os.path.join(folder_path, m)) for m in ("pyproject.toml", "requirements.txt", "setup.py")):
            if "python" in templates or "python" in DEFAULT_TEMPLATES:
                return "python"
        if os.path.exists(os.path.join(folder_path, "package.json")):
            if "node" in templates or "node" in DEFAULT_TEMPLATES:
                return "node"

    default_t = str(settings_dict.get("default_template") or "default").strip()
    if default_t in templates or default_t in DEFAULT_TEMPLATES:
        return default_t
    return "default"


def get_template_config(template_name, settings_dict):
    """Return merged template dictionary for `template_name`."""
    user_templates = settings_dict.get("templates")
    if isinstance(user_templates, dict) and isinstance(user_templates.get(template_name), dict):
        return dict(user_templates[template_name])
    if template_name in DEFAULT_TEMPLATES:
        return dict(DEFAULT_TEMPLATES[template_name])
    return dict(DEFAULT_TEMPLATES["default"])


def build_project_json(
    folders,
    project_dir,
    scope="global",
    template_cfg=None,
    extra_files=None,
    existing_data=None,
    local_host_folder=None,
    meta=None,
    source_project_file=None,
):
    """Build a .sublime-project JSON dict preserving existing custom keys."""
    data = dict(existing_data) if isinstance(existing_data, dict) else {}

    folder_entries = []
    tpl = template_cfg if isinstance(template_cfg, dict) else {}
    folder_excludes = tpl.get("folder_exclude_patterns") or []
    file_excludes = tpl.get("file_exclude_patterns") or []

    existing_folders = data.get("folders") if isinstance(data.get("folders"), list) else []
    existing_by_norm = {}
    for ef in existing_folders:
        if isinstance(ef, dict) and ef.get("path"):
            raw_ef_path = ef["path"]
            resolved_ef = (
                resolve_project_folder_path(raw_ef_path, source_project_file)
                if source_project_file else raw_ef_path
            )
            existing_by_norm[normalize_path(resolved_ef)] = ef

    host_norm = normalize_path(local_host_folder) if local_host_folder else (
        normalize_path(folders[0]) if folders else ""
    )

    for idx, folder in enumerate(folders or []):
        if not folder:
            continue
        norm_f = normalize_path(folder)
        base_entry = dict(existing_by_norm.get(norm_f, {}))
        if scope == "local" and (norm_f == host_norm or (not local_host_folder and idx == 0)):
            base_entry["path"] = compute_relative_folder_path(folder, project_dir)
        else:
            base_entry["path"] = posix_path(display_path(folder))

        if folder_excludes and "folder_exclude_patterns" not in base_entry:
            base_entry["folder_exclude_patterns"] = list(folder_excludes)
        if file_excludes and "file_exclude_patterns" not in base_entry:
            base_entry["file_exclude_patterns"] = list(file_excludes)
        folder_entries.append(base_entry)

    data["folders"] = folder_entries

    tpl_settings = tpl.get("settings")
    if isinstance(tpl_settings, dict) and tpl_settings:
        cur_settings = dict(data.get("settings")) if isinstance(data.get("settings"), dict) else {}
        for k, v in tpl_settings.items():
            cur_settings.setdefault(k, v)
        data["settings"] = cur_settings

    tpl_builds = tpl.get("build_systems")
    if isinstance(tpl_builds, list) and tpl_builds and "build_systems" not in data:
        data["build_systems"] = list(tpl_builds)

    if extra_files is not None:
        cleaned_files = []
        seen_f = set()
        for fpath in extra_files:
            if not fpath:
                continue
            nf = normalize_path(fpath)
            if nf not in seen_f:
                seen_f.add(nf)
                cleaned_files.append(posix_path(display_path(fpath)))
        data[RAPSCALLION_FILES_KEY] = cleaned_files

    if isinstance(meta, dict) and meta:
        cur_meta = dict(data.get(RAPSCALLION_META_KEY)) if isinstance(data.get(RAPSCALLION_META_KEY), dict) else {}
        cur_meta.update(meta)
        data[RAPSCALLION_META_KEY] = cur_meta

    return data


def extract_project_folders_and_files(project_data, project_file):
    """Extract resolved absolute folder paths and tracked file paths from project JSON."""
    if not isinstance(project_data, dict):
        return [], []
    folders = []
    seen_folders = set()
    for item in project_data.get("folders", []) or []:
        if not isinstance(item, dict):
            continue
        raw_p = item.get("path")
        if not raw_p:
            continue
        resolved = resolve_project_folder_path(raw_p, project_file)
        norm_r = normalize_path(resolved)
        if norm_r and norm_r not in seen_folders:
            seen_folders.add(norm_r)
            folders.append(resolved)

    files = []
    seen_files = set()
    for raw_f in project_data.get(RAPSCALLION_FILES_KEY, []) or []:
        if not isinstance(raw_f, str) or not raw_f.strip():
            continue
        resolved_f = resolve_project_folder_path(raw_f, project_file)
        norm_f = normalize_path(resolved_f)
        if norm_f and norm_f not in seen_files:
            seen_files.add(norm_f)
            files.append(resolved_f)
    return folders, files


# ==============================================================================
# Pure-Python Git Helpers
# ==============================================================================

def find_git_dir(folder_path):
    """Locate the .git directory (or gitdir from a worktree .git file) if present."""
    if not folder_path:
        return ""
    dot_git = os.path.join(display_path(folder_path), ".git")
    if os.path.isdir(dot_git):
        return dot_git
    if os.path.isfile(dot_git):
        try:
            with open(dot_git, "r", encoding="utf-8", errors="replace") as f:
                first_line = f.readline().strip()
            if first_line.lower().startswith("gitdir:"):
                target = first_line.split(":", 1)[1].strip()
                if not os.path.isabs(target):
                    target = os.path.join(display_path(folder_path), target)
                target = display_path(target)
                if os.path.isdir(target):
                    return target
        except OSError:
            return ""
    return ""


def read_git_branch(folder_path):
    """Read current Git branch or short commit SHA from .git/HEAD without subprocess."""
    git_dir = find_git_dir(folder_path)
    if not git_dir:
        return ""
    head_file = os.path.join(git_dir, "HEAD")
    if not os.path.isfile(head_file):
        return ""
    try:
        with open(head_file, "r", encoding="utf-8", errors="replace") as f:
            content = f.readline().strip()
    except OSError:
        return ""
    if content.startswith("ref:"):
        ref = content.split(":", 1)[1].strip()
        prefix = "refs/heads/"
        if ref.startswith(prefix):
            return ref[len(prefix):]
        return os.path.basename(ref) or ref
    if _HEX_40_RE.match(content):
        return content[:7]
    return content[:16] if content else ""


def ensure_git_info_exclude(folder_path, patterns):
    """Idempotently append exclude patterns to <git_dir>/info/exclude.

    Returns True if the file was modified or already contained all patterns.
    """
    git_dir = find_git_dir(folder_path)
    if not git_dir or not patterns:
        return False
    info_dir = os.path.join(git_dir, "info")
    exclude_path = os.path.join(info_dir, "exclude")
    try:
        os.makedirs(info_dir, exist_ok=True)
        existing_lines = []
        if os.path.isfile(exclude_path):
            with open(exclude_path, "r", encoding="utf-8", errors="replace") as f:
                existing_lines = [line.rstrip("\r\n") for line in f.readlines()]
        existing_set = set(line.strip() for line in existing_lines if line.strip())
        to_add = [p for p in patterns if p and p.strip() not in existing_set]
        if not to_add:
            return True
        with open(exclude_path, "a", encoding="utf-8", newline="\n") as f:
            if existing_lines and existing_lines[-1] != "":
                f.write("\n")
            if "# RapscallionProjects local excludes" not in existing_set:
                f.write("# RapscallionProjects local excludes\n")
            for p in to_add:
                f.write(p.strip() + "\n")
        return True
    except OSError:
        return False


# ==============================================================================
# Registry Data Model
# ==============================================================================

def empty_registry():
    """Return an empty registry structure."""
    return {
        "version": 1,
        "mru_order": [],
        "projects": {},
    }


def make_project_id(project_file):
    """Generate a stable deterministic project ID from a .sublime-project path."""
    norm = normalize_path(project_file)
    return hashlib.sha1(norm.encode("utf-8", errors="replace")).hexdigest()[:12]


def find_entry_by_project_file(registry, project_file):
    """Return `(project_id, entry)` matching `project_file`, or `(None, None)`."""
    if not project_file or not isinstance(registry, dict):
        return None, None
    target_norm = normalize_path(project_file)
    for pid, entry in (registry.get("projects") or {}).items():
        if not isinstance(entry, dict):
            continue
        if normalize_path(entry.get("project_file", "")) == target_norm:
            return pid, entry
    return None, None


def upsert_project_entry(registry, entry):
    """Insert or update a project entry in `registry`, preserving existing ID if file matches."""
    if not isinstance(registry, dict):
        registry = empty_registry()
    projects = registry.setdefault("projects", {})
    mru = registry.setdefault("mru_order", [])

    proj_file = entry.get("project_file", "")
    existing_id, existing_entry = find_entry_by_project_file(registry, proj_file)
    pid = existing_id or entry.get("id") or make_project_id(proj_file)

    merged = dict(existing_entry) if isinstance(existing_entry, dict) else {}
    merged.update(entry)
    merged["id"] = pid
    if "created_at" not in merged or not merged["created_at"]:
        merged["created_at"] = now_iso()
    if "open_count" not in merged:
        merged["open_count"] = 0
    if "tags" not in merged or not isinstance(merged["tags"], list):
        merged["tags"] = []
    if "folders" not in merged or not isinstance(merged["folders"], list):
        merged["folders"] = []
    if "files" not in merged or not isinstance(merged["files"], list):
        merged["files"] = []
    if "kind" not in merged or not merged["kind"]:
        merged["kind"] = "loose" if merged.get("is_loose_workspace") else ("files" if merged["files"] and not merged["folders"] else "folder")

    projects[pid] = merged
    if pid not in mru:
        mru.append(pid)
    return pid, merged


def record_project_open(registry, project_id):
    """Bump MRU position, last_opened, and open_count for `project_id`."""
    if not isinstance(registry, dict):
        return False
    projects = registry.get("projects") or {}
    entry = projects.get(project_id)
    if not isinstance(entry, dict):
        return False
    entry["last_opened"] = now_iso()
    entry["open_count"] = int(entry.get("open_count") or 0) + 1
    mru = registry.setdefault("mru_order", [])
    if project_id in mru:
        mru.remove(project_id)
    mru.insert(0, project_id)
    return True


def get_previous_project_id(registry, current_project_id=None):
    """Return the most recent non-archived project ID other than `current_project_id`."""
    if not isinstance(registry, dict):
        return None
    projects = registry.get("projects") or {}
    for pid in registry.get("mru_order") or []:
        if pid == current_project_id:
            continue
        entry = projects.get(pid)
        if not isinstance(entry, dict) or entry.get("archived"):
            continue
        pfile = entry.get("project_file", "")
        if pfile and os.path.isfile(pfile):
            return pid
    return None


def find_projects_for_folders(registry, folders):
    """Return matching non-archived project entries whose normalized folder set matches `folders`."""
    if not folders or not isinstance(registry, dict):
        return []
    target_set = tuple(sorted(normalize_path(f) for f in folders if f))
    if not target_set:
        return []
    matches = []
    for entry in (registry.get("projects") or {}).values():
        if not isinstance(entry, dict) or entry.get("archived"):
            continue
        entry_set = tuple(sorted(normalize_path(f) for f in (entry.get("folders") or []) if f))
        if entry_set == target_set:
            matches.append(entry)
    return matches


def find_project_for_file(registry, file_path):
    """Find best-matching registered project containing `file_path` (tracked file or deepest folder)."""
    if not file_path or not isinstance(registry, dict):
        return None
    norm_file = normalize_path(file_path)
    best_entry = None
    best_score = -1

    for entry in (registry.get("projects") or {}).values():
        if not isinstance(entry, dict) or entry.get("archived") or entry.get("is_loose_workspace"):
            continue
        pfile = entry.get("project_file", "")
        if pfile and not os.path.isfile(pfile):
            continue
        for tracked in entry.get("files") or []:
            if normalize_path(tracked) == norm_file:
                return entry
        for folder in entry.get("folders") or []:
            if is_path_within(norm_file, folder):
                score = len(normalize_path(folder))
                if score > best_score:
                    best_score = score
                    best_entry = entry
    return best_entry


def filter_and_sort_projects(
    registry,
    scope_filter="all",
    query="",
    group="",
    tag="",
    sort_by="recent",
    open_project_files=None,
):
    """Filter and sort project entries for Quick Panel and HTML Manager views."""
    projects = list((registry or {}).get("projects", {}).values())
    open_norms = set(normalize_path(p) for p in (open_project_files or []) if p)
    q = str(query or "").strip().lower()
    sf = str(scope_filter or "all").strip().lower()
    grp = str(group or "").strip().lower()
    tg = str(tag or "").strip().lower()

    filtered = []
    for entry in projects:
        if not isinstance(entry, dict):
            continue
        is_archived = bool(entry.get("archived", False))
        is_missing = bool(entry.get("missing", False))
        scope = str(entry.get("scope") or "global").lower()
        kind = str(entry.get("kind") or "folder").lower()
        is_open = normalize_path(entry.get("project_file", "")) in open_norms

        if sf == "archived":
            if not is_archived:
                continue
        else:
            if is_archived:
                continue
            if sf == "local" and scope != "local":
                continue
            elif sf == "global" and scope != "global":
                continue
            elif sf == "files" and kind != "files":
                continue
            elif sf == "pinned" and not entry.get("pinned"):
                continue
            elif sf == "open" and not is_open:
                continue
            elif sf == "missing" and not is_missing:
                continue

        if grp and str(entry.get("group") or "").strip().lower() != grp:
            continue
        if tg:
            entry_tags = [str(t).strip().lower() for t in (entry.get("tags") or [])]
            if tg not in entry_tags:
                continue

        if q:
            haystack = " ".join([
                str(entry.get("name") or ""),
                str(entry.get("group") or ""),
                " ".join(str(t) for t in (entry.get("tags") or [])),
                " ".join(str(f) for f in (entry.get("folders") or [])),
                " ".join(str(f) for f in (entry.get("files") or [])),
            ]).lower()
            if q not in haystack:
                continue

        filtered.append(entry)

    mru_order = (registry or {}).get("mru_order") or []
    mru_rank = {pid: idx for idx, pid in enumerate(mru_order)}

    def _sort_key(e):
        pinned_rank = 0 if e.get("pinned") else 1
        loose_rank = 0 if e.get("is_loose_workspace") else 1
        name_l = str(e.get("name") or "").lower()
        if sort_by == "name":
            return (pinned_rank, name_l)
        if sort_by == "most_used":
            return (pinned_rank, -int(e.get("open_count") or 0), name_l)
        if sort_by == "scope":
            return (pinned_rank, str(e.get("scope") or ""), name_l)
        # "recent"
        last_open = str(e.get("last_opened") or "")
        rank = mru_rank.get(e.get("id"), 999999)
        return (pinned_rank, loose_rank if not last_open else 0, rank, name_l)

    filtered.sort(key=_sort_key)
    return filtered
