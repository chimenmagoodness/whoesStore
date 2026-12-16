import re

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse, HttpResponseBadRequest
from django.views.decorators.http import require_POST
from django.core.mail import send_mail
from django.conf import settings
from django.core.cache import cache
from accounts.models import UserProfile
from accounts.access import seller_required
from products.models import Product, ProductBookmark, Order
from .models import Conversation, ChatMessage, AssistantConfiguration, StoreFAQ
from .forms import MessageForm
from .ai_assistant import (
    GeminiResponseError,
    generate_ai_reply_with_recommendations,
    assistant_welcome,
    find_saved_answer,
    recommendations_need_confirmation,
    ai_configuration_for,
)


def _chat_product_reference(conversation):
    product = conversation.product
    if (
        product
        and product.profile_id == conversation.seller_id
        and product.is_active
        and conversation.seller.store_visible
    ):
        return product
    return None


def _buyer_conversation_or_404(request, token):
    return get_object_or_404(
        Conversation,
        buyer_token=token,
        buyer_email__iexact=request.user.email,
    )


def _start_or_resume_chat(request, seller, product, order, initial_message=None,
                          buyer_city='', buyer_state='', buyer_country='US'):
    """Logged-in buyers skip the contact form and go straight to the chat."""
    user = request.user
    buyer_name = (
        user.profile.display_name.strip()
        or user.get_full_name().strip()
        or user.get_username()
    )
    buyer_email = user.email
    assistant_config = ai_configuration_for(seller)
    conversation = (
        Conversation.objects.filter(
            seller=seller,
            buyer_email__iexact=buyer_email,
            product=product,
            order=order,
        )
        .order_by('-updated_at')
        .first()
    )
    if conversation is None:
        if product:
            subject = f"Inquiry about {product.title}"
        elif order:
            subject = f"Question regarding Order #{order.pk} ({order.product.title})"
        else:
            subject = "Customer Question"
        conversation = Conversation.objects.create(
            seller=seller,
            buyer_name=buyer_name,
            buyer_email=buyer_email,
            buyer_city=buyer_city,
            buyer_state=buyer_state,
            buyer_country=buyer_country,
            product=product,
            order=order,
            subject=subject,
            ai_enabled=bool(assistant_config),
        )
        if assistant_config:
            if initial_message:
                ChatMessage.objects.create(
                    conversation=conversation,
                    sender_type='buyer',
                    sender_name=buyer_name,
                    content=initial_message,
                )
            ChatMessage.objects.create(
                conversation=conversation,
                sender_type='ai',
                sender_name=assistant_config.assistant_name,
                content=assistant_config.welcome_message or assistant_welcome(seller),
                product_reference=product,
            )
            if initial_message:
                ai_text, _unanswered, ai_recommendations = generate_ai_reply_with_recommendations(
                    conversation, initial_message, referenced_product=product, use_saved_answers=False,
                )
                ai_message = ChatMessage.objects.create(
                    conversation=conversation,
                    sender_type='ai',
                    sender_name=assistant_config.assistant_name,
                    content=ai_text,
                    product_reference=product,
                )
                if ai_recommendations:
                    ai_message.recommended_products.set(
                        [p for p in ai_recommendations
                         if p.profile_id == seller.pk and p.is_active and p.is_in_stock()][:3]
                    )
    return redirect('buyer_chat', token=conversation.buyer_token)


@login_required
def start_conversation_view(request):
    """Open or create the logged-in buyer's chat with a seller."""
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
        if seller and product.profile_id != seller.pk:
            return HttpResponseBadRequest('Product does not belong to this seller.')
        seller = product.profile
    if order_token:
        order = get_object_or_404(Order, download_token=order_token)
        is_buyer = order.buyer_email.casefold() == request.user.email.casefold()
        is_seller = getattr(request.user, 'profile', None) and request.user.profile.pk == order.product.profile_id
        if not (is_buyer or is_seller):
            raise Http404
        if product and order.product_id != product.pk:
            return HttpResponseBadRequest('Order does not match this product.')
        if not product:
            product = order.product
        if seller and product.profile_id != seller.pk:
            return HttpResponseBadRequest('Order does not belong to this seller.')
        seller = product.profile
    elif product and seller and product.profile_id != seller.pk:
        return HttpResponseBadRequest('Product does not belong to this seller.')

    if not seller:
        messages.error(request, "Seller not found.")
        return redirect('home')
    if not seller.store_visible and not (
        order or (request.user.is_authenticated and request.user.pk == seller.user_id)
    ):
        raise Http404

    return _start_or_resume_chat(
        request, seller, product, order,
        request.POST.get('initial_message') or None,
        request.POST.get('buyer_city') or '',
        request.POST.get('buyer_state') or '',
        request.POST.get('buyer_country') or 'US',
    )


