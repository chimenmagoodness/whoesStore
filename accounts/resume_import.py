import io
import json
import logging
import re
import urllib.error
import urllib.request
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

MAX_RESUME_BYTES = 10 * 1024 * 1024
MAX_RESUME_PAGES = 200

_URL_RE = re.compile(r'https?://[^\s|)\]]+')
_BARE_SOCIAL_RE = re.compile(
    r'(?:www\.)?(?:linkedin\.com/in/|github\.com/|twitter\.com/|x\.com/|instagram\.com/)[\w\-._]+',
    re.IGNORECASE,
)
_BULLET_RE = re.compile(r'^[\s•\-\*·▪◦]+')

_HEADINGS = {
    'SUMMARY': 'summary',
    'PROFESSIONAL SUMMARY': 'summary',
    'PROFILE': 'summary',
    'PROFESSIONAL PROFILE': 'summary',
    'OBJECTIVE': 'summary',
    'CAREER OBJECTIVE': 'summary',
    'ABOUT': 'summary',
    'ABOUT ME': 'summary',
    'SKILLS': 'skills',
    'TECHNICAL SKILLS': 'skills',
    'CORE SKILLS': 'skills',
    'CORE COMPETENCIES': 'skills',
    'COMPETENCIES': 'skills',
    'EXPERTISE': 'skills',
    'TECHNICAL EXPERTISE': 'skills',
    'EXPERIENCE': 'experience',
    'WORK EXPERIENCE': 'experience',
    'PROFESSIONAL EXPERIENCE': 'experience',
    'EMPLOYMENT': 'experience',
    'EMPLOYMENT HISTORY': 'experience',
    'WORK HISTORY': 'experience',
    'CAREER HISTORY': 'experience',
    'PROJECTS': 'projects',
    'PORTFOLIO': 'projects',
    'PORTFOLIO PROJECTS': 'projects',
    'PERSONAL PROJECTS': 'projects',
    'SELECTED PROJECTS': 'projects',
    'KEY PROJECTS': 'projects',
    'EDUCATION': 'other',
    'CERTIFICATIONS': 'other',
    'CERTIFICATES': 'other',
    'LANGUAGES': 'other',
    'INTERESTS': 'other',
    'REFERENCES': 'other',
    'AWARDS': 'other',
}


def extract_resume_text(uploaded_file):
    if not uploaded_file:
        return None, 'Choose a resume file to upload.'
    if uploaded_file.size > MAX_RESUME_BYTES:
        return None, 'Resume files must be 10 MB or smaller.'
    if uploaded_file.content_type != 'application/pdf' or not uploaded_file.name.lower().endswith('.pdf'):
        return None, 'Upload a PDF resume.'
    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
        raw_file = uploaded_file.read()
        try:
            uploaded_file.seek(0)
        except (OSError, ValueError):
            pass
        if not raw_file.startswith(b'%PDF-'):
            return None, 'The uploaded file is not a valid PDF.'
        reader = PdfReader(io.BytesIO(raw_file), strict=True)
        if reader.is_encrypted:
            return None, 'Password-protected PDFs are not supported.'
        if len(reader.pages) > MAX_RESUME_PAGES:
            return None, 'Resume PDFs are limited to 200 pages.'
        content = '\n'.join(page.extract_text() or '' for page in reader.pages).strip()
    except ImportError as exc:
        return None, f'PDF extraction is unavailable: {exc}'
    except Exception as exc:
        return None, f'Could not read the PDF: {exc}'
    if not content:
        return None, 'The resume PDF did not contain extractable text.'
    return content, None


def _valid_url(value):
    if not value:
        return ''
    value = str(value).strip().rstrip('.,;')
    try:
        parsed = urlparse(value)
    except ValueError:
        return ''
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        return ''
    return value[:500]


def _clean_line(line):
    return _BULLET_RE.sub('', line or '').strip()


