import csv
import hashlib
import io
import logging
import re
import uuid
from decimal import Decimal, InvalidOperation

import dns.resolver
from PIL import Image, ImageDraw, ImageFont
from django import forms
from django.core.cache import cache
from django.conf import settings
from django.contrib import messages
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.db.models import Count
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from .access import seller_required, professional_required
from .entitlements import can_use_custom_domain

from .models import CustomDomain, EmailSubscriber, UserProfile
from django.urls import reverse
from .domain_provider import get_provider, ProviderError

logger = logging.getLogger(__name__)


def _resolve_shared_badge(entity_type, entity_id, badge_type, scope, scope_key):
    from discovery.badge_service import current_badges_for
    from discovery.templatetags.badge_extras import badge_icons
    from discovery.models import RankingBadge

    scope_key = '' if scope_key == 'none' else scope_key
    if badge_type != RankingBadge.BADGE_TOP100 and scope == 'global':
        scope = ''

    if entity_type not in {'store', 'product'}:
        raise Http404
    if badge_type not in {RankingBadge.BADGE_TOP100, RankingBadge.BADGE_TOP_RATED, RankingBadge.BADGE_TRENDING, RankingBadge.BADGE_RISING}:
        raise Http404

    if entity_type == 'store':
        entity = get_object_or_404(UserProfile, pk=entity_id, store_visible=True, user__is_active=True)
        owner_name = entity.store_name or entity.display_name or entity.username_slug
        product = None
    else:
        product = get_object_or_404(
            __import__('products.models', fromlist=['Product']).Product,
            pk=entity_id,
            is_active=True,
            profile__store_visible=True,
            profile__user__is_active=True,
        )
        entity = product.profile
        owner_name = product.title

    badges = current_badges_for(entity_type, [entity_id]).get(entity_id, [])
    matching_badges = [
        badge for badge in badges
        if str(badge.get('type') or badge.get('kind')) == badge_type
        and str(badge.get('scope', '')).strip() == scope
        and str(badge.get('scope_key', '')).strip() == scope_key
    ]
    if not matching_badges:
        raise Http404

    badge_icons_for_card = badge_icons(matching_badges, 1)
    badge_card = badge_icons_for_card[0] if badge_icons_for_card else None
    if badge_card is None:
        raise Http404

    return {
        'entity_type': entity_type,
        'entity': entity,
        'product': product,
        'owner_name': owner_name,
        'badge': badge_card,
    }


def public_shared_badge_view(request, entity_type, entity_id, badge_type, scope, scope_key):
    resolved = _resolve_shared_badge(entity_type, entity_id, badge_type, scope, scope_key)
    badge = resolved['badge']
    share_path = reverse('public_shared_badge', args=[entity_type, entity_id, badge_type, scope or ('global'), scope_key or 'none'])
    preview_path = reverse('shared_badge_preview', args=[entity_type, entity_id, badge_type, scope or ('global'), scope_key or 'none'])
    return render(request, 'accounts/shared_badge.html', {
        **resolved,
        'share_page_url': request.build_absolute_uri(share_path),
        'badge_preview_url': request.build_absolute_uri(preview_path),
    })


def shared_badge_preview_view(request, entity_type, entity_id, badge_type, scope, scope_key):
    resolved = _resolve_shared_badge(entity_type, entity_id, badge_type, scope, scope_key)
    badge = resolved['badge']
    owner_name = resolved['owner_name']

    width, height = 1200, 630
    colors = {
        'gold': ((254, 243, 199), (180, 83, 9)),
        'silver': ((226, 232, 240), (71, 85, 105)),
        'bronze': ((254, 215, 170), (154, 52, 18)),
        '': ((254, 243, 199), (120, 53, 15)),
    }
    bg, accent = colors.get(badge.get('medal', ''), colors[''])
    image = Image.new('RGB', (width, height), (255, 251, 235))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((28, 28, width - 28, height - 28), radius=44, fill=bg, outline=accent, width=8)
    draw.ellipse((118, 115, 418, 415), fill=(255, 255, 255), outline=accent, width=10)

    star_color = accent
    cx, cy = 268, 265
    points = []
    import math
    for index in range(20):
        angle = -math.pi / 2 + index * math.pi / 10
        radius = 122 if index % 2 == 0 else 58
        points.append((cx + math.cos(angle) * radius, cy + math.sin(angle) * radius))
    draw.polygon(points, fill=star_color)
    draw.ellipse((215, 212, 321, 318), fill=(255, 255, 255), outline=accent, width=6)

    font_paths = ['/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf', '/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf']
    body_paths = ['/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf', '/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf']
    title_font = ImageFont.truetype(next((path for path in font_paths if __import__('os').path.exists(path)), font_paths[0]), 58)
    owner_font = ImageFont.truetype(next((path for path in body_paths if __import__('os').path.exists(path)), body_paths[0]), 34)
    rank_font = ImageFont.truetype(next((path for path in font_paths if __import__('os').path.exists(path)), font_paths[0]), 42)

    right_x = 470
    draw.text((right_x, 155), 'WHOSESTORE ACHIEVEMENT', font=owner_font, fill=accent)
    title = badge.get('title', 'Achievement')
    draw.text((right_x, 210), title, font=title_font, fill=(17, 24, 39))
    draw.text((right_x, 300), owner_name[:80], font=owner_font, fill=(55, 65, 81))
    rank = badge.get('rank')
    rank_text = f"Position #{rank}" if rank else 'Verified organic achievement'
    if badge.get('scope'):
        rank_text += f"  •  {badge['scope']}"
    draw.text((right_x, 370), rank_text, font=rank_font, fill=accent)
    draw.text((right_x, 455), 'Whosestore Ranking Achievement', font=owner_font, fill=(107, 114, 128))

    from io import BytesIO
    output = BytesIO()
    image.save(output, format='PNG', optimize=True)
    response = HttpResponse(output.getvalue(), content_type='image/png')
    response['Cache-Control'] = 'public, max-age=3600'
    return response


