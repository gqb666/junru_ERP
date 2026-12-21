"""Keep historical source keys intact. Only a physical store can have an authorization."""
PRIMARY = "1688君如"
JOINT = "1688君如联营"
PROGRAMS = {JOINT: PRIMARY}
JOINT_TOOLS = {"联营", "联营广告", "1688联营", "1688联营广告", "君如联营", JOINT}

def retired(value):
    text="".join(str(value or "").split())
    return text in JOINT_TOOLS or text.startswith(JOINT) or text.startswith("君如联营")

def parent(source):
    return PROGRAMS.get(source, source)

def matches(source, requested):
    return not requested or source == requested or parent(source) == requested

def variants(store):
    return [store] + [k for k, v in PROGRAMS.items() if v == store]

def label(source):
    return "1688君如（不含联营）" if source == PRIMARY else source

def canonical_ad(row):
    # Previously the same ad could be entered either by campaign name or by tool.
    if row.get("kind") != "ad" or parent(row["store"]) != PRIMARY:
        return row
    if "".join(str(row.get("tool", "")).split()) in JOINT_TOOLS:
        return {**row, "store": JOINT, "tool": "联营"}
    return row
