"""The sample site's own files are not a package: they are loaded by path (FB-372)."""

from __future__ import annotations

import sys
from pathlib import Path

SITE = Path(__file__).resolve().parents[2] / "deploy" / "sample-site"
if str(SITE) not in sys.path:
    sys.path.insert(0, str(SITE))