@seller_required
def seller_achievements_view(request):
    profile = request.user.profile
    from discovery.badge_service import current_badges_for
    from discovery.templatetags.badge_extras import badge_icons

    unread = list(request.user.notifications.filter(is_read=False, kind='achievement'))
    has_new_achievements = bool(unread)

    new_store_keys = set()
    new_product_keys = {}
    celebrations = []
    for notification in unread:
        parts = (notification.body or '').split()
        stable_key = next((part for part in parts if part.startswith('achievement:')), '')
        if stable_key:
            data = stable_key.split(':')
            if len(data) >= 6:
                entity_type, entity_id, badge_type, scope, scope_key = data[1], data[2], data[3], data[4], data[5]
                if entity_type == 'store':
                    if str(entity_id) == str(profile.pk):
                        new_store_keys.add(f"{badge_type}|{scope}|{scope_key}")
                else:
                    new_product_keys.setdefault(entity_id, set()).add(f"{badge_type}|{scope}|{scope_key}")

    unread_ids = [notification.pk for notification in unread]
    if unread_ids:
        request.user.notifications.filter(pk__in=unread_ids).update(is_read=True)

    store_badges = current_badges_for('store', [profile.pk]).get(profile.pk, [])
    store_icons = badge_icons(store_badges, 50)
    profile.badges = store_badges

    products = list(profile.products.filter(is_active=True).select_related('profile').order_by('-updated_at')[:100])
    product_badges = current_badges_for('product', [product.pk for product in products])
    total_achievements = len(store_icons)
    for product in products:
        badges = product_badges.get(product.pk, [])
        product.badges = badges
        product.icons = badge_icons(badges, 50)
        product.new_keys = set()
        for icon in product.icons:
            key = icon['key']
            if str(product.pk) in new_product_keys and key in new_product_keys[str(product.pk)]:
                product.new_keys.add(key)
        total_achievements += len(product.icons)

    for icon in store_icons:
        icon_parts = icon['key'].split('|', 2)
        icon_badge_type = icon_parts[0]
        icon_scope = icon_parts[1] if len(icon_parts) > 1 else ''
        icon_scope_key = icon_parts[2] if len(icon_parts) > 2 else ''
        icon_share_scope = icon_scope or 'global'
        icon_share_scope_key = icon_scope_key or 'none'
        icon['share_url'] = reverse('public_shared_badge', args=['store', profile.pk, icon_badge_type, icon_share_scope, icon_share_scope_key])
    for icon in store_icons:
        if icon.get('key') in new_store_keys:
            celebrations.append({
                **icon,
                'entity': 'Your store',
                'label': 'Store achievement',
                'share_url': icon['share_url'],
            })
    for product in products:
        for icon in product.icons:
            icon_parts = icon['key'].split('|', 2)
            icon_badge_type = icon_parts[0]
            icon_scope = icon_parts[1] if len(icon_parts) > 1 else ''
            icon_scope_key = icon_parts[2] if len(icon_parts) > 2 else ''
            icon_share_scope = icon_scope or 'global'
            icon_share_scope_key = icon_scope_key or 'none'
            icon['share_url'] = reverse('public_shared_badge', args=['product', product.pk, icon_badge_type, icon_share_scope, icon_share_scope_key])
        for icon in product.icons:
            if icon['key'] in product.new_keys:
                celebrations.append({
                    **icon,
                    'entity': product.title,
                    'label': 'Product achievement',
                    'share_url': icon['share_url'],
                })

    return render(request, 'accounts/seller_achievements.html', {
        'profile': profile,
        'store_badges': store_badges,
        'store_icons': store_icons,
        'new_store_keys': new_store_keys,
        'products': products,
        'celebrations': celebrations,
        'total_achievements': total_achievements,
        'has_new_achievements': has_new_achievements,
    })


from chat.models import (
    AssistantConfiguration,
    ChatMessage,
    Conversation,
    DeliveryZone,
    ProfessionalAIConfig,
    ProfessionalResume,
    StoreFAQ,
    StoreKnowledgeSource,
    StoreQuestionAnswer,
    question_key_for,
)
from chat.credentials import encrypt_gemini_api_key
from chat.location_data import COUNTRY_LOCATION_DATA, validate_delivery_location
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.views.decorators.http import require_POST


