"""Exercise the public contest catalogue with a fresh user. Never place an order."""
import asyncio
import sys

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


async def check(origin):
    profile = {"city": "Hyderabad", "diet": "veg", "allergens": [], "budget": 500}
    async with httpx.AsyncClient(timeout=120) as client:
        response = await client.post(origin + "/api/eval/token", json=profile)
        response.raise_for_status()
        headers = {"Authorization": "Bearer " + response.json()["token"]}

    async with streamablehttp_client(origin + "/mcp", headers=headers) as (reader, writer, _):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            tools = {tool.name for tool in (await session.list_tools()).tools}
            print("Available tools:", ", ".join(sorted(tools)))
            expected = {"search_restaurants", "get_menu", "add_to_cart", "view_cart",
                        "preview_order", "place_order", "track_order", "cancel_order"}
            if expected - tools:
                raise RuntimeError(f"Missing tools: {expected - tools}")

            async def call(name, **args):
                result = await session.call_tool(name, args)
                if result.isError or result.structuredContent is None:
                    raise RuntimeError(f"{name} did not return a successful structured result")
                return result.structuredContent

            data = await call("search_restaurants", query="biryani", max_price=250)
            dish = next((d for r in data["restaurants"] for d in r["dishes"]
                         if "biryani" in d["name"].lower() and d["diet"] == "veg" and d["price"] <= 250), None)
            if not dish:
                raise RuntimeError("No eligible vegetarian biryani for two in Hyderabad today")
            menu = await call("get_menu", restaurant_id=dish["restaurant_id"])
            if not any(d["dish_id"] == dish["dish_id"] for d in menu["dishes"]):
                raise RuntimeError("Dish no longer on menu")
            print("Test cart:", dish["dish_id"], dish["name"], "x 2")
            await call("add_to_cart", dish_id=dish["dish_id"], quantity=2, max_unit_price=dish["price"])
            cart = await call("view_cart")
            preview = await call("preview_order")
            if cart["total"] != 2 * dish["price"] or preview["total"] != cart["total"] or not preview.get("confirmation_id"):
                raise RuntimeError("Cart or confirmation mismatch")
            print(f"Verified preview for INR {cart['total']:g}. No order placed.")


if __name__ == "__main__":
    url = sys.argv[1] if len(sys.argv) > 1 else "https://twiggy-genie-commerce-4803.onrender.com"
    asyncio.run(check(url.rstrip("/")))
