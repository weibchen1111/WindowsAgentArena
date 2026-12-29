#!/usr/bin/env python3
"""Port OSWorld tasks to WindowsAgentArena by explicit rules, plus a few per-task overrides.

  python3 scripts/osworld_port.py OSWORLD_EXAMPLES IDS_JSON [CLIENT_DIR]

OSWORLD_EXAMPLES is OSWorld's evaluation_examples/examples; IDS_JSON is {domain: [osworld ids]}; CLIENT_DIR defaults to
src/win-arena-container/client. Writes evaluation_examples_windows/examples/<domain>/<id>-osw.json, test_osworld.json and
osworld_port_manifest.json; test_all.json is not touched. A task that a rule cannot port is dropped and listed in the manifest.

The rules keep each task's instruction and evaluator semantics:
  - paths: /home/user -> C:\\Users\\Docker (Desktop stays Desktop), ~/.config/{Code,libreoffice,google-chrome} -> their Windows folders;
    also in the instruction, so that what it names exists
  - LibreOffice window titles use an em dash on Windows ("x.xlsx — LibreOffice Calc"), as in WAA's own ported tasks
  - pkill/killall X -> Stop-Process -Name X; libreoffice -> soffice.exe by full path; mkdir -p -> create_folder;
    "VLC_VERBOSE=-1 vlc ..." (shell) -> vlc with the same options; google-chrome gets --force-renderer-accessibility, as in WAA
  - {SCREEN_WIDTH_HALF}/{SCREEN_HEIGHT_HALF} in pyautogui code -> computed from pyautogui.size() (the VM's resolution varies)
  - "| grep" in vm_command_line -> cmd /c ... | findstr
  - socat 9222->1337 steps are dropped: the VM's logon task runs a Caddy proxy from 9222 to 1337 (vm/setup/on-logon.ps1)
  - calc's compare_table and impress's slide checkers -> OSWorld's own implementations (metrics/osworld, *_osworld names)
  - OSWorld-only keys (proxy, fixed_ip, possibility_of_env_change) are dropped
"""
import json
import re
import shlex
import sys
from pathlib import Path

HOME = "C:\\Users\\Docker"
SOFFICE = "C:\\Program Files\\LibreOffice\\program\\soffice.exe"
FOLDERS = [                                   # (longest first) Linux prefix -> Windows prefix
    ("/home/user/.config/Code/User", HOME + "\\AppData\\Roaming\\Code\\User"),
    ("/home/user/.config/libreoffice/4/user", HOME + "\\AppData\\Roaming\\LibreOffice\\4\\user"),
    ("/home/user/.config/google-chrome", HOME + "\\AppData\\Local\\Google\\Chrome\\User Data"),
    ("/home/user", HOME),
]
DROP_KEYS = ("proxy", "fixed_ip", "possibility_of_env_change")
STEP_TYPES = {"launch", "execute", "command", "open", "download", "sleep", "activate_window", "close_window", "create_folder",
              "create_file", "chrome_open_tabs", "chrome_close_tabs", "close_all", "update_browse_history", "recycle_file"}
OSWORLD_METRICS = {
    "libreoffice_calc": {"compare_table"},
    "libreoffice_impress": {"compare_pptx_files", "check_presenter_console_disable", "check_slide_orientation_Portrait",
                            "evaluate_presentation_fill_to_rgb_distance", "check_transition", "check_page_number_colors",
                            "check_image_stretch_and_center", "check_auto_saving_time"},
}
TITLE = re.compile(r" - (LibreOffice (?:Calc|Writer|Impress))")
LINUX_PATH = re.compile(r"/home/user(?:/[^\s\"',;)]*)?")

