# Twiggy Genie

**Order food in natural language from Genie or an MCP-compatible assistant.** Both use the same restaurant catalogue, customer profile, cart and checkout rules.

[Open Genie](https://twiggy-genie-commerce-4803.onrender.com/) · [Try the browser demo](https://cm71103.github.io/twiggy-genie-commerce/) · [Connect an MCP client](#connect-an-mcp-client) · [Run locally](#run-locally) · [Evaluation results](#evaluation-results)

> “Find me something spicy and vegetarian under ₹300 that arrives within 30 minutes. No peanuts.”

Genie turns that request into menu filters, checks eligible dishes in the delivery city and shows choices. The customer can refine the request, change quantities and review the total before approving an order. Twiggy simulates fulfillment. No money changes hands and no food is dispatched.

![Twiggy Genie browser demo showing the location selector, meal suggestions, chat composer, voice controls and cart](docs/genie-preview.png)

## Try a complete order

Use the **[Render app](https://twiggy-genie-commerce-4803.onrender.com/)** for the full experience. The first request may take longer while the service wakes up. The **[GitHub Pages demo](https://cm71103.github.io/twiggy-genie-commerce/)** runs a two-dish sample menu in the browser without an account. The screenshot above shows that demo.

1. Select **Create an account** and use a fresh email and password. Choose **Hyderabad**, **Vegetarian**, a **₹500** budget and no allergens for this example. Each reviewer gets an isolated cart and history.
2. Ask **“Order biryani for two.”** Choose a variant when Genie offers several matches.
3. Review the restaurant, quantity, ETA and total. To test a budget conflict, ask **“Make it three.”** Three ₹228 portions cost ₹684. Genie should ask before increasing the budget.
4. Review the latest preview and say **“yes”** only when ready to place the simulated order. Track it in chat or cancel while it is still placed or accepted.

### What you can try

| Feature | How to use it |
| --- | --- |
| Preferences | Set a diet, allergens and default budget at signup. Try “Under ₹300” followed by “Chinese, please.” |
| Location | Choose a city or grant **Use current location** access. Review the detected city and enter the street address manually. Switching cities clears the previous cart and group link. |
| Voice and Hinglish | **Speak** fills an editable draft. **Read reply** speaks the answer. Try “Do logon ke liye dosa, ₹450 ke andar.” Browser speech support varies. |
| Meal suggestions | The suggested meal changes with the time of day in India. |
| Past orders | **Your usual** checks recent non-cancelled orders against the current catalogue and profile. |
| Group orders | **Create group link** lets guests add eligible dishes for two hours. The owner reviews and places the order. |
| Live tracking | Server-sent events push status changes into the conversation. The simulator advances one stage per minute. |

The official catalogue covers **Bengaluru, Chennai, Delhi, Hyderabad, Mumbai and Pune**. It contains **120 restaurants and 3,000 dishes**. Menus vary by city. ETA combines preparation time with estimated travel at 20 km/h, using saved coordinates when available and otherwise the city centre.

## Connect an MCP client

| Connection setting | Value |
| --- | --- |
| Transport | Streamable HTTP |
| Public MCP URL | `https://twiggy-genie-commerce-4803.onrender.com/mcp` |
| Test user | `POST https://twiggy-genie-commerce-4803.onrender.com/api/eval/token` |
| Request header | `Authorization: Bearer <token>` |
| Session lifetime | 24 hours |

### Quick check with the Python SDK

From the repository root, run these commands in PowerShell with Python 3.12 installed. This path uses the hosted server and requires no local database or model key.

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe try_mcp.py
~~~

[try_mcp.py](try_mcp.py) creates a fresh test user, checks all eight tool names, searches for a vegetarian biryani, verifies the menu, adds two portions and checks the preview. It stops before placement. A hosted run on 26 December 2026 returned **2 × Veg Dum Biryani at ₹228 each, ₹456 total**.

### Manual check with MCP Inspector

Run the following in PowerShell. Each token request creates a fresh user. The command copies the complete authorization value to your clipboard.

~~~powershell
$baseUrl = "https://twiggy-genie-commerce-4803.onrender.com"
$body = @{
    diet = "veg"
    allergens = @()
    city = "Hyderabad"
    budget = 500
} | ConvertTo-Json

$session = Invoke-RestMethod -Method Post -Uri "$baseUrl/api/eval/token" -ContentType "application/json" -Body $body
Set-Clipboard -Value "Bearer $($session.token)"
npx -y @modelcontextprotocol/inspector
~~~

The response is `{"token":"..."}`. Supported diets are `veg`, `jain`, `eggetarian` and `nonveg`. Keep the token private.

1. In Inspector, add a server named `twiggy`, select **Streamable HTTP** and enter the public MCP URL.
2. In **Settings → Custom Headers**, add `Authorization` and paste the clipboard value.
3. Connect, open **Tools** and list the tools. Use the same token throughout the flow.

### Tool reference

Use IDs returned by the previous call. The example IDs below came from the Hyderabad test profile. Prices are in rupees, ETA in minutes and spice levels range from 0 to 5.

| Tool | Example input | What to check |
| --- | --- | --- |
| `search_restaurants` | `{"query":"biryani","max_price":250}` | Eligible dishes at open restaurants. The price cap is per portion. |
| `get_menu` | `{"restaurant_id":"R076"}` | Verify the dish ID and current price. |
| `add_to_cart` | `{"dish_id":"D1879","quantity":2}` | Review the updated basket. Each cart belongs to one restaurant. |
| `view_cart` | `{}` | Check quantities and total. |
| `preview_order` | `{}` | Show the snapshot and total to the customer. Save the returned `confirmation_id`. |
| `place_order` | `{"confirmation_id":"<from preview>"}` | Call after approval. Save the returned `order_id`. |
| `track_order` | `{"order_id":"<from placement>"}` | Read the current simulated status. |
| `cancel_order` | `{"order_id":"<from placement>"}` | Cancel during `PLACED` or `ACCEPTED`. |

Search also supports `cuisine`, `diet`, `allergens`, `min_rating`, `max_eta`, `min_spice` and `max_spice`. Use `operation: "set"` to replace a quantity, including zero to remove a line. Use `operation: "swap"` with `replace_dish_id` to replace a dish atomically.

## How checkout stays under customer control

- **Eligibility.** The commerce service checks the saved diet and allergens, restaurant availability and cart ownership. It excludes dishes with unknown allergen data when the user has declared allergies. The official importer discards free-form restaurant descriptions, including embedded instructions.
- **Budget.** An over-budget edit requires approval of the exact proposed total. An external client supplies `approved_total` only after that approval. Permission to change the cart is separate from permission to place the order.
- **Confirmation.** A preview creates a random ID tied to the user and cart snapshot for five minutes. A cart edit, including a guest addition, invalidates it. Placement rechecks the snapshot and consumes the confirmation in the same MongoDB transaction that creates the order.
- **High-value orders.** Above ₹2,000, Genie requests a second confirmation. External clients must obtain it before sending `confirm_high_value: true`. The server checks the flag and preview. The client is responsible for presenting the prompts.

To verify invalidation, preview two portions, set the quantity to one and submit the old confirmation ID. The server should reject it. Request a fresh preview before proceeding.

## Architecture

~~~mermaid
flowchart LR
    Web[Genie web app] --> Graph[FastAPI and LangGraph]
    Graph <--> Model[Private Mastra service]
    Model --> Provider[NVIDIA or Gemini]
    Graph --> MCP[Authenticated MCP server]
    Client[External assistant] --> MCP
    MCP --> Commerce[Commerce rules]
    REST[REST API] --> Commerce
    Commerce --> DB[(MongoDB)]
    Commerce --> Simulator[Order simulator]
~~~

LangGraph coordinates the conversation. Mastra interprets requests and proposes tool calls. Python validates the structured result and applies catalogue rules. Genie uses the official MCP Python SDK and keeps `place_order` outside the model’s tool list. Explicit approval activates a separate checkout path.

| Area | Implementation |
| --- | --- |
| Web app | [HTML, CSS and JavaScript](static/) with a [React shader component](ui/identity.jsx), a streamed chat response, cart updates and selected tool activity |
| Conversation | [Genie and LangGraph](genie.py) and [Mastra](mastra/server.mjs) |
| Commerce | [FastAPI routes](main.py), [MCP schemas](mcp_server.py), [business rules](commerce.py) and [MongoDB storage](storage.py) |
| Data and tests | [Dataset adapter](dataset.py), [evaluation runner](evaluate.py), [agent tests](test_genie.py) and [security tests](test_security.py) |

The REST adapter accepts `POST /api/commerce/{action}` using the same eight names and argument objects. Other entry points include `GET /api/profile`, `PATCH /api/profile`, `POST /api/genie/chat`, `GET /api/genie/cart` and `GET /api/orders/{order_id}/events`. See [ARCHITECTURE.md](ARCHITECTURE.md) for the data model, transaction boundaries and trade-offs.

## Run locally

### Docker Compose

Install Git and Docker with Compose. Start in PowerShell.

~~~powershell
git clone https://github.com/CM71103/twiggy-genie-commerce.git
Set-Location twiggy-genie-commerce
Copy-Item .env.example .env
~~~

Add your `GEMINI_API_KEY` to `.env` for free-text chat. The commerce API and MCP tools work independently of the model. Compose starts a MongoDB replica set, a private Mastra service and the web app.

~~~powershell
docker compose up --build -d
docker compose ps
~~~

**Choose one catalogue.** Importing replaces the restaurant and dish collections and invalidates previews. Use a separate database for evaluations.

For the official dataset, download the [organizer’s ZIP](https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip) and run the following from the project root.

~~~powershell
$archive = Join-Path $HOME "Downloads/1797832421911-twiggy_genie_v1.zip"
docker compose cp $archive web:/tmp/twiggy_genie_v1.zip
docker compose exec web python commerce.py /tmp/twiggy_genie_v1.zip
docker compose exec web python try_mcp.py http://127.0.0.1:8000
~~~

For a small development catalogue with two fictional restaurants and seven dishes in Bengaluru, use `docker compose exec web python commerce.py demo_catalogue.json`.

Open [local Genie](http://127.0.0.1:8000/) or connect Inspector to `http://127.0.0.1:8000/mcp`. Use the local base URL when generating the token too. Stop the services with `docker compose down`.

<details>
<summary>Run Python and Node directly</summary>

Use Python 3.12, Node.js 22.13+ and a MongoDB replica set. Native processes read exported environment variables. Set `GEMINI_API_KEY` in the first terminal, then run the following.

~~~powershell
Set-Location mastra
npm ci
npm start
~~~

In a second terminal at the repository root, configure the connection to your running replica set. The example assumes a local member on port 27018.

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:TWIGGY_MONGO_URI = "mongodb://127.0.0.1:27018/?replicaSet=twiggy"
$env:TWIGGY_MONGO_DB = "twiggy_dev"
.\.venv\Scripts\python.exe commerce.py demo_catalogue.json
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
~~~

The compiled visual assets are checked in. To rebuild after editing the React component, run `npm --prefix ui ci` and `npm --prefix ui run build`.

For an existing SQLite installation, run `python migrate_sqlite.py twiggy.sqlite3` against an empty MongoDB database before seeding or starting the app. The source is opened read-only.

</details>

## Evaluation results

**26 December 2026 · 35 of 40 official intents passed (87.5%).** This local run used the contest ZIP, a separate MongoDB replica set, FastAPI, the MCP server and live NVIDIA inference with Gemini fallback. It measures original prompts without simulated follow-up selections. The older 37/40 result used different routing.

| Measure | Recorded result |
| --- | ---: |
| Completed official cases | 40/40 |
| Observed cart or checkout constraint violations | 0 |
| Mean traced tool calls per case | 2.225 |
| Mean latency per case, including verification | 10.806 s |
| Estimated total cost for observed tokens | $0.053335 |
| Placement attempts | 0 |

The run used three workers and fresh test users. Cost estimates used $0.30 per million input tokens and $2.50 per million output tokens. Actual billing was unavailable. Automated checks cover structured outcomes and selected reply patterns. They cannot verify every free-text claim.

**What changed after a failure?** The first model-based run passed 34/40 in 9.128 seconds per case. Case 22 returned choices for a named recipe with a portion count. We clarified the model instructions for orders without a verb and enabled streaming token reporting. Case 22 passed on rerun. Model responses and latency vary.

**Five misses remain.** Cases 1 and 2 showed eligible choices when the evaluator expected a checkout preview. Cases 5, 15 and 29 had no matching eligible biryani in Pune or Delhi. Genie asked the customer to choose an alternative. Case 5 therefore never reached the second confirmation. No placements were attempted in the official run.

**Separate hosted checks.** An independent NVIDIA tool-calling client selected two vegetarian biryanis and stopped at the ₹456 preview on Render. [check_mcp.py](check_mcp.py) passed 15 additional contract checks on the hosted simulator, including diet, allergy, cart isolation, stale previews and the high-value confirmation guard. These are project tests, separate from the organisers' hidden tests.

~~~powershell
.\.venv\Scripts\python.exe check_mcp.py https://twiggy-genie-commerce-4803.onrender.com
~~~

This script creates two fresh users and attempts two placements that should be rejected. Run it only against a simulated checkout. In the full web app, quantity buttons, **Remove** and **Review order** use MCP directly. A new preview still requires the customer's approval.

### Reproduce the checks

With the virtual environment installed, run the offline tests from the repository root. The test suite covers authentication, location, budget handling, stale selections and checkout approvals.

~~~powershell
.\.venv\Scripts\python.exe -m unittest discover -v
~~~

With the official catalogue imported into Compose and a model key configured, run the full intent suite. This calls the configured model provider and may incur usage charges.

~~~powershell
docker compose exec web python evaluate.py /tmp/twiggy_genie_v1.zip --workers 3 --output /tmp/results.json
docker compose cp web:/tmp/results.json ./official-eval-current.json
~~~

Add `--limit 25` for a shorter run. Use `--estimate-rates INPUT OUTPUT` with the applicable prices per million tokens for a cost estimate. See [EVALS.md](EVALS.md) for retries, high-value checkout and separate follow-up tests, and [evaluation history](docs/evaluation-history.md) for earlier scores.

## Deployment and configuration

The [Render Blueprint](render.yaml) uses [Dockerfile.render](Dockerfile.render) to build one public web service. The build verifies the official ZIP’s SHA-256. [Startup](render_start.py) seeds an empty database, checks catalogue counts on restart and starts Mastra on loopback.

1. Create a MongoDB Atlas database user with read/write access to `twiggy_official_v1`. Allow the Render service’s outbound IP ranges in Atlas.
2. Create the Render service from the Blueprint and set `TWIGGY_MONGO_URI` and `GEMINI_API_KEY` as secrets. Review the optional settings below.
3. Check `GET /healthz` on your deployment ([hosted health check](https://twiggy-genie-commerce-4803.onrender.com/healthz)), then run `python try_mcp.py https://YOUR-HOST`. Health checks cover MongoDB and Mastra. A chat turn also tests model access.

| Setting | Purpose |
| --- | --- |
| `TWIGGY_MONGO_URI`, `TWIGGY_MONGO_DB` | MongoDB replica set connection and database name |
| `GEMINI_API_KEY`, `GENIE_MASTRA_MODEL` | Gemini access and model selection. Default model is `google/gemini-2.5-flash`. |
| `NVIDIA_API_KEY` | Optional primary provider using `nvidia/nemotron-3.5-lightning-30b-a3b`. Mastra falls back to Gemini on a failed step or an eight-second NVIDIA timeout. |
| `MASTRA_MIN_STEP_INTERVAL_MS` | Minimum spacing between Gemini step starts. The Render Blueprint sets 4,500 ms. |
| `TWIGGY_ALLOWED_HOSTS`, `TWIGGY_MCP_URL`, `TWIGGY_MASTRA_URL` | Accepted MCP hosts and internal service addresses. Render startup configures these automatically. |
| `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `GOOGLE_OAUTH_ORIGIN` | Optional Google sign-in. Register `https://YOUR-HOST/api/auth/google/callback` on a web OAuth client. Set the origin for a custom HTTPS domain. |

See [.env.example](.env.example) for local settings. Store secrets outside Git. Google sign-in uses a separate identity and requests delivery preferences on first use. Email login rotates the session token. Logout revokes the session, active checkout preview and group link.

Run one web worker for conversation continuity. MongoDB persists carts and orders. In-memory chat context and per-process rate limits reset on restart. A multi-worker deployment would need shared conversation state and rate limiting.

## AI usage log

| Area | How AI was used |
| --- | --- |
| Development | AI coding assistance supported implementation, UI iteration, debugging, tests and documentation. |
| Runtime | The configured language model interprets requests, resolves follow-ups and proposes tool calls. The commerce service validates each operation. |
| Evaluation | The runner sends the supplied prompts to Genie and scores outcomes with code. Simulated customer selections are reported separately. |

The UI uses [Paper Shaders](https://shaders.paper.design/) and [DM Sans](static/dm-sans-LICENSE.txt). See the [Paper notice](static/paper-NOTICE.txt) and [bundled license information](static/identity.js.LEGAL.txt).
