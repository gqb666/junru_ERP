"""Workspace policy for the unified default agent.

Feature-gated on purpose: a branch deploy does not change existing members'
permissions until an administrator enables it in workspace options.
"""
from __future__ import annotations


def settings(user):
    from . import permissions
    value = permissions.workspace(user).options.get("agent_policy", {})
    return value if isinstance(value, dict) else {}


def full_access(user):
    """Default agent may use every registered tool and all workspace data."""
    return settings(user).get("full_access") is True
