"""What a sum of money looks like to the founder reading it.

A label, never a conversion. An account that bills in rupees is reported in rupees; no
figure is ever restated in another currency, because nothing here knows an exchange rate
and a silently converted number is worse than an unlabelled one.

This lives on its own because the same question is asked from two unrelated places - the
form that asks a founder for a budget, and the report that tells them what was spent - and
they were each answering it separately. One of them answered it wrong: the funnel report
formatted an INR account's spend and revenue with a hard-coded "$", so the summary the
founder read said dollars about rupees. That is not a rounding error, it is a wrong number
by roughly ninety times, printed with confidence.
"""

#: Anything not listed shows as its own code, which is still correct - "PLN 400" reads
#: fine. Guessing a symbol would not.
SYMBOL = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£",
          "JPY": "¥", "AUD": "A$", "CAD": "C$", "SGD": "S$", "AED": "AED"}


def symbol(code: str | None) -> str:
    """The symbol for a currency code, or the code itself. Empty stays empty."""
    c = (code or "").strip().upper()
    return SYMBOL.get(c, c)


def money(amount, code: str | None, *, decimals: int = 2) -> str:
    """A figure wearing its currency: 5000 + INR -> "₹5,000.00".

    With no known currency the number is returned bare rather than dressed in a
    default one - an unlabelled figure is read in the founder's own currency, which
    is the right answer. Only a WRONG label is worse than none.
    """
    try:
        n = format(float(amount or 0), f",.{decimals}f")
    except (TypeError, ValueError):
        return str(amount)
    sym = symbol(code)
    if not sym:
        return n
    return f"{sym}{n}" if len(sym) == 1 or sym.endswith("$") else f"{sym} {n}"