def _normalize_fields(raw):
    raw = raw if isinstance(raw, dict) else {}
    skills = []
    for skill in raw.get('skills') or []:
        if not isinstance(skill, str):
            continue
        skill = skill.strip().strip('•·|,').strip()[:100]
        if skill and skill not in skills:
            skills.append(skill)
    experience = []
    for item in raw.get('experience') or []:
        if not isinstance(item, str):
            continue
        item = _clean_line(item)[:1000]
        if item:
            experience.append(item)
    projects = []
    for item in raw.get('projects') or []:
        if not isinstance(item, dict):
            continue
        title = str(item.get('title') or '').strip()[:160]
        url = _valid_url(item.get('url') or '')
        description = str(item.get('description') or '').strip()[:1000]
        if title and url and '|' not in title and '|' not in url and '|' not in description:
            projects.append({'title': title, 'url': url, 'description': description})
    display_name = str(raw.get('display_name') or '').strip()[:100]
    first_name = str(raw.get('first_name') or '').strip()[:100]
    last_name = str(raw.get('last_name') or '').strip()[:100]
    if display_name and not first_name and not last_name:
        parts = display_name.split()
        if len(parts) >= 2:
            first_name = parts[0]
            last_name = ' '.join(parts[1:])
    return {
        'first_name': first_name,
        'last_name': last_name,
        'display_name': display_name,
        'bio': str(raw.get('bio') or '').strip()[:500],
        'skills': skills[:30],
        'experience': experience[:20],
        'portfolio_projects': projects[:10],
        'website': _valid_url(raw.get('website') or ''),
        'twitter': str(raw.get('twitter') or '').strip().lstrip('@')[:100],
        'instagram': str(raw.get('instagram') or '').strip().lstrip('@')[:100],
    }


def _find_urls(text):
    urls = []
    for match in _URL_RE.finditer(text or ''):
        url = _valid_url(match.group(0))
        if url:
            urls.append(url)
    for match in _BARE_SOCIAL_RE.finditer(text or ''):
        url = _valid_url('https://' + match.group(0))
        if url and url not in urls:
            urls.append(url)
    return urls


def _social_fields(urls):
    website = ''
    twitter = ''
    instagram = ''
    github = ''
    linkedin = ''
    generic = ''
    for url in urls:
        parsed = urlparse(url)
        host = (parsed.netloc or '').lower().removeprefix('www.').removeprefix('m.')
        segments = [segment for segment in parsed.path.split('/') if segment]
        if host in ('twitter.com', 'x.com'):
            if segments and not twitter:
                twitter = segments[0].lstrip('@')[:100]
        elif host == 'instagram.com':
            if segments and not instagram:
                instagram = segments[0].lstrip('@')[:100]
        elif host == 'github.com':
            if not github:
                github = url
        elif host == 'linkedin.com':
            if not linkedin:
                linkedin = url
        elif not generic:
            generic = url
    website = generic or github or linkedin
    return website, twitter, instagram


