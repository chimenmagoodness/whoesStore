"""Curated home-page testimonial selection.

The home page shows two marquee rows:
- Top: seller testimonials about the Whosestore platform (one per seller account).
- Bottom: buyer store/product reviews rated 4.0+ (one per buyer account).

Each set is chosen at random once (de-duplicated by account) and then persisted so
the same 50 (or fewer, if not enough exist) are always displayed until refreshed.
"""

import random

from .models import HomeTestimonialSelection, Review, Testimonial

SELLER_LIMIT = 50
BUYER_LIMIT = 50


def _select_seller_ids():
    """Randomly pick up to SELLER_LIMIT public testimonials, one per seller profile."""
    seen_profiles = set()
    picked = []
    qs = (
        Testimonial.objects.filter(
            is_public=True,
            profile__store_visible=True,
            profile__user__is_active=True,
        )
        .select_related('profile')
        .order_by('?')
    )
    for testimonial in qs:
        if testimonial.profile_id in seen_profiles:
            continue
        seen_profiles.add(testimonial.profile_id)
        picked.append(testimonial.pk)
        if len(picked) >= SELLER_LIMIT:
            break
    return picked


def _select_buyer_ids():
    """Randomly pick up to BUYER_LIMIT approved 4.0+ reviews, one per buyer account."""
    seen_emails = set()
    picked = []
    qs = (
        Review.objects.filter(
            is_approved=True,
            is_reported=False,
            rating__gte=4,
        )
        .select_related('product__profile')
        .order_by('?')
    )
    for review in qs:
        key = (review.reviewer_email or '').strip().lower()
        if key in seen_emails:
            continue
        seen_emails.add(key)
        picked.append(review.pk)
        if len(picked) >= BUYER_LIMIT:
            break
    return picked


def get_home_testimonials(refresh=False):
    """Return (seller_testimonials, buyer_reviews) in the persisted order.

    Generates and saves the random selection on first use (or when refresh=True).
    """
    selection = HomeTestimonialSelection.current()
    if refresh or (not selection.seller_ids and not selection.buyer_ids):
        selection.seller_ids = _select_seller_ids()
        selection.buyer_ids = _select_buyer_ids()
        selection.save()

    sellers = list(
        Testimonial.objects.filter(pk__in=selection.seller_ids)
        .select_related('profile')
    )
    buyers = list(
        Review.objects.filter(pk__in=selection.buyer_ids)
        .select_related('product__profile')
    )
    seller_map = {t.pk: t for t in sellers}
    buyer_map = {r.pk: r for r in buyers}
    ordered_sellers = [seller_map[i] for i in selection.seller_ids if i in seller_map]
    ordered_buyers = [buyer_map[i] for i in selection.buyer_ids if i in buyer_map]

    # Attach author display names (store name, else username) and avatar URLs.
    for t in ordered_sellers:
        t.author_display_name = t.profile.store_name or t.profile.username_slug
        t.author_avatar_url = t.profile.avatar.url if t.profile.avatar else ''

    # Buyers have no profile link; match their email to an account for a
    # store name / username and avatar when one exists.
    emails = {(r.reviewer_email or '').strip().lower() for r in ordered_buyers}
    profile_by_email = {}
    if emails:
        from accounts.models import UserProfile
        for prof in (
            UserProfile.objects.filter(user__email__in=emails)
            .select_related('user')
        ):
            key = (prof.user.email or '').strip().lower()
            if key and key not in profile_by_email:
                profile_by_email[key] = prof
    for r in ordered_buyers:
        key = (r.reviewer_email or '').strip().lower()
        prof = profile_by_email.get(key)
        if prof:
            r.author_display_name = prof.store_name or prof.username_slug
            r.author_avatar_url = prof.avatar.url if prof.avatar else ''
        else:
            r.author_display_name = r.reviewer_name
            r.author_avatar_url = ''

    return ordered_sellers, ordered_buyers