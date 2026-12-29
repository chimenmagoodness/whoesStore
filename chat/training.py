import io
import re
import hashlib

from django.conf import settings
from pypdf import PdfReader

from .models import StoreFAQ, StoreKnowledgeSource, ProfessionalKnowledgeDocument


TRAINING_PDF_TITLE = 'Clothing & Perfume Store AI Training'


def _training_pdf_path():
    return settings.BASE_DIR / 'whosestore_clothing_perfume_ai_faq_training.pdf'


def extract_training_pdf():
    path = _training_pdf_path()
    if not path.is_file():
        return ''
    reader = PdfReader(io.BytesIO(path.read_bytes()), strict=True)
    if reader.is_encrypted:
        return ''
    return '\n'.join((page.extract_text() or '').strip() for page in reader.pages).strip()


def _placeholder_answers(profile):
    user = getattr(profile, 'user', None)
    user_email = getattr(user, 'email', '') or ''
    store_hours = profile.store_hours or 'not currently listed'
    location = profile.store_location or 'not currently listed'
    contact_email = (
        profile.store_contact_email or user_email or 'not currently listed'
    )
    policy_text = (profile.store_policies or '').strip()
    return_policy = policy_text or 'not currently verified'
    exchange_policy = policy_text or 'not currently verified'
    cancellation_policy = policy_text or 'not currently verified'
    return_window = 'not currently verified'
    window_match = re.search(
        r'(?i)(\d+\s*(?:day|days|week|weeks|month|months)[^.;]*)',
        policy_text,
    )
    if window_match:
        return_window = window_match.group(1).strip()
    privacy_link = getattr(profile, 'store_privacy_policy_url', '') or 'not currently verified'
    # Derive the store's main product category from its active products.
    store_category = 'not currently listed'
    try:
        from products.models import Product
        main_cat = (
            Product.objects.filter(profile=profile, is_active=True)
            .exclude(category='other')
            .order_by('-created_at')
            .values_list('category', flat=True)
            .first()
        )
        if main_cat:
            store_category = dict(Product.CATEGORY_CHOICES).get(main_cat, main_cat)
    except Exception:
        store_category = 'not currently listed'
    return {
        '{STORE_NAME}': profile.store_name or profile.display_name or getattr(user, 'username', 'this store'),
        '{STORE_USERNAME}': profile.username_slug or 'this store',
        '{STORE_DESCRIPTION}': profile.store_description or profile.bio or 'not currently listed',
        '{STORE_ANNOUNCEMENT}': profile.store_announcement if profile.store_announcement_active else 'not currently listed',
        '{STORE_LOCATION}': location,
        '{STORE_CONTACT_EMAIL}': contact_email,
        '{STORE_PHONE}': profile.store_phone or 'not currently listed',
        '{STORE_HOURS}': store_hours,
        '{STORE_CURRENCY}': profile.store_currency or 'not currently listed',
        '{STORE_CATEGORY}': store_category,
        '{EXCHANGE_POLICY}': exchange_policy,
        '{RETURN_POLICY}': return_policy,
        '{CANCELLATION_POLICY}': cancellation_policy,
        '{RETURN_WINDOW}': return_window,
        '{PRIVACY_POLICY_LINK}': privacy_link,
    }


_PLACEHOLDER_PHRASES = {
    'not currently listed',
    'not currently verified',
}


def _has_real_info(answer):
    """Return True if the answer contains something beyond placeholder phrases."""
    lowered = answer.casefold()
    for phrase in _PLACEHOLDER_PHRASES:
        lowered = lowered.replace(phrase, '')
    # Strip leftover placeholder braces and punctuation.
    lowered = re.sub(r'\{[A-Z_]+\}', '', lowered)
    lowered = re.sub(r'[^a-z0-9\s]', ' ', lowered)
    return bool(re.sub(r'\s+', '', lowered))


def replace_training_placeholders(text, profile):
    replacements = _placeholder_answers(profile)
    for placeholder, value in replacements.items():
        text = text.replace(placeholder, value)
    return re.sub(r'\{[A-Z_]+\}', 'not currently verified', text)


