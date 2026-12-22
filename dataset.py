"""Read the published Twiggy v1 archive without extracting it."""
import json
from zipfile import ZipFile


def official_json(path, name):
    with ZipFile(path) as archive:
        return json.loads(archive.read(f"twiggy_genie_v1/{name}.json"))


def official_catalogue(path):
    restaurants = [
        {"restaurant_id": row["id"], "latitude": row["lat"], "longitude": row["lng"],
         **{key: row[key] for key in ("name", "city", "cuisine", "rating", "is_open")}}
        for row in official_json(path, "restaurants")
    ]
    dishes = [
        {"dish_id": row["id"], "diet": {"egg": "eggetarian"}.get(row["veg_type"], row["veg_type"]),
         "jain": row["jain_friendly"], "spice": row["spice_level"], "prep_time": row["prep_minutes"],
         **{key: row[key] for key in ("restaurant_id", "name", "price", "rating", "allergens")}}
        for row in official_json(path, "dishes")
    ]
    return {"restaurants": restaurants, "dishes": dishes}
