from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import FileResponse, Http404
from django.conf import settings
import os
from .models import Product, Order
from .forms import ProductForm, CheckoutForm


@login_required
def manage_products_view(request):
    """List all products for the logged-in creator."""
    profile = request.user.profile
    products = profile.products.all().order_by('-created_at')
    form = ProductForm()

    context = {
        'products': products,
        'form': form,
        'profile': profile,
    }
    return render(request, 'products/manage_products.html', context)


@login_required
def add_product_view(request):
    """Add a new digital product."""
    if request.method == 'POST':
        form = ProductForm(request.POST, request.FILES)
        if form.is_valid():
            product = form.save(commit=False)
            product.profile = request.user.profile
            product.save()
            messages.success(request, f'Product "{product.title}" created successfully!')
        else:
            messages.error(request, 'Could not create product. Please check the form.')
            # Re-render manage page with errors
            profile = request.user.profile
            products = profile.products.all().order_by('-created_at')
            return render(request, 'products/manage_products.html', {
                'products': products,
                'form': form,
                'profile': profile,
                'show_add_modal': True,
            })
    return redirect('manage_products')


@login_required
def edit_product_view(request, pk):
    """Edit an existing product."""
    product = get_object_or_404(Product, pk=pk, profile=request.user.profile)

    if request.method == 'POST':
        form = ProductForm(request.POST, request.FILES, instance=product)
        if form.is_valid():
            form.save()
            messages.success(request, f'Product "{product.title}" updated!')
            return redirect('manage_products')
        else:
            messages.error(request, 'Could not update product.')
    else:
        form = ProductForm(instance=product)

    profile = request.user.profile
    products = profile.products.all().order_by('-created_at')
    return render(request, 'products/manage_products.html', {
        'products': products,
        'form': form,
        'edit_product': product,
        'profile': profile,
    })


@login_required
def delete_product_view(request, pk):
    """Delete a product."""
    product = get_object_or_404(Product, pk=pk, profile=request.user.profile)
    if request.method == 'POST':
        title = product.title
        # Delete the actual files
        if product.file and os.path.isfile(product.file.path):
            os.remove(product.file.path)
        if product.thumbnail and os.path.isfile(product.thumbnail.path):
            os.remove(product.thumbnail.path)
        product.delete()
        messages.success(request, f'Product "{title}" deleted.')
    return redirect('manage_products')


def product_detail_view(request, pk):
    """Public product detail / purchase page."""
    product = get_object_or_404(Product, pk=pk, is_active=True)
    form = CheckoutForm()
    context = {
        'product': product,
        'form': form,
    }
    return render(request, 'products/product_detail.html', context)


def download_view(request, token):
    """Secure file download via unique order token."""
    order = get_object_or_404(Order, download_token=token, is_paid=True)
    product = order.product

    if not product.file or not os.path.isfile(product.file.path):
        raise Http404("File not found.")

    # Increment download counters
    order.download_count += 1
    order.save(update_fields=['download_count'])
    product.download_count += 1
    product.save(update_fields=['download_count'])

    response = FileResponse(
        open(product.file.path, 'rb'),
        as_attachment=True,
        filename=os.path.basename(product.file.name),
    )
    return response


def purchase_success_view(request):
    """Order confirmed page."""
    return render(request, 'products/purchase_success.html')
