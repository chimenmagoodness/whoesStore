from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import JsonResponse
from .models import Link
from .forms import LinkForm


@login_required
def manage_links_view(request):
    """List and manage all links for the logged-in creator."""
    profile = request.user.profile
    links = profile.links.all().order_by('order', 'created_at')
    form = LinkForm()

    context = {
        'links': links,
        'form': form,
        'profile': profile,
    }
    return render(request, 'links/manage_links.html', context)


@login_required
def add_link_view(request):
    """Add a new link."""
    if request.method == 'POST':
        form = LinkForm(request.POST)
        if form.is_valid():
            link = form.save(commit=False)
            link.profile = request.user.profile
            link.save()
            messages.success(request, f'Link "{link.title}" added successfully!')
        else:
            messages.error(request, 'Could not add link. Please check the form.')
    return redirect('manage_links')


@login_required
def edit_link_view(request, pk):
    """Edit an existing link."""
    link = get_object_or_404(Link, pk=pk, profile=request.user.profile)

    if request.method == 'POST':
        form = LinkForm(request.POST, instance=link)
        if form.is_valid():
            form.save()
            messages.success(request, f'Link "{link.title}" updated!')
            return redirect('manage_links')
        else:
            messages.error(request, 'Could not update link.')
    else:
        form = LinkForm(instance=link)

    links = request.user.profile.links.all().order_by('order', 'created_at')
    return render(request, 'links/manage_links.html', {
        'links': links,
        'form': form,
        'edit_link': link,
        'profile': request.user.profile,
    })


@login_required
def delete_link_view(request, pk):
    """Delete a link."""
    link = get_object_or_404(Link, pk=pk, profile=request.user.profile)
    if request.method == 'POST':
        title = link.title
        link.delete()
        messages.success(request, f'Link "{title}" deleted.')
    return redirect('manage_links')


@login_required
def toggle_link_view(request, pk):
    """Toggle link active/inactive via AJAX or POST."""
    link = get_object_or_404(Link, pk=pk, profile=request.user.profile)
    link.is_active = not link.is_active
    link.save()
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'is_active': link.is_active})
    messages.success(request, f'Link {"activated" if link.is_active else "deactivated"}.')
    return redirect('manage_links')


def track_link_click_view(request, pk):
    """Track a link click and redirect to its URL."""
    link = get_object_or_404(Link, pk=pk, is_active=True)
    link.click_count += 1
    link.save(update_fields=['click_count'])
    return redirect(link.url)
