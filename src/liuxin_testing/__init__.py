"""Development-only test lifetimes; no application imports."""

from .entrypoint import supervised_main
from .ownership import CleanupError, Run, inventory, recover
from .process import owned_process, run_process, stop_process

__version__ = "0.1.0"
__all__ = [
    "Run",
    "supervised_main",
    "CleanupError",
    "recover",
    "inventory",
    "run_process",
    "owned_process",
    "stop_process",
]
