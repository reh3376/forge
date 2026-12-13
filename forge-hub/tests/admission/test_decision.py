"""The admission decision by example (D-18 step 1, FB-256).

The laws are proved over every door and every state in ``test_laws.py``; this file shows the
decision on the real modules and on the cases a reader asks about first.
"""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from tests.admission_specs import (
    admit_presenting,
    agreement_for,
    approved_specs,
    real_spec,
    specs_for_id,
    write_spec,
)
from tests.contract_releases import releases_for_tests
from tests.samples import REPO_ROOT, module_manifest

from forge_core import admission as causes
from forge_core.models.adapter import AdapterManifest
from forge_hub.admission import (
    APPROVED,
    UNDER_CONFORMANCE_TEST,
    AdmissionRefused,
    Admissions,
    Door,
    SpecSource,
    decide,
)
from forge_hub.api.main import create_app
from forge_hub.conformance import SpecsUnderTest
from forge_hub.storage.config import StorageConfig
from forge_ot.adapter import OTModuleAdapter

if TYPE_CHECKING:
    from pathlib import Path

MODULES = ("forge-cmms", "forge-historian", "forge-ims", "forge-integ-erp-netsuite", "forge-nms")
MODULES += ("forge-scanner", "forge-wms")
BRIDGE = REPO_ROOT / "forge-modules/forge-mes/bridge/backend/src/forge/forge-mes.manifest.json"


def refused(manifest: AdapterManifest, specs: SpecSource) -> AdmissionRefused:
    with pytest.raises(AdmissionRefused) as caught:
        admit_presenting(
            Admissions(specs, releases=releases_for_tests()), manifest, Door.GRPC_REGISTER
        )
    return caught.value


class TestTheRealModules:
    @pytest.mark.parametrize("module", MODULES)
    def test_each_module_is_admitted_on_the_specs_the_hub_carries(self, module: str) -> None:
        admission = admit_presenting(
            Admissions(releases=releases_for_tests()), module_manifest(module), Door.GRPC_REGISTER
        )
        facts = real_spec("facts", module)
        assert admission.approval == APPROVED
        assert admission.facts_hash == facts["integrity"]["spec_hash"]
        assert admission.module_hash == real_spec("fmts", module)["integrity"]["spec_hash"]
        assert admission.clock_class == facts["time_governance"]["tolerance_class"]
        assert admission.door == "grpc-register"

    def test_the_hosted_module_is_admitted_on_its_in_code_manifest(self) -> None:
        admission = admit_presenting(
            Admissions(releases=releases_for_tests()), OTModuleAdapter.manifest, Door.HOSTED_MOUNT
        )
        assert (
            admission.clock_class
            == real_spec("facts", "forge-ot")["time_governance"]["tolerance_class"]
        )

    def test_the_interim_mes_bridge_is_refused_while_its_module_spec_awaits_approval(
        self,
    ) -> None:
        """The amendment of 2026-12-02: the bridge is refused with its cause until its module
        spec is approved (the owner: "Accept the refusal")."""
        bridge = AdapterManifest.model_validate(json.loads(BRIDGE.read_text(encoding="utf-8")))
        state = real_spec("fmts", "forge-mes")["integrity"]["hash_state"]
        if state == "approved":
            assert (
                admit_presenting(
                    Admissions(releases=releases_for_tests()), bridge, Door.GRPC_REGISTER
                ).adapter_id
                == "forge-mes"
            )
        else:
            no = refused(bridge, SpecSource())
            assert no.cause == causes.MODULE_SPEC_NOT_APPROVED
            assert "forge-mes.fmts.json" in str(no) and repr(state) in str(no)


