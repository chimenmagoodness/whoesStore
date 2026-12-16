from decimal import Decimal, ROUND_CEILING

MIN_CPC_NGN = Decimal('20')
MIN_AD_NGN = Decimal('10000')


def minimum_cpc_for(min_ad_amount):
    """NGN 20 expressed in the same currency as `min_ad_amount` (the NGN 10,000 minimum, converted)."""
    if not min_ad_amount:
        return None
    return (Decimal(min_ad_amount) * MIN_CPC_NGN / MIN_AD_NGN).quantize(Decimal('0.01'), rounding=ROUND_CEILING)