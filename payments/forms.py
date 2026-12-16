from django import forms

from products.models import Product

from .ad_targeting import parse_keyword_list
from .models import AdCampaign, AdvertisingPackage, AdvertisingPlacement


class AdCampaignEditForm(forms.ModelForm):
    product = forms.ModelChoiceField(queryset=Product.objects.none(), required=False)
    keyword_match_type = forms.ChoiceField(
        choices=AdCampaign.MATCH_TYPE_CHOICES,
        required=False,
    )
    negative_match_type = forms.ChoiceField(
        choices=AdCampaign.MATCH_TYPE_CHOICES,
        required=False,
    )
    scheduled_start = forms.DateTimeField(
        required=False,
        input_formats=['%Y-%m-%dT%H:%M'],
        widget=forms.DateTimeInput(
            attrs={'type': 'datetime-local'},
            format='%Y-%m-%dT%H:%M',
        ),
    )
    target_keywords = forms.CharField(
        required=False,
        label='Target keywords',
        widget=forms.Textarea(attrs={'rows': 3, 'placeholder': 'One keyword or phrase per line'}),
    )
    negative_keywords = forms.CharField(
        required=False,
        label='Negative keywords',
        widget=forms.Textarea(attrs={'rows': 3, 'placeholder': 'One negative phrase per line'}),
    )
    max_cpc = forms.DecimalField(
        required=False,
        label='CPC bid',
        min_value=0.01,
        max_digits=12,
        decimal_places=2,
        widget=forms.NumberInput(attrs={'min': '0.01', 'step': '0.01'}),
    )
    campaign_budget = forms.DecimalField(
        required=False,
        label='Campaign budget',
        min_value=0.01,
        max_digits=12,
        decimal_places=2,
        widget=forms.NumberInput(attrs={'min': '0.01', 'step': '0.01'}),
    )

    class Meta:
        model = AdCampaign
        fields = [
            'name', 'object_type', 'product', 'placement', 'package',
            'scheduled_start', 'objective', 'target_keywords',
            'negative_keywords', 'keyword_match_type', 'negative_match_type',
            'max_cpc', 'campaign_budget',
        ]
        widgets = {
            'name': forms.TextInput(attrs={'maxlength': 120}),
            'objective': forms.TextInput(attrs={'maxlength': 120}),
        }

    def __init__(self, *args, seller, minimum, minimum_cpc, **kwargs):
        super().__init__(*args, **kwargs)
        self.minimum_cpc = minimum_cpc
        self.currency = (self.instance.currency if self.instance.pk else seller.store_currency).upper()
        if self.minimum_cpc is not None:
            self.fields['max_cpc'].widget.attrs['min'] = str(self.minimum_cpc)
        currency = seller.store_currency.upper()
        self.fields['product'].queryset = seller.products.filter(is_active=True)
        self.fields['placement'].queryset = AdvertisingPlacement.objects.filter(is_active=True)
        packages = AdvertisingPackage.objects.filter(is_active=True, currency=currency)
        submitted_placement = self.data.get('placement')
        is_search_campaign = (
            self.instance.pricing_model == AdCampaign.PRICING_CPC
            or AdvertisingPlacement.objects.filter(
                pk=submitted_placement,
                slug__in=['product_search', 'store_search'],
            ).exists()
        )
        if is_search_campaign:
            self.fields['package'].queryset = packages
        else:
            self.fields['package'].queryset = packages.filter(price__gte=minimum) if minimum is not None else packages.none()
        self.seller = seller
        if self.instance.pk:
            self.initial['target_keywords'] = '\n'.join(self.instance.target_keywords)
            self.initial['negative_keywords'] = '\n'.join(self.instance.negative_keywords)

    def clean(self):
        cleaned_data = super().clean()
        object_type = cleaned_data.get('object_type')
        product = cleaned_data.get('product')
        placement = cleaned_data.get('placement')
        if object_type == AdCampaign.OBJECT_PRODUCT and product is None:
            self.add_error('product', 'Choose one of your active products.')
        elif object_type == AdCampaign.OBJECT_STORE and not self.seller.store_visible:
            self.add_error('object_type', 'Your storefront must be visible to promote it.')
        is_search_campaign = placement and placement.slug in {'product_search', 'store_search'}
        if is_search_campaign:
            try:
                target_keywords = parse_keyword_list(cleaned_data.get('target_keywords', ''))
                negative_keywords = parse_keyword_list(cleaned_data.get('negative_keywords', ''))
            except ValueError as error:
                raise forms.ValidationError(str(error))
            max_cpc = cleaned_data.get('max_cpc')
            campaign_budget = cleaned_data.get('campaign_budget')
            expected_search_object_type = (
                AdCampaign.OBJECT_STORE
                if placement.slug == 'store_search'
                else AdCampaign.OBJECT_PRODUCT
            )
            if object_type != expected_search_object_type:
                target = 'your visible storefront' if expected_search_object_type == AdCampaign.OBJECT_STORE else 'one of your products'
                self.add_error('object_type', f'Search-result campaigns must promote {target}.')
            if not self.seller.store_visible:
                self.add_error('object_type', 'Your storefront must be visible to run search-result campaigns.')
            if not target_keywords:
                self.add_error('target_keywords', 'Add at least one targeted keyword.')
            if max_cpc is None:
                self.add_error('max_cpc', 'Enter a CPC bid.')
            elif self.minimum_cpc is not None and max_cpc < self.minimum_cpc:
                self.add_error(
                    'max_cpc',
                    f'The minimum CPC bid is {self.currency} {self.minimum_cpc:,.2f}.',
                )
            if campaign_budget is None:
                self.add_error('campaign_budget', 'Enter a campaign budget.')
            if max_cpc is not None and campaign_budget is not None and campaign_budget < max_cpc:
                self.add_error('campaign_budget', 'Budget must be at least one CPC bid.')
            cleaned_data['target_keywords'] = target_keywords
            cleaned_data['negative_keywords'] = negative_keywords
            cleaned_data['keyword_match_type'] = cleaned_data.get('keyword_match_type') or 'broad'
            cleaned_data['negative_match_type'] = cleaned_data.get('negative_match_type') or 'phrase'
        else:
            cleaned_data['target_keywords'] = []
            cleaned_data['negative_keywords'] = []
            cleaned_data['keyword_match_type'] = 'broad'
            cleaned_data['negative_match_type'] = 'phrase'
            cleaned_data['max_cpc'] = 0
            cleaned_data['campaign_budget'] = 0
        return cleaned_data
