from django import template

register = template.Library()

KIND_ALIASES = {
    "top": "top100", "top_100": "top100", "top100": "top100", "top_seller": "top100",
    "top_rated": "top_rated", "toprated": "top_rated", "rated": "top_rated",
    "trending": "trending",
    "rising": "rising", "rising_star": "rising",
    "best_seller": "best_seller", "bestseller": "best_seller", "sales": "best_seller",
    "most_loved": "most_loved", "loved": "most_loved", "sentiment": "most_loved",
    "customer_choice": "customer_choice", "choice": "customer_choice",
}

TITLES = {
    "top100": "Top 100", "top_rated": "Top Rated", "trending": "Trending",
    "rising": "Rising Star", "best_seller": "Best Seller",
    "most_loved": "Most Loved", "customer_choice": "Customer Choice",
}

# Used only when `kind`/`type` isn't recognised: guess from the label text.
LABEL_HINTS = [
    ("top 100", "top100"), ("top100", "top100"),
    ("top rated", "top_rated"), ("rated", "top_rated"),
    ("trending", "trending"),
    ("rising", "rising"),
    ("best seller", "best_seller"), ("bestseller", "best_seller"),
    ("most loved", "most_loved"),
    ("customer choice", "customer_choice"),
]

PRIORITY = ["top100", "top_rated", "best_seller", "trending", "most_loved", "customer_choice", "rising"]

CONTINENTS = {"africa", "west africa", "east africa", "north africa", "southern africa",
              "central africa", "europe", "asia", "north america", "south america", "oceania"}
COUNTRIES = {"nigeria", "ghana", "kenya", "south africa", "egypt", "tanzania", "uganda",
             "rwanda", "ethiopia", "senegal", "cameroon", "morocco"}
GLOBAL_WORDS = {"global", "worldwide", "world"}

MEDALS = {1: "gold", 2: "silver", 3: "bronze"}


# ───────────────────────── helpers ─────────────────────────
def _get(badge, key, default=""):
    val = badge.get(key, default) if isinstance(badge, dict) else getattr(badge, key, default)
    return default if val is None else val


def _norm(value):
    return str(value).strip().lower().replace("-", "_").replace(" ", "_")


def _kind_for(badge):
    for key in ("kind", "type", "badge_type"):
        raw = _norm(_get(badge, key))
        if raw in KIND_ALIASES:
            return KIND_ALIASES[raw]
    label = str(_get(badge, "label")).lower()
    for hint, kind in LABEL_HINTS:
        if hint in label:
            return kind
    return ""


def _rank_int(badge):
    for key in ("rank", "position"):
        try:
            n = int(_get(badge, key) or 0)
            if n > 0:
                return n
        except (TypeError, ValueError):
            pass
    return 0


def _scope_for(badge, kind):
    scope = str(_get(badge, "scope")).strip()
    if scope.lower() == "category":
        scope_key = str(_get(badge, "scope_key")).strip()
        if scope_key:
            try:
                from products.models import Product
                labels = dict(Product.CATEGORY_CHOICES)
            except Exception:
                labels = {}
            return labels.get(scope_key, scope_key.replace("_", " ").title())
    if scope:
        return scope
    title = TITLES[kind]
    label = str(_get(badge, "label")).strip()
    if label.lower().startswith(title.lower()):
        rest = label[len(title):].strip(" -–—·:|")
        if rest.lower().startswith("in "):
            rest = rest[3:].strip()
        return rest
    return ""


def _level_for(badge, scope):
    """global | continent | country | category | '' for a badge's scope."""
    if str(_get(badge, "scope")).strip().lower() == "category":
        return "category"
    hint = _norm(_get(badge, "scope_level"))
    if hint in ("global", "continent", "country", "category"):
        return hint
    s = str(scope).strip().lower()
    if s in GLOBAL_WORDS:
        return "global"
    if s in CONTINENTS:
        return "continent"
    if s in COUNTRIES:
        return "country"
    return "category" if s else ""


def _symbol_for(badge, kind):
    """Emblem id in the sprite. Top 100 gets a different emblem per scope level."""
    if kind != "top100":
        return kind
    level = _level_for(badge, _scope_for(badge, kind))
    return f"top100_{level}" if level else "top100"


def _detail_for(badge, kind):
    explicit = str(_get(badge, "detail")).strip()
    if explicit:
        return explicit
    rank = _rank_int(badge)
    scope = _scope_for(badge, kind)
    return " · ".join(p for p in (f"#{rank}" if rank else "", scope) if p)


# ───────────────────────── filters ─────────────────────────
@register.filter
def badge_meta(badge):
    kind = _kind_for(badge)
    if not kind:
        return {}
    return {
        "kind": kind,
        "symbol": _symbol_for(badge, kind),
        "title": TITLES[kind],
        "detail": _detail_for(badge, kind),
        "scope": str(_get(badge, "scope")),
        "period": str(_get(badge, "period")),
        "level": str(_get(badge, "scope_level")),   # "country" | "continent" | "global"
    }


@register.filter
def badge_icons(badges, limit=4):
    """Compact, visually distinct badge emblems, capped with an overflow count."""
    try:
        limit = max(0, int(limit))
    except (TypeError, ValueError):
        limit = 4
    entries = []
    for b in badges or []:
        kind = _kind_for(b)
        if not kind:
            continue
        scope = _scope_for(b, kind)
        rank = _rank_int(b)
        entries.append({
            "key": f"{kind}|{str(_get(b, 'scope')).strip()}|{str(_get(b, 'scope_key')).strip()}",
            "kind": kind,
            "symbol": _symbol_for(b, kind),
            "title": TITLES[kind],
            "scope": scope,
            "rank": rank,
            "medal": MEDALS.get(rank, ""),
            "hot": bool(rank) and rank <= 3,
            "tip": " · ".join(p for p in (TITLES[kind], f"#{rank}" if rank else "", scope) if p),
        })
    entries.sort(key=lambda e: (PRIORITY.index(e["kind"]), e["rank"] or 10**6))
    visible = entries[:limit]
    remaining = len(entries) - len(visible)
    if remaining:
        visible.append({
            "overflow": remaining,
            "tip": f"{remaining} more badge{'s' if remaining != 1 else ''}",
        })
    return visible


@register.filter
def badge_ranks(badges):
    """All published Top 100 ranks, ordered by position then scope."""
    ranks = []
    for b in badges or []:
        if _kind_for(b) != "top100":
            continue
        rank = _rank_int(b)
        if rank <= 0:
            continue
        scope = _scope_for(b, "top100")
        if not scope:
            continue
        if str(_get(b, "scope")).strip().lower() != "category":
            scope = scope.title()
        ranks.append({
            "rank": rank,
            "caption": scope,
            "hot": rank <= 3,
            "tip": f"#{rank} in Top 100 in {scope}",
        })
    return sorted(ranks, key=lambda item: (item["rank"], item["caption"].lower()))


@register.filter
def badge_rank_summary(badges):
    """Compact card summary of the first three ranks and their scopes."""
    ranks = badge_ranks(badges)
    visible_ranks = ranks[:3]
    scopes = list(dict.fromkeys(r["caption"] for r in ranks))
    visible_scopes = scopes[:3]
    return {
        "ranks": visible_ranks,
        "remaining_ranks": max(0, len(ranks) - len(visible_ranks)),
        "scopes": visible_scopes,
        "remaining_scopes": max(0, len(scopes) - len(visible_scopes)),
        "tip": "; ".join(r["tip"] for r in ranks),
    }