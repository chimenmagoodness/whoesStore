from django import forms
from django.contrib.auth.models import User
from django.contrib.auth.forms import UserCreationForm, PasswordChangeForm
from django.core.validators import URLValidator
from django.core.exceptions import ValidationError
from .models import (
    UserProfile, ANNOUNCEMENT_DURATIONS, announcement_duration_choices,
    announcement_duration_initial, announcement_expires_at,
)


class RegisterForm(UserCreationForm):
    email = forms.EmailField(required=True, widget=forms.EmailInput(attrs={
        'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white',
        'placeholder': 'you@example.com',
    }))
    username = forms.CharField(widget=forms.TextInput(attrs={
        'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white',
        'placeholder': 'yourcoolname',
    }))
    account_type = forms.ChoiceField(
        choices=UserProfile.ACCOUNT_TYPE_CHOICES,
        initial='seller',
        required=False,
        widget=forms.Select(attrs={
            'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white text-sm',
        }),
    )

    class Meta:
        model = User
        fields = ['username', 'email', 'account_type', 'password1', 'password2']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        input_class = 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white'
        for field_name in ['password1', 'password2']:
            self.fields[field_name].widget.attrs['class'] = input_class
        self.fields['password1'].widget.attrs['placeholder'] = 'Create a password'
        self.fields['password2'].widget.attrs['placeholder'] = 'Confirm your password'

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data['email']
        if commit:
            user.save()
            account_type = self.cleaned_data.get('account_type') or 'seller'
            if hasattr(user, 'profile'):
                user.profile.account_type = account_type
                if account_type == 'professional':
                    user.profile.profile_type = 'portfolio'
                    user.profile.save(update_fields=['account_type', 'profile_type'])
                else:
                    user.profile.save(update_fields=['account_type'])
        return user