class TestOneCauseEach:
    def test_a_spec_that_says_false_in_words_grants_nothing(self, tmp_path: Path) -> None:
        def says_false(spec: dict) -> None:
            spec["capabilities"]["write"] = "false"

        manifest = specs_for_id(tmp_path, "says-false", change=says_false)
        manifest.capabilities.write = True
        no = refused(manifest, SpecSource(tmp_path))
        assert no.cause == causes.CAPABILITY_NOT_GRANTED
        assert "write" in no.detail and "'false'" in no.detail

    def test_a_value_that_is_no_boolean_grants_nothing(self, tmp_path: Path) -> None:
        def maybe(spec: dict) -> None:
            spec["capabilities"]["write"] = "maybe"

        manifest = specs_for_id(tmp_path, "says-maybe", change=maybe)
        manifest.capabilities.write = True
        assert "not a boolean" in refused(manifest, SpecSource(tmp_path)).detail

    def test_granted_and_not_claimed_is_fine(self, tmp_path: Path) -> None:
        manifest = specs_for_id(tmp_path, "claims-less")
        manifest.capabilities.subscribe = False
        assert admit_presenting(
            Admissions(SpecSource(tmp_path), releases=releases_for_tests()), manifest
        ).manifest is (manifest)

    def test_no_time_governance_keeps_the_clocks_cause_and_message(self, tmp_path: Path) -> None:
        manifest = specs_for_id(tmp_path, "ungoverned")
        manifest.time_governance = None
        no = refused(manifest, SpecSource(tmp_path))
        assert no.cause == causes.TIME_GOVERNANCE_MISSING
        assert str(no).startswith(
            "time-governance-missing: the manifest of 'ungoverned' declares no time_governance"
        )

    def test_the_first_field_that_differs_is_named(self, tmp_path: Path) -> None:
        manifest = specs_for_id(tmp_path, "differs")
        manifest.protocol = "carrier-pigeon"
        manifest.data_contract.output_format = "csv"
        no = refused(manifest, SpecSource(tmp_path))
        assert no.cause == causes.MANIFEST_DOES_NOT_MATCH
        assert no.detail.startswith("protocol:")

    @pytest.mark.parametrize("adapter_id", ["../forge-wms", "a/b", ".hidden", "", "x\\y"])
    def test_an_id_that_is_a_path_names_no_spec(self, adapter_id: str, tmp_path: Path) -> None:
        approved_specs(tmp_path, "forge-wms")
        manifest = module_manifest("forge-wms").model_copy(update={"adapter_id": adapter_id})
        assert refused(manifest, SpecSource(tmp_path / "sub")).cause == causes.NO_FACTS_SPEC


class TestNothingBeforeTheSpecsAreRead:
    """Law 4 holds by construction: the specs are read at each decision. A folder that is
    missing or cannot be read refuses, with its cause."""

    def test_a_missing_folder_refuses(self, tmp_path: Path) -> None:
        no = refused(module_manifest("forge-wms"), SpecSource(tmp_path / "none"))
        assert no.cause == causes.NO_FACTS_SPEC and "none" in no.detail

    @pytest.mark.skipif(os.geteuid() == 0, reason="root reads a folder whatever its mode")
    def test_a_folder_that_cannot_be_read_refuses(self, tmp_path: Path) -> None:
        approved_specs(tmp_path / "specs", "forge-wms")
        (tmp_path / "specs").chmod(0)
        try:
            no = refused(module_manifest("forge-wms"), SpecSource(tmp_path / "specs"))
        finally:
            (tmp_path / "specs").chmod(0o755)
        assert no.cause == causes.FACTS_SPEC_UNREADABLE and "PermissionError" in no.detail

    @pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
    def test_a_spec_that_cannot_be_read_refuses(self, tmp_path: Path) -> None:
        approved_specs(tmp_path, "forge-wms")
        (tmp_path / "forge-wms.fmts.json").chmod(0)
        try:
            no = refused(module_manifest("forge-wms"), SpecSource(tmp_path))
        finally:
            (tmp_path / "forge-wms.fmts.json").chmod(0o644)
        assert no.cause == causes.MODULE_SPEC_UNREADABLE

    def test_a_spec_changed_after_it_was_read_is_read_again(self, tmp_path: Path) -> None:
        specs = approved_specs(tmp_path, "forge-wms")
        admissions = Admissions(specs, releases=releases_for_tests())
        admit_presenting(admissions, module_manifest("forge-wms"), Door.GRPC_REGISTER)
        spec = real_spec("facts", "forge-wms")
        write_spec(tmp_path, "facts", "forge-wms", spec, approved_by=None, rehash=False)
        with pytest.raises(AdmissionRefused, match="facts-spec-not-approved"):
            admit_presenting(admissions, module_manifest("forge-wms"), Door.GRPC_REGISTER)


class TestTheKit:
    def test_the_kit_judges_a_draft_under_conformance_test_and_holds_the_rest(
        self, tmp_path: Path
    ) -> None:
        manifest = specs_for_id(tmp_path, "draft")
        spec = real_spec("facts", "forge-wms")
        spec["adapter_identity"]["adapter_id"] = "draft"
        write_spec(tmp_path, "facts", "draft", spec, approved_by=None)
        assert refused(manifest, SpecSource(tmp_path)).cause == causes.FACTS_SPEC_NOT_APPROVED
        kit = admit_presenting(
            Admissions(SpecsUnderTest(tmp_path), releases=releases_for_tests()), manifest
        )
        assert kit.approval == UNDER_CONFORMANCE_TEST
        manifest.version = "9.9.9"
        assert refused(manifest, SpecsUnderTest(tmp_path)).cause == causes.MANIFEST_DOES_NOT_MATCH

    def test_no_hub_app_is_built_on_the_kits_source(self) -> None:
        with (
            patch.dict(os.environ, {"FORGE_GRPC_ENABLED": "false", "FORGE_OT_CONTROL_CONFIG": ""}),
            pytest.raises(ValueError, match="conformance kit's alone"),
        ):
            create_app(storage_config=StorageConfig(), spec_source=SpecsUnderTest())


