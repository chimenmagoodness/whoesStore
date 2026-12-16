"""Badge eligibility and presentation.

Badges are derived from published snapshots (Top 100) and objective thresholds
(Top Rated, Trending, Rising Stars). Current badges are recalculated whenever a
snapshot is published; historical rows are retained with is_current=False.
"""

from django.db.models import Q

from .models import RankingBadge, RankingSnapshot

BADGE_LABELS = {
    RankingBadge.BADGE_TOP100: 'Top 100',
    RankingBadge.BADGE_TOP_RATED: 'Top Rated',
    RankingBadge.BADGE_TRENDING: 'Trending',
    RankingBadge.BADGE_RISING: 'Rising Star',
}


def current_badges_for(entity_type, entity_ids):
    """Return {entity_id: [badge dict, ...]} for currently-earned badges."""
    ids = list(entity_ids)
    if not ids:
        return {}
    rows = list(RankingBadge.objects.filter(
        entity_type=entity_type, entity_id__in=ids, is_current=True,
    ))
    scope_pairs = {(row.scope, row.scope_key) for row in rows}
    rank_filter = Q()
    for scope, scope_key in scope_pairs:
        rank_filter |= Q(scope=scope, scope_key=scope_key)
    ranks = {}
    if scope_pairs:
        ranks = {
            (snapshot.entity_id, snapshot.scope, snapshot.scope_key): snapshot.position
            for snapshot in RankingSnapshot.objects.filter(
                rank_filter,
                entity_type=entity_type,
                entity_id__in=ids,
                period=RankingSnapshot.PERIOD_ALL,
                is_published=True,
            )
        }

    out = {}
    for row in rows:
        out.setdefault(row.entity_id, []).append({
            'type': row.badge_type,
            'label': BADGE_LABELS.get(row.badge_type, row.badge_type),
            'scope': row.scope,
            'scope_key': row.scope_key,
            'rank': ranks.get((row.entity_id, row.scope, row.scope_key)),
        })
    return out


def attach_badges(entity_type, rows, id_attr='pk'):
    """Attach a `badges` list to each object in rows (bulk)."""
    ids = [getattr(obj, id_attr) for obj in rows]
    mapping = current_badges_for(entity_type, ids)
    for obj in rows:
        obj.badges = mapping.get(getattr(obj, id_attr), [])
    return rows