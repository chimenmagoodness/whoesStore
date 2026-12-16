from django.conf import settings
from django.db import models
from django.utils import timezone


class RankingConfiguration(models.Model):
    """Admin-configurable scoring weights and thresholds per ranking type.

    Weights are a JSON map of signal -> fraction (0..1) and must total ~1.0.
    """

    RANKING_PRODUCT = 'product'
    RANKING_STORE = 'store'
    RANKING_TYPE_CHOICES = [
        (RANKING_PRODUCT, 'Product'),
        (RANKING_STORE, 'Store'),
    ]

    name = models.CharField(max_length=120)
    ranking_type = models.CharField(max_length=10, choices=RANKING_TYPE_CHOICES, unique=True)
    weights = models.JSONField(default=dict)
    min_reviews = models.PositiveIntegerField(default=5)
    min_rating = models.FloatField(default=4.5)
    min_activity = models.PositiveIntegerField(default=0)
    recent_days = models.PositiveIntegerField(default=30)
    rising_age_days = models.PositiveIntegerField(default=90)
    trending_ratio = models.FloatField(default=1.5)
    version = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='ranking_configs',
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Ranking configuration'
        verbose_name_plural = 'Ranking configurations'

    def __str__(self):
        return f'{self.get_ranking_type_display()} (v{self.version})'

    @classmethod
    def defaults_for(cls, ranking_type):
        if ranking_type == cls.RANKING_STORE:
            weights = {
                'rating': 0.25, 'orders': 0.25, 'saves': 0.15,
                'search': 0.15, 'visits': 0.10, 'recent': 0.10,
            }
        else:
            weights = {
                'rating': 0.25, 'purchases': 0.25, 'saves': 0.15,
                'search': 0.15, 'views': 0.10, 'recent': 0.10,
            }
        return {'name': f'{ranking_type} ranking', 'weights': weights}

    @classmethod
    def for_type(cls, ranking_type):
        obj, _ = cls.objects.get_or_create(
            ranking_type=ranking_type,
            defaults=cls.defaults_for(ranking_type),
        )
        return obj


class RankingActivity(models.Model):
    """Qualified, de-duplicated activity used for ranking signals.

    Purchases are derived from Order/OrderItem (not stored here). Saves use
    ProductBookmark / StoreBookmark. This table stores qualified views, store
    visits and store search interest, one row per visitor per day.
    """

    KIND_PRODUCT_VIEW = 'product_view'
    KIND_STORE_VISIT = 'store_visit'
    KIND_STORE_SEARCH = 'store_search'
    KIND_CHOICES = [
        (KIND_PRODUCT_VIEW, 'Product view'),
        (KIND_STORE_VISIT, 'Store visit'),
        (KIND_STORE_SEARCH, 'Store search'),
    ]

    kind = models.CharField(max_length=16, choices=KIND_CHOICES)
    product = models.ForeignKey(
        'products.Product', null=True, blank=True,
        on_delete=models.CASCADE, related_name='ranking_activities',
    )
    store = models.ForeignKey(
        'accounts.UserProfile', null=True, blank=True,
        on_delete=models.CASCADE, related_name='ranking_activities',
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='ranking_activities',
    )
    session_key = models.CharField(max_length=40, blank=True)
    day = models.DateField(db_index=True, default=timezone.localdate)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['kind', 'product', 'day']),
            models.Index(fields=['kind', 'store', 'day']),
        ]

    def __str__(self):
        return f'{self.kind} {self.day}'


class StoreBookmark(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='store_bookmarks',
    )
    store = models.ForeignKey(
        'accounts.UserProfile', on_delete=models.CASCADE,
        related_name='bookmarks',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['user', 'store'], name='unique_user_store_bookmark'),
        ]

    def __str__(self):
        return f'{self.user_id} -> {self.store_id}'