@require_POST
def start_profile_ai_chat_view(request):
    """Start or resume an AI chat for a professional's public profile (anonymous or authenticated)."""
    import json
    data = {}
    if request.content_type == 'application/json':
        try:
            data = json.loads(request.body.decode() or '{}')
        except json.JSONDecodeError:
            return JsonResponse({'error': 'Invalid JSON'}, status=400)
    else:
        data = request.POST

    slug = data.get('slug') or data.get('context', {}).get('slug')
    conversation_id = data.get('conversation_id') or data.get('context', {}).get('conversation_id')
    message = data.get('message', '').strip()

    if not slug:
        return JsonResponse({'error': 'Profile slug required'}, status=400)

    from accounts.models import UserProfile
    profile = get_object_or_404(UserProfile, username_slug=slug, account_type='professional', store_visible=True)

    assistant = ai_configuration_for(profile)
    if not assistant or not assistant.enabled:
        return JsonResponse({'error': 'AI assistant is not available for this profile'}, status=404)

    # Resume existing conversation by buyer token stored in session
    conversation = None
    if conversation_id:
        conversation = Conversation.objects.filter(
            seller=profile,
            buyer_token=conversation_id,
        ).first()
    if conversation is None:
        # Create new anonymous conversation
        import secrets
        conversation = Conversation.objects.create(
            seller=profile,
            buyer_name='Visitor',
            buyer_email=f'visitor-{secrets.token_hex(8)}@whosestore.ai',
            subject='Portfolio AI Chat',
            ai_enabled=True,
        )
        # Store welcome message
        ChatMessage.objects.create(
            conversation=conversation,
            sender_type='ai',
            sender_name=assistant.assistant_name,
            content=assistant.welcome_message or f"Hi! I'm {assistant.assistant_name}. Ask me anything about {profile.display_name}'s experience, skills, or projects.",
        )

    if message:
        # Rate limit per conversation
        rate_key = f'chat:profile:{conversation.pk}'
        from django.core.cache import cache
        cache.add(rate_key, 0, timeout=3600)
        if cache.incr(rate_key) > 30:
            return JsonResponse({'error': 'Too many messages. Please wait before sending more.'}, status=429)

        if not profile.can_receive_message(additional=2):
            return JsonResponse({'error': 'This profile has reached its free-plan message limit.'}, status=403)

        # Save buyer message
        ChatMessage.objects.create(
            conversation=conversation,
            sender_type='buyer',
            sender_name='Visitor',
            content=message,
        )

        # Generate AI reply
        from .ai_assistant import generate_ai_reply_with_recommendations
        try:
            ai_text, unanswered, recommendations = generate_ai_reply_with_recommendations(
                conversation, message, use_saved_answers=True,
            )
        except Exception as exc:
            import logging
            logger = logging.getLogger(__name__)
            logger.error('AI reply failed for profile chat: %s', exc, exc_info=True)
            ai_text = "I'm having trouble answering right now. Please try again later."
            unanswered = False
            recommendations = []

        if unanswered and assistant.human_handoff:
            conversation.handoff_requested = True
            conversation.ai_enabled = False
            conversation.save(update_fields=['handoff_requested', 'ai_enabled', 'updated_at'])
            ai_text = "I've let the profile owner know you'd like to speak with them. They can reply here when available."

        ai_message = ChatMessage.objects.create(
            conversation=conversation,
            sender_type='ai',
            sender_name=assistant.assistant_name,
            content=ai_text,
            recommendations_pending=bool(
                recommendations
                and recommendations_need_confirmation(ai_text)
                and not conversation.handoff_requested
            ),
        )
        if recommendations and not conversation.handoff_requested:
            ai_message.recommended_products.set(recommendations)

    return JsonResponse({
        'message': ai_text if message else None,
        'conversation_id': str(conversation.buyer_token),
        'welcome': not message,
    })


