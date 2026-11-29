# Forge: repository-level targets. The Go module has its own Makefile under forge-core/src/go/.
#
# Tutorial package (FB-103), built by tutorial-forge (scripts/tutorial-forge/,
# agent reference scripts/tutorial-forge/FSD.md). Config: tutorial.config.json
# (deck docs/tutorial.md, output build/tutorial-static/, gitignored).
#
# One-time setup on a fresh checkout: cd scripts/tutorial-forge && npm ci
# (Node 22+; downloads Chromium for the Mermaid render, ~150 MB). The
# framework's own tests: cd scripts/tutorial-forge && npm test.

.PHONY: sync-tutorial-embed verify-tutorial-embed check-tutorial-build serve-tutorial tutorial-zip prepush push

# The checks before a push, run on the commit itself (FB-359; scripts/prepush.py). It refuses
# a tree that is not committed, a remote that holds what this branch lacks, and an open pull
# request; then it runs what CI runs, the tutorial's checks and the secrets scan, and records
# the commit.
prepush:
	@uv run python scripts/prepush.py check

# Push the commit the checks passed on. It reads the refusals again at this moment, and it
# never pushes to an approved pull request. The owner's exception for a pull request that is
# not approved and failing: FORGE_PUSH_TO_OPEN_PR=<number> make push.
push:
	@uv run python scripts/prepush.py push

# Render the deck: every Mermaid block to SVG, acronyms expanded on first use, the
# TOC sidebar, one self-contained static site under build/tutorial-static/.
sync-tutorial-embed:
	@test -d scripts/tutorial-forge/node_modules \
		|| (echo "tutorial-forge deps not installed; run: cd scripts/tutorial-forge && npm ci" && exit 1)
	@node scripts/tutorial-forge/cli.mjs build --config tutorial.config.json

# Drift gate (FSD §11.1): the build's SOURCE_SHA256.txt matches the current sources.
verify-tutorial-embed:
	@python3 scripts/verify_tutorial_embed.py \
		|| (echo ""; echo "DRIFT: run 'make sync-tutorial-embed'."; exit 1)
	@echo "  OK: no drift"

# The FSD's verification contracts (§8, §15.6) plus the fragment-link check.
check-tutorial-build:
	@python3 scripts/check_tutorial_build.py

# Browser check: open http://localhost:8000/ at a viewport of 980px or wider.
serve-tutorial:
	@cd build/tutorial-static && python3 -m http.server 8000

# A self-contained archive that works by unzipping and opening index.html.
tutorial-zip: sync-tutorial-embed
	@rm -f forge-tutorial.zip
	@(cd build && zip -qr ../forge-tutorial.zip tutorial-static)
	@du -h forge-tutorial.zip
