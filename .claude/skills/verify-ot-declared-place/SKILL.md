---
name: verify-ot-declared-place
description: "Check a change to where a forge-ot record says it belongs (its machine and its area are what its tag declares and its site is what the module's configuration declares, never read from the shape of the tag path; a tag that declares no machine or no area, or puts a machine in a second area, is never loaded, and is refused with its cause on the module's status and health) against every case in a bound. Use when a change touches forge-modules/forge-ot/src/python/forge_ot/context/resolvers.py (EnrichmentPipeline, enrich, at_site, EnrichmentContext), context/record_builder.py (the context a record is given), tag_engine/persistence.py (load_tags_from_directory, place_refusal, TagRefusal, TagLoad), the area and equipment_id fields of BaseTag in tag_engine/models.py, OTControlConfig.site in control/config.py, how the adapter takes the site and the refused definitions (adapter.py: configure, tags_refused, TAG_REFUSED, health, start), how the host loads tags and shows refusals (host.py: start, status), forge-ot's context fields in its manifest or its FACTS spec, the sample site's tag files, or stage 7 of deploy/sample-site/line_check.py; or for 'where does a record's machine come from', 'can a tag with no machine be loaded', 'is context read from the tag path', 'verify the declared place'."
---

# Verify the place a forge-ot record declares

## The promise and the harm

**Promise (M-1):** a record's machine, area and site are what its tag and its module declare, and nothing of them is read from the tag's path. A tag that declares no machine or no area, or that puts a machine in a second area, is never loaded: it is refused with its cause, shown on the module's status and counted on its health.

**Harm if it breaks:** every figure is grouped by machine. A machine read from the position of a segment in a tag path is right only while every path has one shape; a tag one level deeper names an instrument, and a figure then leaves its values out or gives them to another machine, in silence. Before FB-375 the sample machine's records named the right machine by the luck of its path and the wrong site (the enterprise).

## Does your change touch it

Run the check when a change touches any of these.

| File | What the check covers in it |
|---|---|
| `forge-modules/forge-ot/src/python/forge_ot/context/resolvers.py` | `EnrichmentPipeline.enrich` (the machine and area from the tag, the site from the pipeline), `at_site` |
| `forge-modules/forge-ot/src/python/forge_ot/context/record_builder.py` | the context `build_ot_record` gives a record from the enrichment |
| `forge-modules/forge-ot/src/python/forge_ot/tag_engine/persistence.py` | `load_tags_from_directory` (each definition loaded or refused, none skipped), `place_refusal`, `TagRefusal`, `TagLoad` |
| `forge-modules/forge-ot/src/python/forge_ot/tag_engine/models.py` | `BaseTag.area`, `BaseTag.equipment_id` |
| `forge-modules/forge-ot/src/python/forge_ot/control/config.py` | `OTControlConfig.site`: required, with no default |
| `forge-modules/forge-ot/src/python/forge_ot/adapter.py` | `configure` (the site taken from the control configuration), `tags_refused`, `TAG_REFUSED`, `_tags_message`, what `start`, `health` and `_on_clock_state` do with refused definitions; the manifest's `context_fields` |
| `forge-modules/forge-ot/src/python/forge_ot/host.py` | `start` (the load and its refusals), `status` (`tags_refused`) |
| `forge-modules/forge-ot/fxts/facts/forge-ot.facts.json`, `forge_ot/manifest.json` | the required context (`area`, `equipment_id`, `site`) and its mapping |
| `deploy/sample-site/ot/`, `deploy/sample-site/line_check.py` | the sample site's tags and configuration; stage 7's `declared` and its comparison of every record with them |

**Sync commit:** `d67f73d6` (2026-12-07, FB-375, PR 237: the rule and its check are new). See what changed since:

```bash
git log --oneline <sync>..HEAD -- forge-modules/forge-ot/src/python/forge_ot/context/ forge-modules/forge-ot/src/python/forge_ot/tag_engine/persistence.py forge-modules/forge-ot/src/python/forge_ot/tag_engine/models.py forge-modules/forge-ot/src/python/forge_ot/control/config.py forge-modules/forge-ot/src/python/forge_ot/adapter.py forge-modules/forge-ot/src/python/forge_ot/host.py deploy/sample-site/
```

If that prints commits you did not check, the verification needs a look before you trust a pass. Move the sync commit forward only after you have confirmed that the check still describes the code at the new commit.

## Run it

```bash
uv run pytest tests/modules/ot/context/test_declared_place_exhaustive.py tests/modules/ot/tag_engine/test_tag_load.py tests/modules/ot/context/test_resolvers.py tests/sample_site/test_line_step_7.py -q
```

Under a minute; most of it is the real-wire cases. It needs nothing beyond the locked dependencies. The expected result at the sync commit is `55 passed`.

## What it does

It is not a model. `test_declared_place_exhaustive.py` writes each case as a site's tag file, loads it with the real loader into the real registry, and puts each tag that is loaded through the real enrichment and the real record builder.

- **The bound:** 756 cases. A machine as a tag may spell it (left out, empty, blank, padded, two real names); an area likewise; seven shapes of path, among them paths whose segments name another machine, another area and another site; and what an earlier tag said of the same machine (nothing, the same area, another area).
- **Compared for every case:** the tag is loaded exactly when its machine and its area are clean and no earlier tag put the machine elsewhere; every definition is either loaded or refused with a cause; and a record built for a loaded tag carries exactly the machine and area the tag declares and the site the pipeline was given, for two sites.
- **Able to fail:** a pipeline that reads the place from the position of a segment in the path, as the code did, is caught by the same check. A tag with no machine that is loaded, and a machine read from the path, were each also made in the real files and the run failed.
- **By example** (`test_tag_load.py`): every kind of definition and file that is refused, with its cause; what the adapter's health says of refused definitions from its start, that they are not counted as failed records, and that a clock which recovers does not hide them.
- **The line** (`test_line_step_7.py`): on the real wire every record of the sample machine names `Filler01`, `Packaging` and `sample01`; a tag that declares no machine is refused and the module says so; a module that reads the path is caught.

## Reading a failure

- **`what`, a tuple `(machine, area, path, earlier)`**, in the assertion message: for that case the tag was loaded when it must not be, or refused when it must be loaded, or its record names another place than it declares. `earlier` is the area an earlier tag of the same file put the machine in.
- A failure in `test_tag_load.py` names the definition and the cause that was expected.
- A failure in `test_line_step_7.py` names what stage 7 found, in the line check's own words.

A failure on the current code is a finding: report it with the case, write it to `BACKLOG.md`, and do not narrow the cases until it passes.

## What it does not cover

- **A tag built in code.** `TagRegistry.register` trusts its caller: the conformance kit and the tests build tags with no machine, and such a tag's records state none. Definitions from outside enter through `load_tags_from_directory` only; a second door (a route that creates a tag) must take the same rule.
- **A key a tag definition does not know** is dropped in silence (FB-466), so a misspelt `equipment_id` shows as "it declares no machine", and a misspelt optional field does not show at all.
- **The Ignition bridge.** Its records state no machine and no area: its mapping declares none (FB-468).
- **What the hub does with a record that lacks a required field:** it stores and counts it (FB-465).
- **The batch and the operating mode**, which change with production and are resolved by area as before.

## When the code changes on purpose

- A second door for tag definitions: put it through `place_refusal` and add it to the exhaustive check beside the load.
- A new field that says where a value belongs (a line, a cell): it is declared, never derived; add it to the cases and to the comparison.
- Then move the sync commit, with the run's result.