@login_required
def buyer_chat_view(request, token):
    """Public chat portal for the buyer using unique access token."""
    conversation = _buyer_conversation_or_404(request, token)
    chat_messages = conversation.messages.prefetch_related(
        'recommended_products',
        'product_reference',
    ).order_by('created_at')
    form = MessageForm(
        seller=conversation.seller,
        initial={'product_reference': _chat_product_reference(conversation)},
    )
    bookmarked_product_ids = set()
    if request.user.is_authenticated:
        recommended_product_ids = chat_messages.values_list(
            'recommended_products__pk',
            flat=True,
        )
        bookmarked_product_ids = set(
            ProductBookmark.objects.filter(
                user=request.user,
                product_id__in=recommended_product_ids,
            ).values_list('product_id', flat=True)
        )

    context = {
        'conversation': conversation,
        'chat_messages': chat_messages,
        'form': form,
        'seller': conversation.seller,
        'product': conversation.product,
        'order': conversation.order,
        'is_buyer': True,
        'assistant_config': ai_configuration_for(conversation.seller),
        'bookmarked_product_ids': bookmarked_product_ids,
    }
    return render(request, 'chat/chat_room.html', context)


@login_required
@require_POST
def buyer_send_message_view(request, token):
    """Buyer sends a new message in the chat."""
    conversation = _buyer_conversation_or_404(request, token)
    action = request.POST.get('action')
    if action == 'switch_to_ai':
        conversation.ai_enabled = True
        conversation.handoff_requested = False
        conversation.save(update_fields=['ai_enabled', 'handoff_requested', 'updated_at'])
        messages.success(request, 'Switched to AI assistant.')
        return redirect('buyer_chat', token=token)

    form = MessageForm(request.POST, seller=conversation.seller)
    if not form.is_valid():
        error = 'Choose a product from this store to attach as a reference.'
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({'error': error}, status=400)
        messages.error(request, error)
        return redirect('buyer_chat', token=token)

    content = form.cleaned_data['content'].strip()
    referenced_product = (
        form.cleaned_data['product_reference'] or _chat_product_reference(conversation)
    )

    if not content and not referenced_product:
        return redirect('buyer_chat', token=token)
    if len(content) > 4000:
        return JsonResponse({'error': 'Messages must be 4,000 characters or fewer.'}, status=400)
    rate_key = f'chat:buyer:{conversation.pk}'
    cache.add(rate_key, 0, timeout=3600)
    message_count = cache.incr(rate_key)
    if message_count > 30:
        return JsonResponse({'error': 'Too many messages. Please wait before sending more.'}, status=429)
    assistant = ai_configuration_for(conversation.seller)
    if conversation.ai_enabled and not assistant:
        conversation.ai_enabled = False
        conversation.save(update_fields=['ai_enabled', 'updated_at'])
    ask_ai = request.POST.get('ask_ai') == '1'
    should_ask_ai = bool(assistant and (conversation.ai_enabled or ask_ai))
    direct_handoff = bool(
        assistant
        and conversation.ai_enabled
        and assistant.human_handoff
        and _buyer_requests_handoff(content)
    )
    if not conversation.seller.can_receive_message(additional=2 if should_ask_ai else 1):
        return JsonResponse({'error': 'This store has reached its free-plan 50-message limit for the rolling 30-day period.'}, status=403)

    pending_recommendations = conversation.messages.filter(
        sender_type='ai',
        recommendations_pending=True,
    ).order_by('-created_at').first()
    affirmative_words = re.findall(r'[a-z]+', content.casefold())
    affirmative = (
        bool(affirmative_words)
        and affirmative_words[0] in {'yes', 'yeah', 'yep', 'sure', 'okay', 'ok'}
        and set(affirmative_words[1:]) <= {
            'please', 'show', 'me', 'them', 'i', 'would', 'like', 'to', 'see',
        }
    )
    negative = (
        bool(affirmative_words)
        and affirmative_words[0] in {'no', 'nope', 'nah'}
        and set(affirmative_words[1:]) <= {
            'thanks', 'thank', 'you', 'not', 'right', 'now', 'maybe', 'later',
        }
    )
    is_showing_recommendations = bool(
        pending_recommendations and should_ask_ai and affirmative
    )
    is_dismissing_recommendations = bool(
        pending_recommendations and should_ask_ai and negative
    )
    if pending_recommendations:
        pending_recommendations.recommendations_pending = False
        pending_recommendations.save(update_fields=['recommendations_pending'])
        if not is_showing_recommendations:
            pending_recommendations.recommended_products.clear()

    buyer_message = ChatMessage.objects.create(
        conversation=conversation,
        sender_type='buyer',
        sender_name=conversation.buyer_name,
        content=content or f'Question about {referenced_product.title}.',
        is_unanswered=not should_ask_ai,
        product_reference=referenced_product,
    )

    if direct_handoff:
        buyer_message.is_unanswered = False
        buyer_message.save(update_fields=['is_unanswered'])
        conversation.handoff_requested = True
        conversation.ai_enabled = False
        conversation.save(update_fields=['handoff_requested', 'ai_enabled', 'updated_at'])
        _notify_owner_handoff(conversation, content)
        ChatMessage.objects.create(
            conversation=conversation,
            sender_type='ai',
            sender_name=assistant.assistant_name,
            content='I’ve let the store owner know you’d like to speak with them. They can reply here in this chat.',
            product_reference=referenced_product or conversation.product,
        )
    elif is_showing_recommendations:
        buyer_message.is_unanswered = False
        buyer_message.save(update_fields=['is_unanswered'])
        recommendations = [
            product
            for product in pending_recommendations.recommended_products.filter(
                profile=conversation.seller,
                profile__store_visible=True,
                is_active=True,
            ).order_by('-created_at')
            if product.is_in_stock()
        ][:3]
        pending_recommendations.recommended_products.clear()
        recommendation_message = ChatMessage.objects.create(
            conversation=conversation,
            sender_type='ai',
            sender_name=assistant.assistant_name,
            content=(
                'Absolutely! Here are a few options available in this store:'
                if recommendations else
                'Sorry, those products are no longer available. Please check the store for current products.'
            ),
        )
        recommendation_message.recommended_products.set(recommendations)
    elif is_dismissing_recommendations:
        buyer_message.is_unanswered = False
        buyer_message.save(update_fields=['is_unanswered'])
        ChatMessage.objects.create(
            conversation=conversation,
            sender_type='ai',
            sender_name=assistant.assistant_name,
            content="No problem! Let me know if you'd like help finding anything else.",
        )
    elif should_ask_ai:
        question_for_ai = (
            content
            or f'Please provide details and answer questions about {referenced_product.title}.'
        )
        ai_product_reference = referenced_product
        if ai_product_reference is None:
            previous_reference = conversation.messages.filter(
                product_reference__isnull=False,
            ).exclude(pk=buyer_message.pk).select_related(
                'product_reference',
            ).order_by('-created_at').first()
            ai_product_reference = (
                previous_reference.product_reference
                if previous_reference else _chat_product_reference(conversation)
            )
        ai_text, unanswered, recommendations = generate_ai_reply_with_recommendations(
            conversation,
            question_for_ai,
            referenced_product=ai_product_reference,
        )
        buyer_message.is_unanswered = unanswered
        buyer_message.save(update_fields=['is_unanswered'])
        saved_answer = find_saved_answer(conversation.seller, content)
        if not saved_answer and assistant.human_handoff and _needs_handoff(content, ai_text):
            conversation.handoff_requested = True
            conversation.ai_enabled = False
            conversation.save(update_fields=['handoff_requested', 'ai_enabled', 'updated_at'])
            _notify_owner_handoff(conversation, content)
            ai_text = "I’m handing this conversation to the store owner, who will reply here as soon as possible."
        ai_message = ChatMessage.objects.create(
            conversation=conversation,
            sender_type='ai',
            sender_name=f"{assistant.assistant_name}",
            content=ai_text,
            product_reference=ai_product_reference,
            recommendations_pending=bool(
                recommendations
                and recommendations_need_confirmation(ai_text)
                and not saved_answer
                and not conversation.handoff_requested
            ),
        )
        if recommendations and not saved_answer and not conversation.handoff_requested:
            ai_message.recommended_products.set(recommendations)

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'status': 'ok'})

    return redirect('buyer_chat', token=token)


