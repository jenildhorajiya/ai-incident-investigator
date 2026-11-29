"""HTTP contracts shared by the demo services."""

from typing import Annotated, Literal

from pydantic import BaseModel, Field


class CheckoutRequest(BaseModel):
    sku: Annotated[str, Field(min_length=1, max_length=40, pattern=r"^[a-zA-Z0-9_-]+$")]
    quantity: Annotated[int, Field(strict=True, ge=1, le=10)]


class InventoryResponse(BaseModel):
    available: Literal[True]
    unit_price_cents: Annotated[int, Field(strict=True, gt=0)]


class PaymentRequest(BaseModel):
    amount_cents: Annotated[int, Field(strict=True, gt=0)]


class PaymentResponse(BaseModel):
    status: Literal["authorized"]


class CheckoutResponse(BaseModel):
    status: Literal["confirmed"]
    total_cents: Annotated[int, Field(strict=True, gt=0)]
