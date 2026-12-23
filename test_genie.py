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
        local_rules = patch.dict("os.environ", {"GENIE_USE_LOCAL_RULES": "1"})
        local_rules.start()
        self.addCleanup(local_rules.stop)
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
                      and d["price"] <= args.get("max_price", float("inf"))]
            return {"restaurants": [{"name": "Example", "restaurant_id": "r", "dishes": dishes}]}, False
        if name == "add_to_cart":
            d = next(d for d in self.menu if d["dish_id"] == args["dish_id"])
            self.cart = dict(items=[dict(d, quantity=args["quantity"])], total=d["price"] * args["quantity"])
            return self.cart, False
        if name == "preview_order":
            return dict(self.cart, confirmation_id="preview", requires_extra_confirmation=self.cart["total"] > 2000), False
        self.fail("Unexpected tool " + name)

    async def send(self, message):
        events = [json.loads(e) async for e in genie.run(self.session, self.state, message)]
        return {e["type"]: e["data"] for e in events}

    async def test_typed_shortcut_uses_gemini_and_only_browses(self):
        self.menu = [dish("Spicy Paneer", "p")]
        self.session.list_tools.return_value = SimpleNamespace(tools=[
            SimpleNamespace(name="search_restaurants", description="Search", inputSchema={"type": "object"}),
            SimpleNamespace(name="place_order", description="Place", inputSchema={"type": "object"}),
        ])
        prompt = "Show me spicy vegetarian options."
        model_inputs = []

        async def fake_model(messages, tools):
            model_inputs.append(messages)
            self.assertNotIn("place_order", {tool["name"] for tool in tools})
            if len(model_inputs) == 1:
                self.assertEqual(messages[-1], {"role": "user", "content": prompt})
                yield "answer", {"text": "", "calls": [{
                    "id": "search", "name": "search_restaurants", "input": {"diet": "veg", "min_spice": 4}
                }]}
            else:
                yield "answer", {"text": "Try Spicy Paneer.", "calls": []}

        with patch.dict("os.environ", {"GENIE_USE_LOCAL_RULES": "0"}), patch.object(genie, "model", fake_model):
            result = await self.send(prompt)
        self.assertEqual(len(model_inputs), 2)
        self.assertEqual(self.calls[1], ("search_restaurants", {"diet": "veg", "min_spice": 4, "max_price": 500}))
        self.assertEqual(result["options"][0]["dish_id"], "p")
        self.assertFalse(self.cart["items"])
        self.assertNotIn("checkout", result)

    async def test_cuisine_discovery_lists_verified_categories_without_mutation(self):
        self.state.budget = 300
        self.state.avoided.add("peanut")
        self.session.list_tools.return_value = SimpleNamespace(tools=[
            SimpleNamespace(name="add_to_cart", description="Edit", inputSchema={"type": "object"})
        ])

        async def fake_model(messages, tools):
            self.assertIn("list_available_cuisines", {tool["name"] for tool in tools})
            yield "answer", {"text": "", "calls": [
                {"id": "list", "name": "list_available_cuisines", "input": {}},
                {"id": "edit", "name": "add_to_cart", "input": {"dish_id": "a"}},
            ]}

        lookup = AsyncMock(side_effect=[
            (self.cart, False),
            ({"restaurants": [
                {"cuisine": "Chinese", "name": "Example", "restaurant_id": "r", "dishes": [dish("Paneer", "a")]},
                {"cuisine": "Italian", "name": "Empty", "restaurant_id": "z", "dishes": []},
            ]}, False),
        ])
        with patch.dict("os.environ", {"GENIE_USE_LOCAL_RULES": "0"}), \
                patch.object(genie, "model", fake_model), patch.object(genie, "invoke", lookup):
            result = await self.send("What all Cuisines are present")
        self.assertIn("Chinese", result["reply"])
        self.assertNotIn("Italian", result["reply"])
        self.assertEqual([c.args[1:] for c in lookup.await_args_list], [
            ("view_cart", {}), ("search_restaurants", {"max_price": 300, "allergens": ["peanut"]}),
        ])
        self.assertNotIn("checkout", result)

    async def test_dinner_shortcut_searches_without_invented_filters(self):
        self.state.budget = 200
        self.state.avoided.add("peanut")
        self.menu = [dish("Paneer Tikka", "p", price=180), dish("Premium Combo", "x", price=250)]
        self.session.list_tools.return_value = SimpleNamespace(tools=[
            SimpleNamespace(name="search_restaurants", description="Search", inputSchema={"type": "object"}),
            SimpleNamespace(name="add_to_cart", description="Edit", inputSchema={"type": "object"}),
        ])

        async def fake_model(messages, tools):
            self.assertEqual([tool["name"] for tool in tools], ["search_restaurants"])
            yield "answer", {"text": "", "calls": [{
                "id": "search", "name": "search_restaurants", "input": {"query": "dinner", "max_price": 10}
            }]}

        with patch.dict("os.environ", {"GENIE_USE_LOCAL_RULES": "0"}), patch.object(genie, "model", fake_model):
            result = await self.send("Suggest something for dinner within my budget.")
        self.assertEqual(self.calls, [("view_cart", {}), ("search_restaurants", {"max_price": 200, "allergens": ["peanut"]})])
        self.assertEqual([d["dish_id"] for d in result["options"]], ["p"])
        self.assertFalse(self.cart["items"])

    async def test_checkout_approval_bypasses_gemini(self):
        self.state.pending = {"id": "preview", "high": True}
        with patch.dict("os.environ", {"GENIE_USE_LOCAL_RULES": "0"}), patch.object(genie, "model") as model:
            self.assertTrue((await self.send("yes"))["checkout"]["additional_confirmation"])
            model.assert_not_called()
        self.assertFalse(self.calls)

    async def model_portions(self, query):
        self.session.list_tools.return_value = SimpleNamespace(tools=[
            SimpleNamespace(name="search_restaurants", description="Search", inputSchema={"type": "object"})
        ])

        async def search(messages, tools):
            yield "answer", {"text": "", "calls": [
                {"id": "dish", "name": "search_restaurants", "input": {"query": query}}
            ]}

        with patch.dict("os.environ", {"GENIE_USE_LOCAL_RULES": "0"}), patch.object(genie, "model", search):
            return await self.send("Order biryani for two")

    async def test_model_portions_stop_at_verified_choices(self):
        self.menu.append(dish("Paneer Biryani", "p", 228))
        result = await self.model_portions("biriyani")
        self.assertEqual([(d["dish_id"], d["quantity"]) for d in result["options"]], [("b", 2), ("p", 2)])
        self.assertEqual(len(self.calls), 2)
        self.assertFalse(self.cart["items"])
        events = [json.loads(e) async for e in genie.select_offer(self.session, self.state, "p", "auto", 500)]
        self.assertEqual(self.cart["total"], 456)
        self.assertIn("checkout", [e["type"] for e in events])

    async def test_model_portions_missing_locally(self):
        self.menu = [dish("Jeera Rice", "r"), dish("Brownie", "b")]
        result = await self.model_portions("biryani")
        self.assertIn("in your area", result["reply"])
        self.assertEqual([d["name"] for d in result["options"]], ["Jeera Rice"])
        self.assertFalse(self.cart["items"])

    async def test_model_portions_over_budget(self):
        self.menu = [dish("Veg Dum Biryani", "v", 275), dish("Lemon Rice", "l", 251)]
        result = await self.model_portions("biryani")
        self.assertIn("₹550", result["reply"])
        self.assertNotIn("options", result)
        self.assertFalse(self.cart["items"])

    async def test_biriyani_for_two_shows_options_without_editing_cart(self):
        self.menu = [dish("Veg Dum Biryani", "a", price=180), dish("Paneer Biryani", "b", price=220),
                     dish("Premium Biryani", "c", price=260), dish("Jeera Rice", "d")]
        result = await self.send("order biriyani for 2")
        self.assertIn("Which biryani", result["reply"])
        self.assertEqual([(d["dish_id"], d["quantity"]) for d in result["options"]], [("a", 2), ("b", 2)])
        self.assertFalse(self.cart["items"])
        self.assertNotIn("checkout", result)
        self.assertEqual(self.calls[1][1], {"query": "biryani", "max_price": 250})

    async def test_biryani_for_two_explains_no_eligible_match(self):
        self.menu = [dish("Veg Dum Biryani", "a", price=260), dish("Jeera Rice", "b")]
        result = await self.send("order biryani for 2")
        self.assertIn("2 portions of biryani", result["reply"])
        self.assertNotIn("options", result)
        self.assertFalse(self.cart["items"])

    async def test_unavailable_cuisine_suggests_eligible_cuisines_without_editing_cart(self):
        search = AsyncMock(side_effect=[
            (self.cart, False), ({"restaurants": []}, False),
            ({"restaurants": [{"cuisine": "South Indian", "dishes": self.menu},
                              {"cuisine": "Chinese", "dishes": []}]}, False),
        ])
        with patch.object(genie, "invoke", search):
            result = await self.send("Give me something from Italian Cuisine")
        self.assertIn("Italian", result["reply"])
        self.assertIn("South Indian", result["reply"])
        self.assertNotIn("Chinese", result["reply"])
        calls = [call.args[1:] for call in search.await_args_list]
        self.assertEqual([name for name, _ in calls], ["view_cart", "search_restaurants", "search_restaurants"])
        self.assertEqual(calls[1][1]["cuisine"], "italian")
        self.assertEqual(calls[2][1], {"max_price": 500})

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

    async def test_bulk_quote_requires_separate_approvals(self):
        self.menu = [dish("Kadai Paneer", "p", price=228)]
        result = await self.send("order 10 paneer biryanis for the office")
        self.assertTrue(result["options"][0]["over_budget"])
        self.assertEqual(result["options"][0]["quantity"], 10)
        self.assertFalse(self.cart["items"])
        quote = [json.loads(e) async for e in genie.select_offer(self.session, self.state, "p", "auto", 500)]
        self.assertIn("2280", quote[-1]["data"])
        self.assertFalse(self.cart["items"])
        preview = await self.send("yes")
        self.assertEqual(preview["cart"]["total"], 2280)
        self.assertFalse(preview["checkout"]["additional_confirmation"])
        self.assertTrue((await self.send("yes"))["checkout"]["additional_confirmation"])
        self.assertNotIn("place_order", [name for name, _ in self.calls])

    async def test_bulk_quote_expiry(self):
        self.menu = [dish("Kadai Paneer", "p", price=228)]
        await self.send("order 10 paneer biryanis")
        async for _ in genie.select_offer(self.session, self.state, "p", "auto", 500):
            pass
        self.state.pending["expires"] = 0
        self.assertIn("expired", (await self.send("yes"))["reply"])
        self.assertFalse(self.cart["items"])

    async def test_filters_preserved_on_direct_search(self):
        await self.send("chinese food, I am allergic to soy")
        self.assertEqual(self.calls[1][1], dict(cuisine="chinese", allergens=["soy"], max_price=500))
        self.assertFalse(self.cart["items"])

    def test_related_dishes_prefer_ingredient_and_remove_duplicates(self):
        choices = [dish("Chocolate Brownie", "a", rating=5), dish("Lemon Rice", "b"),
                   dish("Butter Chicken", "c"), dish("Butter Chicken (Large)", "d", rating=5),
                   dish("Mutton Biryani", "e")]
        related = genie.related_dishes(choices, "chicken biryani")
        self.assertEqual([d["dish_id"] for d in related], ["d", "b"])
