"""Development fault injection for routing, applied inside the process making routing calls.

Operations writes the mode to the dev_controls table; every process refreshes it on its
heartbeat loop. Only honoured when DEV_CONTROLS=true.
"""
from __future__ import annotations

import threading

VALID_MODES = ("none", "fail", "slow")


class FaultControl:
    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self._mode = "none"
        self._lock = threading.Lock()

    def routing_mode(self) -> str:
        with self._lock:
            return self._mode if self.enabled else "none"

    def set_routing_mode(self, mode: str) -> None:
        if mode not in VALID_MODES:
            raise ValueError(mode)
        with self._lock:
            self._mode = mode


process_faults = FaultControl()
