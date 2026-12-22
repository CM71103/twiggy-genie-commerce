# Running the official intent evaluation

Twiggy accepts the official v1 ZIP directly. Start Mastra and MongoDB as described in the README. In a fresh shell, select an isolated database, import the archive, then start the app.

```powershell
$env:TWIGGY_MONGO_DB = "twiggy_official_v1"
$env:TWIGGY_MCP_URL = "http://127.0.0.1:8004/mcp"
python commerce.py PATH_TO_OFFICIAL_ZIP
python -m uvicorn main:app --host 127.0.0.1 --port 8004
```

Run the official cases from another shell. Omit `--limit` to run all 40. A run needs at least 25 unique cases unless `--smoke` is passed.

```powershell
python evaluate.py PATH_TO_OFFICIAL_ZIP --base-url http://127.0.0.1:8004 --workers 3 --output official-eval-v1.json
```

Each official request is sent verbatim with a fresh user. Missing profile budgets default to ₹500, the signup default. The runner checks cart and order snapshots for diet, allergen and budget constraints. It uses checkout events for confirmation checks and conservative text heuristics for clarifications and refusals. For the high-value intent, it can accept a pending budget exception and one checkout confirmation to check for the extra prompt. It does not grant final high-value approval. Report these scores as automated signals. The runner does not grade every claim in free-form recommendations. Provider failures count as failed cases and are reported separately as incomplete.

Use `--estimate-rates INPUT OUTPUT` to estimate USD cost from observed token counts at a specified price per million tokens. This is separate from billed cost, which remains unknown when the provider does not report it.

If the model provider limits requests per minute, set `MASTRA_MIN_STEP_INTERVAL_MS` on the Mastra process to pace its steps. For example, 4500 spaces starts far enough apart to stay below 15 requests per minute from this process. Pass `--resume PREVIOUS_REPORT.json` with the same inputs to reuse completed cases and retry only incomplete ones. The report retains prior incomplete attempts and includes their observed token use in the estimated cost. Mean latency and tool calls refer to each case's final attempt.

To test the interactive follow-up separately, pass `--smoke --case-id 1 2 5 8 15 22 29 36 --exercise-selection` with the official ZIP. The runner can select the first verified card as a second user action and checks for a preview without approving a purchase. It checks the cart was empty before selection and verifies the exact selected ID, quantity and total afterwards. This changes the test conversation and should be reported separately from the original official-intent score.

Run `python -m unittest test_genie -v` for offline checks of budget follow-ups, name matching, ranking, substitutions and stale prices.

Run the high-value regression against the official v1 catalogue separately.

```powershell
python evaluate.py checkout_regression.json --smoke --base-url http://127.0.0.1:8004 --output official-eval-high.json
```

This uses an available Mumbai dish and a ₹5,000 profile budget to isolate the ₹2,000 checkout safeguard. It requires a preview, sends one yes and checks for the additional confirmation without placing an order.

Custom regression cases can also be supplied as a JSON array with stable dish IDs. Each entry creates a fresh user. Turns in one entry share that user's conversation and cart.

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
