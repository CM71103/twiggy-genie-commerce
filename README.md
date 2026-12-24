# Twiggy and Genie

Twiggy serves one catalogue, cart and checkout implementation over REST and MCP using FastAPI and MongoDB. Genie uses LangGraph to orchestrate the conversation and calls a private Mastra service for each streamed Gemini step. Genie uses the same MCP endpoint as external assistants. The configured model interprets typed food requests. Set `NVIDIA_API_KEY` on the model service (or the Render web service) to use NVIDIA Nemotron 3.5 Lightning 30B first. Each NVIDIA model step has a 6.5-second deadline and falls back to Gemini on error or empty output. Keep `GEMINI_API_KEY` configured for fallback. Model-proposed tool calls still go through the same MCP validation and checkout guards. Every free-text request except explicit transaction approvals goes through a structured model call. The backend validates the result and checks live catalogue data before showing options. Verified dish selections and approvals work without another model call. Free-text ordering requires a working model provider.

## Render and MongoDB Atlas

Use the repository Blueprint in `render.yaml` to create a single free web service. Configure `TWIGGY_MONGO_URI` for a dedicated Atlas database user with read/write access to `twiggy_official_v1` and set `GEMINI_API_KEY` in Render. Allow the service's outbound IP ranges in the Atlas project. Keep both secrets out of Git.

The image fetches the published ZIP and verifies its SHA-256 during the build. Startup seeds a new empty database and preserves an existing catalogue on restart. FastAPI listens on Render's assigned port. Mastra binds only to loopback. The public origin serves Genie at `/`, readiness at `/healthz`, token creation at `/api/eval/token` and Streamable HTTP at `/mcp`. Test the deployed app using the commands below with the Render HTTPS origin in place of localhost. Free services can take time to wake after inactivity.

## Run locally

With Docker Compose, set `GEMINI_API_KEY` in your environment and run:

~~~powershell
docker compose up --build -d
docker compose exec web python commerce.py demo_catalogue.json
~~~

Open http://127.0.0.1:8000 to register and chat. The API, checkout and external MCP clients can run independently of Gemini. The demo has two fictional restaurants and seven dishes in Bengaluru.

When you have the challenge archive, import it in place of the demo. The importer keeps the official restaurant and dish IDs and uses the JSON files from the ZIP.

~~~powershell
docker compose cp PATH_TO_OFFICIAL_ZIP web:/tmp/twiggy_genie_v1.zip
docker compose exec web python commerce.py /tmp/twiggy_genie_v1.zip
~~~

## Optional Google sign-in

Create a Google OAuth client of type **Web application**. Register `https://YOUR-RENDER-HOST/api/auth/google/callback` as an authorized redirect URI. In Render, set `GOOGLE_OAUTH_CLIENT_ID` and `GOOGLE_OAUTH_CLIENT_SECRET`. The callback uses the Render hostname automatically. For a custom HTTPS domain, set `GOOGLE_OAUTH_ORIGIN` to the site's origin without a trailing path.

For public Google sign-in, configure the OAuth consent screen for an external audience and publish it. In Google's testing mode, add the accounts that will test the sign-in. Without the environment variables, Genie hides the Google button. Google sign-in creates a separate account identified by Google's account ID and asks for delivery preferences on first use. Existing email accounts, their order history and the evaluation token flow continue to work.

## Ordering features

- **Add & review** adds the selected catalogue dish and opens its checkout preview. Genie rechecks the dish, the price, and delivery limits before adding it. Only a separate approval can place the order.

- **Live tracking** appears in chat after checkout. The browser subscribes to an authenticated event stream and reconnects when needed.
- **Your usual** suggests a dish from recent non-cancelled orders that still fits the current profile, budget and menu. Asking about it leaves the cart untouched.
- **Group ordering** lets the owner share a two-hour invite. Guests can add eligible quantities to the same cart. An addition invalidates an existing checkout preview. The link closes when the owner revokes it or completes checkout.
- **Voice and Hinglish** are available from the chat composer. In a browser with speech recognition, **Speak** fills a draft for review. **Read reply** uses browser speech synthesis. Choose **Hinglish** to request Roman-script Hindi-English replies and Hindi speech recognition. Browser voice support varies and microphone use requires permission.
- **Meal suggestions** change by time of day in India. Selecting a suggestion fills the message draft so the user can edit it before sending.

To run the services directly, use Python 3.11 or newer, Node.js 22.13 or newer, and a MongoDB replica set. In one terminal, start Mastra with `GEMINI_API_KEY` set:

~~~powershell
Set-Location mastra
npm ci
npm start
~~~

From the repository directory in a second terminal:

