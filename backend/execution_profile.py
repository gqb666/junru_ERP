"""Execution profile for the unified agent runtime.

Production defaults to one generic shared-VM execution path. The legacy native
office adapters remain available for an explicit compatibility profile while
the migration is tested.
"""
from __future__ import annotations

import os


def vm_only() -> bool:
    value = os.environ.get("JUNRU_VM_ONLY_EXECUTION", "1").strip().lower()
    return value not in {"0", "false", "off", "legacy"}
