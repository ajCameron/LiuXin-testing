"""Bounded by its caller; report only exception types, never connection secrets."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from liuxin_testing.resources import _cleanup

if __name__ == "__main__":
    try:
        _cleanup(Path(sys.argv[1]))
    except Exception as error:
        print(type(error).__name__, flush=True)
        raise SystemExit(74) from None
