from django import forms
from .models import Product, Review, CustomInvoice, Order


class ProductForm(forms.ModelForm):
    class Meta:
        model = Product
        fields = [
            'title', 'description', 'product_type', 'price',
            'shipping_fee', 'inventory_count', 'file', 'thumbnail', 'is_active'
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
            'price': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
                'placeholder': '9.99',
                'min': '0',
                'step': '0.01',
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
            'thumbnail': forms.FileInput(attrs={
                'class': 'block w-full text-sm text-gray-500 file:mr-4 file:py-2.5 file:px-4 file:rounded-xl file:border-0 file:text-xs file:font-semibold file:bg-yellow-100 file:text-yellow-800 hover:file:bg-yellow-200 cursor-pointer',
                'accept': 'image/*',
            }),
            'is_active': forms.CheckboxInput(attrs={
                'class': 'h-5 w-5 rounded border-yellow-300 text-yellow-500 focus:ring-yellow-400',
            }),
        }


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
            'currency', 'tax_rate', 'discount_amount', 'payment_terms', 'notes', 'status'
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
                'placeholder': 'Bank details, thank you note, payment link...',
            }),
            'status': forms.Select(attrs={
                'class': 'w-full px-4 py-2.5 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            }),
        }
