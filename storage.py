"""MongoDB connection and indexes shared by the API and import commands."""
import os

from pymongo import MongoClient
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern


def connect():
    client = MongoClient(
        os.getenv("TWIGGY_MONGO_URI", "mongodb://127.0.0.1:27018/?replicaSet=twiggy"),
        serverSelectionTimeoutMS=5000,
    )
    return client.get_database(os.getenv("TWIGGY_MONGO_DB", "twiggy"))


def initialize(db):
    topology = db.command("hello")
    if not topology.get("setName") and topology.get("msg") != "isdbgrid":
        raise RuntimeError("Twiggy needs a MongoDB replica set or sharded cluster for checkout transactions")
    db.users.create_index("token_hash", unique=True)
    db.users.create_index("email", unique=True, partialFilterExpression={"email": {"$type": "string"}})
    db.users.create_index("google_subject", unique=True, sparse=True)
    db.google_tickets.create_index("expires", expireAfterSeconds=0)
    db.users.create_index("share.token_hash", unique=True, sparse=True)
    db.restaurants.create_index("city_key")
    db.dishes.create_index("restaurant_id")
    db.purchases.create_index("uid")
    db.purchases.create_index([("uid", 1), ("created", -1)])


def transaction(db, operation):
    with db.client.start_session() as session:
        return session.with_transaction(
            operation, read_concern=ReadConcern("snapshot"), write_concern=WriteConcern("majority")
        )