class TestWhatAnAdmissionCarries:
    def test_the_paths_the_hashes_the_door_and_the_judgement(self, tmp_path: Path) -> None:
        specs = approved_specs(tmp_path, "forge-scanner")
        admission = admit_presenting(
            Admissions(specs, releases=releases_for_tests()),
            module_manifest("forge-scanner"),
            Door.GRPC_REGISTER,
        )
        described = admission.describe()
        assert described["facts_spec"]["path"].endswith("forge-scanner.facts.json")
        assert described["module_spec"]["hash"] == admission.module_hash
        assert described["door"] == "grpc-register" and described["approval"] == "approved"

    def test_a_cause_outside_the_list_is_never_raised(self) -> None:
        with pytest.raises(ValueError, match="not a cause"):
            AdmissionRefused("spec-not-approved", "x", adapter_id="m", door="grpc-register")

    def test_the_decision_takes_the_specs_as_data(self, tmp_path: Path) -> None:
        specs = approved_specs(tmp_path, "forge-wms")
        at = admit_presenting(
            Admissions(releases=releases_for_tests()),
            module_manifest("forge-wms"),
            Door.GRPC_REGISTER,
        ).at
        admission = decide(
            module_manifest("forge-wms"),
            agreement=agreement_for("forge-wms", specs),
            specs=specs,
            releases=releases_for_tests().hold(),
            door="grpc-register",
            at=at,
        )
        assert admission.facts_spec.parent == tmp_path


def test_the_record_of_refusals_is_bounded_and_says_what_it_dropped(tmp_path: Path) -> None:
    """A caller names whatever id it likes, so the hub keeps the last refusal of at most
    KEPT_MODULES modules; the oldest go first, how many went is shown, and the counts by cause
    stay whole (no silent failure)."""
    from forge_hub import admission as hub_admission

    record = hub_admission.Admissions(SpecSource(tmp_path), releases=releases_for_tests())
    limit = hub_admission.KEPT_MODULES
    base = specs_for_id(tmp_path, "invented")
    for number in range(limit + 5):
        manifest = base.model_copy(update={"adapter_id": f"nobody-{number}"})
        with pytest.raises(hub_admission.AdmissionRefused):
            admit_presenting(record, manifest, "grpc-register")
    shown = record.describe()
    assert len(shown["last_refusal"]) == limit and shown["modules_not_kept"] == 5
    assert shown["refusals"] == {causes.NO_FACTS_SPEC: limit + 5}
    assert (
        "nobody-0" not in shown["last_refusal"] and f"nobody-{limit + 4}" in shown["last_refusal"]
    )
    assert record.refusals("nobody-0") == {} and record.last_refusal("nobody-0") is None


# ---------------------------------------------------------------------------
# What a refusal may hold (the adversarial review of FB-256)
# ---------------------------------------------------------------------------

#: Ids that are not module names: upper case, a space, Unicode, a lone surrogate, a path, an
#: id too long, and four megabytes of one.
NOT_NAMES = (
    "FORGE-WMS",
    "Forge-Wms",
    "forge-wms ",
    "forgé-wms",
    "\uff46orge-wms",
    "evil\ud800",
    "forge-wms\n",
    "-forge-wms",
    "forge_wms",
    "x" * 64,
    "y" * 4_000_000,
)


