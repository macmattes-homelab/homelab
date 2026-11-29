from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if SRC.exists():
    src_str = str(SRC)
    if src_str not in sys.path:
        sys.path.insert(0, src_str)

os.environ.setdefault("HOMELAB_AUTH_DATABASE_PATH", tempfile.mktemp(suffix=".db"))
