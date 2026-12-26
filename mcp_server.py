"""Authenticated Streamable HTTP adapter for the shared Twiggy commerce service."""
import os
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Literal

from fastapi.responses import JSONResponse
from jsonschema import Draft202012Validator
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel
from starlette.datastructures import Headers
from starlette.concurrency import run_in_threadpool

hosts = ["localhost:*", "127.0.0.1:*", "[::1]:*", "localhost", "127.0.0.1"]
hosts.extend(h.strip() for h in os.getenv("TWIGGY_ALLOWED_HOSTS", "").split(",") if h.strip())
server = FastMCP("Twiggy", stateless_http=True, json_response=True,
                 transport_security=TransportSecuritySettings(
                     enable_dns_rebinding_protection=True, allowed_hosts=hosts,
                     allowed_origins=[f"{scheme}://{host}" for scheme in ("http","https") for host in hosts]))
identity = ContextVar("twiggy_identity")
_execute = None
_input_validators = {}


class Dish(BaseModel):
    dish_id: str
    name: str
    restaurant_id: str
    price: float
    diet: str
    jain: bool
    allergens: list[str] | None
    spice: int
    eta: int
    rating: float


class Item(Dish):
    quantity: int


class Restaurant(BaseModel):
    restaurant_id: str
    name: str
    city: str
    cuisine: str
    rating: float
    dishes: list[Dish]


class Search(BaseModel):
    restaurants: list[Restaurant]


class Menu(BaseModel):
    dishes: list[Dish]


class Cart(BaseModel):
    items: list[Item]
    total: float


class Preview(Cart):
    confirmation_id: str
    expires_at: float
    requires_extra_confirmation: bool


class Order(Cart):
    order_id: str
    status: str


async def invoke(name, args, model):
    values = {key: value for key, value in args.items() if value is not None}
    result = await run_in_threadpool(_execute, identity.get(), name, values)
    return model.model_validate(result)


@server.tool()
async def search_restaurants(query: str | None = None, cuisine: str | None = None,
                             max_price: float | None = None, min_rating: float | None = None,
                             max_eta: int | None = None, min_spice: int | None = None,
                             max_spice: int | None = None, diet: str | None = None,
                             allergens: list[str] | None = None) -> Search:
    """Find open restaurants and eligible dishes in the user's city.

    The saved diet and allergies apply automatically. Query is a literal name or cuisine
    substring. Omit it when searching for any eligible dish. Diet values are veg, jain,
    eggetarian and nonveg. Use min_spice and max_spice for the 0–5 spice scale.
    """
    return await invoke("search_restaurants", locals(), Search)


@server.tool()
async def get_menu(restaurant_id: str) -> Menu:
    """Fetch eligible dishes for one restaurant."""
    return await invoke("get_menu", locals(), Menu)


@server.tool()
async def add_to_cart(dish_id: str, quantity: int = 1,
                      operation: Literal["add", "set", "swap"] = "add",
                      replace_dish_id: str | None = None, budget: float | None = None,
                      approved_total: float | None = None, diet: str | None = None,
                      allergens: list[str] | None = None, max_eta: int | None = None,
                      max_unit_price: float | None = None, expected_quantity: int | None = None) -> Cart:
    """Edit cart. Supply approved_total only after user approves that exact over-budget total."""
    return await invoke("add_to_cart", locals(), Cart)


@server.tool()
async def view_cart() -> Cart:
    """Read the authenticated user's current items and total."""
    return await invoke("view_cart", {}, Cart)


@server.tool()
async def preview_order() -> Preview:
    """Preview checkout and obtain a time-limited confirmation for this cart."""
    return await invoke("preview_order", {}, Preview)


@server.tool()
async def place_order(confirmation_id: str, confirm_high_value: bool = False) -> Order:
    """Place a previewed order after user confirmation. High-value orders need additional approval."""
    return await invoke("place_order", locals(), Order)


@server.tool()
async def track_order(order_id: str) -> Order:
    """Get the current status of an order owned by the authenticated user."""
    return await invoke("track_order", locals(), Order)


@server.tool()
async def cancel_order(order_id: str) -> Order:
    """Cancel an eligible order owned by the authenticated user."""
    return await invoke("cancel_order", locals(), Order)


@asynccontextmanager
async def lifespan(app):
    _input_validators.update({
        tool.name: Draft202012Validator(tool.inputSchema)
        for tool in await server.list_tools()
    })
    async with server.session_manager.run():
        yield


def validate_rest_args(action, args):
    validator = _input_validators.get(action)
    if validator is None:
        raise ValueError("Unknown tool")
    if not validator.is_valid(args):
        raise ValueError("Invalid arguments for " + action)


def install(app, authenticate, execute):
    global _execute
    _execute = execute
    transport = server.streamable_http_app()

    class AuthenticatedTransport:
        async def __call__(self, scope, receive, send):
            scheme, _, token = Headers(scope=scope).get("authorization", "").partition(" ")
            user = None
            if scheme.lower() == "bearer" and token:
                user = await run_in_threadpool(authenticate, token)
            if user is None:
                response = JSONResponse({"detail": "Valid bearer token required"}, status_code=401,
                                        headers={"WWW-Authenticate": "Bearer"})
                return await response(scope, receive, send)
            marker = identity.set(user)
            try:
                await transport(scope, receive, send)
            finally:
                identity.reset(marker)

    app.add_route("/mcp", AuthenticatedTransport(), methods=["GET", "POST", "DELETE"])
