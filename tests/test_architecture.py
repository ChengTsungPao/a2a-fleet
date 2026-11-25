"""The package layering, checked by reading every import.

Each part of the code may import only from the parts listed for it. This keeps
features separable: a node works alone without `net`, tasks work without
conversations, nothing depends on the cloud, and `pc_remote` stands on its own.
If this test fails, either the new import points the wrong way, or the design
changed and ALLOWED (and ARCHITECTURE.md) must change with it.
"""
import ast
from pathlib import Path

SRC = Path(__file__).parent.parent / "src"
FLEET = SRC / "a2a_fleet"

# component -> components it may import from (besides itself and third-party code)
ALLOWED = {
    "models": set(),
    "config": {"state"},                       # state: loads managed.toml
    "state": {"config"},
    "auth": {"config"},
    "agents": {"config", "models"},
    "plugins": set(),                          # the setup(ctx) contract; names other parts for typing only
    "core": {"agents", "auth", "config", "models"},
    "net": {"core", "auth", "config", "models", "state"},
    "conversations": {"net", "core", "auth", "models"},
    "bots": {"core", "auth", "config", "models"},          # chat platforms: they drive core, the app attaches them
    "pool": {"core", "auth", "config", "models"},          # optional: quotas for a shared node
    "host": {"net", "agents", "config", "state"},  # this computer: ZeroTier and agent CLIs, installing them
    "entry": {"conversations", "net", "core", "host", "auth", "config", "models"},
    # app is the only part that may know pc_remote: it mounts it when it is installed
    "app": {"entry", "conversations", "net", "core", "bots", "pool", "plugins", "auth", "config", "pc_remote"},
    "cli": {"app", "entry", "net", "core", "host", "agents", "auth", "config", "state"},  # the program's main: assembles everything
}


def component(module: tuple[str, ...]) -> str:
    """("a2a_fleet", "net", "fleet") -> "net"; ("a2a_fleet", "auth") -> "auth"."""
    return module[1] if len(module) > 1 else "root"


def imports_of(path: Path, package: tuple[str, ...]):
    """(line, absolute module tuple) for every import that runs when the code runs."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    type_only = set()
    for node in ast.walk(tree):  # imports under `if TYPE_CHECKING:` are for annotations only
        if isinstance(node, ast.If) and getattr(node.test, "id", "") == "TYPE_CHECKING":
            type_only.update(id(n) for n in ast.walk(node))
    for node in ast.walk(tree):
        if id(node) in type_only:
            continue
        if isinstance(node, ast.ImportFrom):
            if node.level:
                base = package[:len(package) - (node.level - 1)]
                target = base + tuple(node.module.split(".")) if node.module else base
                names = [target + (a.name,) for a in node.names] if not node.module else [target]
            else:
                names = [tuple(node.module.split("."))]
            for name in names:
                yield node.lineno, name
        elif isinstance(node, ast.Import):
            for a in node.names:
                yield node.lineno, tuple(a.name.split("."))


def test_imports_follow_the_layering():
    problems = []
    for path in sorted(FLEET.rglob("*.py")):
        rel = path.relative_to(FLEET).with_suffix("").parts
        package = ("a2a_fleet", *rel[:-1])
        here = component(("a2a_fleet", *rel)) if rel != ("__init__",) else "root"
        if here == "root":
            continue
        for line, target in imports_of(path, package):
            if target[0] == "pc_remote":
                there = "pc_remote"
            elif target[0] == "a2a_fleet" and len(target) > 1:
                there = target[1]
            else:
                continue  # standard library, third party, or `from a2a_fleet import __version__`
            if there in ("__version__", here) or there in ALLOWED[here]:
                continue
            problems.append(f"{path.relative_to(SRC)}:{line}: {here} must not import {there}")
    assert not problems, "\n".join(problems)


def test_every_component_is_listed():
    found = {p.name if p.is_dir() else p.stem for p in FLEET.iterdir()
             if (p.is_dir() and (p / "__init__.py").exists()) or (p.suffix == ".py" and p.stem != "__init__")}
    assert found == set(ALLOWED), "a new top-level module or package needs an entry in ALLOWED"


def test_the_layering_has_no_cycles():
    def reaches(start, goal, seen=()):
        return any(n == goal or (n not in seen and reaches(n, goal, (*seen, n))) for n in ALLOWED.get(start, ()))

    cycles = [c for c in ALLOWED if c not in ("config", "state") and reaches(c, c)]
    assert cycles == []  # config <-> state is the one deliberate pair: two halves of "configuration on disk"


def test_pc_remote_stands_alone():
    for path in (SRC / "pc_remote").rglob("*.py"):
        for line, target in imports_of(path, ("pc_remote",)):
            assert target[0] != "a2a_fleet", f"{path.name}:{line} imports a2a_fleet"