# Per-task changes the rules cannot make. "drop": why the task cannot be ported faithfully.
OVERRIDES = {
    "chrome/6766f2b8-8a72-417f-a9e5-56fcaa735837": {
        "remove_steps": ["apt-get"],
        "why": "the setup installed unzip with apt; Windows extracts zip files itself",
    },
    "chrome/3299584d-8f11-4457-bf4c-ce98f7600250": {
        "replace_steps": {"apt ": None, "jq ": [
            {"type": "launch", "parameters": {"command": ["powershell", "-Command", "Stop-Process", "-Name", "chrome"]}},
            {"type": "sleep", "parameters": {"seconds": 1}},
            {"type": "execute", "parameters": {"command": ["python", "-c",
                "import json, os; p = os.path.expandvars(r'%LOCALAPPDATA%\\Google\\Chrome\\User Data\\Default\\Preferences'); "
                "d = json.load(open(p, encoding='utf-8')) if os.path.exists(p) else {}; "
                "d['session'] = {'restore_on_startup': 4, 'startup_urls': ['http://funbrain.com/']}; "
                "os.makedirs(os.path.dirname(p), exist_ok=True); json.dump(d, open(p, 'w', encoding='utf-8'))"]}},
        ]},
        "why": "jq (installed with apt) set Chrome's startup pages in Preferences; Python does the same edit on Windows, with Chrome closed",
    },
    "libreoffice_impress/ef9d12bd-bcee-4ba0-a40e-918400f43ddf": {
        "drop": "check_left_panel reads the Linux accessibility tree (AT-SPI), which the Windows VM does not have",
    },
    "vlc/8d9fd4e2-6fdb-46b0-b9b9-02f06495c62f": {
        "drop": "is_vlc_fullscreen needs vm_window_size, which the Windows VM server implements with Xlib only",
    },
}
DOUBTS = {
    "libreoffice_calc/a01fbce3-2793-461f-ab86-43680ccbae25": "postconfig runs soffice --convert-to while the GUI instance is open; on Windows that may hand the job to the running instance or fail",
    "libreoffice_calc/21df9241-f8d7-4509-b7f1-37e501a823f7": "postconfig runs soffice --convert-to while the GUI instance is open; on Windows that may hand the job to the running instance or fail",
    "libreoffice_calc/6e99a1ad-07d2-4b66-a1ce-ece6d99c20a5": "postconfig runs soffice --convert-to while the GUI instance is open; on Windows that may hand the job to the running instance or fail",
    "vlc/bba3381f-b5eb-4439-bd9e-80c22218d5a7": "streams from devstreaming-cdn.apple.com: needs internet in the VM",
    "vs_code/6ed0a554-cbee-4b44-84ea-fd6c042f4fe1": "HIGH: WAA's check_json_settings ignores workspace_dir and compares 'folders' exactly; VS Code on Windows may write the paths differently, so a correct solution may score 0",
    "chrome/3299584d-8f11-4457-bf4c-ce98f7600250": "Preferences edit rewritten in Python; WAA's new_startup_page getter on Windows is untested with it",
    "libreoffice_impress/c59742c0-4323-4b9d-8a02-723c251deaa0": "audio_in_slide getter and WAA's compare_audios (OSWorld's would be vlc.compare_audios); same name, check on validation",
}


def win_path(s):
    for linux, windows in FOLDERS:
        if s == linux or s.startswith(linux + "/"):
            return windows + s[len(linux):].replace("/", "\\")
    return s


def paths_in_text(text):
    return LINUX_PATH.sub(lambda m: win_path(m.group(0)), text)


def walk(x, fn):
    if isinstance(x, dict):
        return {k: walk(v, fn) for k, v in x.items()}
    if isinstance(x, list):
        return [walk(v, fn) for v in x]
    return fn(x) if isinstance(x, str) else x


def strings(x, applied):
    """Paths, ~ and window titles in every string value."""
    def fn(s):
        t = win_path(s)
        if t != s:
            applied.add("paths")
        if s.startswith("~/"):
            t = win_path("/home/user" + s[1:])
            applied.add("paths")
        u = TITLE.sub(r" — \1", t)
        if u != t:
            applied.add("window-title-em-dash")
        return u
    return walk(x, fn)


def screen(code, applied):
    new = (code.replace("{SCREEN_WIDTH_HALF}", "pyautogui.size()[0] // 2").replace("{SCREEN_HEIGHT_HALF}", "pyautogui.size()[1] // 2")
               .replace("{SCREEN_WIDTH}", "pyautogui.size()[0]").replace("{SCREEN_HEIGHT}", "pyautogui.size()[1]"))
    if new != code:
        applied.add("screen-size-at-runtime")
    return new


def command(cmd, shell, applied):
    """-> (steps replacing the command's step, or None to keep the type) for a launch/execute/command step"""
    if isinstance(cmd, str):
        if not shell:
            cmd = shlex.split(cmd)
        else:
            words = shlex.split(cmd)
            while words and re.fullmatch(r"[A-Z_]+=\S*", words[0]):     # VLC_VERBOSE=-1 vlc ...
                words = words[1:]
            if words and words[0] == "vlc" and not any(c in cmd for c in "|&;><"):
                applied.add("vlc-shell-to-list")
                return [w if w.startswith("-") else win_path(w) for w in words], False
            raise ValueError(f"shell command without a rule: {cmd!r}")
    head = cmd[0] if cmd else ""
    if head in ("pkill", "killall"):
        applied.add("pkill-to-Stop-Process")
        return ["powershell", "-Command", "Stop-Process", "-Name", cmd[-1]], False
    if head in ("libreoffice", "soffice"):
        applied.add("libreoffice-to-soffice.exe")
        return [SOFFICE] + [win_path(c) for c in cmd[1:]], False
    if head == "google-chrome" and "--force-renderer-accessibility" not in cmd:
        applied.add("chrome-accessibility-flag")
        cmd = cmd[:2] + ["--force-renderer-accessibility"] + cmd[2:]
    if head == "python" and len(cmd) == 3 and cmd[1] == "-c":
        return ["python", "-c", screen(cmd[2], applied)], shell
    if head in ("bash", "sh", "sudo", "apt", "apt-get", "xdotool", "jq", "unzip", "tar", "gsettings", "xdg-open"):
        raise ValueError(f"Linux-only command: {cmd!r}")
    return [win_path(c) for c in cmd], shell