@seller_required
def ai_assistant_settings_view(request):
    profile = request.user.profile
    config, _ = AssistantConfiguration.objects.get_or_create(seller=profile)
    if request.method == 'POST':
        submitted_gemini_key = request.POST.get('gemini_api_key', '').strip()
        if len(submitted_gemini_key) > 1024:
            messages.error(request, 'Gemini API keys must be 1,024 characters or fewer.')
            return redirect('ai_assistant_settings')
        try:
            if request.POST.get('clear_gemini_api_key') == 'on':
                config.gemini_api_key_encrypted = ''
            elif submitted_gemini_key:
                config.gemini_api_key_encrypted = encrypt_gemini_api_key(submitted_gemini_key)
                from chat.training import ingest_clothing_perfume_training
                try:
                    ingest_clothing_perfume_training(profile)
                except (OSError, ValueError) as exc:
                    messages.warning(
                        request,
                        f'The Gemini key was saved, but starter PDF knowledge could not be loaded: {exc}',
                    )
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect('ai_assistant_settings')
        config.enabled = request.POST.get('enabled') == 'on'
        config.assistant_name = request.POST.get('assistant_name', '').strip()[:80] or 'Store Assistant'
        config.welcome_message = request.POST.get('welcome_message', '').strip()[:300]
        config.tone = request.POST.get('tone') if request.POST.get('tone') in {'friendly', 'professional', 'concise'} else 'friendly'
        config.custom_instructions = request.POST.get('custom_instructions', '').strip()[:2000]
        config.recommend_products = request.POST.get('recommend_products') == 'on'
        config.offer_product_links = request.POST.get('offer_product_links') == 'on'
        config.human_handoff = request.POST.get('human_handoff') == 'on'
        config.save()
        messages.success(request, 'AI Store Assistant settings saved.')
        return redirect('ai_assistant_settings')
    conversations = profile.conversations.all()
    buyer_questions = ChatMessage.objects.filter(
        conversation__seller=profile,
        sender_type='buyer',
    )
    question_counts = {}
    recent_questions = buyer_questions.order_by('-created_at').values_list('content', flat=True)[:3000]
    for question in recent_questions:
        key = question_key_for(question)
        if key not in question_counts:
            question_counts[key] = {'question': question, 'count': 0}
        question_counts[key]['count'] += 1
    top_questions = sorted(question_counts.items(), key=lambda item: item[1]['count'], reverse=True)[:50]
    saved_answers = {
        answer.question_key: answer
        for answer in StoreQuestionAnswer.objects.filter(
            seller=profile,
            question_key__in=[key for key, _value in top_questions],
        )
    }
    question_rows = [
        {
            'key': key,
            'question': value['question'],
            'count': value['count'],
            'saved_answer': saved_answers.get(key),
            'answer_text': saved_answers[key].answer if key in saved_answers else '',
        }
        for key, value in top_questions
    ]
    popular_products = []
    for row in conversations.filter(product__isnull=False).values('product__title').annotate(total=Count('id')).order_by('-total')[:5]:
        popular_products.append(row)
    return render(request, 'accounts/ai_assistant_settings.html', {
        'profile': profile, 'config': config,
        'gemini_key_saved': bool(config.gemini_api_key_encrypted),
        'gemini_encryption_configured': bool(getattr(settings, 'GEMINI_ENCRYPTION_KEY', '')),
        'faqs': StoreFAQ.objects.filter(seller=profile, knowledge_source__isnull=True),
        'knowledge_sources': StoreKnowledgeSource.objects.filter(seller=profile).prefetch_related('generated_faqs'),
        'question_rows': question_rows,
        'conversation_count': conversations.count(),
        'answered_count': buyer_questions.filter(is_unanswered=False).count(),
        'question_count': buyer_questions.count(),
        'unanswered_count': buyer_questions.filter(is_unanswered=True).count(),
        'handoff_count': profile.conversations.filter(handoff_requested=True).count(),
        'popular_products': popular_products,
        'delivery_location_data': COUNTRY_LOCATION_DATA,
        'delivery_zones': DeliveryZone.objects.filter(seller=profile).order_by('-is_active', 'location_name'),
    })


@professional_required
@require_POST
def professional_ai_instruction_suggestion_view(request):
    """Regenerate custom-instruction suggestions from the latest uploaded resume."""
    from accounts.resume_import import suggest_custom_instructions

    resume = getattr(request.user.profile, 'professional_resume', None)
    if not resume or not resume.extracted_text:
        return JsonResponse({'error': 'Upload a resume with extractable text first.'}, status=400)
    return JsonResponse({
        'suggestion': suggest_custom_instructions(resume.extracted_text),
    })


