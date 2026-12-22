"""Offline regression checks for choice, price caps and checkout."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import genie


def dish(name, key, price=140, rating=4.2):
    return dict(name=name, dish_id=key, restaurant_id="r", price=price, eta=25, rating=rating)


class GenieTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.session = SimpleNamespace(list_tools=AsyncMock(return_value=SimpleNamespace(tools=[])))
        self.state = genie.Conversation()
        self.cart = {"items": [], "total": 0}
        self.menu = [dish("Hyderabadi Chicken Biryani", "b"),
                     dish("Chicken Kathi Roll", "k"), dish("Chocolate Brownie", "c")]
        self.calls = []
        mock = patch.object(genie, "invoke", new=AsyncMock(side_effect=self.call))
        mock.start()
        self.addCleanup(mock.stop)

    async def call(self, session, name, args):
        self.calls.append((name, args))
        if name == "view_cart":
            return self.cart, False
        if name == "search_restaurants":
            dishes = [d for d in self.menu if args.get("query", "") in d["name"].lower()
                      and d["price"] <= args["max_price"]]
            return {"restaurants": [{"name": "Example", "restaurant_id": "r", "dishes": dishes}]}, False
        if name == "add_to_cart":
            d = next(d for d in self.menu if d["dish_id"] == args["dish_id"])
            self.cart = dict(items=[dict(d, quantity=args["quantity"])], total=d["price"] * args["quantity"])
            return self.cart, False
        if name == "preview_order":
            return dict(self.cart, confirmation_id="preview", requires_extra_confirmation=False), False
        self.fail("Unexpected tool " + name)

    async def send(self, message):
        events = [json.loads(e) async for e in genie.run(self.session, self.state, message)]
        return {e["type"]: e["data"] for e in events}

    async def test_spicy_order_previews_with_constraints(self):
        self.menu = [dish("Kadai Paneer", "p")]
        result = await self.send("order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian")
        self.assertIn("checkout", result)
        self.assertEqual(self.calls[1][1], dict(min_spice=4, max_eta=30, diet="veg",
                                               allergens=["peanuts"], max_price=300))
        self.assertIn("Kadai Paneer", result["reply"])
        self.assertNotIn("options", result)

    async def test_light_lunch_skips_heavier_dishes(self):
        self.menu = [dish("Paneer Butter Masala", "p", rating=5), dish("Sprouts Chaat", "s")]
        result = await self.send("get me a light jain lunch")
        self.assertEqual(self.calls[1][1]["diet"], "jain")
        self.assertIn("Sprouts Chaat", result["reply"])
        self.assertIn("checkout", result)

    async def test_no_light_match_does_not_edit(self):
        result = await self.send("get me a light lunch")
        self.assertNotIn("checkout", result)
        self.assertFalse(self.cart["items"])

    def test_meal_preview_requires_permission(self):
        for message in ("show me a spicy meal", "order something under 300", "order something not spicy",
                        "order spicy food without sesame", "get me a light lunch from Spice House"):
            self.assertIsNone(genie.meal_request(message))

    async def test_budget_then_quantity(self):
        self.assertIn("?", (await self.send("under 300"))["reply"])
        self.assertFalse(self.calls)
        result = await self.send("chicken   biryani for   two")
        self.assertEqual(result["cart"]["total"], 280)
        self.assertIn("Example", result["reply"])
        self.assertIn("checkout", result)
        self.assertEqual(self.calls[1][1]["max_price"], 150)

    async def test_unaffordable_main_requires_choice(self):
        self.menu[0]["price"] = 160
        await self.send("under 300")
        result = await self.send("chicken biryani for two")
        self.assertEqual([d["dish_id"] for d in result["options"]], ["k"])
        self.assertFalse(self.cart["items"])
        self.assertIsNone(self.state.pending)

    async def test_price_change_invalidates_selection(self):
        self.menu.pop(0)
        await self.send("chicken biryani for two")
        self.menu[0]["price"] += 1
        events = [json.loads(e) async for e in genie.select_offer(None, self.state, "k", "auto", 500)]
        self.assertIn("changed", events[-1]["data"])
        self.assertFalse(self.cart["items"])

    def test_discovery_and_negation(self):
        for message in ("show chicken biryani for two", "no chicken biryani for two",
                        "something spicy under 300", "chicken biryani for two?"):
            self.assertIsNone(genie.quantified_dish(message))

    def test_rank_regular_first(self):
        choices = [dish("Chicken Biryani (Combo)", "combo", rating=5),
                   dish("Chicken Biryani", "plain"), dish("Chicken Biryani Wrap", "wrap")]
        self.assertEqual([d["dish_id"] for d in genie.rank_matches(choices, "chicken biryani")],
                         ["plain", "combo"])
