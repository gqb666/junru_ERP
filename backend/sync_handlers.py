"""Registered execution routes for tools executed by a chat Turn.

The generic Turn still owns authorization, attachment checks and result
wrapping. Provider-specific dispatch lives in named routes registered here, so
adding a shop/web/knowledge handler does not require editing Turn's method as
one growing if/elif chain.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class Route:
    name: str
    matches: Callable
    run: Callable


ROUTES: list[Route] = []


def register(name: str, matches: Callable, run: Callable) -> None:
    ROUTES.append(Route(name, matches, run))


def execute(turn, s, u, tool: str, args: dict):
    if getattr(turn, "full_access", False) and tool in ("search_skills", "load_skill"):
        from . import worktools
        return worktools.run(s, u, tool, args, unified=True)
    for route in ROUTES:
        if route.matches(turn, tool, args):
            return route.run(turn, s, u, tool, args)
    from . import gateway
    return gateway.handle(s, None, u, tool, args)


def _knowledge(turn, tool, args):
    from . import knowledge
    return bool(turn.knowledge and turn.knowledge.public and tool in knowledge.GUIDES)


def _knowledge_run(turn, s, u, tool, args):
    from . import knowledge
    return knowledge.guide(turn, tool, args)


def _detail_matcher(turn, tool, args):
    from . import shop_agent
    return (turn.shop or turn.full_access) and tool == shop_agent.DETAIL


def _detail_run(turn, s, u, tool, args):
    from . import shop_agent
    return shop_agent.inquiry(args)


def _lookup_matcher(turn, tool, args):
    from . import shop_ads
    return (turn.shop or turn.full_access) and tool in shop_ads.LOOKUPS and "solution_id" in args


def _lookup_run(turn, s, u, tool, args):
    from . import shop_ads
    return shop_ads.lookup(tool, args, turn.plans)


def _ad_matches(turn, tool, args):
    from agent import merchant
    return (turn.shop or turn.full_access) and tool in merchant.AD_TOOLS


def _ad_run(turn, s, u, tool, args):
    from . import ai_access as acl
    from .core import need
    need(acl.permitted(u, tool), "广告查询权限已变化", 403, "FORBIDDEN")
    return turn.plans.run(tool.removeprefix("shop_1688_"), args)


def _legacy_guide_matches(turn, tool, args):
    from . import shop_agent
    return turn.shop and not turn.full_access and tool in shop_agent.GUIDES


def _legacy_guide_run(turn, s, u, tool, args):
    from . import shop_agent
    return shop_agent.guide_call(u, tool, args, s)


def _web_matches(turn, tool, args):
    from . import web_tools
    return tool in web_tools.TOOLS


def _web_run(turn, s, u, tool, args):
    from . import web_tools
    return web_tools.run(tool, args)


def _legacy_sheet_matches(turn, tool, args):
    from . import shop_agent
    return turn.shop and not turn.full_access and tool in shop_agent.SHEETS


def _legacy_sheet_run(turn, s, u, tool, args):
    from . import shop_agent
    return shop_agent.output(u, tool, args, turn.evidence)


register("knowledge-guide", _knowledge, _knowledge_run)
register("shop-inquiry-detail", _detail_matcher, _detail_run)
register("shop-ad-lookup-with-solution", _lookup_matcher, _lookup_run)
register("shop-ad-report", _ad_matches, _ad_run)
register("legacy-shop-guide", _legacy_guide_matches, _legacy_guide_run)
register("web-tool", _web_matches, _web_run)
register("legacy-shop-sheet", _legacy_sheet_matches, _legacy_sheet_run)