~~~powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:TWIGGY_MONGO_URI = "mongodb://127.0.0.1:27018/?replicaSet=twiggy"
python commerce.py demo_catalogue.json
python -m uvicorn main:app --host 127.0.0.1 --port 8000
~~~

Use a new database for evaluation by setting `TWIGGY_MONGO_DB`. The importer replaces the catalogue and invalidates existing checkout previews. The root JSON object contains `restaurants` and `dishes` arrays. See `commerce.Restaurant` and `commerce.Dish` for fields and numeric bounds. Prices are whole INR, times are minutes, and coordinates are decimal degrees. An unknown allergen list is null. The importer discards free-form descriptions.

### Move an existing SQLite database

~~~powershell
python migrate_sqlite.py twiggy.sqlite3
~~~

Run this against an empty MongoDB database before importing the demo catalogue or starting to serve traffic. It copies accounts, token digests, profiles, the catalogue, carts, and order history. Existing checkout previews expire during migration. The SQLite source is opened read-only.

## Connect an MCP client

With the Python dependencies installed, run `python try_mcp.py` to test Render with the official MCP Python client. It creates a fresh Hyderabad test user, lists the tools, checks the menu, adds two vegetarian biryanis and verifies the preview. It never places an order or prints the token. To test a local service seeded with the contest catalogue, run `python try_mcp.py http://127.0.0.1:8000`.

For manual testing on Render, replace `http://127.0.0.1:8000` in both addresses below with `https://twiggy-genie-commerce-4803.onrender.com`.

~~~powershell
$profile = @{diet="veg"; allergens=@("peanut"); city="Bengaluru"; budget=300} | ConvertTo-Json
$token = (Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/eval/token -ContentType application/json -Body $profile).token
~~~

Create a Streamable HTTP connection to http://127.0.0.1:8000/mcp in MCP Inspector. Add the request header Authorization with value Bearer followed by a space and the token. Each call to the token endpoint creates a fresh test user. Signup and login use separate endpoints for durable accounts. Login rotates the bearer token. Sessions expire after 24 hours. Tokens created before expiry tracking was introduced are invalid. Sign in again or request a fresh evaluation token. Authenticated `POST /api/logout` invalidates the session, checkout preview and active group link.

The application limits requests per client IP over a rolling minute to 15 login attempts, 10 signups and 120 evaluation tokens. Counters are per process. For public hosting, configure HTTPS, trusted proxy addresses and shared rate limits at the gateway. Keep the Mastra service and database private. The browser holds its token in session storage. The live app uses a same-origin content policy and disables API response caching.

Run `python -m unittest test_security test_genie -v` for session and ordering regressions.

Start with search_restaurants, choose a dish_id, then use add_to_cart and view_cart. To change quantities use operation set; quantity zero removes an item. To swap, use operation swap and replace_dish_id. Show the preview_order result before asking permission to place_order. Pass its confirmation_id after approval. For totals above ₹2,000 obtain an additional approval before setting confirm_high_value. track_order and cancel_order take the resulting order_id.

## Deployment

