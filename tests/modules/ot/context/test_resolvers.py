"""Tests for forge-ot's context: the batch and mode resolvers, and the pipeline.

Where a value belongs is declared (FB-375): the machine and the area by the tag, the site by
the module's configuration. Nothing is read from the shape of a tag path.
"""

import pytest

from forge_ot.context.resolvers import (
    BatchContextResolver,
    EnrichmentContext,
    EnrichmentPipeline,
    OperatingModeResolver,
)
from forge_ot.tag_engine.models import MemoryTag

# ---------------------------------------------------------------------------
# BatchContextResolver
# ---------------------------------------------------------------------------


class TestBatchContextResolver:
    def test_no_active_batch(self):
        resolver = BatchContextResolver()
        ctx = resolver.resolve("Distillery01")
        assert ctx.batch_id is None

    def test_set_and_resolve(self):
        resolver = BatchContextResolver()
        resolver.set_active_batch(
            "Distillery", batch_id="B2026-0408-001", lot_id="L-001", recipe_id="R-BOURBON-01"
        )
        ctx = resolver.resolve("Distillery")
        assert ctx.batch_id == "B2026-0408-001"
        assert ctx.lot_id == "L-001"
        assert ctx.recipe_id == "R-BOURBON-01"

    def test_clear_active_batch(self):
        resolver = BatchContextResolver()
        resolver.set_active_batch("Distillery", batch_id="B001")
        resolver.clear_active_batch("Distillery")
        ctx = resolver.resolve("Distillery")
        assert ctx.batch_id is None

    def test_active_areas(self):
        resolver = BatchContextResolver()
        resolver.set_active_batch("Distillery", batch_id="B001")
        resolver.set_active_batch("Granary", batch_id="B002")
        assert sorted(resolver.active_areas) == ["Distillery", "Granary"]

    def test_resolve_none_area(self):
        resolver = BatchContextResolver()
        ctx = resolver.resolve(None)
        assert ctx.batch_id is None


# ---------------------------------------------------------------------------
# OperatingModeResolver
# ---------------------------------------------------------------------------


class TestOperatingModeResolver:
    def test_no_mode_set(self):
        resolver = OperatingModeResolver()
        assert resolver.resolve("Distillery") is None

    def test_set_and_resolve(self):
        resolver = OperatingModeResolver()
        resolver.set_mode("Distillery", "production", source="plc")
        assert resolver.resolve("Distillery") == "PRODUCTION"

    def test_mode_detail(self):
        resolver = OperatingModeResolver()
        resolver.set_mode("Distillery", "CIP", source="mes")
        detail = resolver.get_mode_detail("Distillery")
        assert detail["mode"] == "CIP"
        assert detail["source"] == "mes"

    def test_resolve_none_area(self):
        resolver = OperatingModeResolver()
        assert resolver.resolve(None) is None


# ---------------------------------------------------------------------------
# EnrichmentPipeline
# ---------------------------------------------------------------------------


def declared(
    path: str = "SMP/sample01/Packaging/Filler01/StateCurrent",
    *,
    equipment_id: str = "Filler01",
    area: str = "Packaging",
) -> MemoryTag:
    return MemoryTag(path=path, equipment_id=equipment_id, area=area)


class TestEnrichmentPipeline:
    def test_the_place_is_what_is_declared(self):
        """The machine and the area are the tag's; the site is the configuration's."""
        ctx = EnrichmentPipeline(site="sample01").enrich(declared())
        assert isinstance(ctx, EnrichmentContext)
        assert (ctx.site, ctx.area, ctx.equipment_id) == ("sample01", "Packaging", "Filler01")

    @pytest.mark.parametrize(
        "path",
        [
            "StateCurrent",
            "Filler01/StateCurrent",
            "SMP/sample01/Packaging/Filler01/StateCurrent",
            "SMP/sample01/Packaging/Filler01/Status/StateCurrent",
            "Other/Elsewhere/Warehouse/Crane07/Admin/Deep/StateCurrent",
            "",
        ],
    )
    def test_nothing_is_read_from_the_shape_of_the_path(self, path):
        """A tag one level deeper, or named after another machine, belongs where it says."""
        ctx = EnrichmentPipeline(site="sample01").enrich(declared(path))
        assert (ctx.site, ctx.area, ctx.equipment_id) == ("sample01", "Packaging", "Filler01")

    def test_a_pipeline_given_no_site_states_none(self):
        """Before a configuration declares the site, a record names none: it is not guessed."""
        pipeline = EnrichmentPipeline()
        assert pipeline.site is None
        ctx = pipeline.enrich(declared())
        assert ctx.site is None and ctx.equipment_id == "Filler01" and ctx.area == "Packaging"

    def test_a_tag_built_in_code_with_no_place_states_none(self):
        """Such a tag cannot come from a site's files (the load refuses it); built in code it
        states nothing, and nothing is made up for it."""
        ctx = EnrichmentPipeline(site="sample01").enrich(MemoryTag(path="a/b/c/d/e"))
        assert ctx.equipment_id is None and ctx.area is None

    def test_at_site_keeps_what_production_set(self):
        batches, modes = BatchContextResolver(), OperatingModeResolver()
        batches.set_active_batch("Packaging", batch_id="B001")
        modes.set_mode("Packaging", "PRODUCTION", source="plc")
        pipeline = EnrichmentPipeline(batch_resolver=batches, mode_resolver=modes).at_site(
            "sample01"
        )
        ctx = pipeline.enrich(declared())
        assert (ctx.site, ctx.batch_id, ctx.operating_mode) == ("sample01", "B001", "PRODUCTION")

    def test_the_batch_and_the_mode_are_those_of_the_declared_area(self):
        batches, modes = BatchContextResolver(), OperatingModeResolver()
        batches.set_active_batch("Packaging", batch_id="B001", lot_id="L-001", recipe_id="R-01")
        modes.set_mode("Packaging", "PRODUCTION", source="plc")
        pipeline = EnrichmentPipeline(site="sample01", batch_resolver=batches, mode_resolver=modes)

        ctx = pipeline.enrich(declared())
        assert (ctx.batch_id, ctx.lot_id, ctx.recipe_id) == ("B001", "L-001", "R-01")
        assert ctx.operating_mode == "PRODUCTION"

        elsewhere = pipeline.enrich(declared(equipment_id="Crane07", area="Warehouse"))
        assert elsewhere.batch_id is None and elsewhere.operating_mode is None

    def test_the_batch_and_the_mode_are_resolved_live(self):
        """What production changes is read at every call, never kept from an earlier one."""
        batches, modes = BatchContextResolver(), OperatingModeResolver()
        pipeline = EnrichmentPipeline(site="sample01", batch_resolver=batches, mode_resolver=modes)
        first = pipeline.enrich(declared())
        assert first.batch_id is None and first.operating_mode is None

        batches.set_active_batch("Packaging", batch_id="B001")
        modes.set_mode("Packaging", "CIP")
        second = pipeline.enrich(declared())
        assert second.batch_id == "B001" and second.operating_mode == "CIP"
