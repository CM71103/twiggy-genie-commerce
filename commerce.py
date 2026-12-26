"""Commerce rules shared by the REST and MCP entry points."""
import argparse
import json
import math
import secrets
import time
from collections import Counter
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, StrictBool

from storage import connect, initialize, transaction


class Restaurant(BaseModel):
    restaurant_id: str = Field(min_length=1)
    name: str
    city: str
    cuisine: str
    rating: float = Field(ge=0, le=5)
    is_open: StrictBool
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class Dish(BaseModel):
    dish_id: str = Field(min_length=1)
    restaurant_id: str
    name: str
    price: int = Field(gt=0)
    diet: Literal["veg", "eggetarian", "nonveg"]
    jain: StrictBool
    allergens: list[str] | None
    spice: int = Field(ge=0, le=5)
    prep_time: int = Field(ge=0)
    rating: float = Field(ge=0, le=5)


CITY_ALIASES = {
    "bangalore": "bengaluru",
    "new delhi": "delhi",
    "bombay": "mumbai",
    "madras": "chennai",
}


def city_key(value):
    cleaned = " ".join(norm(value).split())
    if "," in cleaned:
        cleaned = cleaned.split(",", 1)[0].strip()
    return CITY_ALIASES.get(cleaned, cleaned)


def import_catalogue(db, data, *, only_if_empty=False):
    restaurants = [Restaurant.model_validate(value).model_dump() for value in data["restaurants"]]
    dishes = [Dish.model_validate(value).model_dump() for value in data["dishes"]]
    restaurant_ids = {item["restaurant_id"] for item in restaurants}
    if len(restaurant_ids) != len(restaurants) or len({item["dish_id"] for item in dishes}) != len(dishes):
        raise ValueError("Duplicate catalogue ID")
    if any(item["restaurant_id"] not in restaurant_ids for item in dishes):
        raise ValueError("Unknown restaurant in dish record")

    def replace(session):
        if only_if_empty:
            if db.restaurants.find_one({}, session=session) or db.dishes.find_one({}, session=session):
                return
        else:
            db.dishes.delete_many({}, session=session)
            db.restaurants.delete_many({}, session=session)
        if restaurants:
            db.restaurants.insert_many([
                dict(item, _id=item["restaurant_id"], city_key=city_key(item["city"]))
                for item in restaurants
            ], session=session)
        if dishes:
            db.dishes.insert_many([dict(item, _id=item["dish_id"]) for item in dishes], session=session)
        db.users.update_many({"preview": {"$exists": True}}, {"$unset": {"preview": ""}}, session=session)

    transaction(db, replace)


def norm(s):
    return s.casefold().strip()


def allergens(values):
    groups = {"peanut": ["groundnut","peanuts","groundnuts"], "milk":["dairy","lactose"],
              "egg":["eggs"],"tree nut":["tree nuts","cashew","almond","walnut","pistachio","cashews","almonds","walnuts","pistachios"],
              "soy":["soya","soybean"],"wheat":["gluten"]}
    names = {norm(x).replace("_", " ").replace("-", " ") for x in values}
    for group, variants in groups.items():
        if names.intersection([group,*variants]):
            names.add(group)
    if "nuts" in names or "nut" in names:
        names.update(["tree nut","peanut"])
    return names


def eligible(d, diet, avoided):
    diets = {"jain":{"veg"}, "veg":{"veg"}, "eggetarian":{"veg","eggetarian"}, "nonveg":{"veg","eggetarian","nonveg"}}
    if d["diet"] not in diets.get(diet,set()) or (diet=="jain" and not d["jain"]):
        return False
    return not avoided or (d["allergens"] is not None and not allergens(avoided).intersection(allergens(d["allergens"])))


CENTRES = {"bengaluru":(12.972,77.595),"bangalore":(12.972,77.595),"mumbai":(19.076,72.878),
           "delhi":(28.614,77.209),"hyderabad":(17.385,78.487),"pune":(18.520,73.857),"chennai":(13.083,80.271)}
CITY_NAMES = {
    "bengaluru": "Bengaluru",
    "mumbai": "Mumbai",
    "delhi": "Delhi",
    "hyderabad": "Hyderabad",
    "pune": "Pune",
    "chennai": "Chennai",
}


