from django import forms
from .image_processing import optimize_product_image
from .models import Product, ProductImage, Review, CustomInvoice, Order


class MultipleImageInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleImageField(forms.ImageField):
    widget = MultipleImageInput

    def clean(self, data, initial=None):
        if not data:
            return []
        if not isinstance(data, (list, tuple)):
            data = [data]
        clean_upload = super().clean
        return [clean_upload(upload, initial) for upload in data]


class ProductForm(forms.ModelForm):
    currency = forms.ChoiceField(choices=Product.CURRENCY_CHOICES, required=False)
    product_images = MultipleImageField(
        required=False,
        label='Product images',
        help_text='Upload up to 4 JPG, PNG, or WebP images. Images are resized and compressed to WebP.',
    )
    remove_product_images = forms.MultipleChoiceField(
        required=False,
        widget=forms.CheckboxSelectMultiple,
        label='Remove existing product images',
    )

    def __init__(self, *args, **kwargs):
        store_currency = kwargs.pop('store_currency', '')
        super().__init__(*args, **kwargs)
        if store_currency:
            allowed = {'USD', store_currency.upper()}
            if self.instance and self.instance.currency:
                allowed.add(self.instance.currency)
            self.fields['currency'].choices = [choice for choice in Product.CURRENCY_CHOICES if choice[0] in allowed]
        if self.instance and self.instance.pk:
            self.fields['remove_product_images'].choices = [
                (image.pk, image.image.name.rsplit('/', 1)[-1])
                for image in self.instance.images.all()
            ]
        self.fields['product_images'].widget.attrs.update({
            'class': 'block w-full text-sm text-gray-500 file:mr-4 file:py-2.5 file:px-4 file:rounded-xl file:border-0 file:text-xs file:font-semibold file:bg-yellow-100 file:text-yellow-800 hover:file:bg-yellow-200 cursor-pointer',
            'accept': 'image/jpeg,image/png,image/webp',
            'multiple': True,
        })
        self.fields['currency'].widget.attrs.update({
            'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
        })

    class Meta:
        model = Product
        fields = [
            'title', 'description', 'category', 'product_type', 'price', 'currency',
            'shipping_fee', 'inventory_count', 'file', 'is_active'
        ]
        widgets = {
            'title': forms.TextInput(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'placeholder': 'e.g. Minimalist Notion Planner, Handmade Ceramic Mug',
            }),
            'description': forms.Textarea(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm resize-none',
                'rows': 4,
                'placeholder': 'Describe what buyers get, key features, and specifications...',
            }),
            'product_type': forms.Select(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'id': 'id_product_type',
            }),
            'category': forms.Select(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            }),
            'price': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'placeholder': '9.99',
                'min': '0',
                'step': '0.01',
            }),
            'currency': forms.Select(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            }),
            'shipping_fee': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'placeholder': '0.00',
                'min': '0',
                'step': '0.01',
            }),
            'inventory_count': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'placeholder': '100',
                'min': '0',
            }),
            'file': forms.FileInput(attrs={
                'class': 'block w-full text-sm text-gray-500 file:mr-4 file:py-2.5 file:px-4 file:rounded-xl file:border-0 file:text-xs file:font-semibold file:bg-yellow-100 file:text-yellow-800 hover:file:bg-yellow-200 cursor-pointer',
            }),
            'is_sponsored': forms.CheckboxInput(attrs={
                'class': 'h-5 w-5 rounded border-yellow-300 text-yellow-500 focus:ring-yellow-400',
            }),
            'is_active': forms.CheckboxInput(attrs={
                'class': 'h-5 w-5 rounded border-yellow-300 text-yellow-500 focus:ring-yellow-400',
            }),
        }
    def clean_inventory_count(self):
        value = self.cleaned_data.get('inventory_count')
        if value is not None and value < 0:
            raise forms.ValidationError('Inventory cannot be negative.')
        return value

    def clean_currency(self):
        return self.cleaned_data.get('currency') or self.initial.get('currency') or 'USD'

    def clean_product_images(self):
        return [
            optimize_product_image(upload)
            for upload in self.cleaned_data.get('product_images', [])
        ]

    def clean(self):
        cleaned_data = super().clean()
        remove_ids = cleaned_data.get('remove_product_images', [])
        existing_images = self.instance.images.exclude(pk__in=remove_ids).count() if self.instance.pk else 0
        existing_cover = bool(self.instance.thumbnail) if self.instance.pk else False
        image_count = existing_images + existing_cover + len(cleaned_data.get('product_images', []))
        if image_count > 4:
            self.add_error('product_images', 'A product can have up to 4 images total. Remove an existing image before adding more.')
        if cleaned_data.get('product_type') == 'course' and not cleaned_data.get('file'):
            self.add_error('file', 'Upload the course materials buyers will receive after payment.')
        return cleaned_data

    def save_product_images(self, product):
        remove_ids = self.cleaned_data.get('remove_product_images', [])
        if remove_ids:
            product.images.filter(pk__in=remove_ids).delete()

        last_position = product.images.order_by('-position').values_list('position', flat=True).first()
        next_position = last_position + 1 if last_position is not None else 0
        for offset, image in enumerate(self.cleaned_data.get('product_images', [])):
            ProductImage.objects.create(
                product=product,
                image=image,
                position=next_position + offset,
            )


