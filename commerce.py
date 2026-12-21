"""SQLite commerce rules shared by the REST and MCP entry points."""
import argparse
import json
import math
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, StrictBool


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


def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS restaurants(id TEXT PRIMARY KEY,data TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS dishes(id TEXT PRIMARY KEY,rid TEXT NOT NULL,data TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS dishes_by_restaurant ON dishes(rid);
    CREATE TABLE IF NOT EXISTS basket(uid INTEGER PRIMARY KEY,data TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS previews(uid INTEGER PRIMARY KEY,token TEXT NOT NULL,expires INTEGER NOT NULL,snapshot TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS purchases(id TEXT PRIMARY KEY,uid INTEGER NOT NULL,created INTEGER NOT NULL,cancelled INTEGER NOT NULL,snapshot TEXT NOT NULL);
    """)


def import_catalogue(db, data):
    init(db)
    restaurants = [Restaurant.model_validate(x) for x in data["restaurants"]]
    dishes = [Dish.model_validate(x) for x in data["dishes"]]
    ids = {r.restaurant_id for r in restaurants}
    if len(ids) != len(restaurants) or len({d.dish_id for d in dishes}) != len(dishes):
        raise ValueError("Duplicate catalogue ID")
    if any(d.restaurant_id not in ids for d in dishes):
        raise ValueError("Unknown restaurant in dish record")
    with db:
        db.execute("DELETE FROM dishes")
        db.execute("DELETE FROM restaurants")
        db.executemany("INSERT INTO restaurants VALUES (?,?)", ((r.restaurant_id,r.model_dump_json()) for r in restaurants))
        db.executemany("INSERT INTO dishes VALUES (?,?,?)", ((d.dish_id,d.restaurant_id,d.model_dump_json()) for d in dishes))
        db.execute("DELETE FROM previews")


def norm(s):
    return s.casefold().strip()


def allergens(values):
    groups = {"peanut": ["groundnut","peanuts","groundnuts"], "milk":["dairy","lactose"],
              "egg":["eggs"],"tree nut":["tree nuts","cashew","almond","walnut","pistachio","cashews","almonds","walnuts","pistachios"],
              "soy":["soya","soybean"],"wheat":["gluten"]}
    names = {norm(x) for x in values}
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


def catalogue(db,profile):
    places = [json.loads(row[0]) for row in db.execute("SELECT data FROM restaurants")]
    city = norm(profile["city"]).replace("bangalore","bengaluru")
    local = {r["restaurant_id"]:r for r in places if norm(r["city"]).replace("bangalore","bengaluru")==city}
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
        for row in db.execute("SELECT data FROM dishes WHERE rid=?", (rid,)):
            d=json.loads(row[0])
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


def run(db,user_id,profile,name,args):
    now=int(time.time())
    args={k:v for k,v in args.items() if v is not None}
    with db:
        read_only = name in {"track_order", "search_restaurants", "get_menu", "view_cart"}
        db.execute("BEGIN" if read_only else "BEGIN IMMEDIATE")
        if name in ("track_order","cancel_order"):
            row=db.execute("SELECT created,cancelled,snapshot FROM purchases WHERE id=? AND uid=?",(args["order_id"],user_id)).fetchone()
            if not row:
                raise ValueError("Order not found")
            stage="CANCELLED" if row[1] else STAGES[min(4,max(0,(now-row[0])//60))]
            if name=="cancel_order" and stage!="CANCELLED":
                if stage not in STAGES[:2]:
                    raise ValueError("Too late to cancel")
                db.execute("UPDATE purchases SET cancelled=1 WHERE id=? AND uid=?",(args["order_id"],user_id))
                stage="CANCELLED"
            return dict(json.loads(row[2]),order_id=args["order_id"],status=stage)
        local,dishes=catalogue(db,profile)
        if name in ("search_restaurants","get_menu"):
            return find(local,dishes,profile,args,name=="get_menu")
        row=db.execute("SELECT data FROM basket WHERE uid=?",(user_id,)).fetchone()
        cart=json.loads(row[0]) if row else {"quantities":{},"budget":profile["budget"]}
        if name=="add_to_cart":
            current=edit(args,cart,profile,dishes,local)
            db.execute("INSERT OR REPLACE INTO basket VALUES (?,?)",(user_id,json.dumps(cart)))
            db.execute("DELETE FROM previews WHERE uid=?",(user_id,))
            return current
        current=snapshot(cart["quantities"],dishes)
        if name=="view_cart":
            return current
        if name not in ("preview_order","place_order"):
            raise ValueError("Unknown tool")
        if not current["items"] or any(not local[d["restaurant_id"]]["is_open"] or not eligible(d,profile["diet"],profile["allergens"]) for d in current["items"]):
            raise ValueError("Checkout requires a nonempty, eligible cart from an open restaurant")
        if current["total"]>min(profile["budget"],cart["budget"]) and current["total"]!=cart.get("approved_total"):
            raise ValueError("Updated total requires budget approval")
        data=json.dumps(current,sort_keys=True)
        high=current["total"]>2000
        if name=="preview_order":
            token=secrets.token_urlsafe(24)
            db.execute("INSERT OR REPLACE INTO previews VALUES (?,?,?,?)",(user_id,token,now+300,data))
            return dict(current,confirmation_id=token,expires_at=now+300,requires_extra_confirmation=high)
        match=db.execute("SELECT 1 FROM previews WHERE uid=? AND token=? AND expires>? AND snapshot=?",(user_id,args.get("confirmation_id"),now,data)).fetchone()
        if not match:
            raise ValueError("Valid confirmation for this user's current cart required")
        if high and args.get("confirm_high_value") is not True:
            raise ValueError("Ask for an additional confirmation for orders above 2000 rupees")
        oid=secrets.token_urlsafe(12)
        db.execute("INSERT INTO purchases VALUES (?,?,?,0,?)",(oid,user_id,now,data))
        db.execute("DELETE FROM basket WHERE uid=?",(user_id,))
        db.execute("DELETE FROM previews WHERE uid=?",(user_id,))
        return dict(current,order_id=oid,status="PLACED")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description="Import a normalized Twiggy JSON catalogue")
    parser.add_argument("catalogue",type=Path)
    parser.add_argument("--db",default=Path(__file__).with_name("twiggy.sqlite3"))
    opts=parser.parse_args()
    import_catalogue(sqlite3.connect(opts.db),json.loads(opts.catalogue.read_text(encoding="utf-8-sig")))