def available_cities(db):
    found = {
        city_key(doc["city"]): doc["city"].strip()
        for doc in db.restaurants.find({}, {"city": 1, "_id": 0})
        if doc.get("city")
    }
    ordered = [CITY_NAMES[k] for k in CITY_NAMES if k in found]
    for key, label in sorted(found.items()):
        if key not in CITY_NAMES:
            ordered.append(label)
    return ordered or list(CITY_NAMES.values())


def nearest_city(latitude, longitude):
    best_key = None
    best_km = float("inf")
    for key, label in CITY_NAMES.items():
        lat, lon = CENTRES[key]
        km = 111.2 * math.hypot(latitude - lat, (longitude - lon) * math.cos(math.radians((lat + latitude) / 2)))
        if km < best_km:
            best_km = km
            best_key = key
    return CITY_NAMES[best_key], best_km


def catalogue(db, profile, session):
    city = city_key(profile["city"])
    places = db.restaurants.find({"city_key": city}, {"_id": 0, "city_key": 0}, session=session)
    local = {restaurant["restaurant_id"]: restaurant for restaurant in places}
    if not local:
        return {}, {}
    centre = CENTRES.get(city) or tuple(sum(r[k] for r in local.values())/len(local) for k in ("latitude","longitude"))
    lat,lon = centre
    if profile.get("latitude") is not None and profile.get("longitude") is not None:
        lat,lon=profile["latitude"],profile["longitude"]
    dishes = {}
    for rid,r in local.items():
        # Local equirectangular distance; model a 20 km/h city courier.
        km = 111.2*math.hypot(r["latitude"]-lat,(r["longitude"]-lon)*math.cos(math.radians((lat+r["latitude"])/2)))
        travel = math.ceil(km*3)
        for d in db.dishes.find({"restaurant_id": rid}, {"_id": 0}, session=session):
            dishes[d["dish_id"]]=dict(d,eta=d["prep_time"]+travel)
    return local,dishes


def find(local,dishes,p,a,menu):
    groups={}
    for d in dishes.values():
        r=local[d["restaurant_id"]]
        if not menu and not r["is_open"]:
            continue
        if menu and r["restaurant_id"]!=a["restaurant_id"]:
            continue
        if not eligible(d,p["diet"],p["allergens"]) or not eligible(d,a.get("diet") or "nonveg",a.get("allergens") or []):
            continue
        haystack=" ".join([r["name"],d["name"],r["cuisine"]]).casefold()
        if norm(a.get("query") or "") not in haystack or norm(a.get("cuisine") or "") not in norm(r["cuisine"]):
            continue
        if any(a.get(k) is not None and value>a[k] for k,value in [("max_price",d["price"]),("max_eta",d["eta"]),("max_spice",d["spice"])]):
            continue
        if any(a.get(k) is not None and value<a[k] for k,value in [("min_rating",r["rating"]),("min_spice",d["spice"])]):
            continue
        group=groups.setdefault(r["restaurant_id"],dict(r,dishes=[]))
        group["dishes"].append(d)
    if menu:
        if a["restaurant_id"] not in local:
            raise ValueError("Restaurant unavailable")
        return {"dishes":groups.get(a["restaurant_id"],{}).get("dishes",[])}
    return {"restaurants":sorted(groups.values(), key=lambda r:-r["rating"])}


def snapshot(quantities,dishes):
    if any(k not in dishes for k in quantities):
        raise ValueError("Cart contains an unavailable dish. Remove it before checkout.")
    items=[dict(dishes[k],quantity=q) for k,q in quantities.items()]
    return {"items":items,"total":sum(i["quantity"]*i["price"] for i in items)}


