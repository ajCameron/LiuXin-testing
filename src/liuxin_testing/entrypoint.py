"""Give standalone developer scripts the same lifetime as the supervised CLI."""

import os
import signal
import sys
from pathlib import Path

from .ownership import CleanupError
from .process import run_process


def supervised_main(main, script):
    """Re-enter a script under a guard unless an ancestor already supervises it."""
    if os.environ.get("LIUXIN_TEST_SUPERVISED") == "1":
        return main()
    previous = signal.getsignal(signal.SIGTERM)

    def interrupt(number, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupt)
    try:
        result = run_process(
            [sys.executable, str(Path(script).resolve()), *sys.argv[1:]]
        )
        return result.returncode if result.returncode >= 0 else 128 - result.returncode
    except KeyboardInterrupt:
        return 130
    except CleanupError as error:
        print(f"Test cleanup/budget gate failed: {error}", file=sys.stderr)
        return 74
    finally:
        signal.signal(signal.SIGTERM, previous)
