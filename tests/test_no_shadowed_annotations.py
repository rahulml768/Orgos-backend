"""A class that defines a method named like a builtin must not annotate with that builtin.

`class Repo: def list(self) -> list[dict]` is fine, but a LATER `def prepare(self, rows: list[dict])`
in the same class reads `list` as the method just defined, and on Python before 3.14 that raises
`TypeError: 'function' object is not subscriptable` at import - which took the whole server
down on Render while passing every test here, because this machine runs 3.14, where annotations
are evaluated lazily. The rule is checked from the source so it holds whatever interpreter runs it:
the module either defers annotations (`from __future__ import annotations`) or does not do this.
"""
import ast
import pathlib

SHADOWABLE = {"list", "dict", "set", "tuple", "frozenset", "type"}
ROOT = pathlib.Path("app")


def _annotations(fn):
    args = fn.args
    for a in [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]:
        if a is not None and a.annotation is not None:
            yield a.annotation
    if fn.returns is not None:
        yield fn.returns


def _subscripted_names(node):
    for sub in ast.walk(node):
        if isinstance(sub, ast.Subscript) and isinstance(sub.value, ast.Name):
            yield sub.value.id


def offenders(source: str) -> list[str]:
    tree = ast.parse(source)
    deferred = any(isinstance(n, ast.ImportFrom) and n.module == "__future__"
                   and any(a.name == "annotations" for a in n.names) for n in tree.body)
    if deferred:
        return []
    found = []
    for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
        defined: set[str] = set()
        for item in cls.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for ann in _annotations(item):
                    for name in _subscripted_names(ann):
                        if name in defined and name in SHADOWABLE:
                            found.append(f"{cls.name}.{item.name}: {name}[...] after def {name}")
                if item.name in SHADOWABLE:
                    defined.add(item.name)
    return found


def test_the_check_catches_the_shape_that_crashed_render():
    bad = ("class R:\n    def list(self) -> list[dict]:\n        return []\n"
           "    def prepare(self, rows: list[dict]) -> list[dict]:\n        return rows\n")
    # one finding per offending annotation: the parameter and the return type
    assert offenders(bad) == ["R.prepare: list[...] after def list"] * 2
    assert offenders("from __future__ import annotations\n" + bad) == []
    assert offenders("class R:\n    def list(self) -> list[dict]:\n        return []\n") == []


def test_no_module_shadows_a_builtin_it_then_annotates_with():
    problems = {}
    for path in sorted(ROOT.rglob("*.py")):
        found = offenders(path.read_text(encoding="utf-8"))
        if found:
            problems[str(path)] = found
    assert not problems, problems
