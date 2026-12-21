"""Small helpers shared by routers."""
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated

from pydantic import Field

Money = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=4)]
Qty = Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=4)]
Percent = Annotated[Decimal, Field(ge=0, le=100, max_digits=5, decimal_places=2)]
ZERO = Decimal("0")


def money(v: Decimal) -> Decimal:
    """Round to the 4 decimals the database stores."""
    return v.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def plain(row) -> dict:
    """Row -> JSON-friendly dict. Decimals become strings so no precision is lost."""
    return {k: (str(v) if isinstance(v, Decimal) else v) for k, v in dict(row).items()}


def fmt_qty(v: Decimal) -> str:
    """Decimal('60.0000') -> '60', Decimal('2.5000') -> '2.5' (for messages people read)."""
    return format(v.normalize(), "f")


def fmt_money(v: Decimal) -> str:
    return f"{v:,.2f}"