@login_required
@require_POST
def buyer_handoff_view(request, token):
    conversation = _buyer_conversation_or_404(request, token)
    if not conversation.seller.can_receive_message():
        return JsonResponse({'error': 'This store has reached its free-plan 50-message limit for the rolling 30-day period.'}, status=403)
    conversation.handoff_requested = True
    conversation.ai_enabled = False
    conversation.save(update_fields=['handoff_requested', 'ai_enabled', 'updated_at'])
    ChatMessage.objects.create(
        conversation=conversation,
        sender_type='buyer',
        sender_name=conversation.buyer_name,
        content='The buyer requested a direct conversation with the store owner.',
    )
    _notify_owner_handoff(conversation, 'The buyer requested a direct conversation with you.')
    messages.success(request, 'The store owner has been notified and can reply in this chat.')
    return redirect('buyer_chat', token=token)


def _needs_handoff(question, reply):
    # Escalation is last resort: only trigger when the AI genuinely cannot resolve
    # the issue (explicit failure to help, contradictory info, critical decisions).
    # Normal questions about refunds/returns/cancellations should be answered by AI
    # using store policies, not auto-escalated.
    failure_terms = ('cannot help', "can't help", 'unable to help', 'do not have enough information', "don't have enough information", 'please contact the seller', 'contact the seller directly', 'seller must decide', 'requires seller approval', 'needs seller approval', 'cannot process a refund directly', 'cannot cancel this order directly', 'cannot modify this order directly')
    content = f'{question} {reply}'.lower()
    return any(term in content for term in failure_terms)