@professional_required
def professional_ai_settings_view(request):
    """Professional AI settings: upload a resume and connect the personal AI assistant.

    This is separate from the store AI (ai_assistant_settings). A professional's
    assistant answers from the uploaded resume and can hand chats over to the
    professional owner when it cannot answer.
    """
    profile = request.user.profile
    config, _ = ProfessionalAIConfig.objects.get_or_create(profile=profile)
    resume = getattr(profile, 'professional_resume', None)
    if request.method == 'POST':
        action = request.POST.get('action', 'save_config')
        if action == 'remove_resume':
            resume = getattr(profile, 'professional_resume', None)
            if resume:
                resume.file.delete(save=False)
                resume.delete()
                messages.success(request, 'Resume removed.')
            return redirect('professional_ai_settings')
        if action == 'upload_resume':
            uploaded_file = request.FILES.get('document')
            if not uploaded_file:
                messages.error(request, 'Choose a resume file to upload.')
                return redirect('professional_ai_settings')
            if uploaded_file.size > 10 * 1024 * 1024:
                messages.error(request, 'Resume files must be 10 MB or smaller.')
                return redirect('professional_ai_settings')
            if uploaded_file.content_type != 'application/pdf' or not uploaded_file.name.lower().endswith('.pdf'):
                messages.error(request, 'Upload a PDF resume.')
                return redirect('professional_ai_settings')
            try:
                from pypdf import PdfReader
                from pypdf.errors import PdfReadError
                raw_file = uploaded_file.read()
                if not raw_file.startswith(b'%PDF-'):
                    messages.error(request, 'The uploaded file is not a valid PDF.')
                    return redirect('professional_ai_settings')
                reader = PdfReader(io.BytesIO(raw_file), strict=True)
                if reader.is_encrypted:
                    messages.error(request, 'Password-protected PDFs are not supported.')
                    return redirect('professional_ai_settings')
                if len(reader.pages) > 200:
                    messages.error(request, 'Resume PDFs are limited to 200 pages.')
                    return redirect('professional_ai_settings')
                content = '\n'.join(page.extract_text() or '' for page in reader.pages).strip()
            except ImportError as exc:
                messages.error(request, f'PDF extraction is unavailable: {exc}')
                return redirect('professional_ai_settings')
            except (PdfReadError, ValueError, OSError, UnicodeDecodeError) as exc:
                messages.error(request, f'Could not read the PDF: {exc}')
                return redirect('professional_ai_settings')
            if not content:
                messages.error(request, 'The resume PDF did not contain extractable text.')
                return redirect('professional_ai_settings')
            if resume:
                resume.file = uploaded_file
                resume.extracted_text = content
                resume.save()
            else:
                ProfessionalResume.objects.create(profile=profile, file=uploaded_file, extracted_text=content)
            messages.success(request, 'Resume uploaded. Your AI can now answer questions from it.')
            return redirect('professional_ai_settings')
        submitted_gemini_key = request.POST.get('gemini_api_key', '').strip()
        if len(submitted_gemini_key) > 1024:
            messages.error(request, 'Gemini API keys must be 1,024 characters or fewer.')
            return redirect('professional_ai_settings')
        try:
            if request.POST.get('clear_gemini_api_key') == 'on':
                config.gemini_api_key_encrypted = ''
            elif submitted_gemini_key:
                config.gemini_api_key_encrypted = encrypt_gemini_api_key(submitted_gemini_key)
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect('professional_ai_settings')
        config.enabled = request.POST.get('enabled') == 'on'
        config.assistant_name = request.POST.get('assistant_name', '').strip()[:80] or 'Career Assistant'
        config.welcome_message = request.POST.get('welcome_message', '').strip()[:300]
        config.tone = request.POST.get('tone') if request.POST.get('tone') in {'friendly', 'professional', 'concise'} else 'professional'
        config.custom_instructions = request.POST.get('custom_instructions', '').strip()[:2000]
        config.human_handoff = request.POST.get('human_handoff') == 'on'
        config.save()
        messages.success(request, 'Professional AI settings saved.')
        return redirect('professional_ai_settings')
    from accounts.resume_import import suggest_custom_instructions
    return render(request, 'professional/ai_settings.html', {
        'profile': profile, 'config': config, 'resume': resume,
        'suggested_custom_instructions': (
            suggest_custom_instructions(resume.extracted_text)
            if resume and resume.extracted_text else ''
        ),
        'gemini_key_saved': bool(config.gemini_api_key_encrypted),
        'gemini_encryption_configured': bool(getattr(settings, 'GEMINI_ENCRYPTION_KEY', '')),
    })


def ai_question_answers_view(request):
    profile = request.user.profile
    config = AssistantConfiguration.objects.filter(seller=profile).first()
    if not config:
        messages.error(request, 'Configure the AI Store Assistant before managing saved answers.')
        return redirect('ai_assistant_settings')

    seller_questions = {}
    for question in ChatMessage.objects.filter(
        conversation__seller=profile,
        sender_type='buyer',
    ).order_by('-created_at').values_list('content', flat=True)[:5000]:
        seller_questions.setdefault(question_key_for(question), question)

    action = request.POST.get('action', '')
    if action.startswith('save:'):
        key = action.partition(':')[2]
        question = seller_questions.get(key)
        answer = request.POST.get(f'answer_{key}', '').strip()
        if not question:
            messages.error(request, 'That question is not available in your store history.')
        elif not answer:
            messages.error(request, 'Write an answer before saving.')
        elif len(answer) > 4000:
            messages.error(request, 'Answers must be 4,000 characters or fewer.')
        else:
            StoreQuestionAnswer.objects.update_or_create(
                seller=profile,
                question_key=key,
                defaults={
                    'question': question,
                    'answer': answer,
                    'answer_source': 'manual',
                },
            )
            messages.success(request, 'Your answer was saved and will be used for this question.')
        return redirect('ai_assistant_settings')

    if action.startswith('ai:'):
        selected_keys = [action.partition(':')[2]]
    elif action == 'bulk_ai':
        selected_keys = list(dict.fromkeys(request.POST.getlist('selected_questions')))
    else:
        messages.error(request, 'Choose a question action.')
        return redirect('ai_assistant_settings')

    selected_keys = [key for key in selected_keys if key in seller_questions][:50]
    if not selected_keys:
        messages.error(request, 'Select at least one question from your store history.')
        return redirect('ai_assistant_settings')
    if not config.gemini_api_key_encrypted:
        messages.error(request, 'Add your Gemini API key in AI Store Assistant settings to generate AI answers.')
        return redirect('ai_assistant_settings')

    from chat.ai_assistant import GeminiResponseError, generate_ai_reply_result

    saved_count = 0
    uncertain_count = 0
    failed_count = 0
    failure_reason = ''
    for key in selected_keys:
        question = seller_questions[key]
        try:
            answer, unanswered = generate_ai_reply_result(
                Conversation(seller=profile),
                question,
                use_saved_answers=False,
                require_enabled=False,
                allow_unmatched_documents=True,
                raise_on_gemini_error=True,
            )
        except GeminiResponseError as exc:
            failed_count += 1
            failure_reason = failure_reason or str(exc)
            continue
        if unanswered or not answer or len(answer) > 4000:
            uncertain_count += 1
            continue
        StoreQuestionAnswer.objects.update_or_create(
            seller=profile,
            question_key=key,
            defaults={
                'question': question,
                'answer': answer,
                'answer_source': 'ai',
            },
        )
        saved_count += 1

    if saved_count:
        messages.success(request, f'Saved AI answers for {saved_count} question(s).')
    if uncertain_count:
        messages.warning(
            request,
            f'{uncertain_count} AI suggestion(s) were not saved because the answer could not be supported by your store information. Add relevant facts under FAQs or Private custom knowledge, then try again or write an answer manually.',
        )
    if failed_count:
        messages.error(
            request,
            f'Gemini failed for {failed_count} question(s): {failure_reason}',
        )
    return redirect('ai_assistant_settings')


