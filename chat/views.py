from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import JsonResponse, HttpResponseBadRequest
from django.views.decorators.http import require_POST
from accounts.models import UserProfile
from products.models import Product, Order
from .models import Conversation, ChatMessage
from .forms import StartConversationForm, MessageForm
from .ai_assistant import generate_ai_reply


def start_conversation_view(request):
    """Start a new chat between buyer and seller."""
    seller_slug = request.GET.get('seller') or request.POST.get('seller')
    product_id = request.GET.get('product') or request.POST.get('product')
    order_token = request.GET.get('order') or request.POST.get('order')

    seller = None
    product = None
    order = None

    if seller_slug:
        seller = get_object_or_404(UserProfile, username_slug=seller_slug)
    if product_id:
        product = get_object_or_404(Product, pk=product_id)
        if not seller:
            seller = product.profile
    if order_token:
        order = get_object_or_404(Order, download_token=order_token)
        if not product:
            product = order.product
        if not seller:
            seller = product.profile

    if not seller:
        messages.error(request, "Seller not found.")
        return redirect('home')

    if request.method == 'POST':
        form = StartConversationForm(request.POST)
        if form.is_valid():
            buyer_name = form.cleaned_data['buyer_name']
            buyer_email = form.cleaned_data['buyer_email']
            subject = form.cleaned_data['subject'] or (f"Inquiry about {product.title}" if product else "Customer Question")
            initial_msg = form.cleaned_data['initial_message']

            conversation = Conversation.objects.create(
                seller=seller,
                buyer_name=buyer_name,
                buyer_email=buyer_email,
                product=product,
                order=order,
                subject=subject,
                ai_enabled=True,
            )

            # Record customer's initial message
            ChatMessage.objects.create(
                conversation=conversation,
                sender_type='buyer',
                sender_name=buyer_name,
                content=initial_msg,
            )

            # Auto generate AI welcoming/helpful reply
            ai_text = generate_ai_reply(conversation, initial_msg)
            ChatMessage.objects.create(
                conversation=conversation,
                sender_type='ai',
                sender_name=f"{seller.display_name}'s AI Assistant",
                content=ai_text,
            )

            return redirect('buyer_chat', token=conversation.buyer_token)
    else:
        initial_data = {}
        if order:
            initial_data['buyer_name'] = order.buyer_name
            initial_data['buyer_email'] = order.buyer_email
            initial_data['subject'] = f"Question regarding Order #{order.pk} ({order.product.title})"
        elif product:
            initial_data['subject'] = f"Inquiry about {product.title}"

        form = StartConversationForm(initial=initial_data)

    context = {
        'form': form,
        'seller': seller,
        'product': product,
        'order': order,
    }
    return render(request, 'chat/start_conversation.html', context)


def buyer_chat_view(request, token):
    """Public chat portal for the buyer using unique access token."""
    conversation = get_object_or_404(Conversation, buyer_token=token)
    chat_messages = conversation.messages.all().order_by('created_at')
    form = MessageForm()

    context = {
        'conversation': conversation,
        'chat_messages': chat_messages,
        'form': form,
        'seller': conversation.seller,
        'product': conversation.product,
        'order': conversation.order,
        'is_buyer': True,
    }
    return render(request, 'chat/chat_room.html', context)


@require_POST
def buyer_send_message_view(request, token):
    """Buyer sends a new message in the chat."""
    conversation = get_object_or_404(Conversation, buyer_token=token)
    content = request.POST.get('content', '').strip()

    if not content:
        return redirect('buyer_chat', token=token)

    ChatMessage.objects.create(
        conversation=conversation,
        sender_type='buyer',
        sender_name=conversation.buyer_name,
        content=content,
    )

    # If buyer specifically asks AI or AI is enabled, generate response
    ask_ai = request.POST.get('ask_ai') == '1'
    if ask_ai or conversation.ai_enabled:
        ai_text = generate_ai_reply(conversation, content)
        ChatMessage.objects.create(
            conversation=conversation,
            sender_type='ai',
            sender_name=f"{conversation.seller.display_name}'s AI Assistant",
            content=ai_text,
        )

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'status': 'ok'})

    return redirect('buyer_chat', token=token)


@login_required
def seller_inbox_view(request):
    """Seller's messages inbox in the dashboard."""
    profile = request.user.profile
    conversations = profile.conversations.all().select_related('product', 'order').order_by('-updated_at')

    filter_status = request.GET.get('status')
    if filter_status == 'resolved':
        conversations = conversations.filter(is_resolved=True)
    elif filter_status == 'open':
        conversations = conversations.filter(is_resolved=False)

    context = {
        'conversations': conversations,
        'profile': profile,
        'filter_status': filter_status or 'all',
        'open_count': profile.conversations.filter(is_resolved=False).count(),
    }
    return render(request, 'chat/seller_inbox.html', context)


@login_required
def seller_chat_view(request, pk):
    """Seller view of an active conversation."""
    profile = request.user.profile
    conversation = get_object_or_404(Conversation, pk=pk, seller=profile)

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'toggle_ai':
            conversation.ai_enabled = not conversation.ai_enabled
            conversation.save(update_fields=['ai_enabled'])
            messages.success(request, f"AI Auto-reply {'enabled' if conversation.ai_enabled else 'disabled'}.")
            return redirect('seller_chat', pk=pk)
        elif action == 'toggle_resolved':
            conversation.is_resolved = not conversation.is_resolved
            conversation.save(update_fields=['is_resolved'])
            messages.success(request, f"Conversation marked as {'resolved' if conversation.is_resolved else 'reopened'}.")
            return redirect('seller_chat', pk=pk)
        else:
            content = request.POST.get('content', '').strip()
            if content:
                ChatMessage.objects.create(
                    conversation=conversation,
                    sender_type='seller',
                    sender_name=profile.display_name,
                    content=content,
                )
                messages.success(request, "Message sent to buyer.")
                return redirect('seller_chat', pk=pk)

    chat_messages = conversation.messages.all().order_by('created_at')
    form = MessageForm()

    context = {
        'conversation': conversation,
        'chat_messages': chat_messages,
        'form': form,
        'seller': profile,
        'product': conversation.product,
        'order': conversation.order,
        'is_buyer': False,
    }
    return render(request, 'chat/chat_room.html', context)