def steps(seq, key, applied, override):
    out = []
    for s in seq:
        s = json.loads(json.dumps(s))
        p = s.get("parameters", {})
        text = json.dumps(p)
        hit = next((k for k in override.get("replace_steps", {}) if k in text), None)
        if hit is not None:
            applied.add(f"override:{key}")
            out += override["replace_steps"][hit] or []
            continue
        if any(k in text for k in override.get("remove_steps", [])):
            applied.add(f"override:{key}")
            continue
        if s["type"] in ("launch", "execute", "command"):
            c = p.get("command")
            if isinstance(c, list) and c[:1] == ["socat"]:
                applied.add("socat-dropped-caddy-proxies")
                continue
            if s["type"] == "command" and isinstance(c, list) and c[:2] == ["mkdir", "-p"]:
                applied.add("mkdir-to-create_folder")
                out.append({"type": "create_folder", "parameters": {"path": win_path(c[2])}})
                continue
            p["command"], shell = command(c, p.get("shell", False), applied)
            if shell:
                p["shell"] = True
            else:
                p.pop("shell", None)
        if s["type"] not in STEP_TYPES:
            raise ValueError(f"setup step {s['type']} has no Windows implementation in WAA")
        out.append(s)
    return out


def getters(ev, applied):
    for k in ("result", "expected"):
        for g in (ev.get(k) if isinstance(ev.get(k), list) else [ev.get(k)]):
            if isinstance(g, dict) and g.get("type") == "vm_command_line":
                c = g["command"]
                if "|" in c and "grep" in c:
                    applied.add("grep-to-findstr")
                    g["command"] = ["cmd", "/c"] + ["findstr" if w == "grep" else w for w in c]


def port(domain, task):
    key = f"{domain}/{task['id']}"
    override = OVERRIDES.get(key, {})
    if "drop" in override:
        raise ValueError(override["drop"])
    applied = set()
    t = {k: v for k, v in task.items() if k not in DROP_KEYS}
    t["id"] = task["id"] + "-osw"
    instruction = paths_in_text(task["instruction"])
    if instruction != task["instruction"]:
        applied.add("instruction-paths")
    t["instruction"] = instruction
    t["config"] = steps(strings(task.get("config", []), applied), key, applied, override)
    ev = strings(task["evaluator"], applied)
    if "postconfig" in ev:
        ev["postconfig"] = steps(ev["postconfig"], key, applied, override)
    getters(ev, applied)
    renames = OSWORLD_METRICS.get(domain, set())
    funcs = ev["func"] if isinstance(ev["func"], list) else [ev["func"]]
    if any(f in renames for f in funcs):
        applied.add("osworld-checker")
        new = [f + "_osworld" if f in renames else f for f in funcs]
        ev["func"] = new if isinstance(ev["func"], list) else new[0]
    t["evaluator"] = ev
    t["_ported_from"] = {"osworld_id": task["id"], "rules": sorted(applied), "note": override.get("why", "")}
    return t, sorted(applied)


def main():
    examples, ids = Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text())
    client = Path(sys.argv[3]) if len(sys.argv) > 3 else Path(__file__).resolve().parent.parent / "src/win-arena-container/client"
    out = client / "evaluation_examples_windows"
    listed, manifest = {}, {"source": "https://github.com/xlang-ai/OSWorld (commit d8fa079)", "tasks": {}, "dropped": {}}
    for domain, tids in ids.items():
        for tid in tids:
            key = f"{domain}/{tid}"
            try:
                t, applied = port(domain, json.loads((examples / domain / f"{tid}.json").read_text(encoding="utf-8")))
            except (ValueError, KeyError) as e:
                manifest["dropped"][key] = str(e)
                continue
            (out / "examples" / domain).mkdir(parents=True, exist_ok=True)
            (out / "examples" / domain / f"{t['id']}.json").write_text(json.dumps(t, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            listed.setdefault(domain, []).append(t["id"])
            manifest["tasks"][f"{domain}/{t['id']}"] = {"osworld_id": tid, "rules": applied, "override": OVERRIDES.get(key, {}).get("why"),
                                                         "doubt": DOUBTS.get(key)}
    (out / "test_osworld.json").write_text(json.dumps(listed, indent=2) + "\n")
    (out / "osworld_port_manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({d: len(v) for d, v in listed.items()}), "dropped:", len(manifest["dropped"]))


if __name__ == "__main__":
    main()
