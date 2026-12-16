from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.text import slugify


class DocumentationCategory(models.Model):
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140, unique=True)
    description = models.TextField(blank=True)
    icon = models.CharField(max_length=60, default='book-open')
    parent = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True, related_name='children'
    )
    display_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['display_order', 'name']
        indexes = [models.Index(fields=['slug', 'is_active'])]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)[:140]
        super().save(*args, **kwargs)


class PublishedArticleManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(
            status=DocumentationArticle.STATUS_PUBLISHED,
            published_at__lte=timezone.now(),
        )


class DocumentationArticle(models.Model):
    # Article type (classification) — separate from publication status.
    TYPE_PROBLEM = 'problem'
    TYPE_SOLUTION = 'solution'
    TYPE_GUIDE = 'guide'
    TYPE_QA = 'qa'
    TYPE_TIP = 'tip'
    TYPE_ANNOUNCEMENT = 'announcement'
    TYPE_CHOICES = [
        (TYPE_PROBLEM, 'Problem'),
        (TYPE_SOLUTION, 'Solution'),
        (TYPE_GUIDE, 'Guide'),
        (TYPE_QA, 'Question & Answer'),
        (TYPE_TIP, 'Tip'),
        (TYPE_ANNOUNCEMENT, 'Announcement'),
    ]

    # Publication / moderation status (separate from type).
    STATUS_DRAFT = 'draft'
    STATUS_SUBMITTED = 'submitted'
    STATUS_UNDER_REVIEW = 'under_review'
    STATUS_CHANGES_REQUESTED = 'changes_requested'
    STATUS_APPROVED = 'approved'
    STATUS_PUBLISHED = 'published'
    STATUS_REJECTED = 'rejected'
    STATUS_ARCHIVED = 'archived'
    # Legacy alias kept for backwards compatibility with older rows.
    STATUS_IN_REVIEW = 'in_review'
    STATUS_CHOICES = [
        (STATUS_DRAFT, 'Draft'),
        (STATUS_SUBMITTED, 'Submitted'),
        (STATUS_UNDER_REVIEW, 'Under review'),
        (STATUS_CHANGES_REQUESTED, 'Changes requested'),
        (STATUS_APPROVED, 'Approved'),
        (STATUS_PUBLISHED, 'Published'),
        (STATUS_REJECTED, 'Rejected'),
        (STATUS_ARCHIVED, 'Archived'),
        (STATUS_IN_REVIEW, 'In review (legacy)'),
    ]

    # Statuses that are visible to the public.
    PUBLIC_STATUSES = {STATUS_PUBLISHED}
    # Statuses the author may still edit.
    AUTHOR_EDITABLE_STATUSES = {STATUS_DRAFT, STATUS_CHANGES_REQUESTED, STATUS_REJECTED}

    category = models.ForeignKey(
        DocumentationCategory, on_delete=models.CASCADE, related_name='articles'
    )
    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220)
    article_type = models.CharField(
        max_length=20, choices=TYPE_CHOICES, default=TYPE_GUIDE
    )
    short_description = models.CharField(max_length=300, blank=True)
    content = models.TextField(blank=True)
    featured_image = models.ImageField(upload_to='docs/', blank=True, null=True)
    tags = models.CharField(
        max_length=300, blank=True, help_text='Comma-separated tags'
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='docs_articles',
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    is_official = models.BooleanField(
        default=False, help_text='Official Whosestore documentation'
    )
    is_verified_solution = models.BooleanField(
        default=False, help_text='Verified by a moderator as a working solution'
    )
    is_pinned = models.BooleanField(default=False)
    display_order = models.PositiveIntegerField(default=0)
    is_featured = models.BooleanField(default=False)
    view_count = models.PositiveIntegerField(default=0)
    seo_title = models.CharField(max_length=200, blank=True)
    seo_description = models.CharField(max_length=300, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_reviewed_at = models.DateTimeField(null=True, blank=True)

    objects = models.Manager()
    published = PublishedArticleManager()

    class Meta:
        ordering = ['display_order', 'title']
        unique_together = [('category', 'slug')]
        indexes = [
            models.Index(fields=['status', 'published_at']),
            models.Index(fields=['slug']),
            models.Index(fields=['article_type', 'status']),
        ]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.title)[:220]
        if self.status == self.STATUS_PUBLISHED and not self.published_at:
            self.published_at = timezone.now()
        super().save(*args, **kwargs)

    @property
    def is_public(self):
        return self.status == self.STATUS_PUBLISHED and (
            self.published_at is None or self.published_at <= timezone.now()
        )

    @property
    def type_label(self):
        return dict(self.TYPE_CHOICES).get(self.article_type, self.article_type)

    @property
    def status_label(self):
        return dict(self.STATUS_CHOICES).get(self.status, self.status)

    @property
    def helpful_count(self):
        return self.feedback.filter(helpful=True).count()

    @property
    def unhelpful_count(self):
        return self.feedback.filter(helpful=False).count()

    def tag_list(self):
        return [t.strip() for t in self.tags.split(',') if t.strip()]


class ArticleRelationship(models.Model):
    RELATION_RESOLVES = 'resolves'
    RELATION_RELATED_PROBLEM = 'related_problem'
    RELATION_RELATED_SOLUTION = 'related_solution'
    RELATION_RELATED_GUIDE = 'related_guide'
    RELATION_RELATED_QUESTION = 'related_question'
    RELATION_CHOICES = [
        (RELATION_RESOLVES, 'Resolves'),
        (RELATION_RELATED_PROBLEM, 'Related problem'),
        (RELATION_RELATED_SOLUTION, 'Related solution'),
        (RELATION_RELATED_GUIDE, 'Related guide'),
        (RELATION_RELATED_QUESTION, 'Related question'),
    ]

    source = models.ForeignKey(
        DocumentationArticle, on_delete=models.CASCADE, related_name='outgoing_relations'
    )
    related = models.ForeignKey(
        DocumentationArticle, on_delete=models.CASCADE, related_name='incoming_relations'
    )
    relation_type = models.CharField(
        max_length=30, choices=RELATION_CHOICES, default=RELATION_RELATED_SOLUTION
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='docs_relations',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['source', 'related', 'relation_type'],
                name='unique_article_relationship',
            )
        ]

    def __str__(self):
        return f"{self.source.title} {self.relation_type} {self.related.title}"


