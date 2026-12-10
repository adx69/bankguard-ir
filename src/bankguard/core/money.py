"""Money is always integer paise."""

from decimal import Decimal, InvalidOperation


def rupees_to_paise(text: str) -> int:
    try:
        value = Decimal(text)
    except (InvalidOperation, TypeError) as exc:
        raise ValueError(f"not an amount: {text!r}") from exc
    paise = value * 100
    if not value.is_finite() or paise != paise.to_integral_value():
        raise ValueError(f"amount has sub-paise precision: {text!r}")
    if paise <= 0:
        raise ValueError("amount must be positive")
    return int(paise)


def show(paise: int | None) -> str:
    """Indian digit grouping: 4999900 -> '₹49,999.00'."""
    if paise is None:
        return "not recorded"
    whole, frac = divmod(int(paise), 100)
    digits = str(whole)
    head, tail = digits[:-3], digits[-3:]
    while head:
        tail = f"{head[-2:]},{tail}"
        head = head[:-2]
    return f"₹{tail}.{frac:02d}"
