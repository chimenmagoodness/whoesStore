from django import forms
from products.models import Product
from .models import ChatMessage


class StartConversationForm(forms.Form):
    buyer_name = forms.CharField(
        max_length=150,
        widget=forms.TextInput(attrs={
            'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            'placeholder': 'Your full name',
        })
    )
    buyer_email = forms.EmailField(
        widget=forms.EmailInput(attrs={
            'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            'placeholder': 'you@example.com',
        })
    )
    subject = forms.CharField(
        max_length=200,
        required=False,
        widget=forms.TextInput(attrs={
            'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            'placeholder': 'Subject (e.g. Question about my order, Product inquiry)',
        })
    )
    initial_message = forms.CharField(
        max_length=4000,
        widget=forms.Textarea(attrs={
            'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm resize-none',
            'rows': 4,
            'placeholder': 'Ask your question or leave a note for the seller...',
        })
    )
    buyer_city = forms.CharField(
        max_length=100,
        required=False,
        widget=forms.TextInput(attrs={
            'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            'placeholder': 'City',
        })
    )
    buyer_state = forms.CharField(
        max_length=100,
        required=False,
        widget=forms.TextInput(attrs={
            'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            'placeholder': 'State / Province',
        })
    )
    buyer_country = forms.CharField(
        max_length=100,
        required=False,
        initial='US',
        widget=forms.TextInput(attrs={
            'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
            'placeholder': 'Country',
        })
    )


class MessageForm(forms.ModelForm):
    product_reference = forms.ModelChoiceField(
        queryset=Product.objects.none(),
        required=False,
        empty_label='No product reference',
        widget=forms.Select(attrs={
            'class': 'w-full rounded-xl border border-yellow-200 bg-white px-3 py-2 text-xs',
        }),
    )

    def __init__(self, *args, seller=None, **kwargs):
        super().__init__(*args, **kwargs)
        if seller is not None:
            self.fields['product_reference'].queryset = Product.objects.filter(
                profile=seller,
                profile__store_visible=True,
                is_active=True,
            ).order_by('title')

    class Meta:
        model = ChatMessage
        fields = ['content', 'product_reference']
        widgets = {
            'content': forms.Textarea(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm resize-none',
                'rows': 2,
                'placeholder': 'Type your message...',
                'maxlength': 4000,
            })
        }
