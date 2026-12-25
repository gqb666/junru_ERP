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
    try:
        value = settings(user)
    except Exception:
        # Detached test doubles and service accounts without a live workspace
        # never receive the opt-in privilege.
        return False
    if value.get("full_access") is not True:
        return False
    roles = value.get("roles")
    return not roles or user.role in roles


def configuration(user):
    """Administrator view of the raw policy, independent of the caller's role."""
    from .core import ROLES
    value = settings(user)
    roles = value.get("roles")
    return {"full_access": value.get("full_access") is True,
            "roles": list(roles) if isinstance(roles, list) and roles else list(ROLES)}
