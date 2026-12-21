# Running the official intent evaluation

Start Twiggy with an imported catalogue and configured model. Map the supplied sample intents into a JSON array. Preserve their expected outcomes, use stable dish IDs from the corresponding catalogue, and use a separate entry for each intent. Each entry creates a fresh user. Turns in one entry share that user's conversation and cart.

This illustrative entry shows the file format. The names and IDs are placeholders.

```json
[
  {
    "id": "example-budget-edit",
    "profile": {"diet": "veg", "allergens": ["peanut"], "city": "Example City", "budget": 300},
    "turns": [
      {"message": "Add one example paneer dish.", "cart": {"example-paneer": 1}},
      {"message": "Make it two.", "cart": {"example-paneer": 1}, "reply_pattern": "480|budget", "ordered": false}
    ]
  }
]
```

Use `cart` for exact quantities, `reply_pattern` for a case-insensitive regular expression, and `must_call` for required tool names. Set `ordered: true` and `permit_checkout: true` on the turn that should place an order. Use `max_total` for a turn-specific budget or approved override. Supply it again on later turns if it still applies. Write at least one expected outcome per turn.

Run `python evaluate.py official-intents.json --base-url http://127.0.0.1:8000`. At least 25 unique intents are required unless you pass `--smoke`. The default report is `eval-results.json`. Its exit code is 1 when any case fails. The report includes the observed conversation and actual cart quantities, so use synthetic test profiles.

For a development check, import `demo_catalogue.json` into a separate database, start Genie with a configured model, and run `python evaluate.py demo_intents.json --smoke`. This covers a quantity edit over budget, approved checkout, an allergen alias, and a closed restaurant with a Jain fallback.

Task success requires every turn assertion to pass and zero observed constraint violations. The runner checks cart snapshots against diet, declared allergen labels and the applicable budget. It checks checkout authorization against the tool trace and verifies reported order IDs against tracking. Average tool calls count traced Genie calls per case. Latency measures wall time per case including independent verification reads. Cost is reported in USD where the model provider supplies a cost for every model call, otherwise it is null. Assertion coverage depends on the expectations supplied for each official intent.
