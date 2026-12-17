"""Each value held to the agreed release: the one check (FB-428 part 2; the design record's §3.3
and §3.5).

``held_to(model, release)`` holds a built record, manifest or health to a contract release: every
value of a field the coded-field table places "held to a list the release carries" is a value of
that list, or :class:`~forge_core.link.codes.NotInRelease` names the field, the value as shown and
why. The reader, given the release, holds the raw values first, so a value the image's own types
do not know is a ``NotInRelease`` and not a validation error; without one it reads as part 1.

Run against each release in the tree and a scratch release derived from the newest whose
``time-doubts`` lacks a value the image knows, so the list check itself is exercised and not
only the compiled twin. The fields read are the table's: a field the table places on a record,
a manifest or a health that the check has no way to read fails here.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import TYPE_CHECKING, Any

import pytest
from pydantic import ValidationError
from tests import samples
from tests.contract_releases import (
    LACKED_DOUBT,
    TREE_RELEASES,
    scratch_release,
    tree_release,
)

from forge_core.clock import TimeDoubt, TimeQuality
from forge_core.link import coded_fields, reader
from forge_core.link.codes import CodeNotDefined, NotInRelease, carries_cause, shown
from forge_core.link.proto_bridge import contextual_record_to_proto
from forge_core.link.serialization import pydantic_to_proto
from forge_core.models.adapter import AdapterHealth, AdapterManifest
from forge_core.models.contextual_record import ContextualRecord

if TYPE_CHECKING:
    from forge_core.releases import Release

DOUBT = "forge.v1.TimeQuality.doubt"


def _releases() -> list[Release]:
    return [*(tree_release(name) for name in TREE_RELEASES), scratch_release()]


def with_doubt(doubt: str | None) -> ContextualRecord:
    """The sample record, its time marked not reliable for ``doubt``, or reliable when None."""
    record = samples.sample_record()
    quality = (
        TimeQuality(synchronized=True)
        if doubt is None
        else TimeQuality(synchronized=False, doubt=TimeDoubt(doubt))
    )
    record.timestamp = record.timestamp.model_copy(update={"time_quality": quality})
    return record


def test_a_code_not_defined_is_a_value_not_in_the_release() -> None:
    """One error family; the part 1 refusal keeps its words."""
    error = CodeNotDefined("forge.v1.RecordValue.quality", "0", "unset")
    assert isinstance(error, NotInRelease) and isinstance(error, ValueError)
    assert str(error) == "forge.v1.RecordValue.quality is not a defined code: 0 (unset)"
    assert (error.field, error.shown, error.why) == ("forge.v1.RecordValue.quality", "0", "unset")


@pytest.mark.parametrize("doubt", [None, *(member.value for member in TimeDoubt)])
def test_every_doubt_is_held_to_each_release(doubt: str | None) -> None:
    """Each release of the tree carries every doubt the image knows; the scratch release lacks
    one, and a record that holds it is refused there, by the check and by the reader on both
    forms, naming the field and the value."""
    record = with_doubt(doubt)
    for release in _releases():
        carried = release.carried(DOUBT) or ()
        passes = doubt is None or doubt in carried
        assert passes is (release.name in TREE_RELEASES or doubt != LACKED_DOUBT)
        for form in ("model", "proto", "dict"):
            try:
                if form == "model":
                    reader.held_to(record, release)
                elif form == "proto":
                    reader.read_record(contextual_record_to_proto(record), release=release)
                else:
                    reader.read_record(pydantic_to_proto(record), release=release)
            except NotInRelease as refused:
                assert not passes, f"{release.name} {form} {doubt}: refused {refused}"
                assert (refused.field, refused.shown) == (DOUBT, repr(doubt))
                assert f"not a value of time-doubts in release {release.name}" in str(refused)
            else:
                assert passes, f"{release.name} {form} {doubt}: passed"


@pytest.mark.parametrize("value", ["drifted", "MOVED", "moved\n", "x" * 400])
def test_a_doubt_the_image_does_not_know_is_not_in_the_release_and_not_a_validation_error(
    value: str,
) -> None:
    """Held as it came, before the model is built: the field is named, the value shown cut
    short. Without a release the reader is part 1's, and the model refuses it."""
    message = contextual_record_to_proto(with_doubt("moved"))
    message.timestamp.time_quality.doubt = value
    form = pydantic_to_proto(with_doubt("moved"))
    form["timestamp"]["time_quality"]["doubt"] = value
    for raw in (message, form):
        for release in _releases():
            with pytest.raises(NotInRelease) as refused:
                reader.read_record(raw, release=release)
            assert (refused.value.field, refused.value.shown) == (DOUBT, shown(value))
        with pytest.raises(ValidationError):
            reader.read_record(raw)


@pytest.mark.parametrize("value", [5, True, 1.5, ["moved"], {"id": "moved"}, ""])
def test_a_doubt_that_is_not_text_is_refused_on_the_dict_form(value: Any) -> None:
    form = pydantic_to_proto(with_doubt("moved"))
    form["timestamp"]["time_quality"]["doubt"] = value
    for release in _releases():
        with pytest.raises(NotInRelease) as refused:
            reader.read_record(form, release=release)
        assert refused.value.field == DOUBT


