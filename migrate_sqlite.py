"""Copy an existing Twiggy SQLite database into an empty MongoDB database."""
import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from commerce import city_key
from storage import connect, initialize, transaction


def read_sqlite(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("BEGIN")
        users = {
            user_id: {"_id": user_id, "token_hash": token_hash, "profile": json.loads(profile)}
            for user_id, token_hash, profile in conn.execute("SELECT id, token_hash, profile FROM users")
        }
        for email, user_id, salt, password_hash in conn.execute("SELECT email, user_id, salt, password_hash FROM accounts"):
            users[user_id].update(email=email, salt=salt, password_hash=password_hash)
        for user_id, cart in conn.execute("SELECT uid, data FROM basket"):
            users[user_id]["cart"] = json.loads(cart)
        restaurants = []
        for restaurant_id, raw in conn.execute("SELECT id, data FROM restaurants"):
            restaurant = json.loads(raw)
            restaurants.append(dict(restaurant, _id=restaurant_id, city_key=city_key(restaurant["city"])))
        dishes = [dict(json.loads(raw), _id=dish_id) for dish_id, raw in conn.execute("SELECT id, data FROM dishes")]
        orders = [
            {"_id": order_id, "uid": user_id, "created": created, "cancelled": bool(cancelled),
             "snapshot": json.loads(snapshot)}
            for order_id, user_id, created, cancelled, snapshot in conn.execute(
                "SELECT id, uid, created, cancelled, snapshot FROM purchases"
            )
        ]
    return {"users": list(users.values()), "restaurants": restaurants, "dishes": dishes, "purchases": orders}


def migrate(db, records):
    def copy(session):
        for name in records:
            if db[name].find_one({}, {"_id": 1}, session=session) is not None:
                raise ValueError("Use an empty MongoDB database for migration")
        for name, documents in records.items():
            if documents:
                db[name].insert_many(documents, session=session)

    transaction(db, copy)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    db = connect()
    try:
        initialize(db)
        records = read_sqlite(args.source)
        migrate(db, records)
        print("Copied " + ", ".join(f"{len(documents)} {name}" for name, documents in records.items()))
    finally:
        db.client.close()
