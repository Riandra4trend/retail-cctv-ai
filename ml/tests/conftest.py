import sys
from pathlib import Path

ML_ROOT = Path(__file__).resolve().parents[1]
for p in (ML_ROOT, ML_ROOT / "detector", ML_ROOT / "role_classifier", ML_ROOT / "benchmark"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
