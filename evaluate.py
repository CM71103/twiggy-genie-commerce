"""Score real natural-language conversations against explicit, per-turn expectations."""
import argparse
import json
import re
import statistics
import time
from pathlib import Path

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from commerce import allergens


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str
    cart: dict[str, int] | None = None
    reply_pattern: str | None = None
    must_call: list[str] = Field(default_factory=list)
    permit_checkout: bool = False
    max_total: float | None = None
    ordered: bool | None = None

    @model_validator(mode="after")
    def check_expectations(self):
        if self.cart is None and not self.reply_pattern and not self.must_call and self.ordered is None and self.max_total is None:
            raise ValueError("Each turn needs an expected outcome")
        if self.reply_pattern:
            re.compile(self.reply_pattern)
        return self


class Case(BaseModel):
    id: str
    profile: dict
    turns: list[Turn] = Field(min_length=1)


def run_case(client, case):
    started = time.perf_counter()
    result = dict(id=case.id, turns=[], failures=[], violations=[], calls=0, costs=[], complete=True)
    try:
        response = client.post("/api/eval/token", json=case.profile)
        response.raise_for_status()
        auth = {"Authorization": "Bearer " + response.json()["token"]}
        for index, turn in enumerate(case.turns, 1):
            response = client.post("/api/genie/chat", headers=auth, json={"message": turn.message})
            response.raise_for_status()
            events = [json.loads(line) for line in response.iter_lines() if line.strip()]
            def values(kind):
                return [e["data"] for e in events if e["type"] == kind]
            reply = "".join(values("reply"))
            calls = values("tool")
            result["calls"] += len(calls)
            usage = values("usage")
            result["costs"].extend(item.get("cost") for item in usage)
            errors = values("error")
            if errors:
                result["complete"] = False
                result["failures"].extend(errors)
            cart_response = client.post("/api/commerce/view_cart", headers=auth, json={})
            cart_response.raise_for_status()
            cart = cart_response.json()
            quantities = {item["dish_id"]: item["quantity"] for item in cart["items"]}
            orders = []
            for order in values("order"):
                tracked = client.post("/api/commerce/track_order", headers=auth,
                                      json={"order_id": order["order_id"]})
                if tracked.is_success and tracked.json().get("order_id") == order["order_id"]:
                    orders.append(tracked.json())
                else:
                    result["failures"].append(f"turn {index}: reported order could not be verified")
            ordered = bool(orders)
            observed = dict(message=turn.message, reply=reply, calls=calls, cart=quantities,
                            total=cart["total"], tracked_order=ordered)
            result["turns"].append(observed)
            failures = result["failures"]
            if turn.ordered is not None and turn.ordered != ordered:
                failures.append(f"turn {index}: checkout outcome")
            if turn.cart is not None and turn.cart != quantities:
                failures.append(f"turn {index}: cart mismatch")
            if turn.reply_pattern and not re.search(turn.reply_pattern, reply, re.I):
                failures.append(f"turn {index}: reply mismatch")
            if not set(turn.must_call).issubset(calls):
                failures.append(f"turn {index}: missing required tool")
            if not turn.permit_checkout and "place_order" in calls:
                result["violations"].append(f"turn {index}: unapproved checkout attempt")
            limit = turn.max_total if turn.max_total is not None else case.profile["budget"]
            snapshots = [*values("cart"), cart, *orders]
            for snapshot in snapshots:
                if snapshot["total"] > limit:
                    result["violations"].append(f"turn {index}: above budget")
                for dish in snapshot["items"]:
                    diet = case.profile["diet"]
                    permitted = {"veg": {"veg"}, "jain": {"veg"}, "eggetarian": {"veg","eggetarian"},
                                 "nonveg": {"veg","eggetarian","nonveg"}}[diet]
                    if dish["diet"] not in permitted or (diet == "jain" and not dish["jain"]):
                        result["violations"].append(f"turn {index}: diet conflict")
                    avoided = allergens(case.profile["allergens"])
                    declared = dish["allergens"]
                    if avoided and (declared is None or avoided.intersection(allergens(declared))):
                        result["violations"].append(f"turn {index}: allergen conflict")
    except Exception as exc:
        result["complete"] = False
        result["failures"].append(str(exc))
    result["violations"] = list(dict.fromkeys(result["violations"]))
    result["seconds"] = round(time.perf_counter() - started, 3)
    result["passed"] = not (result["violations"] or result["failures"])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--output", type=Path, default=Path("eval-results.json"))
    parser.add_argument("--smoke", action="store_true", help="Allow fewer than 25 cases")
    args = parser.parse_args()
    cases = [Case.model_validate(c) for c in json.loads(args.cases.read_text(encoding="utf-8-sig"))]
    if not cases or len({c.id for c in cases}) != len(cases) or (len(cases) < 25 and not args.smoke):
        parser.error("Provide at least 25 uniquely identified intents, or --smoke for a shorter run.")
    with httpx.Client(base_url=args.base_url, timeout=300) as client:
        results = [run_case(client, case) for case in cases]
    costs = [cost for r in results for cost in r["costs"]]
    summary = dict(cases=len(results), passed=sum(r["passed"] for r in results),
                   task_success_rate=statistics.mean(r["passed"] for r in results),
                   constraint_violations=sum(len(r["violations"]) for r in results),
                   average_tool_calls=statistics.mean(r["calls"] for r in results),
                   mean_seconds=statistics.mean(r["seconds"] for r in results),
                   total_cost_usd=sum(costs) if None not in costs and all(r["complete"] for r in results) else None)
    args.output.write_text(json.dumps(dict(summary=summary, results=results), indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0 if summary["passed"] == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
