"""Export all SQLAlchemy models so metadata registration is automatic."""
from app.models.cart import Cart, CartItem
from app.models.catalog import Dish, Restaurant
from app.models.chat import ChatMessage, ChatSession
from app.models.order import Order, OrderConfirmation, OrderEvent, OrderItem
from app.models.user import ApiToken, User

__all__ = [
    "User",
    "ApiToken",
    "Restaurant",
    "Dish",
    "Cart",
    "CartItem",
    "OrderConfirmation",
    "Order",
    "OrderItem",
    "OrderEvent",
    "ChatSession",
    "ChatMessage",
]
