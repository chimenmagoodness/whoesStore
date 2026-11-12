from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import login, logout, authenticate
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.contrib import messages
from django.contrib.auth.models import User
from .forms import RegisterForm, ProfileEditForm
from .models import UserProfile
from links.models import Link
from products.models import Product, Order


def home_view(request):
    """Landing page."""
    if request.user.is_authenticated:
        return redirect('dashboard')
    return render(request, 'home.html')


def register_view(request):
    """User registration."""
    if request.user.is_authenticated:
        return redirect('dashboard')

    if request.method == 'POST':
        form = RegisterForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            messages.success(request, f"Welcome to Linkhive, @{user.profile.username_slug}! Set up your profile to get started.")
            return redirect('dashboard')
        else:
            messages.error(request, 'Please fix the errors below.')
    else:
        form = RegisterForm()

    return render(request, 'accounts/register.html', {'form': form})


def login_view(request):
    """User login."""
    if request.user.is_authenticated:
        return redirect('dashboard')

    if request.method == 'POST':
        form = AuthenticationForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            next_url = request.GET.get('next', 'dashboard')
            messages.success(request, f"Welcome back, @{user.profile.username_slug}!")
            return redirect(next_url)
        else:
            messages.error(request, 'Invalid username or password.')
    else:
        form = AuthenticationForm()

    return render(request, 'accounts/login.html', {'form': form})


def logout_view(request):
    """User logout."""
    logout(request)
    messages.info(request, 'You have been logged out.')
    return redirect('home')


@login_required
def dashboard_view(request):
    """Creator dashboard — overview."""
    profile = request.user.profile
    links = profile.get_active_links()
    products = profile.get_active_products()
    recent_orders = Order.objects.filter(
        product__profile=profile, is_paid=True
    ).select_related('product').order_by('-created_at')[:5]

    context = {
        'profile': profile,
        'link_count': links.count(),
        'product_count': products.count(),
        'total_clicks': profile.total_clicks(),
        'total_earnings': profile.total_earnings(),
        'recent_orders': recent_orders,
    }
    return render(request, 'accounts/dashboard.html', context)


@login_required
def edit_profile_view(request):
    """Edit creator profile."""
    profile = request.user.profile

    if request.method == 'POST':
        form = ProfileEditForm(request.POST, request.FILES, instance=profile, user=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, 'Profile updated successfully!')
            return redirect('dashboard')
        else:
            messages.error(request, 'Please fix the errors below.')
    else:
        form = ProfileEditForm(instance=profile, user=request.user)

    return render(request, 'accounts/edit_profile.html', {'form': form, 'profile': profile})


def public_profile_view(request, username_slug):
    """Public-facing link-in-bio page for a creator."""
    profile = get_object_or_404(UserProfile, username_slug=username_slug)
    links = profile.get_active_links()
    products = profile.get_active_products()

    context = {
        'profile': profile,
        'links': links,
        'products': products,
    }
    return render(request, 'public/profile.html', context)