class AccountSettingsForm(forms.Form):
    THEME_CHOICES = UserProfile.THEME_CHOICES
    email = forms.EmailField(widget=forms.EmailInput(attrs={
        'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 bg-white text-sm',
    }))
    theme = forms.ChoiceField(choices=THEME_CHOICES, widget=forms.Select(attrs={
        'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 bg-white text-sm',
    }))
    display_name = forms.CharField(required=False, max_length=100)
    first_name = forms.CharField(required=False, max_length=150)
    last_name = forms.CharField(required=False, max_length=150)
    username_slug = forms.SlugField(required=False, max_length=50)
    avatar = forms.ImageField(required=False)
    store_name = forms.CharField(required=False, max_length=120)
    store_description = forms.CharField(required=False, max_length=1000)
    store_policies = forms.CharField(required=False, max_length=3000, widget=forms.Textarea(attrs={'rows': 4, 'class': 'w-full rounded-xl border border-yellow-200 px-3 py-2 text-sm'}))
    store_logo = forms.ImageField(required=False)
    store_contact_email = forms.EmailField(required=False)
    store_phone = forms.CharField(required=False, max_length=40)
    store_location = forms.CharField(required=False, max_length=160)
    store_currency = forms.ChoiceField(required=False, choices=[('NGN', 'NGN'), ('GHS', 'GHS'), ('KES', 'KES'), ('ZAR', 'ZAR')])
    store_hours = forms.CharField(required=False, max_length=500)
    store_open_day = forms.ChoiceField(
        required=False,
        choices=[('', 'Select day'), *UserProfile.STORE_WEEKDAY_CHOICES],
    )
    store_close_day = forms.ChoiceField(
        required=False,
        choices=[('', 'Select day'), *UserProfile.STORE_WEEKDAY_CHOICES],
    )
    store_announcement = forms.CharField(required=False, max_length=300)
    announcement_duration = forms.ChoiceField(required=False, choices=ANNOUNCEMENT_DURATIONS)
    announcement_bg_color = forms.CharField(required=False, max_length=20, widget=forms.TextInput(attrs={'type': 'color'}))
    announcement_text_color = forms.CharField(required=False, max_length=20, widget=forms.TextInput(attrs={'type': 'color'}))
    announcement_border_color = forms.CharField(required=False, max_length=20, widget=forms.TextInput(attrs={'type': 'color'}))
    announcement_image = forms.URLField(required=False, max_length=500, widget=forms.URLInput(attrs={'placeholder': 'https://...'}))
    announcement_height = forms.CharField(required=False, max_length=20, widget=forms.TextInput(attrs={'placeholder': 'e.g. auto, 60px'}))
    store_visible = forms.BooleanField(required=False)
    portfolio_theme = forms.ChoiceField(
        choices=UserProfile.PORTFOLIO_THEME_CHOICES,
        required=False,
        widget=forms.Select(attrs={
            'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 bg-white text-sm',
        }),
    )

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        self.fields['email'].initial = user.email
        self.fields['theme'].initial = user.profile.theme
        self.fields['first_name'].initial = user.first_name
        self.fields['last_name'].initial = user.last_name
        for field in ('display_name', 'username_slug', 'store_name', 'store_description', 'store_policies', 'store_contact_email', 'store_phone', 'store_location', 'store_currency', 'store_hours', 'store_open_day', 'store_close_day', 'store_announcement', 'store_visible'):
            self.fields[field].initial = getattr(user.profile, field)
        self.fields['avatar'].initial = user.profile.avatar
        self.fields['store_logo'].initial = user.profile.store_logo
        self._announcement_expires_at = user.profile.store_announcement_expires_at
        self.fields['announcement_duration'].choices = announcement_duration_choices(self._announcement_expires_at)
        self.fields['announcement_duration'].initial = announcement_duration_initial(self._announcement_expires_at)
        self.fields['announcement_bg_color'].initial = user.profile.store_announcement_bg_color or '#fefce8'
        self.fields['announcement_text_color'].initial = user.profile.store_announcement_text_color or '#854d0e'
        self.fields['announcement_border_color'].initial = user.profile.store_announcement_border_color or '#fef3c7'
        self.fields['announcement_image'].initial = user.profile.store_announcement_image or ''
        self.fields['announcement_height'].initial = user.profile.store_announcement_height or 'auto'
        self.fields['portfolio_theme'].initial = user.profile.portfolio_theme

    def clean_username_slug(self):
        value = self.cleaned_data['username_slug'].lower()
        if UserProfile.objects.exclude(pk=self.user.profile.pk).filter(username_slug=value).exists():
            raise forms.ValidationError('That username is already in use.')
        return value

    def clean_email(self):
        value = self.cleaned_data['email'].strip()
        if User.objects.exclude(pk=self.user.pk).filter(email__iexact=value).exists():
            raise forms.ValidationError('An account already uses this email address.')
        return value

    def clean_theme(self):
        theme = self.cleaned_data['theme']
        if theme != 'honey' and not self.user.profile.has_paid_plan():
            raise forms.ValidationError('Upgrade to Creator Plus to unlock this theme.')
        return theme

    def clean(self):
        cleaned_data = super().clean()
        if bool(cleaned_data.get('store_open_day')) != bool(cleaned_data.get('store_close_day')):
            raise forms.ValidationError('Choose both the opening day and closing day, or leave both blank.')
        return cleaned_data

    def save(self):
        self.user.email = self.cleaned_data['email']
        profile = self.user.profile
        new_slug = self.cleaned_data.get('username_slug') or profile.username_slug
        self.user.first_name = self.cleaned_data.get('first_name', '')[:150]
        self.user.last_name = self.cleaned_data.get('last_name', '')[:150]
        self.user.save(update_fields=['email', 'first_name', 'last_name'])
        profile.display_name = self.cleaned_data.get('display_name') or profile.display_name
        profile.username_slug = new_slug
        if self.cleaned_data.get('avatar'):
            profile.avatar = self.cleaned_data['avatar']
        for field in ('store_name', 'store_description', 'store_policies', 'store_contact_email', 'store_phone', 'store_location', 'store_hours', 'store_open_day', 'store_close_day', 'store_announcement'):
            setattr(profile, field, self.cleaned_data.get(field, getattr(profile, field)))
        if self.cleaned_data.get('store_logo'):
            profile.store_logo = self.cleaned_data['store_logo']
        profile.store_currency = self.cleaned_data.get('store_currency') or profile.store_currency
        profile.store_visible = self.cleaned_data.get('store_visible', profile.store_visible)
        profile.theme = self.cleaned_data['theme']
        profile.portfolio_theme = self.cleaned_data.get('portfolio_theme', 'default')
        profile.accepted_payment_methods = 'paystack,stripe'
        profile.store_announcement_expires_at = announcement_expires_at(
            self.cleaned_data.get('store_announcement'),
            self.cleaned_data.get('announcement_duration'),
            self._announcement_expires_at,
        )
        profile.store_announcement_bg_color = self.cleaned_data.get('announcement_bg_color') or '#fefce8'
        profile.store_announcement_text_color = self.cleaned_data.get('announcement_text_color') or '#854d0e'
        profile.store_announcement_border_color = self.cleaned_data.get('announcement_border_color') or '#fef3c7'
        profile.store_announcement_image = self.cleaned_data.get('announcement_image') or ''
        profile.store_announcement_height = self.cleaned_data.get('announcement_height') or 'auto'
        profile.save(update_fields=['display_name', 'username_slug', 'avatar', 'store_name', 'store_description', 'store_policies', 'store_logo', 'store_contact_email', 'store_phone', 'store_location', 'store_currency', 'store_hours', 'store_open_day', 'store_close_day', 'store_announcement', 'store_announcement_bg_color', 'store_announcement_text_color', 'store_announcement_border_color', 'store_announcement_image', 'store_announcement_height', 'store_announcement_expires_at', 'store_visible', 'theme', 'accepted_payment_methods', 'portfolio_theme', 'updated_at'])
        return profile


