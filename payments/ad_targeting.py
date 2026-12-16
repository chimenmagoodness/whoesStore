import re


MAX_KEYWORDS_PER_CAMPAIGN = 20
MAX_KEYWORD_LENGTH = 80


def parse_keyword_list(value):
    keywords = []
    seen = set()
    for raw_keyword in re.split(r'[,\n]', value or ''):
        keyword = ' '.join(raw_keyword.casefold().split())
        if not keyword or keyword in seen:
            continue
        if len(keyword) > MAX_KEYWORD_LENGTH:
            raise ValueError(f'Keywords must be {MAX_KEYWORD_LENGTH} characters or fewer.')
        keywords.append(keyword)
        seen.add(keyword)
    if len(keywords) > MAX_KEYWORDS_PER_CAMPAIGN:
        raise ValueError(f'Use no more than {MAX_KEYWORDS_PER_CAMPAIGN} keywords in each list.')
    return keywords


def _tokens(value):
    return re.findall(r'[\w]+', value.casefold())


def _keyword_matches(keyword_tokens, query_tokens, match_type):
    if not keyword_tokens:
        return False
    if match_type == 'exact':
        return query_tokens == keyword_tokens
    if match_type == 'phrase':
        return any(
            query_tokens[index:index + len(keyword_tokens)] == keyword_tokens
            for index in range(len(query_tokens) - len(keyword_tokens) + 1)
        )
    return all(token in query_tokens for token in keyword_tokens)


def campaign_matches_search(campaign, query):
    query_tokens = _tokens(query)
    if not query_tokens:
        return False

    negative_keywords = getattr(campaign, 'negative_keywords', [])
    negative_match_type = getattr(campaign, 'negative_match_type', 'phrase')
    for keyword in negative_keywords:
        negative_tokens = _tokens(keyword)
        if _keyword_matches(negative_tokens, query_tokens, negative_match_type):
            return False

    target_keywords = getattr(campaign, 'target_keywords', [])
    keyword_match_type = getattr(campaign, 'keyword_match_type', 'broad')
    return any(
        _keyword_matches(keyword_tokens, query_tokens, keyword_match_type)
        for keyword_tokens in (_tokens(keyword) for keyword in target_keywords)
    )