@seller_required
@require_POST
def ai_faq_add_view(request):
    question = request.POST.get('question', '').strip()
    answer = request.POST.get('answer', '').strip()
    if question and answer:
        StoreFAQ.objects.create(seller=request.user.profile, question=question[:300], answer=answer[:3000])
        messages.success(request, 'FAQ added.')
    else:
        messages.error(request, 'Enter both a question and answer.')
    return redirect('ai_assistant_settings')


@seller_required
@require_POST
def ai_faq_delete_view(request, pk):
    get_object_or_404(StoreFAQ, pk=pk, seller=request.user.profile).delete()
    messages.success(request, 'FAQ removed.')
    return redirect('ai_assistant_settings')


@seller_required
@require_POST
def ai_pdf_faq_toggle_view(request, pk):
    faq = get_object_or_404(
        StoreFAQ,
        pk=pk,
        seller=request.user.profile,
        knowledge_source__seller=request.user.profile,
    )
    faq.is_active = not faq.is_active
    faq.save(update_fields=['is_active', 'updated_at'])
    if faq.is_active:
        messages.success(request, 'This FAQ is now available to the assistant.')
    else:
        messages.success(request, 'This FAQ is no longer used by the assistant.')
    return redirect('ai_assistant_settings')


@seller_required
@require_POST
def ai_pdf_faq_bulk_view(request):
    action = request.POST.get('action')
    if action not in {'activate', 'deactivate'}:
        messages.error(request, 'Choose whether to use or stop using the selected FAQ answers.')
        return redirect('ai_assistant_settings')

    selected_ids = list(dict.fromkeys(request.POST.getlist('faq_ids')))
    faqs = StoreFAQ.objects.filter(
        pk__in=selected_ids,
        seller=request.user.profile,
        knowledge_source__seller=request.user.profile,
    )
    updated = faqs.update(
        is_active=(action == 'activate'),
        updated_at=timezone.now(),
    )
    if updated:
        messages.success(
            request,
            f'Updated {updated} selected PDF FAQ answer(s).',
        )
    else:
        messages.error(request, 'Select at least one PDF FAQ answer.')
    return redirect('ai_assistant_settings')


@seller_required
@require_POST
def ai_pdf_faq_generate_view(request, pk):
    profile = request.user.profile
    source = get_object_or_404(
        StoreKnowledgeSource,
        pk=pk,
        seller=profile,
        source_type='pdf',
    )
    config = AssistantConfiguration.objects.filter(seller=profile).first()
    if not config:
        messages.error(request, 'Configure the AI Store Assistant before generating PDF FAQs.')
        return redirect('ai_assistant_settings')
    try:
        from chat.ai_assistant import GeminiResponseError, generate_pdf_faq_suggestions

        suggestions = generate_pdf_faq_suggestions(config, source)
    except GeminiResponseError as exc:
        messages.error(request, str(exc))
        return redirect('ai_assistant_settings')

    existing_keys = {
        question_key_for(faq.question)
        for faq in source.generated_faqs.all()
    }
    created_count = 0
    for suggestion in suggestions:
        key = question_key_for(suggestion['question'])
        if key in existing_keys:
            continue
        StoreFAQ.objects.create(
            seller=profile,
            knowledge_source=source,
            question=suggestion['question'],
            answer=suggestion['answer'],
            is_active=False,
        )
        existing_keys.add(key)
        created_count += 1

    if created_count:
        messages.success(
            request,
            f'Generated and saved {created_count} FAQ(s) from “{source.title}”. Review them below.',
        )
    else:
        messages.info(request, f'No new FAQs were added from “{source.title}”. Existing generated questions were kept.')
    return redirect('ai_assistant_settings')