class TestOnlyAModuleNameNamesASpec:
    @pytest.mark.parametrize("adapter_id", NOT_NAMES, ids=lambda i: ascii(i)[:24])
    def test_an_id_that_is_not_a_module_name_is_refused_before_anything_is_looked_up(
        self, adapter_id: str, tmp_path: Path
    ) -> None:
        """A: refused ``no-facts-spec`` on the specs the hub carries, as on a folder, before a
        file is looked for; the refusal holds the id only in a short ASCII spelling."""
        approved_specs(tmp_path, "forge-wms")
        manifest = module_manifest("forge-wms").model_copy(update={"adapter_id": adapter_id})
        for specs in (SpecSource(), SpecSource(tmp_path)):
            record = Admissions(specs, releases=releases_for_tests())
            # the module presents its agreement; the hub looks nothing up for this id
            agreement = agreement_for("forge-wms", SpecSource(tmp_path))
            with (
                patch.object(SpecSource, "find", side_effect=AssertionError("looked up")),
                pytest.raises(AdmissionRefused) as caught,
            ):
                record.admit(manifest, Door.GRPC_REGISTER, agreement=agreement)
            no = caught.value
            assert no.cause == causes.NO_FACTS_SPEC and "is not a module name" in no.detail
            assert no.adapter_id.isascii() and len(no.adapter_id) <= 120
            assert len(str(no)) < 400
            json.dumps(record.describe(), ensure_ascii=False).encode("utf-8")  # always encodable
            assert list(record.describe()["last_refusal"]) == [no.adapter_id]

    def test_a_spec_is_found_only_under_its_exact_name(self, tmp_path: Path) -> None:
        """A: on a disk that ignores case, ``forge-wms`` would be answered with a file named
        ``FORGE-WMS.facts.json``; a spec counts only when the folder lists its exact name."""
        approved_specs(tmp_path, "forge-wms")
        for framework in ("facts", "fmts"):
            low = tmp_path / f"forge-wms.{framework}.json"
            low.rename(tmp_path / f"FORGE-WMS.{framework}.json")
        assert SpecSource(tmp_path).find("facts", "forge-wms") is None
        assert refused(module_manifest("forge-wms"), SpecSource(tmp_path)).cause == (
            causes.NO_FACTS_SPEC
        )

    def test_the_repository_lookup_counts_only_the_exact_name(self, tmp_path: Path) -> None:
        """A: ``locations.find_spec`` answers as the folder lists the file, not as the disk
        matches it."""
        from forge_core.fxts import locations

        folder = tmp_path / "forge-modules" / "forge-x" / "fxts" / "facts"
        folder.mkdir(parents=True)
        (folder / "FORGE-X.facts.json").write_text("{}", encoding="utf-8")
        assert locations.find_spec("facts", "forge-x.facts.json", tmp_path) is None
        assert locations.find_spec("facts", "FORGE-X.facts.json", tmp_path) == (
            folder / "FORGE-X.facts.json"
        )


class TestWhatARefusalShows:
    def test_a_value_a_refusal_echoes_is_cut_to_a_fixed_size(self, tmp_path: Path) -> None:
        """F: a manifest field of a megabyte on a real id is shown cut, with its length."""
        specs = approved_specs(tmp_path, "forge-wms")
        manifest = module_manifest("forge-wms").model_copy(update={"version": "9" * 1_000_000})
        record = Admissions(specs, releases=releases_for_tests())
        with pytest.raises(AdmissionRefused) as caught:
            admit_presenting(record, manifest, Door.GRPC_REGISTER)
        no = caught.value
        assert no.cause == causes.MANIFEST_DOES_NOT_MATCH and no.detail.startswith("version:")
        assert len(no.detail) < 400 and "(1000002 characters)" in no.detail
        assert len(json.dumps(record.describe())) < 4000

    def test_a_value_a_spec_holds_is_cut_and_spelled_in_ascii(self, tmp_path: Path) -> None:
        """F: what the spec states is shown cut too, and in ASCII."""

        def odd(spec: dict) -> None:
            spec["adapter_identity"]["protocol"] = "\u00e9" * 5000

        manifest = specs_for_id(tmp_path, "odd-spec")
        write_spec(tmp_path, "facts", "odd-spec", _changed(real_spec("facts", "forge-wms"), odd))
        no = refused(manifest, SpecSource(tmp_path))
        assert no.cause == causes.MANIFEST_DOES_NOT_MATCH
        assert no.detail.isascii() and len(no.detail) < 400


def _changed(spec: dict, change) -> dict:
    spec["adapter_identity"]["adapter_id"] = "odd-spec"
    change(spec)
    return spec


class TestAnApproverIsSomeone:
    @pytest.mark.parametrize("approver", ["​", " ", "\t\n", "​‌", "--", ""])
    def test_an_approver_with_no_letter_or_digit_approves_nothing(
        self, approver: str, tmp_path: Path
    ) -> None:
        """G: a spec marked approved by a zero-width space, or by marks with no letter or digit,
        names no one, and is not approved."""
        manifest = specs_for_id(tmp_path, "nobody-approved")
        spec = real_spec("facts", "forge-wms")
        spec["adapter_identity"]["adapter_id"] = "nobody-approved"
        write_spec(tmp_path, "facts", "nobody-approved", spec, approved_by=approver)
        assert refused(manifest, SpecSource(tmp_path)).cause == causes.FACTS_SPEC_NOT_APPROVED

    def test_an_approver_with_a_name_approves(self, tmp_path: Path) -> None:
        manifest = specs_for_id(tmp_path, "someone-approved")
        spec = real_spec("facts", "forge-wms")
        spec["adapter_identity"]["adapter_id"] = "someone-approved"
        write_spec(tmp_path, "facts", "someone-approved", spec, approved_by="​reh3376")
        assert admit_presenting(
            Admissions(SpecSource(tmp_path), releases=releases_for_tests()), manifest
        ).approval == (APPROVED)
