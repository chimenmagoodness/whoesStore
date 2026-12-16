import re
from datetime import timedelta

from django.db.models import Avg, Count, Q
from django.utils import timezone

from .models import Order, Product, ProductBookmark, ProductSearchEvent


def _average_rating(product):
    rating = getattr(product, 'public_average_rating')
    return float(rating) if rating is not None else None


def _review_count(product):
    return int(getattr(product, 'public_review_count'))


def _paid_order_count(product):
    return int(getattr(product, 'paid_order_count'))


def _weighted_rating(product, prior_rating):
    rating = _average_rating(product)
    if rating is None:
        return 0
    count = _review_count(product)
    return (count / (count + 3)) * rating + (3 / (count + 3)) * prior_rating


def _available_products():
    return Product.objects.filter(
        is_active=True,
        profile__store_visible=True,
        profile__user__is_active=True,
    ).filter(
        ~Q(product_type='physical')
        | Q(inventory_count__isnull=True)
        | Q(inventory_count__gt=0)
    )


def _search_terms(searches):
    terms = []
    seen = set()
    for query in searches:
        for word in re.findall(r'[\w-]{3,}', query.lower()):
            if word not in seen:
                terms.append(word[:40])
                seen.add(word)
            if len(terms) >= 12:
                return terms
    return terms


def _interest_data(request, profile):
    cutoff = timezone.now() - timedelta(days=90)
    categories = {
        'store': set(profile.products.filter(is_active=True).values_list('category', flat=True)),
        'saved': set(),
        'purchased': set(),
        'searched': set(),
    }

    if request.user.is_authenticated:
        bookmarks = ProductBookmark.objects.filter(user=request.user).select_related('product')[:50]
        categories['saved'].update(item.product.category for item in bookmarks)
        categories['purchased'].update(
            Order.objects.filter(
                buyer_email__iexact=request.user.email,
                is_paid=True,
            ).values_list('product__category', flat=True).distinct()
        )
        searches = list(
            ProductSearchEvent.objects.filter(user=request.user, created_at__gte=cutoff)
            .values_list('query', flat=True)[:30]
        )
    else:
        session_key = request.session.session_key
        searches = list(
            ProductSearchEvent.objects.filter(
                session_key=session_key or '',
                user__isnull=True,
                created_at__gte=cutoff,
            ).values_list('query', flat=True)[:30]
        ) if session_key else []

    terms = _search_terms(searches)
    if terms:
        search_query = Q()
        for term in terms:
            search_query |= Q(title__icontains=term) | Q(description__icontains=term)
        categories['searched'].update(
            _available_products().filter(search_query)
            .values_list('category', flat=True).distinct()[:8]
        )
    return categories, terms


def public_profile_discovery(request, profile, own_products):
    """Return related top-rated products and products personalized to the visitor."""
    categories, terms = _interest_data(request, profile)
    annotated_products = _available_products().exclude(profile=profile).select_related('profile').prefetch_related('images').annotate(
        public_average_rating=Avg('reviews__rating', filter=Q(reviews__is_approved=True)),
        public_review_count=Count('reviews', filter=Q(reviews__is_approved=True), distinct=True),
        paid_order_count=Count('orders', filter=Q(orders__is_paid=True), distinct=True),
    )

    store_categories = categories['store']
    rated = list(
        annotated_products.filter(
            category__in=store_categories,
            public_review_count__gt=0,
        ).order_by('-public_average_rating', '-public_review_count')[:100]
    ) if store_categories else []
    prior_ratings = []
    for product in rated:
        rating = _average_rating(product)
        if rating is not None:
            prior_ratings.append(rating)
    prior_rating = sum(prior_ratings) / len(prior_ratings) if prior_ratings else 0
    rated.sort(
        key=lambda product: (
            -_weighted_rating(product, prior_rating),
            -_review_count(product),
        )
    )
    top_rated_products = rated[:6]

    all_interest_categories = (
        categories['store']
        | categories['saved']
        | categories['purchased']
        | categories['searched']
    )
    recommendation_query = annotated_products
    if all_interest_categories:
        recommendation_query = recommendation_query.filter(category__in=all_interest_categories)
    if terms:
        term_query = Q()
        for term in terms:
            term_query |= Q(title__icontains=term) | Q(description__icontains=term)
        recommendation_query = annotated_products.filter(
            Q(category__in=all_interest_categories) | term_query
        )

    candidates = list(recommendation_query.order_by(
        '-paid_order_count', '-public_average_rating', '-public_review_count',
    )[:100])
    store_categories = categories['store']
    saved_categories = categories['saved']
    purchased_categories = categories['purchased']
    searched_categories = categories['searched']

    def recommendation_score(product):
        score = 0
        score += 2 if product.category in store_categories else 0
        score += 6 if product.category in saved_categories else 0
        score += 4 if product.category in purchased_categories else 0
        score += 5 if product.category in searched_categories else 0
        title_and_description = f'{product.title} {product.description}'.lower()
        score += sum(1 for term in terms if term in title_and_description)
        score += min(_paid_order_count(product), 20) * 0.1
        average_rating = _average_rating(product)
        if average_rating:
            score += average_rating * min(_review_count(product), 10) / 20
        return score

    top_rated_ids = {product.pk for product in top_rated_products}
    candidates.sort(key=lambda product: (-recommendation_score(product), -product.pk))
    recommended_products = [
        product for product in candidates if product.pk not in top_rated_ids
    ][:6]

    product_ids = {product.pk for product in own_products}
    product_ids.update(product.pk for product in top_rated_products)
    product_ids.update(product.pk for product in recommended_products)
    bookmarked_product_ids = set()
    if request.user.is_authenticated and product_ids:
        bookmarked_product_ids = set(
            ProductBookmark.objects.filter(
                user=request.user,
                product_id__in=product_ids,
            ).values_list('product_id', flat=True)
        )
    return {
        'top_rated_products': top_rated_products,
        'recommended_products': recommended_products,
        'bookmarked_product_ids': bookmarked_product_ids,
    }