@seller_required
@require_POST
def ai_knowledge_add_view(request):
    profile = request.user.profile
    title = request.POST.get('title', '').strip()
    custom_text = request.POST.get('content', '').strip()
    uploaded_file = request.FILES.get('document')
    if uploaded_file:
        if uploaded_file.size > 10 * 1024 * 1024:
            messages.error(request, 'PDF files must be 10 MB or smaller.')
            return redirect('ai_assistant_settings')
        if uploaded_file.content_type != 'application/pdf' or not uploaded_file.name.lower().endswith('.pdf'):
            messages.error(request, 'Upload a PDF document.')
            return redirect('ai_assistant_settings')
        try:
            from pypdf import PdfReader
            from pypdf.errors import PdfReadError
            raw_file = uploaded_file.read()
            if not raw_file.startswith(b'%PDF-'):
                messages.error(request, 'The uploaded file is not a valid PDF.')
                return redirect('ai_assistant_settings')
            reader = PdfReader(io.BytesIO(raw_file), strict=True)
            if reader.is_encrypted:
                messages.error(request, 'Password-protected PDFs are not supported.')
                return redirect('ai_assistant_settings')
            if len(reader.pages) > 200:
                messages.error(request, 'PDF files are limited to 200 pages.')
                return redirect('ai_assistant_settings')
            content = '\n'.join(page.extract_text() or '' for page in reader.pages).strip()
        except ImportError as exc:
            messages.error(request, f'PDF extraction is unavailable: {exc}')
            return redirect('ai_assistant_settings')
        except (PdfReadError, ValueError, OSError, UnicodeDecodeError) as exc:
            messages.error(request, f'Could not read the PDF: {exc}')
            return redirect('ai_assistant_settings')
        if not content:
            messages.error(request, 'The PDF did not contain extractable text.')
            return redirect('ai_assistant_settings')
        source_type = 'pdf'
        filename = uploaded_file.name[:255]
        title = title or uploaded_file.name
    else:
        content = custom_text
        source_type = 'text'
        filename = ''
    if not title or not content:
        messages.error(request, 'Add a title and custom knowledge text, or upload a PDF.')
        return redirect('ai_assistant_settings')
    if source_type != 'pdf':
        content = content[:20000]
    digest = hashlib.sha256(content.encode('utf-8')).hexdigest()
    StoreKnowledgeSource.objects.create(
        seller=profile,
        title=title[:160],
        source_type=source_type,
        source_filename=filename,
        content=content,
        content_hash=digest,
    )
    messages.success(request, 'Private assistant knowledge source added.')
    return redirect('ai_assistant_settings')


@seller_required
@require_POST
def ai_knowledge_delete_view(request, pk):
    source = get_object_or_404(StoreKnowledgeSource, pk=pk, seller=request.user.profile)
    source.delete()
    messages.success(request, 'Assistant knowledge source removed.')
    return redirect('ai_assistant_settings')


@seller_required
@require_POST
def ai_delivery_zone_add_view(request):
    profile = request.user.profile
    location_name = request.POST.get('location_name', '').strip()
    country = request.POST.get('country', '').strip()
    state = request.POST.get('state', '').strip()
    city = request.POST.get('city', '').strip()
    days = request.POST.get('delivery_days_estimate', '').strip()

    if not location_name or not days:
        messages.error(request, 'Enter a location name and delivery days estimate.')
        return redirect('ai_assistant_settings')
    try:
        days_int = int(days)
        if days_int < 1 or days_int > 365:
            raise ValueError()
    except ValueError:
        messages.error(request, 'Delivery days must be a number between 1 and 365.')
        return redirect('ai_assistant_settings')

    fee_raw = request.POST.get('delivery_fee', '').strip()
    delivery_fee = None
    if fee_raw:
        try:
            delivery_fee = Decimal(fee_raw)
            if delivery_fee < 0:
                raise InvalidOperation
        except InvalidOperation:
            messages.error(request, 'Delivery fee must be zero or more.')
            return redirect('ai_assistant_settings')

    valid_location, location_error = validate_delivery_location(country, state, city)
    if not valid_location:
        messages.error(request, location_error)
        return redirect('ai_assistant_settings')

    DeliveryZone.objects.create(
        seller=profile,
        location_name=location_name[:120],
        country=country[:100],
        state=state[:100],
        city=city[:100],
        delivery_days_estimate=days_int,
        delivery_fee=delivery_fee,
        is_active=True,
    )
    messages.success(request, f'Delivery zone “{location_name}” added.')
    return redirect('ai_assistant_settings')


@seller_required
@require_POST
def ai_delivery_zone_delete_view(request, pk):
    zone = get_object_or_404(DeliveryZone, pk=pk, seller=request.user.profile)
    zone.delete()
    messages.success(request, 'Delivery zone removed.')
    return redirect('ai_assistant_settings')


@seller_required
@require_POST
def ai_delivery_zone_toggle_view(request, pk):
    zone = get_object_or_404(DeliveryZone, pk=pk, seller=request.user.profile)
    zone.is_active = not zone.is_active
    zone.save(update_fields=['is_active', 'updated_at'])
    if zone.is_active:
        messages.success(request, f'Delivery zone “{zone.location_name}” is now active.')
    else:
        messages.success(request, f'Delivery zone “{zone.location_name}” is now inactive.')
    return redirect('ai_assistant_settings')