def edit(a,cart,p,dishes,local):
    quantities=cart["quantities"]
    key=a["dish_id"]
    quantity=a.get("quantity",1)
    op=a.get("operation","add")
    if "expected_quantity" in a and quantities.get(key, 0) != a["expected_quantity"]:
        raise ValueError("Cart changed. Review the latest quantity before editing.")
    if type(quantity) is not int or quantity<0 or quantity>999 or op not in ("add","set","swap") or (not quantity and op!="set"):
        raise ValueError("Invalid cart operation or quantity")
    if op=="swap":
        old=a.get("replace_dish_id")
        if old not in quantities:
            raise ValueError("Replacement item is absent from the cart")
        del quantities[old]
    if quantity:
        d=dishes.get(key)
        if not d or not local[d["restaurant_id"]]["is_open"] or not eligible(d,p["diet"],p["allergens"]):
            raise ValueError("Dish unavailable for this profile or restaurant is closed")
        if not eligible(d, a.get("diet") or "nonveg", a.get("allergens") or []):
            raise ValueError("Dish no longer fits the requested diet or allergy restrictions")
        if any(key in a and d[field] > a[key] for key, field in (("max_eta", "eta"), ("max_unit_price", "price"))):
            raise ValueError("Dish no longer fits the displayed price or delivery time")
        quantities[key]=quantity if op=="set" else quantities.get(key,0)+quantity
    else:
        quantities.pop(key,None)
    current=snapshot(quantities,dishes)
    if len({d["restaurant_id"] for d in current["items"]})>1:
        raise ValueError("Choose dishes from one restaurant per order")
    if a.get("budget") is not None:
        cart["budget"]=min(cart["budget"],a["budget"])
    if current["total"]>cart["budget"] and current["total"]!=a.get("approved_total") and current["total"]!=cart.get("approved_total"):
        raise ValueError(f"Cart would cost {current['total']} rupees, above the {cart['budget']} rupee budget. Ask for approval of this total.")
    cart["approved_total"]=current["total"] if current["total"]>cart["budget"] else None
    return current


STAGES=("PLACED","ACCEPTED","PREPARING","OUT_FOR_DELIVERY","DELIVERED")


def usual_dish(db, user_id, profile):
    def find_usual(session):
        orders = db.purchases.find(
            {"uid": user_id, "cancelled": False}, {"snapshot.items.dish_id": 1}, session=session
        ).sort("created", -1).limit(50)
        counts = Counter(
            dish_id for order in orders
            for dish_id in dict.fromkeys(item["dish_id"] for item in order["snapshot"]["items"])
        )
        if not counts:
            return None
        local, dishes = catalogue(db, profile, session)
        for dish_id, count in counts.most_common():
            dish = dishes.get(dish_id)
            if (dish and local[dish["restaurant_id"]]["is_open"] and dish["price"] <= profile["budget"]
                    and eligible(dish, profile["diet"], profile["allergens"])):
                return {"dish_id": dish_id, "name": dish["name"], "price": dish["price"], "order_count": count}
        return None
    return transaction(db, find_usual)


def shared_cart(db, token_hash, addition=None):
    def use_invite(session):
        account = db.users.find_one(
            {"share.token_hash": token_hash, "share.expires": {"$gt": int(time.time())}},
            {"profile": 1, "cart": 1}, session=session
        )
        if account is None:
            return None
        profile = account["profile"]
        cart = account.get("cart", {"quantities": {}, "budget": profile["budget"]})
        local, dishes = catalogue(db, profile, session)
        if addition:
            current = edit(addition, cart, profile, dishes, local)
            save_cart(db, account["_id"], cart, session)
        else:
            current = snapshot(cart["quantities"], dishes)
        restaurant_id = current["items"][0]["restaurant_id"] if current["items"] else None
        choices = [
            {field: dish[field] for field in ("dish_id", "name", "price", "eta")}
            | {"restaurant": local[dish["restaurant_id"]]["name"]}
            for dish in dishes.values()
            if local[dish["restaurant_id"]]["is_open"]
            and (not restaurant_id or dish["restaurant_id"] == restaurant_id)
            and current["total"] + dish["price"] <= cart["budget"]
            and eligible(dish, profile["diet"], profile["allergens"])
        ]
        public_cart = {
            "items": [{key: item[key] for key in ("name", "quantity")} for item in current["items"]],
            "total": current["total"],
        }
        return {"cart": public_cart, "choices": choices}
    return transaction(db, use_invite)