class RankingSnapshot(models.Model):
    """A published (or in-progress) leaderboard snapshot."""

    ENTITY_PRODUCT = 'product'
    ENTITY_STORE = 'store'
    ENTITY_CHOICES = [(ENTITY_PRODUCT, 'Product'), (ENTITY_STORE, 'Store')]

    SCOPE_GLOBAL = 'global'
    SCOPE_NIGERIA = 'nigeria'
    SCOPE_AFRICA = 'africa'
    SCOPE_CATEGORY = 'category'
    SCOPE_CHOICES = [
        (SCOPE_GLOBAL, 'Global'), (SCOPE_NIGERIA, 'Nigeria'),
        (SCOPE_AFRICA, 'Africa'), (SCOPE_CATEGORY, 'Category'),
    ]

    PERIOD_TRENDING = 'trending'
    PERIOD_30 = '30d'
    PERIOD_90 = '90d'
    PERIOD_ALL = 'all'
    PERIOD_CHOICES = [
        (PERIOD_TRENDING, 'Trending Now'), (PERIOD_30, 'Last 30 Days'),
        (PERIOD_90, 'Last 90 Days'), (PERIOD_ALL, 'All-Time'),
    ]

    entity_type = models.CharField(max_length=10, choices=ENTITY_CHOICES)
    scope = models.CharField(max_length=10, choices=SCOPE_CHOICES)
    scope_key = models.CharField(max_length=64, blank=True)
    period = models.CharField(max_length=10, choices=PERIOD_CHOICES, default=PERIOD_ALL)
    entity_id = models.BigIntegerField()
    position = models.PositiveIntegerField()
    score = models.FloatField(default=0)
    config_version = models.PositiveIntegerField(default=1)
    is_published = models.BooleanField(default=False)
    calculated_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['position']
        indexes = [
            models.Index(fields=['entity_type', 'scope', 'scope_key', 'period', 'is_published', 'position']),
        ]

    def __str__(self):
        return f'{self.entity_type}:{self.scope}:{self.scope_key}:{self.period} #{self.position}'


class RankingBadge(models.Model):
    """Current + historical achievement badges for entities."""

    BADGE_TOP100 = 'top100'
    BADGE_TOP_RATED = 'top_rated'
    BADGE_TRENDING = 'trending'
    BADGE_RISING = 'rising'
    BADGE_CHOICES = [
        (BADGE_TOP100, 'Top 100'), (BADGE_TOP_RATED, 'Top Rated'),
        (BADGE_TRENDING, 'Trending'), (BADGE_RISING, 'Rising Star'),
    ]

    entity_type = models.CharField(max_length=10, choices=RankingSnapshot.ENTITY_CHOICES)
    entity_id = models.BigIntegerField()
    badge_type = models.CharField(max_length=12, choices=BADGE_CHOICES)
    scope = models.CharField(max_length=10, blank=True)
    scope_key = models.CharField(max_length=64, blank=True)
    is_current = models.BooleanField(default=True)
    awarded_at = models.DateTimeField(default=timezone.now)
    last_confirmed_at = models.DateTimeField(default=timezone.now)
    snapshot = models.ForeignKey(
        RankingSnapshot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='badges',
    )

    class Meta:
        ordering = ['-awarded_at']
        indexes = [
            models.Index(fields=['entity_type', 'entity_id', 'badge_type', 'is_current']),
        ]

    def __str__(self):
        return f'{self.entity_type}:{self.entity_id}:{self.badge_type}:{self.scope}'


class RankingCalculationLog(models.Model):
    calculation_type = models.CharField(max_length=40)
    config_version = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=12, default='running')
    entities_processed = models.PositiveIntegerField(default=0)
    errors = models.TextField(blank=True)
    started_at = models.DateTimeField(default=timezone.now)
    completed_at = models.DateTimeField(null=True, blank=True)
    initiated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='ranking_calcs',
    )

    class Meta:
        ordering = ['-started_at']

    def __str__(self):
        return f'{self.calculation_type}:{self.status}'