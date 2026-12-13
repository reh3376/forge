"""The kinds of participant a module presents at Register are one list (FB-164).

A module presents its kind beside its manifest (D-15 Q-3, T-3), and the hub admits it only when
the kind is its approved module spec's ``module_identity.kind`` (``kind-differs``). The values a
module may present are the governed list ``participant-kinds``; the values a module spec may
state are the module spec schema's enum. The two are one set, so a kind a spec can state is a
kind a module can present, and no other.
"""

from __future__ import annotations

from forge_core import c14n, contract
from forge_core.fxts.shared import lists


def _schema_kinds() -> list[str]:
    schema = c14n.read_path(contract.schema_path("fmts")).value
    return list(schema["properties"]["module_identity"]["properties"]["kind"]["enum"])


def test_the_list_is_the_module_spec_schemas_kinds_in_its_order() -> None:
    governed = lists.load(lists.PARTICIPANT_KINDS)
    assert [str(entry["id"]) for entry in governed.entries] == _schema_kinds()


def test_every_real_module_spec_states_a_kind_of_the_list() -> None:
    from forge_core.fxts import locations

    kinds = lists.load(lists.PARTICIPANT_KINDS).ids
    specs = locations.spec_files("fmts")
    assert specs
    for path in specs:
        stated = c14n.read_path(path).value["module_identity"]["kind"]
        assert stated in kinds, (path.name, stated)