class NotificationPreferencesForm(forms.Form):
    new_orders = forms.BooleanField(required=False, label='New orders')
    successful_payments = forms.BooleanField(required=False, label='Successful payments')
    new_subscribers = forms.BooleanField(required=False, label='New subscribers')
    customer_messages = forms.BooleanField(required=False, label='Customer messages')
    ai_escalations = forms.BooleanField(required=False, label='AI escalations')
    payout_updates = forms.BooleanField(required=False, label='Payout updates')

    def __init__(self, *args, profile, **kwargs):
        self.profile = profile
        super().__init__(*args, **kwargs)
        preferences = profile.notification_preferences or {}
        for name in self.fields:
            self.fields[name].initial = preferences.get(name, True)

    def save(self):
        self.profile.notification_preferences = {
            name: self.cleaned_data.get(name, False)
            for name in self.fields
        }
        self.profile.save(update_fields=['notification_preferences', 'updated_at'])
        return self.profile


class AccountDeletionRequestForm(forms.Form):
    password = forms.CharField(widget=forms.PasswordInput, label='Confirm your password')

    def __init__(self, *args, user, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_password(self):
        password = self.cleaned_data['password']
        if not self.user.check_password(password):
            raise forms.ValidationError('Your password is incorrect.')
        return password


class StyledPasswordChangeForm(PasswordChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = 'w-full px-4 py-3 rounded-xl border border-yellow-200 bg-white text-sm'


class ProfileEditForm(forms.ModelForm):
    subscriber_heading = forms.CharField(required=False)
    subscriber_description = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 2}))
    subscriber_form_enabled = forms.BooleanField(required=False)
    portfolio_projects = forms.CharField(
        required=False,
        label='Portfolio projects',
        help_text='Add one project per line as: Project title | https://example.com | Short description',
        widget=forms.Textarea(attrs={
            'rows': 5,
            'class': 'w-full rounded-xl border border-yellow-200 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-yellow-400',
            'placeholder': 'Case study | https://example.com/case-study | Redesigned the onboarding experience.',
        }),
    )

    services = forms.CharField(
        required=False,
        label='Services',
        help_text='Add one service per line as: Service title | Description | Price (optional)',
        widget=forms.Textarea(attrs={
            'rows': 4,
            'class': 'w-full rounded-xl border border-yellow-200 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-yellow-400',
            'placeholder': 'UI/UX Design | Complete design system and user flows | $5,000+',
        }),
    )

    education = forms.CharField(
        required=False,
        label='Education & Certifications',
        help_text='Add one entry per line as: Degree | Institution | Period (optional)',
        widget=forms.Textarea(attrs={
            'rows': 4,
            'class': 'w-full rounded-xl border border-yellow-200 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-yellow-400',
            'placeholder': 'MFA Visual Arts | Harmony Institute | 2012-2014',
        }),
    )

    portfolio_theme = forms.ChoiceField(
        choices=UserProfile.PORTFOLIO_THEME_CHOICES,
        required=False,
        label='Portfolio theme',
        help_text='Choose the design for your public portfolio page.',
        widget=forms.Select(attrs={
            'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 bg-white text-sm focus:outline-none focus:ring-2 focus:ring-yellow-400',
        }),
    )

    first_name = forms.CharField(required=False, widget=forms.TextInput(attrs={
        'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white',
        'placeholder': 'First name',
    }))
    last_name = forms.CharField(required=False, widget=forms.TextInput(attrs={
        'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white',
        'placeholder': 'Last name',
    }))

    class Meta:
        model = UserProfile
        fields = ['display_name', 'username_slug', 'profile_type', 'bio', 'skills', 'experience', 'portfolio_projects', 'services', 'education', 'portfolio_theme', 'is_hiring', 'subscriber_form_enabled', 'subscriber_heading', 'subscriber_description', 'avatar', 'cover_image', 'website', 'twitter', 'instagram']
        widgets = {
            'profile_type': forms.Select(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white',
            }),
            'portfolio_theme': forms.Select(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 bg-white text-sm focus:outline-none focus:ring-2 focus:ring-yellow-400',
            }),
            'display_name': forms.TextInput(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white',
                'placeholder': 'Your display name',
            }),
            'username_slug': forms.TextInput(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white',
                'placeholder': 'your-username',
            }),
            'bio': forms.Textarea(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white resize-none',
                'rows': 4,
                'placeholder': 'Tell visitors who you are and what you create...',
            }),
            'skills': forms.Textarea(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white resize-y',
                'rows': 3,
                'placeholder': 'e.g. Design, Python, teaching',
            }),
            'experience': forms.Textarea(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white resize-y',
                'rows': 4,
                'placeholder': 'Work history, achievements, or portfolio highlights',
            }),
            'services': forms.Textarea(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white resize-y',
                'rows': 4,
                'placeholder': 'UI/UX Design | Complete design system and user flows | $5,000+',
            }),
            'education': forms.Textarea(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white resize-y',
                'rows': 4,
                'placeholder': 'MFA Visual Arts | Harmony Institute | 2012-2014',
            }),
            'is_hiring': forms.CheckboxInput(attrs={
                'class': 'h-5 w-5 rounded border-yellow-300 text-yellow-500 focus:ring-yellow-400',
            }),
            'avatar': forms.FileInput(attrs={
                'class': 'block w-full text-sm text-gray-500 file:mr-4 file:py-2 file:px-4 file:rounded-xl file:border-0 file:text-sm file:font-semibold file:bg-yellow-100 file:text-yellow-700 hover:file:bg-yellow-200',
                'accept': 'image/*',
            }),
            'cover_image': forms.FileInput(attrs={
                'class': 'block w-full text-sm text-gray-500 file:mr-4 file:py-2 file:px-4 file:rounded-xl file:border-0 file:text-sm file:font-semibold file:bg-yellow-100 file:text-yellow-700 hover:file:bg-yellow-200',
                'accept': 'image/*',
            }),
            'website': forms.URLInput(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white',
                'placeholder': 'https://yourwebsite.com',
            }),
            'twitter': forms.TextInput(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white',
                'placeholder': 'yourhandle (without @)',
            }),
            'instagram': forms.TextInput(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-yellow-200 focus:outline-none focus:ring-2 focus:ring-yellow-400 bg-white',
                'placeholder': 'yourhandle (without @)',
            }),
            'subscriber_form_enabled': forms.CheckboxInput(attrs={'class': 'h-5 w-5 rounded border-yellow-300 text-yellow-500'}),
            'subscriber_heading': forms.TextInput(attrs={'class': 'w-full rounded-xl border border-yellow-200 px-3 py-2'}),
            'subscriber_description': forms.Textarea(attrs={'class': 'w-full rounded-xl border border-yellow-200 px-3 py-2', 'rows': 2}),
        }

    @staticmethod
    def _project_items(projects):
        items = []
        for line in projects.splitlines():
            if not line.strip():
                continue
            parts = [part.strip() for part in line.split('|', 2)]
            items.append({
                'title': parts[0] if parts else '',
                'url': parts[1] if len(parts) > 1 else '',
                'description': parts[2] if len(parts) > 2 else '',
            })
        return items

    @property
    def skill_items(self):
        if self.is_bound and 'professional_items_submitted' in self.data:
            return [value.strip() for value in self.data.getlist('skill_item') if value.strip()]
        return [
            value.strip()
            for value in self.instance.skills.replace('\n', ',').split(',')
            if value.strip()
        ]

    @property
    def experience_items(self):
        if self.is_bound and 'professional_items_submitted' in self.data:
            return [value.strip() for value in self.data.getlist('experience_item') if value.strip()]
        return [line.strip() for line in self.instance.experience.splitlines() if line.strip()]

    @property
    def project_items(self):
        if self.is_bound and 'professional_items_submitted' in self.data:
            titles = self.data.getlist('project_title')
            urls = self.data.getlist('project_url')
            descriptions = self.data.getlist('project_description')
            return [
                {
                    'title': titles[index] if index < len(titles) else '',
                    'url': urls[index] if index < len(urls) else '',
                    'description': descriptions[index] if index < len(descriptions) else '',
                }
                for index in range(max(len(titles), len(urls), len(descriptions)))
            ]
        return self._project_items(self.instance.portfolio_projects)

    @staticmethod
    def _service_items(services):
        items = []
        for line in services.splitlines():
            if not line.strip():
                continue
            parts = [part.strip() for part in line.split('|', 2)]
            items.append({
                'title': parts[0] if parts else '',
                'description': parts[1] if len(parts) > 1 else '',
                'price': parts[2] if len(parts) > 2 else '',
            })
        return items

    @property
    def service_items(self):
        if self.is_bound and 'professional_items_submitted' in self.data:
            titles = self.data.getlist('service_title')
            descriptions = self.data.getlist('service_description')
            prices = self.data.getlist('service_price')
            return [
                {
                    'title': titles[index] if index < len(titles) else '',
                    'description': descriptions[index] if index < len(descriptions) else '',
                    'price': prices[index] if index < len(prices) else '',
                }
                for index in range(max(len(titles), len(descriptions), len(prices)))
            ]
        return self._service_items(self.instance.services)

    @staticmethod
    def _education_items(education):
        items = []
        for line in education.splitlines():
            if not line.strip():
                continue
            parts = [part.strip() for part in line.split('|', 2)]
            items.append({
                'degree': parts[0] if parts else '',
                'institution': parts[1] if len(parts) > 1 else '',
                'period': parts[2] if len(parts) > 2 else '',
            })
        return items

    @property
    def education_items(self):
        if self.is_bound and 'professional_items_submitted' in self.data:
            degrees = self.data.getlist('education_degree')
            institutions = self.data.getlist('education_institution')
            periods = self.data.getlist('education_period')
            return [
                {
                    'degree': degrees[index] if index < len(degrees) else '',
                    'institution': institutions[index] if index < len(institutions) else '',
                    'period': periods[index] if index < len(periods) else '',
                }
                for index in range(max(len(degrees), len(institutions), len(periods)))
            ]
        return self._education_items(self.instance.education)

    def clean(self):
        cleaned_data = super().clean()
        skills = self.skill_items
        experience = self.experience_items
        projects = [
            item for item in self.project_items
            if item['title'].strip() or item['url'].strip() or item['description'].strip()
        ]
        services = [
            item for item in self.service_items
            if item['title'].strip() or item['description'].strip() or item['price'].strip()
        ]
        education = [
            item for item in self.education_items
            if item['degree'].strip() or item['institution'].strip() or item['period'].strip()
        ]
        validate_url = URLValidator(schemes=['http', 'https'])
        serialized_projects = []
        for index, project in enumerate(projects, start=1):
            title = project['title'].strip()
            url = project['url'].strip()
            description = project['description'].strip()
            if not title or not url:
                self.add_error(None, f'Project {index} needs both a title and a URL.')
                continue
            if any('|' in value for value in (title, url, description)):
                self.add_error(None, f'Project {index} cannot contain the | character.')
                continue
            try:
                validate_url(url)
            except ValidationError as error:
                self.add_error(None, f'Project {index} must use a valid http or https URL.')
                continue
            serialized_projects.append('|'.join((title, url, description)))
        serialized_services = []
        for index, service in enumerate(services, start=1):
            title = service['title'].strip()
            description = service['description'].strip()
            price = service['price'].strip()
            if not title:
                self.add_error(None, f'Service {index} needs a title.')
                continue
            if any('|' in value for value in (title, description, price)):
                self.add_error(None, f'Service {index} cannot contain the | character.')
                continue
            serialized_services.append('|'.join((title, description, price)))
        serialized_education = []
        for index, edu in enumerate(education, start=1):
            degree = edu['degree'].strip()
            institution = edu['institution'].strip()
            period = edu['period'].strip()
            if not degree:
                self.add_error(None, f'Education entry {index} needs a degree.')
                continue
            if any('|' in value for value in (degree, institution, period)):
                self.add_error(None, f'Education entry {index} cannot contain the | character.')
                continue
            serialized_education.append('|'.join((degree, institution, period)))
        cleaned_data['skills'] = '\n'.join(skills)
        cleaned_data['experience'] = '\n'.join(experience)
        cleaned_data['portfolio_projects'] = '\n'.join(serialized_projects)
        cleaned_data['services'] = '\n'.join(serialized_services)
        cleaned_data['education'] = '\n'.join(serialized_education)
        return cleaned_data

    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        if self.user and self.user.profile.account_type == 'professional':
            self.fields['profile_type'].choices = [('portfolio', 'Professional Portfolio')]
            self.fields['profile_type'].initial = 'portfolio'
            self.fields['profile_type'].disabled = True
        if self.user:
            self.fields['first_name'].initial = self.user.first_name
            self.fields['last_name'].initial = self.user.last_name
            self.fields['portfolio_theme'].initial = self.user.profile.portfolio_theme

    def save(self, commit=True):
        profile = super().save(commit=False)
        if self.user:
            self.user.first_name = self.cleaned_data.get('first_name', '')
            self.user.last_name = self.cleaned_data.get('last_name', '')
            self.user.save()
        if commit:
            profile.save()
        return profile
