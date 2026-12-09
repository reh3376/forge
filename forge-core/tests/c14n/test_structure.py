"""What keeps the reader independent of the interpreter, and its causes one list (FB-478).

* The reader (``forge_core/c14n/reader.py``) imports no ``json``, uses no floating point and
  no ``repr``, and no function in it calls itself: what it reads and writes then depends on
  ``str``, ``bytes`` and ``int`` alone, which is why Python 3.12 and 3.14 give one answer.
* The causes in the code are the entries of the governed list ``c14n-refusals``, in its
  order, and the list's entries say which part of the definition each comes from.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

from forge_core import c14n
from forge_core.c14n import reader

LIST = Path(__file__).resolve().parents[2] / "contract" / "lists" / "c14n-refusals.list.json"


def tree() -> ast.Module:
    return ast.parse(Path(reader.__file__).read_text(encoding="utf-8"))


def test_the_reader_imports_no_json_module() -> None:
    imported = set()
    for node in ast.walk(tree()):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    assert "json" not in imported
    assert imported <= {"__future__", "re", "typing"}, imported


def test_the_reader_uses_no_floating_point_and_no_repr() -> None:
    for node in ast.walk(tree()):
        if isinstance(node, ast.Name):
            assert node.id not in {"float", "repr", "eval", "complex"}, node.id
        if isinstance(node, ast.Constant):
            assert not isinstance(node.value, float), node.value


def calls_itself(function: ast.FunctionDef, call: ast.Call) -> bool:
    """A call of the function by its own name, or of the same method on ``self``."""
    target = call.func
    if isinstance(target, ast.Name):
        return target.id == function.name
    return (
        isinstance(target, ast.Attribute)
        and isinstance(target.value, ast.Name)
        and target.value.id == "self"
        and target.attr == function.name
    )


def test_no_function_in_the_reader_calls_itself() -> None:
    functions = [node for node in ast.walk(tree()) if isinstance(node, ast.FunctionDef)]
    assert len(functions) > 10
    for function in functions:
        for call in ast.walk(function):
            if isinstance(call, ast.Call):
                assert not calls_itself(function, call), f"{function.name} calls itself"


def test_the_recursion_check_sees_a_function_that_calls_itself() -> None:
    module = ast.parse("def f(x):\n    return f(x)\nclass A:\n    def g(self):\n        self.g()\n")
    functions = [node for node in ast.walk(module) if isinstance(node, ast.FunctionDef)]
    found = [
        function.name
        for function in functions
        for call in ast.walk(function)
        if isinstance(call, ast.Call) and calls_itself(function, call)
    ]
    assert found == ["f", "g"]


def test_the_causes_are_the_governed_lists_entries_in_its_order() -> None:
    document = json.loads(LIST.read_text(encoding="utf-8"))
    assert document["list"] == "c14n-refusals"
    assert [entry["id"] for entry in document["entries"]] == list(c14n.CAUSES)
    assert len(c14n.CAUSES) == 19


def test_every_cause_in_the_list_says_where_the_definition_states_it() -> None:
    document = json.loads(LIST.read_text(encoding="utf-8"))
    for entry in document["entries"]:
        assert "§3" in entry["description"] or "§7" in entry["description"], entry["id"]