def subscribe_view(request, username_slug):
    if request.method != 'POST':
        return redirect('/')
    key = f'feature:subscribe:{request.META.get("REMOTE_ADDR", "unknown")}'
    count = cache.get(key, 0)
    if count >= 10:
        messages.error(request, 'Please wait before submitting another subscription.')
        return redirect('/@' + username_slug + '/')
    cache.set(key, count + 1, 3600)
    profile = get_object_or_404(UserProfile, username_slug=username_slug, subscriber_form_enabled=True)
    email = request.POST.get('email', '').strip().lower()
    if request.POST.get('consent') not in {'on', 'yes', 'true'}:
        messages.error(request, 'Please confirm you agree to receive email updates.')
        return redirect(profile.get_public_url())
    try:
        email = forms.EmailField().clean(email)
    except forms.ValidationError:
        messages.error(request, 'Enter a valid email address.')
        return redirect(profile.get_public_url())
    try:
        subscriber, _ = EmailSubscriber.objects.get_or_create(profile=profile, email=email)
    except IntegrityError:
        subscriber = EmailSubscriber.objects.get(profile=profile, email=email)
    if subscriber.status == 'active' and subscriber.email_verified:
        messages.success(request, 'You are already subscribed.')
        return redirect(profile.get_public_url())
    subscriber.status = 'pending'
    subscriber.email_verified = False
    subscriber.unsubscribed_at = None
    subscriber.save(update_fields=['status', 'email_verified', 'unsubscribed_at'])
    verify_url = request.build_absolute_uri(f'/subscribe/verify/{subscriber.token}/')
    unsubscribe_url = request.build_absolute_uri(f'/subscribe/unsubscribe/{subscriber.token}/')
    send_mail('Confirm your Whosestore subscription', f'Confirm your subscription to {profile.display_name}: {verify_url}\n\nUnsubscribe at any time: {unsubscribe_url}', settings.DEFAULT_FROM_EMAIL, [email], fail_silently=True)
    messages.success(request, 'Check your email to confirm your subscription.')
    return redirect(profile.get_public_url())


def verify_subscriber_view(request, token):
    subscriber = get_object_or_404(EmailSubscriber, token=token)
    if subscriber.status != 'unsubscribed':
        subscriber.status = 'active'
        subscriber.email_verified = True
        subscriber.save(update_fields=['status', 'email_verified'])
    return render(request, 'accounts/subscriber_result.html', {'message': 'Your subscription is confirmed.'})


def unsubscribe_view(request, token):
    subscriber = get_object_or_404(EmailSubscriber, token=token)
    if subscriber.status != 'unsubscribed':
        subscriber.status = 'unsubscribed'
        subscriber.unsubscribed_at = timezone.now()
        subscriber.save(update_fields=['status', 'unsubscribed_at'])
    return render(request, 'accounts/subscriber_result.html', {'message': 'You have been unsubscribed.'})


@seller_required
def subscribers_view(request):
    profile = request.user.profile
    subscribers = profile.subscribers.all()
    query = request.GET.get('q', '').strip()
    status = request.GET.get('status', '').strip()
    if query:
        subscribers = subscribers.filter(email__icontains=query)
    if status in {'pending', 'active', 'unsubscribed'}:
        subscribers = subscribers.filter(status=status)
    return render(request, 'accounts/subscribers.html', {
        'profile': profile, 'subscribers': subscribers,
        'active_count': profile.subscribers.filter(status='active', email_verified=True).count(),
        'total_count': profile.subscribers.count(), 'query': query, 'status': status,
    })


@seller_required
def export_subscribers_view(request):
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="whosestore_subscribers.csv"'
    writer = csv.writer(response)
    writer.writerow(['Email', 'Status', 'Verified', 'Subscribed', 'Unsubscribed'])
    for item in request.user.profile.subscribers.all().order_by('-subscribed_at'):
        writer.writerow([item.email, item.status, item.email_verified, item.subscribed_at.isoformat(), item.unsubscribed_at.isoformat() if item.unsubscribed_at else ''])
    return response


@seller_required
@require_POST
def remove_subscriber_view(request, pk):
    subscriber = get_object_or_404(EmailSubscriber, pk=pk, profile=request.user.profile)
    subscriber.status = 'unsubscribed'
    subscriber.unsubscribed_at = timezone.now()
    subscriber.save(update_fields=['status', 'unsubscribed_at'])
    return redirect('subscribers')


DOMAIN_RE = re.compile(r'^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$', re.I)


def _sync_provider_and_ssl(domain_obj):
    """Create/refresh the provider hostname and reconcile SSL status.

    Returns a list of (level, message) tuples. Never raises; provider failures
    are reported as warnings and never mark the domain active.
    """
    notes = []
    provider = get_provider()
    if not provider.is_configured():
        domain_obj.ssl_status = CustomDomain.SSL_NOT_STARTED
        if domain_obj.status in {CustomDomain.STATUS_DNS_VERIFIED, CustomDomain.STATUS_SSL_PENDING}:
            domain_obj.status = CustomDomain.STATUS_SSL_PENDING
        domain_obj.save(update_fields=['ssl_status', 'status', 'updated_at'])
        notes.append((
            'warning',
            'DNS ownership verified. SSL provisioning requires the server-side '
            'domain provider to be configured by the platform operator.',
        ))
        return notes
    try:
        host_id, ssl_status = provider.create_custom_hostname(domain_obj.domain)
        domain_obj.provider = provider.name
        domain_obj.provider_host_id = host_id or domain_obj.provider_host_id
        domain_obj.ssl_status = ssl_status
        domain_obj.last_error = ''
        if ssl_status == CustomDomain.SSL_ACTIVE:
            domain_obj.ssl_verified_at = domain_obj.ssl_verified_at or timezone.now()
            domain_obj.status = CustomDomain.STATUS_ACTIVE
            domain_obj.activated_at = domain_obj.activated_at or timezone.now()
            notes.append(('success', 'SSL certificate is active. Your domain is live.'))
        else:
            domain_obj.status = CustomDomain.STATUS_SSL_PENDING
            notes.append((
                'info',
                'DNS verified. The SSL certificate is being provisioned and will '
                'activate automatically once issued.',
            ))
        domain_obj.save(update_fields=[
            'provider', 'provider_host_id', 'ssl_status', 'ssl_verified_at',
            'status', 'activated_at', 'last_error', 'updated_at',
        ])
    except ProviderError as exc:
        domain_obj.ssl_status = CustomDomain.SSL_FAILED
        domain_obj.last_error = str(exc)[:300]
        domain_obj.status = CustomDomain.STATUS_SSL_PENDING
        domain_obj.save(update_fields=['ssl_status', 'last_error', 'status', 'updated_at'])
        notes.append(('error', str(exc)))
    return notes


