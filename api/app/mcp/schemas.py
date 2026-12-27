"""Typed Pydantic output schemas for the 8 Twiggy Genie MCP tools.

Note: Restaurant `description` is intentionally excluded from all schemas so
prompt injections embedded in catalog text can never reach an LLM.
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class SafeRestaurant(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    open_now: bool
    price_band: int
    eta_minutes: int | None = None
    distance_km: float | None = None
    closed_reason: str | None = None


class SafeDish(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float
    eta_minutes: int | None = None
    allowed_for_profile: bool | None = None


class SearchRestaurantItem(SafeRestaurant):
    matching_dish_count: int = 0
    sample_safe_dishes: list[SafeDish] = Field(default_factory=list)


class SearchRestaurantsOutput(BaseModel):
    city: str
    total_matches: int
    restaurants: list[SearchRestaurantItem]


class GetMenuOutput(BaseModel):
    restaurant: SafeRestaurant
    dishes: list[SafeDish]
    excluded_unsafe_count: int
    user_diet: str
    user_allergens: list[str]


class CartItemOut(SafeDish):
    quantity: int
    line_total: int


class CartOutput(BaseModel):
    cart_id: str
    restaurant: SafeRestaurant | None = None
    items: list[CartItemOut]
    item_count: int
    subtotal: int
    delivery_fee: int
    total: int
    eta_minutes: int | None = None
    delivery_address: str
    over_budget: bool
    user_budget: int | None = None
    requires_high_value_confirm: bool


class PreviewOrderItem(BaseModel):
    dish_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    unit_price: int
    quantity: int
    line_total: int


class PreviewOrderOutput(BaseModel):
    confirmation_id: str
    restaurant: SafeRestaurant
    items: list[PreviewOrderItem]
    subtotal: int
    delivery_fee: int
    total: int
    eta_minutes: int
    delivery_address: str
    over_budget: bool
    user_budget: int | None = None
    requires_high_value_confirm: bool
    high_value_threshold: int
    warnings: list[str]
    expires_at: str


class OrderItemOut(BaseModel):
    dish_id: str
    dish_name: str
    veg_type: str
    jain_friendly: bool
    unit_price: int
    quantity: int
    line_total: int


class OrderEventOut(BaseModel):
    from_status: str | None = None
    to_status: str
    note: str
    created_at: str


class OrderRestaurantRef(BaseModel):
    id: str
    name: str | None = None
    city: str | None = None
    cuisine: str | None = None
    rating: float | None = None
    open_hours: str | None = None
    is_open: bool | None = None
    open_now: bool | None = None
    price_band: int | None = None
    lat: float | None = None
    lng: float | None = None


class OrderOutput(BaseModel):
    order_id: str
    order_code: str
    restaurant: OrderRestaurantRef
    status: str
    cancellable: bool
    delivery_address: str
    subtotal: int
    delivery_fee: int
    total: int
    eta_minutes: int
    placed_at: str
    status_updated_at: str
    items: list[OrderItemOut]
    events: list[OrderEventOut]
