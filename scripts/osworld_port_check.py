#!/usr/bin/env python3
"""Static checks on the tasks ported from OSWorld (test_osworld.json): valid JSON, every metric, getter and setup step exists in WAA's
client, no Linux leftovers. Exit status 1 when a task fails; it prints each failure.

  python3 scripts/osworld_port_check.py [CLIENT_DIR]"""
import ast
import json
import re
import sys
from pathlib import Path

LEFTOVERS = re.compile(r"/home/user|(?<![\w.])/tmp/|\bsudo\b|\bapt(-get)?\b|\bxdotool\b|\bsocat\b|\bpkill\b|\bkillall\b|\bgsettings\b|"
                       r"\bxdg-open\b|\{SCREEN_|\{CLIENT_PASSWORD\}| - LibreOffice (Calc|Writer|Impress)")


def names(init):
    """Names a package's __init__ imports or assigns at top level."""
    out = set()
    for node in ast.parse(init.read_text()).body:
        if isinstance(node, ast.ImportFrom):
            out |= {a.asname or a.name for a in node.names}
        elif isinstance(node, ast.Assign):
            out |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, ast.FunctionDef):
            out.add(node.name)
    return out


def main():
    client = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "src/win-arena-container/client"
    ev = client / "desktop_env/evaluators"
    metrics, getters = names(ev / "metrics/__init__.py"), names(ev / "getters/__init__.py")
    setups = set(re.findall(r"def _(\w+)_setup\(", (client / "desktop_env/controllers/setup.py").read_text()))
    tasks = json.loads((client / "evaluation_examples_windows/test_osworld.json").read_text())
    failed = 0
    for domain, ids in tasks.items():
        for tid in ids:
            problems = []
            path = client / "evaluation_examples_windows/examples" / domain / f"{tid}.json"
            try:
                text = path.read_text(encoding="utf-8")
                t = json.loads(text)
            except (OSError, ValueError) as e:
                print(f"{domain}/{tid}: {e}")
                failed += 1
                continue
            if t.get("id") != tid:
                problems.append(f"id {t.get('id')!r} is not the file name")
            e = t["evaluator"]
            for f in e["func"] if isinstance(e["func"], list) else [e["func"]]:
                if f not in metrics:
                    problems.append(f"metric {f} not in metrics/__init__")
            for k in ("result", "expected"):
                for g in e.get(k) if isinstance(e.get(k), list) else [e.get(k)]:
                    if isinstance(g, dict) and f"get_{g.get('type')}" not in getters:
                        problems.append(f"getter get_{g.get('type')} not in getters/__init__")
            for s in t.get("config", []) + e.get("postconfig", []):
                if s["type"] not in setups:
                    problems.append(f"setup step {s['type']} not in SetupController")
            source = json.dumps({k: v for k, v in t.items() if k != "_ported_from"}, ensure_ascii=False)
            problems += [f"leftover {m.group(0)!r}" for m in LEFTOVERS.finditer(source)]
            for p in problems:
                print(f"{domain}/{tid}: {p}")
            failed += bool(problems)
    print(f"{sum(map(len, tasks.values()))} tasks, {failed} with problems")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
