from django.contrib import admin

from .models import (
    RankingActivity, RankingBadge, RankingCalculationLog, RankingConfiguration,
    RankingSnapshot, StoreBookmark,
)


@admin.register(RankingConfiguration)
class RankingConfigurationAdmin(admin.ModelAdmin):
    list_display = ('name', 'ranking_type', 'version', 'is_active', 'updated_at')
    list_filter = ('ranking_type', 'is_active')


@admin.register(RankingSnapshot)
class RankingSnapshotAdmin(admin.ModelAdmin):
    list_display = ('entity_type', 'scope', 'scope_key', 'period', 'position', 'entity_id', 'score', 'is_published')
    list_filter = ('entity_type', 'scope', 'period', 'is_published')


@admin.register(RankingBadge)
class RankingBadgeAdmin(admin.ModelAdmin):
    list_display = ('entity_type', 'entity_id', 'badge_type', 'scope', 'is_current', 'awarded_at')
    list_filter = ('entity_type', 'badge_type', 'is_current')


@admin.register(RankingCalculationLog)
class RankingCalculationLogAdmin(admin.ModelAdmin):
    list_display = ('calculation_type', 'status', 'entities_processed', 'started_at', 'completed_at')
    list_filter = ('status',)


admin.site.register(RankingActivity)
admin.site.register(StoreBookmark)