@seller_required
def custom_domain_view(request):
    profile = request.user.profile
    domain_obj = getattr(profile, 'custom_domain', None)
    provider = get_provider()
    verify_key = f'feature:domain-verify:{profile.pk}'
    if request.method == 'POST' and request.POST.get('action') in {'verify', 'retry'}:
        attempts = cache.get(verify_key, 0)
        if attempts >= 10:
            messages.error(request, 'Too many DNS verification checks. Try again later.')
            return redirect('custom_domain')
        cache.set(verify_key, attempts + 1, 3600)
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'remove':
            if domain_obj:
                if provider.is_configured() and domain_obj.provider_host_id:
                    try:
                        provider.delete_custom_hostname(domain_obj.provider_host_id)
                    except ProviderError:
                        logger.warning('Failed to remove provider hostname for %s', domain_obj.domain)
                domain_obj.delete()
                messages.success(request, 'Custom domain removed.')
            return redirect('custom_domain')
        if action in {'verify', 'retry'}:
            if not domain_obj or not can_use_custom_domain(profile):
                messages.error(request, 'An active Pro subscription and a saved domain are required.')
                return redirect('custom_domain')
            domain_obj.last_verification_at = timezone.now()
            domain_obj.status = CustomDomain.STATUS_VERIFYING
            domain_obj.save(update_fields=['last_verification_at', 'status', 'updated_at'])
            try:
                answers = dns.resolver.resolve(domain_obj.dns_record_name, 'TXT', lifetime=5)
                found = any(
                    domain_obj.dns_record_value in ''.join(str(value) for value in answer.strings)
                    for answer in answers
                )
            except Exception:
                found = False
                domain_obj.last_error = 'DNS lookup failed or the record is not visible yet.'
            if not found:
                domain_obj.is_verified = False
                domain_obj.status = CustomDomain.STATUS_PENDING_DNS
                domain_obj.last_error = domain_obj.last_error or 'The required DNS TXT record was not found.'
                domain_obj.save(update_fields=[
                    'is_verified', 'status', 'last_error', 'updated_at',
                ])
                messages.error(request, domain_obj.last_error)
                return redirect('custom_domain')
            domain_obj.is_verified = True
            domain_obj.verified_at = timezone.now()
            domain_obj.last_error = ''
            domain_obj.status = CustomDomain.STATUS_DNS_VERIFIED
            domain_obj.save(update_fields=[
                'is_verified', 'verified_at', 'status', 'last_error', 'updated_at',
            ])
            for level, note in _sync_provider_and_ssl(domain_obj):
                getattr(messages, level)(request, note)
            return redirect('custom_domain')
        domain = CustomDomain.normalize_domain(request.POST.get('domain', ''))
        if not can_use_custom_domain(profile):
            messages.error(request, 'Custom domains require an active Pro subscription.')
        elif not DOMAIN_RE.fullmatch(domain):
            messages.error(request, 'Enter a valid hostname, such as links.example.com (no paths or URLs).')
        else:
            try:
                with transaction.atomic():
                    changed = not domain_obj or domain_obj.domain != domain
                    if domain_obj:
                        domain_obj.domain = domain
                        domain_obj.is_verified = False
                        domain_obj.verified_at = None
                        domain_obj.ssl_verified_at = None
                        domain_obj.activated_at = None
                        domain_obj.ssl_status = CustomDomain.SSL_NOT_STARTED
                        domain_obj.status = CustomDomain.STATUS_PENDING_DNS
                        domain_obj.provider_host_id = ''
                        domain_obj.last_error = ''
                        if changed:
                            domain_obj.verification_token = uuid.uuid4()
                        domain_obj.save()
                    else:
                        domain_obj = CustomDomain.objects.create(
                            profile=profile, domain=domain, status=CustomDomain.STATUS_PENDING_DNS
                        )
                messages.success(request, 'Add the displayed DNS TXT record, then verify ownership.')
            except IntegrityError:
                messages.error(request, 'That domain is already assigned to another creator.')
    context = {
        'profile': profile,
        'domain_obj': domain_obj,
        'can_custom_domain': can_use_custom_domain(profile),
        'provider_configured': provider.is_configured(),
        'dns_target': provider.dns_target() if provider.is_configured() else '',
    }
    return render(request, 'accounts/custom_domain.html', context)


def resolve_custom_domain(request):
    host = request.get_host().split(':', 1)[0].lower().rstrip('.')
    if host in {'localhost', '127.0.0.1', 'testserver'} or host.endswith('.whosestore.com'):
        return None
    domain = (
        CustomDomain.objects.filter(domain=host, is_verified=True)
        .exclude(status__in=list(CustomDomain.BLOCKED_STATUSES))
        .select_related('profile')
        .first()
    )
    if domain and can_use_custom_domain(domain.profile):
        return domain.profile
    return None
