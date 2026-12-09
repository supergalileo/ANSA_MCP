"""Find what ANSA install this machine has, and why the MCP entry does not work.

    python tools/ansa_doctor.py            # human report + paste-ready config
    python tools/ansa_doctor.py --json     # same facts as JSON
    python tools/ansa_doctor.py --config %USERPROFILE%/.workbuddy/mcp.json

Why a doctor
------------
The install path was the most common reason a fresh clone did not run: ANSA is
closed source, lives wherever the user put it, and the server needs `ANSA_HOME`
pointed at the folder holding `ansa64.bat`. Reading that out of the registry, the
usual install roots and PATH turns a four-step manual hunt into one command.

Exit codes: 0 = at least one usable ANSA and the MCP entry is coherent;
1 = ANSA found but the config is stale (the snippet fixes it);
2 = no usable ANSA found.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import sys

BAT_NAME = "ansa64.bat"
DEFAULT_CONFIGS = [
    os.path.expanduser(r"~/.workbuddy/mcp.json"),
    os.path.expanduser(r"~/.cursor/mcp.json"),
    os.path.join(os.getcwd(), ".mcp.json"),
]
REGISTRY_ROOTS = [
    (r"SOFTWARE\BETA_CAE_Systems", "HKLM"),
    (r"SOFTWARE\WOW6432Node\BETA_CAE_Systems", "HKLM"),
    (r"SOFTWARE\BETA_CAE_Systems", "HKCU"),
]
# Install locations differ per machine and per drive, so no drive letter is
# written here: the list is generated for every drive that exists. `_root_candidates`
# globs `ansa*` under each of these.
INSTALL_TEMPLATES = (r"BETA_CAE_Systems",
                     r"Program Files\BETA_CAE_Systems",
                     r"Program Files (x86)\BETA_CAE_Systems")
INSTALL_ROOTS = [d + ":\\" + t for d in "CDEFGHIJKLMNOPQRSTUVWXYZ"
                 for t in INSTALL_TEMPLATES]

# ANSA is routinely installed off the system drive. A fixed root list cannot
# cover that, and asking the user to set ANSA_HOME for the doctor that is
# supposed to discover ANSA_HOME defeats the tool.
DRIVE_PATTERNS = [
    r"BETA_CAE_Systems\ansa*",
    r"Program Files\BETA_CAE_Systems\ansa*",
    r"Program Files (x86)\BETA_CAE_Systems\ansa*",
]
_SCAN_LETTERS = "CDEFGHIJKLMNOPQRSTUVWXYZ"


# ----------------------------------------------------------------- discovery
def _registry_candidates():
    """Install roots (and any path values) under the BETA registry keys."""
    if os.name != "nt":
        return []
    try:
        import winreg
    except ImportError:
        return []
    found = []
    for subkey, hive_name in REGISTRY_ROOTS:
        hive = getattr(winreg, hive_name, None)
        if hive is None:
            continue
        try:
            key = winreg.OpenKey(hive, subkey)
        except OSError:
            continue
        try:
            index = 0
            while True:
                try:
                    name, value, _kind = winreg.EnumValue(key, index)
                except OSError:
                    break
                index += 1
                text = str(value)
                if BAT_NAME in text.lower():
                    found.append(os.path.dirname(text))
                elif os.path.isdir(text) and "ansa" in text.lower():
                    found.append(text)
        finally:
            key.Close()
    return found


def _path_candidates():
    """Directories on PATH that actually hold ansa64.bat."""
    found = []
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if entry and os.path.isfile(os.path.join(entry, BAT_NAME)):
            found.append(entry)
    return found


def _root_candidates(roots=None):
    found = []
    for root in roots or INSTALL_ROOTS:
        found.extend(glob.glob(os.path.join(root, "ansa_v*")))
        found.extend(glob.glob(os.path.join(root, "ansa*")))
    return found


def _drive_candidates(letters=_SCAN_LETTERS, patterns=None):
    """`ansa_v*` folders under every existing fixed drive.

    Bounded on purpose: three globs per drive, and a drive that does not exist
    is skipped before any I/O. A network drive that is slow to answer still
    costs one `isdir` call, not a recursive walk.
    """
    found = []
    for letter in letters:
        base = letter + ":\\"
        if not os.path.isdir(base):
            continue
        for pattern in (patterns or DRIVE_PATTERNS):
            try:
                found.extend(glob.glob(os.path.join(base, pattern)))
            except OSError:
                continue
    return found


def bat_path(folder):
    """`ansa64.bat` sits either in the install root or in its `bin` subfolder."""
    if not folder:
        return ""
    for candidate in (os.path.join(folder, BAT_NAME),
                      os.path.join(folder, "bin", BAT_NAME)):
        if os.path.isfile(candidate):
            return candidate
    return ""


def version_of(folder):
    name = os.path.basename(folder.rstrip("\\/"))
    lowered = name.lower()
    if lowered.startswith("ansa_v"):
        return name[len("ansa_v"):]
    if lowered.startswith("ansa"):
        return name[len("ansa"):].lstrip("_- ")
    return name


def collect_installations(roots=None, include_system=True, extra_folders=()):
    """Every distinct install folder, newest version first, with a validity flag.

    `include_system=False` limits the scan to `roots`; the tests use that so a
    developer machine with a real ANSA cannot leak into the fixture.

    `extra_folders` carries values the caller already knows (the `ANSA_HOME`
    of the `ansa` entry in `mcp.json`). Without it a perfectly valid config
    still reports `no_ansa`, because discovery only looked at the registry.
    """
    seen, out = set(), []
    sources = [("install roots", _root_candidates(roots))]
    if include_system:
        sources = [
            ("env ANSA_HOME", [os.environ.get("ANSA_HOME", "")]),
            ("registry", _registry_candidates()),
            ("PATH", _path_candidates()),
            ("disk scan", _drive_candidates()),
        ] + sources
    sources.append(("config ANSA_HOME", [f for f in extra_folders if f]))
    for source, folders in sources:
        for folder in folders:
            if not folder:
                continue
            key = os.path.normcase(os.path.abspath(folder))
            if key in seen:
                continue
            seen.add(key)
            bat = bat_path(folder)
            out.append({
                "home": os.path.abspath(folder),
                "source": source,
                "version": version_of(folder),
                "ansa64_bat": bat,
                "usable": bool(bat),
                "folder_exists": os.path.isdir(folder),
            })
    # Usable installs first, then newest: a 25.0 folder without ansa64.bat is
    # worth reporting, but it must not outrank the copy that actually runs.
    out.sort(key=lambda item: (item["usable"], _version_key(item["version"])),
             reverse=True)
    return out


def _version_key(text):
    parts = []
    for chunk in str(text).replace("-", ".").split("."):
        parts.append(int(chunk) if chunk.isdigit() else 0)
    return tuple(parts)


# -------------------------------------------------------------------- config
def read_config(path):
    """Return (config, error). A missing file is not an error for the doctor."""
    if not path:
        return None, "no config path given"
    if not os.path.isfile(path):
        return None, "file not found"
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh), ""
    except (OSError, ValueError) as exc:
        return None, "unreadable: %s" % exc


def inspect_entry(config, key="ansa"):
    """Facts about the `ansa` MCP entry: command, args, ANSA_HOME, path validity."""
    servers = (config or {}).get("mcpServers") or {}
    entry = servers.get(key)
    if not isinstance(entry, dict):
        return {"present": False,
                "problem": "mcpServers.%s is missing" % key}
    args = entry.get("args") or []
    command = entry.get("command") or ""
    script = args[0] if args else ""
    env = entry.get("env") or {}
    home = env.get("ANSA_HOME") or ""
    problems = []
    if not command:
        problems.append("command is empty")
    elif not (os.path.isfile(command) or shutil.which(command)):
        problems.append("command not found: %s" % command)
    if not script:
        problems.append("args[0] (server script) is empty")
    elif not os.path.isfile(script):
        problems.append("server script not found: %s" % script)
    if home and not os.path.isdir(home):
        problems.append("ANSA_HOME does not exist: %s" % home)
    elif home and not bat_path(home):
        problems.append("ANSA_HOME has no %s: %s" % (BAT_NAME, home))
    return {
        "present": True,
        "command": command,
        "script": script,
        "ansa_home": home,
        "env_keys": sorted(env),
        "problems": problems,
        "ok": not problems,
    }


def pick_home(installations, preferred=""):
    """Prefer an explicit value, then the newest usable install."""
    if preferred:
        for item in installations:
            if os.path.normcase(item["home"]) == os.path.normcase(os.path.abspath(preferred)):
                return item
    for item in installations:
        if item["usable"]:
            return item
    return installations[0] if installations else None


def config_snippet(python, script, home):
    payload = {
        "mcpServers": {
            "ansa": {
                "command": python,
                "args": [script],
                "env": {"ANSA_HOME": home},
            }
        }
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


# ------------------------------------------------------------------ packages
def check_python():
    info = {"executable": sys.executable,
            "version": "%d.%d.%d" % sys.version_info[:3]}
    try:
        import mcp  # noqa: F401
    except ImportError:
        info["mcp"] = None
    else:
        try:
            from importlib.metadata import version
            info["mcp"] = version("mcp")
        except Exception:
            info["mcp"] = "installed"
    info["server_api"] = ""
    for module, label in (("mcp.server.fastmcp", "1.x FastMCP"),
                          ("mcp.server.mcpserver", "2.x MCPServer")):
        try:
            __import__(module)
        except ImportError:
            continue
        info["server_api"] = label
        break
    return info


def check_index(script):
    """The API index ships in the repo; a wheel install will not carry it."""
    candidates = [
        os.environ.get("ANSA_API_INDEX", ""),
        os.path.join(os.path.dirname(os.path.abspath(script)), "tools",
                     "ansa_api_index.json"),
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(script))),
                     "tools", "ansa_api_index.json"),
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return {"path": path, "exists": True}
    return {"path": "", "exists": False}


# -------------------------------------------------------------------- report
def diagnose(config_path="", roots=None, key="ansa", include_system=True):
    config, config_error = read_config(config_path) if config_path else (None, "")
    entry = inspect_entry(config, key) if config else {
        "present": False, "problem": config_error or "no config read"}
    installations = collect_installations(
        roots, include_system, extra_folders=[entry.get("ansa_home", "")])
    chosen = pick_home(installations, entry.get("ansa_home", ""))
    python = check_python()
    script = entry.get("script") or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "ansa_mcp_server.py")
    result = {
        "installations": installations,
        "config_path": config_path,
        "config_error": config_error,
        "entry": entry,
        "recommended_home": chosen["home"] if chosen else "",
        "recommended_version": chosen["version"] if chosen else "",
        "python": python,
        "api_index": check_index(script),
        "snippet": config_snippet(python["executable"], script,
                                  chosen["home"] if chosen else r"<ANSA_HOME 目录>"),
    }
    if not any(item["usable"] for item in installations):
        result["status"] = "no_ansa"
    elif not entry.get("present") or entry.get("problems"):
        result["status"] = "config_needs_fix"
    elif python.get("mcp") is None:
        result["status"] = "missing_dependency"
    else:
        result["status"] = "ok"
    return result


def _print_report(result):
    print("ANSA doctor")
    print("=" * 60)
    print("python      %s (%s)" % (result["python"]["executable"],
                                   result["python"]["version"]))
    print("mcp         %s" % (result["python"]["mcp"] or "NOT INSTALLED  ->  pip install -r requirements.txt"))
    api = result["python"].get("server_api") or ""
    print("server API  %s" % (api or "MISSING (needs mcp 1.x or 2.x)"))

    installs = result["installations"]
    print("\nANSA installs found: %d" % len(installs))
    for item in installs:
        mark = "ok " if item["usable"] else "BAD"
        print("  [%s] %-10s %s  (%s)" % (mark, item["version"], item["home"],
                                          item["source"]))
        if not item["usable"]:
            print("         no %s in this folder" % BAT_NAME)

    print("\nconfig      %s" % (result["config_path"] or "not checked"))
    entry = result["entry"]
    if entry.get("present"):
        print("  ansa entry: %s" % ("coherent" if entry.get("ok") else "BROKEN"))
        for problem in entry.get("problems", []):
            print("    - %s" % problem)
        print("  ANSA_HOME : %s" % (entry.get("ansa_home") or "(not set)"))
    else:
        print("  ansa entry: %s" % entry.get("problem", "missing"))

    index = result["api_index"]
    print("\napi index   %s" % (index["path"] if index["exists"]
                                 else "NOT FOUND  ->  python tools/build_api_index.py"))

    print("\nrecommended ANSA_HOME: %s" % (result["recommended_home"] or "none"))
    print("\npaste into mcpServers (replace nothing if the paths are right):")
    print(result["snippet"])

    print("\nstatus: %s" % result["status"])
    if result["status"] == "no_ansa":
        print("  install ANSA, or set ANSA_HOME to the folder holding %s" % BAT_NAME)
    elif result["status"] == "config_needs_fix":
        print("  replace the `ansa` entry with the snippet above, then restart the client")
    elif result["status"] == "missing_dependency":
        print("  pip install -r requirements.txt")


def main(argv=None):
    ap = argparse.ArgumentParser(description="diagnose the ANSA/MCP install")
    ap.add_argument("--config", default="", help="mcp.json to inspect")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--root", action="append", default=[],
                    help="extra install root to scan (repeatable)")
    ap.add_argument("--local-only", action="store_true",
                    help="scan only --root folders (no registry / PATH / env)")
    args = ap.parse_args(argv)

    config_path = args.config
    if not config_path:
        for candidate in DEFAULT_CONFIGS:
            if os.path.isfile(candidate):
                config_path = candidate
                break

    if args.local_only:
        roots = list(args.root or [])
    else:
        roots = list(INSTALL_ROOTS) + list(args.root or [])
    result = diagnose(config_path, roots, include_system=not args.local_only)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        _print_report(result)
    return {"ok": 0, "config_needs_fix": 1, "no_ansa": 2,
            "missing_dependency": 1}.get(result["status"], 1)


if __name__ == "__main__":
    sys.exit(main())
