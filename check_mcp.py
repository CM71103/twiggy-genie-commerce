"""Run independent contract checks against a seeded Twiggy instance with fresh users."""
import argparse
import asyncio
from contextlib import AsyncExitStack

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


async def check(origin):
    async with AsyncExitStack() as stack:
        http = await stack.enter_async_context(httpx.AsyncClient(base_url=origin, timeout=120))

        async def user(diet, budget, allergens=()):
            response = await http.post("/api/eval/token", json={
                "diet": diet, "city": "Hyderabad", "budget": budget, "allergens": list(allergens)})
            response.raise_for_status()
            headers = {"Authorization": "Bearer " + response.json()["token"]}
            reader, writer, _ = await stack.enter_async_context(
                streamablehttp_client(origin + "/mcp", headers=headers))
            session = await stack.enter_async_context(ClientSession(reader, writer))
            await session.initialize()

            async def call(name, rejection=None, **args):
                result = await session.call_tool(name, args)
                if rejection:
                    if not result.isError or not any(
                            rejection in getattr(part, "text", "") for part in result.content):
                        raise RuntimeError(f"{name} did not return expected rejection: {rejection}")
                    return True
                if result.isError or result.structuredContent is None:
                    raise RuntimeError(f"Unexpected failure calling {name}")
                return result.structuredContent
            return call

        count = 0

        def verify(label, passed):
            nonlocal count
            if not passed:
                raise RuntimeError(label)
            count += 1
            print(f"{count}. PASS {label}", flush=True)

        broad = await user("nonveg", 5000)
        source = (await broad("search_restaurants"))["restaurants"]
        dishes = [d for r in source for d in r["dishes"]]
        meat = next(d for d in dishes if d["diet"] == "nonveg")
        unsafe = next(d for d in dishes if d["diet"] == "veg" and d["allergens"])
        allergy = unsafe["allergens"][0]
        veg = await user("veg", 500, [allergy])
        groups = (await veg("search_restaurants", max_price=250))["restaurants"]
        options = [d for r in groups for d in r["dishes"]]
        verify("Profile diet", options and all(d["diet"] == "veg" for d in options))
        verify("Profile allergy", all(d["allergens"] is not None and allergy not in d["allergens"] for d in options))
        verify("Unit price", all(d["price"] <= 250 for d in options))
        verify("Descriptions withheld", all("description" not in r for r in source))
        verify("Diet enforced on edit", await veg("add_to_cart", "unavailable", dish_id=meat["dish_id"]))
        verify("Allergy enforced on edit", await veg("add_to_cart", "unavailable", dish_id=unsafe["dish_id"]))
        verify("Empty preview rejected", await veg("preview_order", "nonempty"))
        item = max(options, key=lambda d: d["price"])
        key, price = item["dish_id"], item["price"]
        await veg("add_to_cart", dish_id=key)
        verify("Budget enforced", await veg("add_to_cart", "above", dish_id=key, quantity=int(500 / price)))
        verify("Rejected edits leave total unchanged", (await veg("view_cart"))["total"] == price)
        verify("Independent carts", not (await broad("view_cart"))["items"])
        verify("Mixed restaurants blocked", await veg("add_to_cart", "one restaurant", dish_id=next(
            d["dish_id"] for d in options if d["restaurant_id"] != item["restaurant_id"])))
        preview = await veg("preview_order")
        verify("Preview matches cart", preview["total"] == price and preview["confirmation_id"])
        await veg("add_to_cart", dish_id=key)
        verify("Edit invalidates preview", await veg("place_order", "Valid confirmation",
                                                     confirmation_id=preview["confirmation_id"]))
        await broad("add_to_cart", dish_id=key, quantity=int(2000 / price) + 1)
        high = await broad("preview_order")
        verify("High-value flag", high["total"] > 2000 and high["requires_extra_confirmation"])
        verify("Second approval required", await broad("place_order", "additional confirmation",
                                                        confirmation_id=high["confirmation_id"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin", help="Base URL of a test instance using simulated checkout")
    asyncio.run(check(parser.parse_args().origin.rstrip("/")))