def _buyer_requests_handoff(message):
    """Recognize explicit requests for a person so buyers need no separate handoff control."""
    patterns = (
        r"\b(?:talk|speak|chat|connect|transfer|put me through)\b.{0,50}\b(?:seller|store owner|owner|human|person|someone|support)\b",
        r"\b(?:seller|store owner|owner|human|person|someone|support)\b.{0,40}\b(?:please|now|instead|directly)\b",
        r"\b(?:contact|message|call)\b.{0,35}\b(?:the )?(?:seller|store owner|owner|a person|someone)\b",
        r"\b(?:real person|human agent|speak to a human|talk to a human)\b",
    )
    return any(re.search(pattern, message, re.IGNORECASE) for pattern in patterns)


def _notify_owner_handoff(conversation, reason):
    from accounts.models import notify_user
    notify_user(
        conversation.seller.user,
        f'Customer chat needs your attention: {conversation.subject}',
        f'{reason} {conversation.buyer_name} ({conversation.buyer_email})',
        target_url=f'/dashboard/messages/{conversation.pk}/',
        kind='ai_handoff',
        email=True,
    )


@seller_required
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


@seller_required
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
            form = MessageForm(request.POST, seller=profile)
            if not form.is_valid():
                messages.error(request, 'Enter a message and choose a product from this store if you want to attach a reference.')
                return redirect('seller_chat', pk=pk)
            content = form.cleaned_data['content'].strip()
            if action == 'ask_store_ai':
                referenced_product = form.cleaned_data['product_reference']
                if not referenced_product:
                    messages.error(request, 'Choose one of your active products to ask the store AI about.')
                    return redirect('seller_chat', pk=pk)
                if len(content) > 4000:
                    messages.error(request, 'Questions must be 4,000 characters or fewer.')
                    return redirect('seller_chat', pk=pk)
                if not AssistantConfiguration.objects.filter(seller=profile, enabled=True).exists():
                    messages.error(request, 'Enable the store AI in your assistant settings before asking a question.')
                    return redirect('seller_chat', pk=pk)
                try:
                    answer, _unanswered, _recommendations = generate_ai_reply_with_recommendations(
                        conversation,
                        content,
                        referenced_product=referenced_product,
                        raise_on_gemini_error=True,
                    )
                except GeminiResponseError as exc:
                    messages.error(request, str(exc))
                else:
                    messages.info(request, f'Private AI answer: {answer}')
                return redirect('seller_chat', pk=pk)
            if not profile.can_receive_message(additional=2 if conversation.ai_enabled else 1):
                messages.error(request, 'This store has reached its free-plan 50-message limit for the rolling 30-day period.')
                return redirect('seller_chat', pk=pk)
            message = form.save(commit=False)
            message.conversation = conversation
            message.sender_type = 'seller'
            message.sender_name = profile.display_name
            message.content = content
            message.save()
            conversation.ai_enabled = False
            conversation.handoff_requested = True
            conversation.save(update_fields=['ai_enabled', 'handoff_requested', 'updated_at'])
            messages.success(request, "Message sent to buyer.")
            return redirect('seller_chat', pk=pk)

    chat_messages = conversation.messages.select_related(
        'product_reference',
    ).all().order_by('created_at')
    form = MessageForm(
        seller=profile,
        initial={'product_reference': _chat_product_reference(conversation)},
    )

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