def parse_training_faqs(text, profile):
    pattern = re.compile(
        r'(?m)^\s*(\d{1,3})\.\s+(.*?)\s*\n\s*Answer:\s*(.*?)(?=^\s*\d{1,3}\.\s+|\Z)',
        re.DOTALL,
    )
    faqs = []
    seen = set()
    for _number, question, answer in pattern.findall(text):
        question = re.sub(r'\s+', ' ', question).strip()
        answer = re.sub(r'\s+', ' ', answer).strip()
        answer = replace_training_placeholders(answer, profile)
        key = re.sub(r'\s+', ' ', question).strip().casefold()
        if not question or not answer or key in seen:
            continue
        seen.add(key)
        # Keep the FAQ active if it carries at least some real seller info.
        is_active = _has_real_info(answer)
        faqs.append((question[:300], answer[:3000], is_active))
    return faqs


def ingest_clothing_perfume_training(profile):
    content = extract_training_pdf()
    if not content:
        return None, 0

    digest = __import__('hashlib').sha256(content.encode('utf-8')).hexdigest()
    source = StoreKnowledgeSource.objects.filter(
        seller=profile,
        content_hash=digest,
    ).first()
    if not source:
        source = StoreKnowledgeSource.objects.create(
            seller=profile,
            title=TRAINING_PDF_TITLE,
            source_type='pdf',
            source_filename='whosestore_clothing_perfume_ai_faq_training.pdf',
            content=content,
            content_hash=digest,
        )

    seeded = 0
    for question, answer, is_active in parse_training_faqs(content, profile):
        faq, created = StoreFAQ.objects.get_or_create(
            seller=profile,
            knowledge_source=source,
            question=question,
            defaults={
                'answer': answer,
                'is_active': is_active,
            },
        )
        if created:
            seeded += 1
    return source, seeded


def install_professional_knowledge(profile):
    """Generate structured, account-specific knowledge documents for a professional profile.

    Retrieves actual profile information (bio, skills, experience, education,
    portfolio projects, services, pricing, hiring preferences) and organizes it
    into ProfessionalKnowledgeDocument records, one per category. Replaces any
    existing documents for the same profile/category/title to keep knowledge
    current when the profile is updated.
    """
    if getattr(profile, 'account_type', '') != 'professional':
        return 0

    documents = []

    # Biography
    bio = (profile.bio or '').strip()
    if bio:
        documents.append(('biography', 'Professional Biography', bio, 'profile.bio'))

    # Skills
    skills = (profile.skills or '').strip()
    if skills:
        documents.append(('skills', 'Skills and Strengths', skills, 'profile.skills'))

    # Experience
    experience = (profile.experience or '').strip()
    if experience:
        documents.append(('experience', 'Professional Experience', experience, 'profile.experience'))

    # Education
    education = (profile.education or '').strip()
    if education:
        documents.append(('education', 'Education and Qualifications', education, 'profile.education'))

    # Portfolio projects
    projects = (profile.portfolio_projects or '').strip()
    if projects:
        documents.append(('portfolio_projects', 'Portfolio Projects', projects, 'profile.portfolio_projects'))

    # Services
    services = (profile.services or '').strip()
    if services:
        documents.append(('services', 'Services Offered', services, 'profile.services'))

    # Hiring / availability
    hiring_parts = []
    if profile.is_hiring:
        hiring_parts.append('This professional is currently available for work and open to new opportunities.')
    if profile.display_name:
        hiring_parts.append(f'Professional name: {profile.display_name}.')
    if profile.username_slug:
        hiring_parts.append(f'Profile: @{profile.username_slug}.')
    if hiring_parts:
        documents.append(('hiring', 'Hiring and Availability', '\n'.join(hiring_parts), 'profile.is_hiring + metadata'))

    installed = 0
    for category, title, content, source_ref in documents:
        content_hash = hashlib.sha256(content.encode('utf-8')).hexdigest()
        obj, created = ProfessionalKnowledgeDocument.objects.update_or_create(
            profile=profile,
            category=category,
            title=title,
            defaults={
                'content': content,
                'source_reference': source_ref,
                'content_hash': content_hash,
            },
        )
        installed += 1

    return installed
