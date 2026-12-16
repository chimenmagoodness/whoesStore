"""Pure scoring primitives: confidence ratings, normalization, blending.

All functions are deterministic and side-effect free so they are easy to test
and reproduce from stored inputs.
"""

import math

# Bayesian prior weight (pseudo-review count) for confidence-adjusted ratings.
DEFAULT_PRIOR_WEIGHT = 5.0


def bayesian_rating(average, count, prior, weight=DEFAULT_PRIOR_WEIGHT):
    """Confidence-adjusted rating.

    Shrinks a low-count average toward the global prior so a single 5-star
    review cannot outrank hundreds of consistently positive reviews.
    """
    count = count or 0
    if count <= 0:
        return float(prior)
    weight = max(weight, 0.0)
    return (count / (count + weight)) * float(average) + (weight / (count + weight)) * float(prior)


def log_normalize(value, max_value):
    """Log-scale normalization to 0..1 relative to the group maximum."""
    value = max(float(value or 0), 0.0)
    max_value = max(float(max_value or 0), 0.0)
    if max_value <= 0:
        return 0.0
    return math.log1p(value) / math.log1p(max_value)


def normalize_group(values):
    """Return a dict id->normalized 0..1 using log normalization vs group max."""
    max_value = max((float(v or 0) for v in values.values()), default=0.0)
    return {key: log_normalize(val, max_value) for key, val in values.items()}


def blend(components, weights):
    """Weighted blend of normalized components (each 0..1) scaled to 0..100.

    Weights are fractions; missing weights default to 0. The result is bounded
    to 0..100 and reproducible.
    """
    total_weight = sum(weights.values()) or 1.0
    score = 0.0
    for key, weight in weights.items():
        score += (components.get(key, 0.0) or 0.0) * (weight / total_weight)
    return round(max(0.0, min(1.0, score)) * 100.0, 4)


# ── Geography ────────────────────────────────────────────────────────────────

# ISO-2 country codes treated as Africa for regional leaderboards. Extended as
# the platform's supported markets grow (Paystack markets: NG, GH, KE, ZA).
AFRICA_COUNTRIES = {
    'DZ', 'AO', 'BJ', 'BW', 'BF', 'BI', 'CM', 'CV', 'CF', 'TD', 'KM', 'CG',
    'CD', 'CI', 'DJ', 'EG', 'GQ', 'ER', 'SZ', 'ET', 'GA', 'GM', 'GH', 'GN',
    'GW', 'KE', 'LS', 'LR', 'LY', 'MG', 'MW', 'ML', 'MR', 'MU', 'MA', 'MZ',
    'NA', 'NE', 'NG', 'RW', 'ST', 'SN', 'SC', 'SL', 'SO', 'ZA', 'SS', 'SD',
    'TZ', 'TG', 'TN', 'UG', 'ZM', 'ZW',
}


def is_africa(country_code):
    return (country_code or '').upper() in AFRICA_COUNTRIES


def is_nigeria(country_code):
    return (country_code or '').upper() == 'NG'