def _heuristic_parse(text):
    lines = (_clean_line(line) for line in (text or '').splitlines())
    sections = {'summary': [], 'skills': [], 'experience': [], 'projects': [], 'other': []}
    header_lines = []
    current = None
    for line in lines:
        if not line:
            continue
        stripped = line.rstrip(':').strip()
        heading_key = _HEADINGS.get(re.sub(r'[^A-Z ]', '', stripped.upper()).strip())
        inline_rest = ''
        if heading_key is None and ':' in line:
            prefix, _, rest = line.partition(':')
            candidate = _HEADINGS.get(re.sub(r'[^A-Z ]', '', prefix.upper()).strip())
            if candidate:
                heading_key = candidate
                inline_rest = rest.strip()
        if heading_key is not None:
            current = heading_key
            if inline_rest:
                sections[current].append(inline_rest)
            continue
        if current is None:
            header_lines.append(line)
        else:
            sections[current].append(line)

    display_name = ''
    for line in header_lines[:4]:
        words = line.split()
        if not (2 <= len(words) <= 5) or len(line) > 60:
            continue
        if '@' in line or 'http' in line.lower() or '|' in line or any(ch.isdigit() for ch in line):
            continue
        if not all(re.match(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'\-]*", word) for word in words):
            continue
        if re.sub(r'[^A-Z ]', '', line.upper()).strip() in _HEADINGS or line.upper() in ('CURRICULUM VITAE', 'RESUME', 'CV'):
            continue
        display_name = line
        break

    skills = []
    for line in sections['skills']:
        for part in re.split(r'[,•·|]', line):
            skill = part.strip().strip('•·|,').strip()[:100]
            if skill and skill not in skills:
                skills.append(skill)

    projects = []
    pending_title = ''
    pending_desc = ''
    for line in sections['projects']:
        urls = _find_urls(line)
        url = urls[0] if urls else ''
        if url:
            before, _, after = line.partition(url)
            title = before.strip(' -:|') or pending_title
            description = after.strip(' -:|') or pending_desc
            if title:
                projects.append({'title': title, 'url': url, 'description': description})
            pending_title = ''
            pending_desc = ''
        elif not pending_title:
            pending_title = line
        elif not pending_desc:
            pending_desc = line
        else:
            pending_desc = f'{pending_desc} {line}'

    website, twitter, instagram = _social_fields(_find_urls(text))
    bio = ' '.join(sections['summary']).strip()[:500]
    return _normalize_fields({
        'display_name': display_name,
        'bio': bio,
        'skills': skills,
        'experience': sections['experience'],
        'projects': projects,
        'website': website,
        'twitter': twitter,
        'instagram': instagram,
    })


def _gemini_api_key_for(profile):
    if profile is None:
        return ''
    try:
        from chat.credentials import decrypt_gemini_api_key
        from chat.models import ProfessionalAIConfig
        config = ProfessionalAIConfig.objects.filter(profile=profile).first()
        if not config or not config.gemini_api_key_encrypted:
            return ''
        return decrypt_gemini_api_key(config.gemini_api_key_encrypted)
    except Exception:
        logger.warning('Could not load a Gemini API key for resume import (profile %s).', getattr(profile, 'pk', None))
        return ''


def _parse_with_gemini(text, profile):
    from django.conf import settings
    api_key = _gemini_api_key_for(profile)
    if not api_key:
        return None
    model = getattr(settings, 'GEMINI_MODEL', 'gemini-3.5-flash-lite').strip() or 'gemini-3.5-flash-lite'
    prompt = (
        'Extract portfolio profile fields from this resume. Reply with JSON only (no markdown) with keys: '
        'first_name, last_name, display_name, bio (a professional summary of at most 500 characters), '
        'skills (list of strings), experience (list of strings, one per role or achievement), '
        'projects (list of objects with title, url, description; only include projects that have a real '
        'http(s) link in the resume), website (the main personal/portfolio URL or ""), '
        'twitter (handle without @ or ""), instagram (handle without @ or ""). '
        'Use "" or [] for anything missing. Resume:\n---\n' + (text or '')[:12000]
    )
    payload = {'contents': [{'parts': [{'text': prompt}]}]}
    req = urllib.request.Request(
        f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent',
        data=json.dumps(payload).encode(),
        headers={'Content-Type': 'application/json', 'x-goog-api-key': api_key},
        method='POST',
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            result = json.loads(response.read().decode())
        reply = result['candidates'][0]['content']['parts'][0]['text'].strip()
    except Exception:
        logger.warning('Gemini resume extraction failed; falling back to built-in parsing.', exc_info=True)
        return None
    if reply.startswith('```'):
        reply = re.sub(r'^```(?:json)?\s*|\s*```$', '', reply)
    try:
        parsed = json.loads(reply)
    except ValueError:
        logger.warning('Gemini resume extraction returned non-JSON; falling back to built-in parsing.')
        return None
    if not isinstance(parsed, dict):
        return None
    return _normalize_fields(parsed)


def parse_resume_fields(text, profile=None):
    ai_fields = _parse_with_gemini(text, profile)
    if ai_fields is not None:
        return ai_fields
    return _heuristic_parse(text)


def suggest_custom_instructions(text):
    """Create editable AI guidance grounded in the structured contents of a resume."""
    fields = _heuristic_parse(text or '')
    details = []
    if fields['bio']:
        details.append(f"Professional summary: {fields['bio']}")
    if fields['skills']:
        details.append('Skills: ' + ', '.join(fields['skills'][:12]))
    if fields['experience']:
        details.append('Experience: ' + '; '.join(fields['experience'][:5]))
    if fields['portfolio_projects']:
        details.append('Projects: ' + '; '.join(
            f"{project['title']}: {project['description']}".rstrip(': ')
            for project in fields['portfolio_projects'][:5]
        ))

    instruction = (
        'Use my uploaded resume as the source of truth when answering questions about my career. '
        'Emphasize relevant strengths and explain experience in clear, visitor-friendly language. '
        'Do not invent qualifications, employers, dates, achievements, or project details that are not in the resume. '
        'If the resume does not contain the requested detail, say so and offer to connect the visitor with me.'
    )
    if details:
        instruction += '\n\nResume details to emphasize:\n' + '\n'.join(details)
    return instruction[:2000]
