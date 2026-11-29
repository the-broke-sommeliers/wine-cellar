from collections import defaultdict
from decimal import Decimal

from django.conf import settings
from django.utils.formats import number_format


def format_money(amount, currency, places="0.00"):
    symbol = settings.CURRENCY_SYMBOLS.get(currency, currency)
    value = Decimal(amount).quantize(Decimal(places))
    return f"{number_format(value, use_l10n=True)}{symbol}"


def format_totals(totals, places="0.00"):
    """``{currency: amount}`` as e.g. "12,00€ / 15,00$"."""
    return " / ".join(
        format_money(amount, currency, places)
        for currency, amount in sorted(totals.items())
    )


def average_price(rows):
    """Unweighted mean, per currency, of each vintage's average bottle price.

    ``rows``: iterable of ``(vintage_id, price, currency)``. Returns a
    formatted string or None."""
    per_vintage = defaultdict(list)
    for vintage_id, price, currency in rows:
        if price is not None:
            per_vintage[(currency, vintage_id)].append(price)
    if not per_vintage:
        return None
    by_currency = defaultdict(list)
    for (currency, _vintage_id), prices in per_vintage.items():
        by_currency[currency].append(sum(prices) / len(prices))
    return format_totals(
        {currency: sum(avgs) / len(avgs) for currency, avgs in by_currency.items()}
    )
