"""Offline regression checks for choice, price caps and checkout."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import genie
import commerce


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
                      and d["price"] <= args.get("max_price", float("inf"))]
            return {"restaurants": [{"name": "Example", "restaurant_id": "r", "dishes": dishes}]}, False
        if name == "add_to_cart":
            d = next(d for d in self.menu if d["dish_id"] == args["dish_id"])
            self.cart = dict(items=[dict(d, quantity=args["quantity"])], total=d["price"] * args["quantity"])
            return self.cart, False
        if name == "preview_order":
            return dict(self.cart, confirmation_id="preview", requires_extra_confirmation=self.cart["total"] > 2000), False
        self.fail("Unexpected tool " + name)

    async def send(self, message, action=None, **fields):
        async def fake_model(messages, tools):
            self.assertEqual(messages[-1]["content"], message)
            self.assertEqual([t["name"] for t in tools], ["interpret_request"])
            self.assertIsNotNone(action, "approval must bypass the model")
            fields.setdefault("quantity", self.state.quantity)
            yield "answer", {"text": "", "calls": [
                {"id": "intent", "name": "interpret_request", "input": dict(action=action, **fields)}
            ]}

        with patch.object(genie, "model", fake_model):
            events = [json.loads(e) async for e in genie.run(self.session, self.state, message)]
        return {e["type"]: e["data"] for e in events}

    async def test_cart_controls_preview_without_placement(self):
        self.state.pending = {"id": "old", "high": False}
        self.state.budget = 300
        turn = genie.Turn(message="Increase", cart_edit={
            "dish_id": "b", "expected_quantity": 1, "change": 1, "price": 140})
        events = [json.loads(e) async for e in genie.cart_control(self.session, self.state, turn)]
        self.assertEqual([name for name, _ in self.calls], ["add_to_cart", "preview_order"])
        self.assertEqual(self.calls[0][1]["budget"], 300)
        self.assertEqual(self.calls[0][1]["expected_quantity"], 1)
        self.assertEqual(self.cart["total"], 280)
        self.assertEqual(events[-1]["type"], "checkout")
        self.assertEqual(self.state.pending["id"], "preview")

    async def test_rejected_control_clears_pending(self):
        self.state.pending = {"id": "old", "high": False}
        turn = genie.Turn(message="Increase", cart_edit={
            "dish_id": "b", "expected_quantity": 2, "change": 1, "price": 140})
        with patch.object(genie, "invoke", return_value=({"message": "above the 300 rupee budget"}, True)) as call:
            events = [json.loads(e) async for e in genie.cart_control(self.session, self.state, turn)]
        call.assert_awaited_once()
        self.assertIsNone(self.state.pending)
        self.assertIn("budget", events[-1]["data"])

    def test_stale_group_quantity_cannot_overwrite_guest_edit(self):
        cart = {"quantities": {"b": 3}, "budget": 500}
        with self.assertRaisesRegex(ValueError, "Cart changed"):
            commerce.edit({"dish_id": "b", "expected_quantity": 1, "quantity": 0,
                           "operation": "set"}, cart, {}, {}, {})
        self.assertEqual(cart["quantities"], {"b": 3})

    async def test_typed_shortcut_uses_model_and_only_browses(self):
        self.menu = [dish("Spicy Paneer", "p")]
        result = await self.send("Show me spicy vegetarian options.", "browse", diet="veg", min_spice=4)
        self.assertEqual(self.calls[1], ("search_restaurants", {"diet": "veg", "min_spice": 4, "max_price": 500}))
        self.assertEqual(result["options"][0]["dish_id"], "p")
        self.assertFalse(self.cart["items"])

    async def test_cuisine_discovery_lists_verified_categories_without_mutation(self):
        self.state.budget = 300
        self.state.avoided.add("peanut")
        lookup = AsyncMock(side_effect=[
            (self.cart, False),
            ({"restaurants": [
                {"cuisine": "Chinese", "name": "Example", "restaurant_id": "r", "dishes": [dish("Paneer", "a")]},
                {"cuisine": "Italian", "name": "Empty", "restaurant_id": "z", "dishes": []},
            ]}, False),
        ])
        with patch.object(genie, "invoke", lookup):
            result = await self.send("What all Cuisines are present", "cuisines")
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
        result = await self.send("Suggest something for dinner within my budget.", "browse", meal=True)
        self.assertEqual(self.calls, [("view_cart", {}), ("search_restaurants", {"max_price": 200, "allergens": ["peanut"]})])
        self.assertEqual([d["dish_id"] for d in result["options"]], ["p"])
        self.assertFalse(self.cart["items"])

    async def test_checkout_approval_bypasses_gemini(self):
        self.state.pending = {"id": "preview", "high": True}
        self.assertTrue((await self.send("yes"))["checkout"]["additional_confirmation"])
        self.assertFalse(self.calls)

    async def model_portions(self, query):
        return await self.send("Order biryani for two", "browse", query=query, quantity=2)

    async def test_diet_label_is_a_filter_not_part_of_the_recipe(self):
        self.menu = [dish("Veg Dum Biryani (Large)", "v", 228),
                     dish("Paneer Biryani (Special)", "p", 240),
                     dish("Lemon Rice", "l", 120), dish("Veg Biryani", "x", 260)]
        for query in ("vegetarian biryani", "Veg Biryani", "biryani vegetarian"):
            with self.subTest(query=query):
                result = await self.send("Show me vegetarian biryani options for two under 500 rupees.",
                                         "browse", query=query, quantity=2, budget=500)
                self.assertEqual(self.calls[-1], ("search_restaurants", {"diet": "veg"}))
                self.assertEqual([d["dish_id"] for d in result["options"]], ["v", "p"])
                self.assertNotIn("alternatives", result["reply"])
                self.assertIn("2 portions", result["reply"])
                self.assertFalse(self.cart["items"])

    def test_diet_normalization_preserves_ingredients_and_stricter_filters(self):
        for query, diet, recipe, expected in [
            ("veg paneer biryani", "jain", "paneer biryani", "jain"),
            ("Jain dosa", None, "dosa", "jain"),
            ("egg biryani", None, "egg biryani", None),
            ("non vegetarian biryani", None, "non vegetarian biryani", None),
        ]:
            intent = genie.Intent(action="browse", quantity=1, query=query, diet=diet)
            result = genie.normalize_food_terms(intent, query)
            self.assertEqual((result.query, result.diet), (recipe, expected))

    async def test_model_portions_stop_at_verified_choices(self):
        self.menu.append(dish("Paneer Biryani", "p", 228))
        result = await self.model_portions("biryani")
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

    async def test_invalid_model_result_cannot_edit_cart(self):
        result = await self.send("order one", "order", query="Chicken Kathi Roll", quantity=-1)
        self.assertIn("rephrase", result["reply"])
        self.assertEqual(self.calls, [("view_cart", {})])

    async def test_missing_portion_count_stops_before_search(self):
        async def missing_quantity(messages, tools):
            yield "answer", {"calls": [{"name": "interpret_request", "input": {
                "action": "order", "query": "biryani"
            }}]}

        with patch.object(genie, "model", missing_quantity):
            events = [json.loads(e) async for e in genie.run(self.session, self.state, "Order biryani for two")]
        self.assertIn("rephrase", events[-1]["data"])
        self.assertEqual(self.calls, [("view_cart", {})])

    async def test_cart_edit_goes_to_model_without_placement_access(self):
        self.cart = {"items": [dict(self.menu[0], quantity=1)], "total": 140}
        self.session.list_tools.return_value = SimpleNamespace(tools=[
            SimpleNamespace(name=name, description=name, inputSchema={"type": "object"})
            for name in ("add_to_cart", "preview_order", "place_order")
        ])
        steps = iter([
            ("interpret_request", {"action": "manage", "quantity": 2}),
            ("add_to_cart", {"dish_id": "b", "operation": "set", "quantity": 2}),
            ("preview_order", {}),
        ])

        async def edit(messages, tools):
            name, args = next(steps)
            names = [tool["name"] for tool in tools]
            self.assertIn(name, names)
            self.assertNotIn("place_order", names)
            yield "answer", {"text": "", "calls": [{"name": name, "input": args, "id": name}]}

        with patch.object(genie, "model", edit):
            events = [json.loads(e) async for e in genie.run(self.session, self.state, "make it a pair")]
        self.assertIn("checkout", [e["type"] for e in events])
        self.assertEqual(self.cart["total"], 280)

    async def test_model_cannot_place_order(self):
        result = await self.send("whatever", "place_order", confirmation_id="test")
        self.assertIn("rephrase", result["reply"])
        self.assertEqual(self.calls, [("view_cart", {})])

    async def test_unavailable_cuisine_suggests_eligible_cuisines_without_editing_cart(self):
        search = AsyncMock(side_effect=[
            (self.cart, False), ({"restaurants": []}, False),
            ({"restaurants": [{"cuisine": "South Indian", "name": "X", "restaurant_id": "r", "dishes": self.menu},
                              {"cuisine": "Chinese", "restaurant_id": "s", "dishes": []}]}, False),
        ])
        with patch.object(genie, "invoke", search):
            result = await self.send("Give me something from Italian Cuisine", "browse", cuisine="italian")
        self.assertIn("Italian", result["reply"])
        self.assertIn("South Indian", result["reply"])
        self.assertNotIn("Chinese", result["reply"])
        calls = [call.args[1:] for call in search.await_args_list]
        self.assertEqual([name for name, _ in calls], ["view_cart", "search_restaurants", "search_restaurants"])
        self.assertEqual(calls[1][1]["cuisine"], "italian")
        self.assertEqual(calls[2][1], {"max_price": 500})

    async def test_spicy_order_previews_with_constraints(self):
        self.menu = [dish("Kadai Paneer", "p")]
        result = await self.send("order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian", "delegate", meal=True, diet="veg", allergens=["peanuts"], min_spice=4, max_eta=30, budget=300)
        self.assertIn("checkout", result)
        self.assertEqual(self.calls[1][1], dict(min_spice=4, max_eta=30, diet="veg",
                                               allergens=["peanuts"], max_price=300))
        self.assertIn("Kadai Paneer", result["reply"])
        self.assertNotIn("options", result)

    async def test_light_lunch_skips_heavier_dishes(self):
        self.menu = [dish("Paneer Butter Masala", "p", rating=5), dish("Sprouts Chaat", "s")]
        result = await self.send("get me a light jain lunch", "delegate", diet="jain", meal=True, light=True)
        self.assertEqual(self.calls[1][1]["diet"], "jain")
        self.assertIn("Sprouts Chaat", result["reply"])
        self.assertIn("checkout", result)

    async def test_no_light_match_does_not_edit(self):
        result = await self.send("get me a light lunch", "delegate", meal=True, light=True)
        self.assertNotIn("checkout", result)
        self.assertFalse(self.cart["items"])

    async def test_meal_preview_requires_permission(self):
        result = await self.send("show me a spicy meal", "browse", meal=True, min_spice=4)
        self.assertIn("options", result)
        self.assertFalse(self.cart["items"])

    async def test_budget_then_quantity(self):
        self.assertIn("?", (await self.send("under 300", "clarify", budget=300))["reply"])
        self.assertEqual(self.calls, [("view_cart", {})])
        result = await self.send("chicken   biryani for   two", "order", query="chicken biryani", quantity=2)
        self.assertEqual(result["cart"]["total"], 280)
        self.assertIn("Example", result["reply"])
        self.assertIn("checkout", result)
        self.assertEqual(self.calls[4][1]["max_price"], 150)

    async def test_unaffordable_main_requires_choice(self):
        self.menu[0]["price"] = 160
        await self.send("under 300", "clarify", budget=300)
        result = await self.send("chicken biryani for two", "order", query="chicken biryani", quantity=2)
        self.assertEqual([d["dish_id"] for d in result["options"]], ["k"])
        self.assertFalse(self.cart["items"])
        self.assertIsNone(self.state.pending)

    async def test_price_change_invalidates_selection(self):
        self.menu.pop(0)
        await self.send("chicken biryani for two", "order", query="chicken biryani", quantity=2)
        self.menu[0]["price"] += 1
        events = [json.loads(e) async for e in genie.select_offer(None, self.state, "k", "auto", 500)]
        self.assertIn("changed", events[-1]["data"])
        self.assertFalse(self.cart["items"])

    async def test_negation_does_not_edit(self):
        await self.send("no chicken biryani for two", "clarify", question="What instead?")
        self.assertFalse(self.cart["items"])

    def test_rank_regular_first(self):
        choices = [dish("Chicken Biryani (Combo)", "combo", rating=5),
                   dish("Chicken Biryani", "plain"), dish("Chicken Biryani Wrap", "wrap")]
        self.assertEqual([d["dish_id"] for d in genie.rank_matches(choices, "chicken biryani")],
                         ["plain", "combo"])

    async def test_bulk_quote_requires_separate_approvals(self):
        self.menu = [dish("Kadai Paneer", "p", price=228)]
        result = await self.send("order 10 paneer biryanis for the office", "order", query="paneer biryani", quantity=10)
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
        await self.send("order 10 paneer biryanis", "order", query="paneer biryani", quantity=10)
        async for _ in genie.select_offer(self.session, self.state, "p", "auto", 500):
            pass
        self.state.pending["expires"] = 0
        self.assertIn("expired", (await self.send("yes"))["reply"])
        self.assertFalse(self.cart["items"])

    async def test_filters_preserved_on_direct_search(self):
        await self.send("chinese food, I am allergic to soy", "browse", cuisine="chinese", allergens=["soy"])
        self.assertEqual(self.calls[1][1], dict(cuisine="chinese", allergens=["soy"], max_price=500))
        self.assertFalse(self.cart["items"])

    def test_related_dishes_prefer_ingredient_and_remove_duplicates(self):
        choices = [dish("Chocolate Brownie", "a", rating=5), dish("Lemon Rice", "b"),
                   dish("Butter Chicken", "c"), dish("Butter Chicken (Large)", "d", rating=5),
                   dish("Mutton Biryani", "e")]
        related = genie.related_dishes(choices, "chicken biryani")
        self.assertEqual([d["dish_id"] for d in related], ["d", "b"])

    async def test_tolerates_zero_quantity_and_extra_fields_on_browse(self):
        self.menu = [dish("Vada Pav", "v", price=120)]
        async def noisy_model(messages, tools):
            yield "answer", {"calls": [{"name": "interpret_request", "input": {
                "action": "browse", "query": "fast food", "quantity": 0, "diet": "vegetarian", "notes": "extra"
            }}]}

        lookup = AsyncMock(side_effect=[
            (self.cart, False),
            ({"restaurants": [{"cuisine": "Street Food", "name": "Snack Hub", "restaurant_id": "r", "dishes": self.menu}]}, False),
        ])
        with patch.object(genie, "model", noisy_model), patch.object(genie, "invoke", lookup):
            events = [json.loads(e) async for e in genie.run(self.session, self.state, "fast food")]
        payload = {e["type"]: e["data"] for e in events}
        self.assertEqual(payload["options"][0]["dish_id"], "v")
        self.assertEqual(lookup.await_args_list[1].args[2]["cuisine"], "Street Food")
        self.assertEqual(lookup.await_args_list[1].args[2]["diet"], "veg")

    async def test_generic_tasty_or_missing_intent_shows_options(self):
        self.menu = [dish("Masala Dosa", "d", price=180)]
        async def empty_clarify(messages, tools):
            yield "answer", {"calls": [{"name": "interpret_request", "input": {
                "action": "clarify", "query": "i want something tasty", "quantity": 1
            }}]}

        with patch.object(genie, "model", empty_clarify):
            events = [json.loads(e) async for e in genie.run(self.session, self.state, "i want something tasty")]
        payload = {e["type"]: e["data"] for e in events}
        self.assertEqual(payload["options"][0]["dish_id"], "d")

        async def no_call(messages, tools):
            yield "answer", {"text": "Sure", "calls": []}

        with patch.object(genie, "model", no_call):
            events = [json.loads(e) async for e in genie.run(self.session, self.state, "surprise me")]
        payload = {e["type"]: e["data"] for e in events}
        self.assertEqual(payload["options"][0]["dish_id"], "d")

    async def test_empty_search_preserves_eta_and_diet(self):
        self.state.eta = 20
        self.state.requested_diet = "jain"
        self.menu = [dish("Chilli Paneer", "p", price=240)]

        async def empty_then_found(session, name, args):
            if name != "search_restaurants":
                return await self.call(session, name, args)
            self.calls.append((name, args))
            if args.get("max_eta") == 20 or args.get("diet") == "jain":
                return {"restaurants": []}, False
            return {"restaurants": [{"name": "Dragon Hub", "restaurant_id": "r", "dishes": self.menu}]}, False

        with patch.object(genie, "invoke", new=AsyncMock(side_effect=empty_then_found)):
            result = await self.send("chilli paneer", "order", query="chilli paneer", quantity=1)
        self.assertNotIn("checkout", result)
        self.assertFalse(self.cart["items"])
        self.assertEqual(self.state.requested_diet, "jain")
        self.assertEqual(self.state.eta, 20)
        self.assertEqual(len(self.calls), 2)

    async def test_empty_browse_preserves_prior_budget(self):
        self.state.budget = 100
        self.menu = [dish("Paneer Roll", "p", price=240)]
        result = await self.send("what else?", "browse")
        self.assertNotIn("options", result)
        self.assertEqual(self.state.budget, 100)

    def test_city_aliases(self):
        import commerce
        self.assertEqual(commerce.city_key("New Delhi, India"), "delhi")
        self.assertEqual(commerce.city_key("Bangalore"), "bengaluru")
        self.assertEqual(commerce.city_key("Bombay"), "mumbai")
        self.assertEqual(commerce.city_key("Madras"), "chennai")