class DocumentationFeedback(models.Model):
    article = models.ForeignKey(
        DocumentationArticle, on_delete=models.CASCADE, related_name='feedback'
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='docs_feedback',
    )
    helpful = models.BooleanField()
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['article', 'helpful'])]
        constraints = [
            models.UniqueConstraint(
                fields=['article', 'user'],
                condition=models.Q(user__isnull=False),
                name='unique_feedback_per_user',
            )
        ]

    def __str__(self):
        return f"{'Helpful' if self.helpful else 'Unhelpful'} on {self.article.title}"


class ArticleReport(models.Model):
    REASON_INCORRECT = 'incorrect'
    REASON_OUTDATED = 'outdated'
    REASON_DUPLICATE = 'duplicate'
    REASON_SPAM = 'spam'
    REASON_INAPPROPRIATE = 'inappropriate'
    REASON_SECURITY = 'security'
    REASON_OTHER = 'other'
    REASON_CHOICES = [
        (REASON_INCORRECT, 'Incorrect information'),
        (REASON_OUTDATED, 'Outdated information'),
        (REASON_DUPLICATE, 'Duplicate content'),
        (REASON_SPAM, 'Spam'),
        (REASON_INAPPROPRIATE, 'Inappropriate content'),
        (REASON_SECURITY, 'Security concern'),
        (REASON_OTHER, 'Other'),
    ]
    STATUS_OPEN = 'open'
    STATUS_REVIEWED = 'reviewed'
    STATUS_DISMISSED = 'dismissed'
    STATUS_CHOICES = [
        (STATUS_OPEN, 'Open'),
        (STATUS_REVIEWED, 'Reviewed'),
        (STATUS_DISMISSED, 'Dismissed'),
    ]

    article = models.ForeignKey(
        DocumentationArticle, on_delete=models.CASCADE, related_name='reports'
    )
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='docs_reports',
    )
    reason = models.CharField(max_length=20, choices=REASON_CHOICES, default=REASON_OTHER)
    explanation = models.TextField(blank=True, max_length=1000)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_OPEN)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='docs_reports_reviewed',
    )
    review_notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['article', 'status'])]

    def __str__(self):
        return f"Report ({self.reason}) on {self.article.title}"


class ArticleModeration(models.Model):
    ACTION_SUBMITTED = 'submitted'
    ACTION_STARTED_REVIEW = 'started_review'
    ACTION_APPROVED = 'approved'
    ACTION_CHANGES_REQUESTED = 'changes_requested'
    ACTION_REJECTED = 'rejected'
    ACTION_PUBLISHED = 'published'
    ACTION_UNPUBLISHED = 'unpublished'
    ACTION_ARCHIVED = 'archived'
    ACTION_NOTE = 'note'
    ACTION_CHOICES = [
        (ACTION_SUBMITTED, 'Submitted'),
        (ACTION_STARTED_REVIEW, 'Started review'),
        (ACTION_APPROVED, 'Approved'),
        (ACTION_CHANGES_REQUESTED, 'Changes requested'),
        (ACTION_REJECTED, 'Rejected'),
        (ACTION_PUBLISHED, 'Published'),
        (ACTION_UNPUBLISHED, 'Unpublished'),
        (ACTION_ARCHIVED, 'Archived'),
        (ACTION_NOTE, 'Note'),
    ]

    article = models.ForeignKey(
        DocumentationArticle, on_delete=models.CASCADE, related_name='moderation'
    )
    moderator = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='docs_moderation',
    )
    action = models.CharField(max_length=30, choices=ACTION_CHOICES)
    private_notes = models.TextField(
        blank=True, help_text='Internal only — never shown to the author or public'
    )
    author_feedback = models.TextField(
        blank=True, help_text='Shown to the author in their dashboard/notifications'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['article', 'action'])]

    def __str__(self):
        return f"{self.action} on {self.article.title}"


class DocumentationRevision(models.Model):
    article = models.ForeignKey(
        DocumentationArticle, on_delete=models.CASCADE, related_name='revisions'
    )
    previous_content = models.TextField(blank=True)
    updated_content = models.TextField(blank=True)
    editor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='docs_revisions',
    )
    notes = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Revision of {self.article.title} at {self.created_at:%Y-%m-%d %H:%M}"