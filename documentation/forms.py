from django import forms

from .models import (
    ArticleReport,
    DocumentationArticle,
    DocumentationCategory,
    DocumentationFeedback,
)


class DocumentationFeedbackForm(forms.Form):
    helpful = forms.BooleanField(required=False)
    comment = forms.CharField(
        required=False,
        max_length=1000,
        widget=forms.Textarea(attrs={'rows': 3, 'class': 'w-full rounded-xl border border-yellow-200 px-3 py-2 text-sm'}),
    )


class DocumentationCategoryForm(forms.ModelForm):
    class Meta:
        model = DocumentationCategory
        fields = ['name', 'slug', 'description', 'icon', 'parent', 'display_order', 'is_active']


class DocumentationArticleForm(forms.ModelForm):
    class Meta:
        model = DocumentationArticle
        fields = [
            'category', 'title', 'slug', 'article_type', 'short_description',
            'content', 'tags', 'status', 'is_official', 'is_verified_solution',
            'is_pinned', 'display_order', 'is_featured', 'seo_title', 'seo_description',
        ]
        widgets = {
            'content': forms.Textarea(attrs={'rows': 18, 'class': 'w-full rounded-xl border border-yellow-200 px-3 py-2 font-mono text-sm'}),
        }

    def clean_content(self):
        # Store raw; sanitization happens at render time in services.
        return self.cleaned_data.get('content', '')


class CommunityArticleForm(forms.ModelForm):
    """Form for authenticated users to author community articles.

    The author and publication status are set by the view, never the client.
    """

    related_problems = forms.CharField(
        required=False,
        help_text='Slugs of related problem articles, comma-separated',
        widget=forms.TextInput(attrs={'class': 'w-full rounded-xl border border-yellow-200 px-3 py-2 text-sm'}),
    )
    related_solutions = forms.CharField(
        required=False,
        help_text='Slugs of related solution articles, comma-separated',
        widget=forms.TextInput(attrs={'class': 'w-full rounded-xl border border-yellow-200 px-3 py-2 text-sm'}),
    )

    class Meta:
        model = DocumentationArticle
        fields = [
            'title', 'article_type', 'category', 'short_description',
            'content', 'featured_image', 'tags',
        ]
        widgets = {
            'title': forms.TextInput(attrs={'class': 'w-full rounded-xl border border-yellow-200 px-3 py-2 text-sm', 'maxlength': 200}),
            'short_description': forms.Textarea(attrs={'rows': 2, 'class': 'w-full rounded-xl border border-yellow-200 px-3 py-2 text-sm', 'maxlength': 300}),
            'content': forms.Textarea(attrs={'rows': 16, 'class': 'w-full rounded-xl border border-yellow-200 px-3 py-2 font-mono text-sm'}),
            'tags': forms.TextInput(attrs={'class': 'w-full rounded-xl border border-yellow-200 px-3 py-2 text-sm'}),
        }

    def clean_content(self):
        content = self.cleaned_data.get('content', '').strip()
        if len(content) < 20:
            raise forms.ValidationError('Article content is too short.')
        return content


class ArticleReportForm(forms.Form):
    reason = forms.ChoiceField(
        choices=ArticleReport.REASON_CHOICES,
        widget=forms.Select(attrs={'class': 'w-full rounded-xl border border-yellow-200 px-3 py-2 text-sm'}),
    )
    explanation = forms.CharField(
        required=False,
        max_length=1000,
        widget=forms.Textarea(attrs={'rows': 3, 'class': 'w-full rounded-xl border border-yellow-200 px-3 py-2 text-sm'}),
    )