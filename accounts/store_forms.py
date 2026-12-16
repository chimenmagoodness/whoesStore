from django.contrib import admin
from django.contrib.auth.models import User
from django.db import models
from django import forms
from .models import (
    UserProfile, ANNOUNCEMENT_DURATIONS, announcement_duration_choices,
    announcement_duration_initial, announcement_expires_at,
)


class AccountSettingsForm(forms.Form):
    email = forms.EmailField()
    display_name = forms.CharField(max_length=100)
    username_slug = forms.SlugField(max_length=50)
    store_name = forms.CharField(max_length=120, required=False)
    store_description = forms.CharField(max_length=1000, required=False)
    store_contact_email = forms.EmailField(required=False)
    store_phone = forms.CharField(max_length=40, required=False)
    store_location = forms.CharField(max_length=160, required=False)
    store_currency = forms.ChoiceField(choices=[('NGN', 'NGN'), ('GHS', 'GHS'), ('KES', 'KES'), ('ZAR', 'ZAR')])
    store_hours = forms.CharField(max_length=500, required=False)
    store_announcement = forms.CharField(max_length=300, required=False)
    announcement_duration = forms.ChoiceField(required=False, choices=ANNOUNCEMENT_DURATIONS)
    store_visible = forms.BooleanField(required=False)

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        profile = user.profile
        for field, value in {'email': user.email, 'display_name': profile.display_name, 'username_slug': profile.username_slug,
                             'store_name': profile.store_name, 'store_description': profile.store_description,
                             'store_contact_email': profile.store_contact_email, 'store_phone': profile.store_phone,
                             'store_location': profile.store_location, 'store_currency': profile.store_currency,
                              'store_hours': profile.store_hours, 'store_announcement': profile.store_announcement,
                              'store_visible': profile.store_visible}.items():
            self.fields[field].initial = value
        self._announcement_expires_at = profile.store_announcement_expires_at
        self.fields['announcement_duration'].choices = announcement_duration_choices(self._announcement_expires_at)
        self.fields['announcement_duration'].initial = announcement_duration_initial(self._announcement_expires_at)

    def clean_username_slug(self):
        value = self.cleaned_data['username_slug']
        if UserProfile.objects.exclude(pk=self.user.profile.pk).filter(username_slug=value).exists():
            raise forms.ValidationError('That username is already in use.')
        return value

    def save(self):
        user = self.user
        user.email = self.cleaned_data['email']
        user.first_name = self.cleaned_data['display_name'][:150]
        user.save(update_fields=['email', 'first_name'])
        profile = user.profile
        for field in ('display_name', 'username_slug', 'store_name', 'store_description', 'store_contact_email', 'store_phone', 'store_location', 'store_currency', 'store_hours', 'store_announcement', 'store_visible'):
            setattr(profile, field, self.cleaned_data[field])
        profile.store_announcement_expires_at = announcement_expires_at(
            self.cleaned_data.get('store_announcement'),
            self.cleaned_data.get('announcement_duration'),
            self._announcement_expires_at,
        )
        profile.save()
        return profile