[Try the GitHub Pages preview](https://cm71103.github.io/twiggy-genie-commerce/). It runs a sample menu and demo checkout in the browser without accounts or real orders. GitHub Pages serves static files. Run the Python service separately for live Genie chat, authentication, and the remote MCP endpoint.

Keep MongoDB and Mastra on a private network. Use a persistent MongoDB replica set or a managed cluster and set `TWIGGY_MONGO_URI` plus `TWIGGY_MONGO_DB` on the web service. Set `TWIGGY_MASTRA_URL` to the private Mastra address and supply the Gemini key to Mastra only. Set `TWIGGY_ALLOWED_HOSTS` to the external MCP hostname, and terminate TLS at the reverse proxy. Run one web worker for chat continuity. In Compose, only the web service publishes a port.

## Evaluation status

The official v1 archive contains 120 restaurants, 3,000 dishes and 40 sample intents. The evaluation runner reads those intents directly. Development checks do not count toward the required 25 official cases.

### Latest full run with ranked alternatives

All 40 original v1 prompts completed with fresh local users and three workers. **37/40 passed (92.5%)** with zero observed cart or checkout constraint violations and no placement attempts. Mean time per case fell from 29.49 to 2.735 seconds, including verification reads. The run averaged 2.125 traced calls. Estimated model cost was $0.009739 at the rates below. Actual billing is unknown.

This run used the earlier local-shortcut routing. Only one case recorded model usage. The results and latency below describe that version. The current structured model routing has not been scored against all 40 intents.

Cases 5, 15 and 29 still require customer decisions because Pune and Delhi lack the requested biryanis. In separate follow-ups, selecting a related dish reached checkout in both cities. For case 5, choosing ten ₹228 paneer portions left the cart empty until the customer approved the ₹2,280 total above their ₹400 budget. The next yes triggered a second checkout prompt. No purchase was made. These follow-ups are excluded from the 37/40 score.

### Immediate checkout previews

For explicit requests to order a spicy, mild or light meal, Genie can select a matching dish and show the checkout preview immediately. It still asks for approval before purchase. Budget-only messages still trigger a preference question. The catalogue has no nutrition data, so light meals use dish types such as salad, sprouts, idli and khichdi.

**Earlier full official v1 rerun on commit `1358c48` — 37/40 passed (92.5%).** All 40 original prompts completed with fresh local users, no retries and no simulated selections. Cases 1 and 2 now preview a ₹272 vegetarian dosa and a ₹483 Jain-friendly sprouts chaat. Every previously passing case still passed. Cases 5, 15 and 29 remain unresolved because the supplied Pune and Delhi menus have no biryani.

The run recorded zero observed constraint violations and zero placement attempts. It averaged 2.95 traced tool calls and 29.49 seconds per case with three workers. Estimated model cost was $0.123081 at the rates below. Actual billing is unknown.

### Previous full official v1 results

**35/40 passed (87.5%)** after adding direct previews for unambiguous quantity requests. The run used fresh local profiles and the original prompts. There were zero observed cart or checkout constraint violations and zero placement attempts. Mean latency was 38.56 seconds per case with provider pacing, and the mean was 2.825 traced tool calls. Observed usage cost an estimated $0.118651 at the rates below, including one interrupted attempt on case 33 that completed on retry. Actual billing is unknown.

Cases 8, 22 and 36 now preview two matching portions and wait for approval. Cases 1 and 2 wait for a dish selection. Delhi and Pune have no biryani in the supplied catalogue, so cases 15 and 29 offer related dishes and case 5 cannot reach high-value confirmation. All five remain failures under the original automated checks.

In a separate test with a simulated customer choice, 7 of the 8 previously failing requests reached a preview. The runner checked the selected dish ID, quantity and total. A separate Mumbai regression for ₹2,860 required an additional yes and stopped before purchase. See [evaluation instructions](EVALS.md).

### Earlier baseline

The **official v1 run completed all 40 cases** against a separate local MongoDB database. Mastra was configured to request `google/gemini-2.5-flash`. These are automated scores.

| Metric | Result |
| --- | ---: |
| Task success | 32/40 (80%) |
| Observed cart and checkout constraint violations | 0 |
| Average tool calls per case | 2.8 |
| Mean latency per case | 41.95 s |
| Estimated model cost for observed usage, including retries | $0.144475 |

The initial run hit the provider's rate limit on 23 cases. All finished after retrying at a paced rate. Mean latency and tool calls are for final attempts, including queue time. The estimate uses $0.30 per million input tokens and $2.50 per million output tokens. Actual billing is unknown.

Seven cases expected a checkout preview and received dish choices or a clarification instead. The high-value intent asked for ten paneer biryanis in Pune, where the supplied catalogue has no matching dish at an open restaurant. That case did not reach the extra approval step. A separate checkout check using a real catalogue dish confirmed that the server rejects placement above ₹2,000 without the additional approval. The automated evaluator checks structured cart and order data and does not verify every claim in free-form recommendations.

A separate **Add & review follow-up** passed 7 of those 8 cases, with zero observed constraint violations and no purchases. It simulated a customer selecting a verified card where one was offered. The Pune paneer biryani request still could not reach a high-value checkout. The original 32/40 score above reports the original test conversations.

The full official suite was rerun on commit `8329f46` using a fresh database and no synthetic dish selections. The same **32 of 40 cases passed**, with no observed cart or checkout constraint violations and no placement attempts. All **124 displayed dish cards** matched the official catalogue and applicable diet, allergen, budget, and delivery checks. The same seven missing previews and one missing high-value approval remained. Two interrupted cases completed on retry. The rerun averaged 2.75 traced tool calls and 43.78 seconds per case, with an estimated $0.140570 for observed token usage including retries. Actual billing is unknown.

The Gemini 2.5 Flash smoke run on LangGraph, Mastra, and MongoDB passed all 4 fictional demo cases with 0 observed constraint violations. Genie averaged 6.5 traced tool calls and 19.95 seconds per case. USD cost was unavailable from the provider. A separate MongoDB concurrency check confirmed that two simultaneous attempts with the same checkout confirmation created exactly one order.

Development smoke cases and instructions for running the official inputs are in [EVALS.md](EVALS.md).
