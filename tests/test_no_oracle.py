"""The robot's code never touches the simulator's ground truth (review fable-bt1, finding 2).

AST-walks mailroom/ (except fakes.py, which is the test world) and fails on imports of the
stocker / pool / stage spec, the manifest-derived helpers, and string literals naming the
sim's ground-truth DoCommands or files. A real site has none of these.
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "mailroom"
# fakes.py is the test world; ground_truth.py is the opt-in ground-truth mode (the service
# imports it only when its `ground_truth` attribute asks: test_ground_truth_is_opt_in).
EXEMPT = {"fakes.py", "ground_truth.py"}
BANNED_MODULES = {"stocker", "pool", "spec", "labels", "build_stage", "viam_client", "dataset_capture"}
BANNED_NAMES = {"package_world_state", "LABEL_ROOT", "GENERATED", "POOL_JSON", "load_pool"}
BANNED_STRINGS = ("manifest", "obstacles", "prop_poses", "prim_poses", "raycast", "place_props",
                  "set_textures", ".scratch/generated", "pool.json", "DataMatrix", "sim-world",
                  "stocker")
# Allowed exceptions, each with its reason. Remove when the reason goes away.
ALLOW = {
    # the service names the stocker only to depend on it in opt-in ground-truth mode
    # (required_deps adds it only when `ground_truth` is set: test_service.py)
    ("service_viam.py", "stocker"),
    ("service_viam.py", "manifest"),
}


def _files():
    return [p for p in sorted(ROOT.glob("*.py")) if p.name not in EXEMPT]


def test_mailroom_has_files():
    assert len(_files()) >= 5


def lint(name: str, source: str) -> list:
    bad = []
    if True:
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                mods = [node.module or ""] + [a.name for a in node.names]
            else:
                mods = []
            for m in mods:
                if m.split(".")[-1] in BANNED_MODULES or m in BANNED_NAMES:
                    bad.append(f"{name}:{node.lineno} imports {m}")
            if isinstance(node, ast.Name) and node.id in BANNED_NAMES:
                bad.append(f"{name}:{node.lineno} uses {node.id}")
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                for s in BANNED_STRINGS:
                    if s in node.value and (name, s) not in ALLOW:
                        bad.append(f"{name}:{node.lineno} literal {s!r}")
    return bad


def test_no_ground_truth_imports_or_literals():
    bad = [b for p in _files() for b in lint(p.name, p.read_text())]
    assert not bad, "\n".join(bad)


def test_lint_catches_leaks():
    src = ("import stocker\nfrom probes.viam_client import package_world_state\n"
           "async def f(w):\n    return await w.do_command({'command': 'prop_poses'})\n")
    bad = " ".join(lint("x.py", src))
    assert "imports stocker" in bad and "package_world_state" in bad and "prop_poses" in bad


def test_ground_truth_is_opt_in():
    """Nothing in mailroom/ imports ground_truth at module level; the one import sits in
    service_viam.py behind the flag."""
    for path in _files():
        tree = ast.parse(path.read_text())
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] + [getattr(node, "module", "") or ""]
                assert not any("ground_truth" in n for n in names), f"{path.name}: top-level ground_truth import"
    src = (ROOT / "service_viam.py").read_text()
    assert src.count("import ground_truth") == 1 and "if self.gt:" in src