def recent_orders(db, user_id, limit=3):
    now = int(time.time())
    rows = db.purchases.find({"uid": user_id}, {"created": 1, "cancelled": 1, "snapshot": 1}).sort("created", -1).limit(limit)
    orders = []
    for order in rows:
        stage = "CANCELLED" if order["cancelled"] else STAGES[min(4, max(0, (now - order["created"]) // 60))]
        orders.append({
            "order_id": order["_id"],
            "status": stage,
            "total": order["snapshot"]["total"],
            "items": [{"name": i["name"], "quantity": i["quantity"]} for i in order["snapshot"]["items"]],
        })
    return orders


def save_cart(db, user_id, cart, session):
    db.users.update_one(
        {"_id": user_id}, {"$set": {"cart": cart}, "$unset": {"preview": ""}}, session=session
    )


def run(db, user_id, name, args):
    args = {key: value for key, value in args.items() if value is not None}
    owner = {"_id": user_id}

    def execute(session):
        now = int(time.time())
        if name in {"track_order", "cancel_order"}:
            order_filter = {"_id": args["order_id"], "uid": user_id}
            order = db.purchases.find_one(order_filter, session=session)
            if not order:
                raise ValueError("Order not found")
            stage = "CANCELLED" if order["cancelled"] else STAGES[min(4, max(0, (now - order["created"]) // 60))]
            if name == "cancel_order" and stage != "CANCELLED":
                if stage not in STAGES[:2]:
                    raise ValueError("Too late to cancel")
                db.purchases.update_one(order_filter, {"$set": {"cancelled": True}}, session=session)
                stage = "CANCELLED"
            return dict(order["snapshot"], order_id=order["_id"], status=stage)

        # Read the delivery city in the same transaction as the cart, including retries.
        account = db.users.find_one(owner, {"profile": 1, "cart": 1, "preview": 1}, session=session)
        if account is None:
            raise ValueError("User unavailable")
        profile = account["profile"]
        local, dishes = catalogue(db, profile, session)
        if name in {"search_restaurants", "get_menu"}:
            return find(local, dishes, profile, args, name == "get_menu")

        cart = account.get("cart", {"quantities": {}, "budget": profile["budget"]})
        if name == "add_to_cart":
            current = edit(args, cart, profile, dishes, local)
            save_cart(db, user_id, cart, session)
            return current
        current = snapshot(cart["quantities"], dishes)
        if name == "view_cart":
            return current
        if name not in {"preview_order", "place_order"}:
            raise ValueError("Unknown tool")
        if not current["items"] or any(
            not local[dish["restaurant_id"]]["is_open"] or not eligible(dish, profile["diet"], profile["allergens"])
            for dish in current["items"]
        ):
            raise ValueError("Checkout requires a nonempty, eligible cart from an open restaurant")
        if current["total"] > min(profile["budget"], cart["budget"]) and current["total"] != cart.get("approved_total"):
            raise ValueError("Updated total requires budget approval")
        high = current["total"] > 2000
        if name == "preview_order":
            token = secrets.token_urlsafe(24)
            db.users.update_one(owner, {"$set": {"preview": {
                "token": token, "expires": now + 300, "snapshot": current
            }}}, session=session)
            return dict(current, confirmation_id=token, expires_at=now + 300, requires_extra_confirmation=high)
        preview = account.get("preview")
        if (not preview or preview["token"] != args.get("confirmation_id")
                or preview["expires"] <= now or preview["snapshot"] != current):
            raise ValueError("Valid confirmation for this user's current cart required")
        if high and args.get("confirm_high_value") is not True:
            raise ValueError("Ask for an additional confirmation for orders above 2000 rupees")
        order_id = secrets.token_urlsafe(12)
        db.purchases.insert_one({
            "_id": order_id, "uid": user_id, "created": now, "cancelled": False, "snapshot": current
        }, session=session)
        db.users.update_one(owner, {"$unset": {"cart": "", "preview": "", "share": ""}}, session=session)
        return dict(current, order_id=order_id, status="PLACED")

    return transaction(db, execute)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Import the official Twiggy ZIP or a normalized JSON catalogue")
    parser.add_argument("catalogue", type=Path)
    options = parser.parse_args()
    db = connect()
    try:
        initialize(db)
        if options.catalogue.suffix.lower() == ".zip":
            from dataset import official_catalogue

            data = official_catalogue(options.catalogue)
        else:
            data = json.loads(options.catalogue.read_text(encoding="utf-8-sig"))
        import_catalogue(db, data)
    finally:
        db.client.close()