class CheckoutForm(forms.Form):
    buyer_name = forms.CharField(
        max_length=200,
        widget=forms.TextInput(attrs={
            'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            'placeholder': 'Full name',
        })
    )
    buyer_email = forms.EmailField(
        widget=forms.EmailInput(attrs={
            'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            'placeholder': 'you@example.com',
        })
    )

    # Shipping fields (populated if product is physical)
    shipping_address = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={
            'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            'placeholder': '123 Main St, Apt 4B',
        })
    )
    shipping_city = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={
            'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            'placeholder': 'City',
        })
    )
    shipping_state = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={
            'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            'placeholder': 'State / Province',
        })
    )
    shipping_zip = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={
            'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            'placeholder': 'ZIP / Postal code',
        })
    )
    shipping_country = forms.CharField(
        required=False,
        initial='US',
        widget=forms.TextInput(attrs={
            'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            'placeholder': 'Country',
        })
    )

    def __init__(self, *args, **kwargs):
        is_physical = kwargs.pop('is_physical', False)
        super().__init__(*args, **kwargs)
        if is_physical:
            self.fields['shipping_address'].required = True
            self.fields['shipping_city'].required = True
            self.fields['shipping_zip'].required = True


class ReviewForm(forms.ModelForm):
    class Meta:
        model = Review
        fields = ['rating', 'title', 'comment', 'reviewer_name', 'reviewer_email']
        widgets = {
            'rating': forms.Select(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            }, choices=[(5, '⭐⭐⭐⭐⭐ (5/5)'), (4, '⭐⭐⭐⭐ (4/5)'), (3, '⭐⭐⭐ (3/5)'), (2, '⭐⭐ (2/5)'), (1, '⭐ (1/5)')]),
            'title': forms.TextInput(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'placeholder': 'Headline (e.g. Excellent quality, super helpful!)',
            }),
            'comment': forms.Textarea(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm resize-none',
                'rows': 3,
                'placeholder': 'What did you like or dislike? How does it look or work?',
            }),
            'reviewer_name': forms.TextInput(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'placeholder': 'Your name',
            }),
            'reviewer_email': forms.EmailInput(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'placeholder': 'Your email (kept private)',
            }),
        }


class CustomInvoiceForm(forms.ModelForm):
    class Meta:
        model = CustomInvoice
        fields = [
            'invoice_number', 'issue_date', 'due_date',
            'seller_name', 'seller_email', 'seller_address', 'seller_tax_id',
            'client_name', 'client_email', 'client_address', 'client_company',
            'currency', 'tax_rate', 'discount_amount', 'payment_terms', 'notes',
            'bank_name', 'bank_account_name', 'bank_account_number', 'bank_routing_code',
            'bank_iban', 'bank_swift_code', 'payment_method', 'payment_reference',
            'payment_date', 'payment_note', 'status'
        ]
        widgets = {
            'invoice_number': forms.TextInput(attrs={
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm font-mono',
            }),
            'issue_date': forms.DateInput(attrs={
                'type': 'date',
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            }),
            'due_date': forms.DateInput(attrs={
                'type': 'date',
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            }),
            'seller_name': forms.TextInput(attrs={
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'placeholder': 'Your Business or Creator Name',
            }),
            'seller_email': forms.EmailInput(attrs={
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            }),
            'seller_address': forms.Textarea(attrs={
                'class': 'w-full px-4 py-2 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm resize-none',
                'rows': 2,
                'placeholder': 'Street, City, Postal Code, Country',
            }),
            'seller_tax_id': forms.TextInput(attrs={
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'placeholder': 'VAT / Tax ID (optional)',
            }),
            'client_name': forms.TextInput(attrs={
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'placeholder': 'Client Contact Name',
            }),
            'client_company': forms.TextInput(attrs={
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'placeholder': 'Client Company / Brand (optional)',
            }),
            'client_email': forms.EmailInput(attrs={
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'placeholder': 'client@example.com',
            }),
            'client_address': forms.Textarea(attrs={
                'class': 'w-full px-4 py-2 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm resize-none',
                'rows': 2,
                'placeholder': 'Client Billing Address',
            }),
            'currency': forms.Select(attrs={
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            }, choices=[('USD', 'USD ($)'), ('EUR', 'EUR (€)'), ('GBP', 'GBP (£)'), ('CAD', 'CAD ($)'), ('AUD', 'AUD ($)')]),
            'tax_rate': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'placeholder': '0.00',
                'step': '0.1',
            }),
            'discount_amount': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'placeholder': '0.00',
                'step': '0.01',
            }),
            'payment_terms': forms.TextInput(attrs={
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'placeholder': 'e.g. Net 15, Due upon receipt',
            }),
            'notes': forms.Textarea(attrs={
                'class': 'w-full px-4 py-2 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm resize-none',
                'rows': 2,
                'placeholder': 'Additional message for your client...',
            }),
            'bank_name': forms.TextInput(attrs={
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'autocomplete': 'off',
            }),
            'bank_account_name': forms.TextInput(attrs={
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'autocomplete': 'off',
            }),
            'bank_account_number': forms.TextInput(attrs={
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'inputmode': 'numeric', 'autocomplete': 'off',
            }),
            'bank_routing_code': forms.TextInput(attrs={
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'autocomplete': 'off',
            }),
            'bank_iban': forms.TextInput(attrs={
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'autocomplete': 'off',
            }),
            'bank_swift_code': forms.TextInput(attrs={
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm uppercase',
                'autocomplete': 'off',
            }),
            'payment_method': forms.TextInput(attrs={
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'placeholder': 'e.g. Bank transfer, card, cash',
            }),
            'payment_reference': forms.TextInput(attrs={
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm font-mono',
            }),
            'payment_date': forms.DateInput(attrs={
                'type': 'date',
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            }),
            'payment_note': forms.TextInput(attrs={
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'placeholder': 'Optional receipt note',
            }),
            'status': forms.Select(attrs={
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            }),
        }