def test_an_absent_doubt_passes_and_the_model_still_ties_it_to_synchronized() -> None:
    record = samples.sample_record()
    assert record.timestamp.time_quality is None
    for release in _releases():
        assert reader.held_to(record, release) is record
        assert reader.read_record(contextual_record_to_proto(record), release=release) == record
        form = pydantic_to_proto(with_doubt(None))
        assert reader.read_record(form, release=release) == with_doubt(None)
        form["timestamp"]["time_quality"]["synchronized"] = False  # a mark with no reason
        with pytest.raises(ValidationError, match="doubt is missing"):
            reader.read_record(form, release=release)


def test_without_a_release_the_reader_is_part_ones() -> None:
    record = with_doubt(LACKED_DOUBT)
    assert reader.read_record(contextual_record_to_proto(record)) == record
    assert reader.read_record(pydantic_to_proto(record)) == record


def test_a_manifest_and_a_health_are_held_and_read_with_a_release() -> None:
    """No field of a manifest or a health is carried by a list today: each is held and passes."""
    from forge_core.link.proto_bridge import health_to_proto, manifest_to_proto

    manifest, health = samples.sample_manifest(), samples.sample_health()
    for release in _releases():
        assert reader.held_to(manifest, release) is manifest
        assert reader.held_to(health, release) is health
        assert reader.read_manifest(manifest_to_proto(manifest), release=release) == manifest
        assert reader.read_manifest(pydantic_to_proto(manifest), release=release) == manifest
        assert reader.read_health(health_to_proto(health), release=release) == health
    with pytest.raises(TypeError, match="not dict"):
        reader.held_to({}, tree_release())  # type: ignore[type-var]


# --------------------------------------------------------------------------------------------
# Driven by the table: a field a later release carries cannot be missed
# --------------------------------------------------------------------------------------------


MODELS = ((ContextualRecord, reader.RECORD), (AdapterManifest, reader.MANIFEST))
MODELS += ((AdapterHealth, reader.HEALTH),)


def test_the_check_reads_every_carried_field_of_a_record_a_manifest_and_a_health() -> None:
    """Every field the table holds to a list that lies in one of the three messages is found by
    walking the descriptors, and the check can read it on the model."""
    placed = {
        name for name, p in coded_fields.FIELDS.items() if p.rule is coded_fields.Rule.RELEASE_LIST
    }
    found = {name for _, root in MODELS for name, _ in reader.carried_paths(root)}
    assert found == {DOUBT} and found <= placed
    for model_type, root in MODELS:
        assert reader.unreadable(model_type, root) == [], model_type


def _placed(monkeypatch: pytest.MonkeyPatch, **rules: coded_fields.Placement) -> None:
    table = dict(coded_fields.FIELDS)
    table.update({name.replace("__", "."): rule for name, rule in rules.items()})
    monkeypatch.setattr(coded_fields, "FIELDS", MappingProxyType(table))


def test_a_field_the_table_places_on_a_record_later_is_held_the_day_it_is_placed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Placed "held to a list the release carries", the record's operating mode is read by the
    check with no code changed: a release that carries no list for it refuses a value."""
    _placed(
        monkeypatch,
        **{"forge__v1__RecordContext__operating_mode": coded_fields._list("modes.id")},
    )
    assert {name for name, _ in reader.carried_paths(reader.RECORD)} == {
        DOUBT,
        "forge.v1.RecordContext.operating_mode",
    }
    assert reader.unreadable(ContextualRecord, reader.RECORD) == []
    record = samples.sample_record()
    with pytest.raises(NotInRelease, match="carries no list for this field") as refused:
        reader.held_to(record, tree_release())
    assert (refused.value.field, refused.value.shown) == (
        "forge.v1.RecordContext.operating_mode",
        "'PRODUCTION'",
    )
    with pytest.raises(NotInRelease):
        reader.read_record(pydantic_to_proto(record), release=tree_release())


def test_a_field_the_check_has_no_way_to_read_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    """A carried field that is not text, or a step the model has no field for, fails the tree's
    test: here the time quality's ``synchronized`` (a boolean) and a manifest field the proto has
    and the model reads under another name."""
    from forge_core.proto_gen.forge.v1 import adapter_pb2

    proto_only = [
        f.name
        for f in adapter_pb2.AdapterManifest.DESCRIPTOR.fields
        if f.name not in AdapterManifest.model_fields and f.type == f.TYPE_STRING
    ]
    _placed(monkeypatch, forge__v1__TimeQuality__synchronized=coded_fields._list("x.id"))
    assert reader.unreadable(ContextualRecord, reader.RECORD) == [
        "forge.v1.TimeQuality.synchronized: not a string field of the proto, so not a list's value"
    ]
    if proto_only:  # a field the model names otherwise: the check cannot follow it
        name = f"forge.v1.AdapterManifest.{proto_only[0]}"
        _placed(monkeypatch, **{name.replace(".", "__"): coded_fields._list("x.id")})
        assert reader.unreadable(AdapterManifest, reader.MANIFEST) == [
            f"{name}: AdapterManifest has no {proto_only[0]}"
        ]


def test_the_cause_is_told_only_where_the_release_carries_it() -> None:
    """``value-not-in-release`` is in 1.1.0's admission-refusals and not in 1.0.0's: read from
    the release, never named in code."""
    told = {release.name: carries_cause(release, "value-not-in-release") for release in _releases()}
    assert told == {"1.0.0": False, "1.1.0": True, "1.2.0": True}
    assert carries_cause(None, "value-not-in-release") is False
    assert carries_cause(tree_release("1.0.0"), "not-admitted") is True
