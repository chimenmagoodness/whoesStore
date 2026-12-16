from django import forms
from .models import UserProfile


class CustomDomainForm(forms.Form):
    domain = forms.CharField(max_length=253)


class SubscriberSettingsForm(forms.ModelForm):
    class Meta:
        model = UserProfile
        fields = ['subscriber_form_enabled', 'subscriber_heading', 'subscriber_description']
