# Twiggy and Genie

Twiggy serves one catalogue, cart and checkout implementation over REST and MCP. Genie uses the remote MCP endpoint just like an external assistant.

## Run locally

Use Python 3.11 or newer. From this directory in PowerShell:

~~~powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:GENIE_BASE_URL = "https://api.openai.com/v1"
$env:GENIE_MODEL = "YOUR_TOOL_CALLING_MODEL"
# Set GENIE_API_KEY privately in the server environment.
python -m uvicorn main:app --host 127.0.0.1 --port 8000
~~~

Open http://127.0.0.1:8000 to register and chat. The API, checkout and external MCP clients can run independently of an LLM key. The database starts empty. Import a normalized catalogue with the command below. The import replaces the current catalogue and invalidates existing previews. Use a separate database for evaluation.

~~~powershell
python commerce.py demo_catalogue.json --db twiggy.sqlite3
~~~

The included fictional demo has two Bengaluru restaurants and seven dishes. Replace the input filename to import your own normalized JSON. The root JSON object contains restaurants and dishes arrays. See commerce.Restaurant and commerce.Dish for fields, allowed values and numeric bounds. Prices are whole INR, times are minutes, and coordinates are decimal degrees. An unknown allergen list is null. Free-form descriptions are discarded on import.

## Connect an MCP client

~~~powershell
$profile = @{diet="veg"; allergens=@("peanut"); city="Bengaluru"; budget=300} | ConvertTo-Json
$token = (Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/eval/token -ContentType application/json -Body $profile).token
~~~

Create a Streamable HTTP connection to http://127.0.0.1:8000/mcp in MCP Inspector. Add the request header Authorization with value Bearer followed by a space and the token. Each call to the token endpoint creates a fresh test user. Signup and login use separate endpoints for durable accounts. Login rotates the bearer token.

Start with search_restaurants, choose a dish_id, then use add_to_cart and view_cart. To change quantities use operation set; quantity zero removes an item. To swap, use operation swap and replace_dish_id. Show the preview_order result before asking permission to place_order. Pass its confirmation_id after approval. For totals above ₹2,000 obtain an additional approval before setting confirm_high_value. track_order and cancel_order take the resulting order_id.

## Deployment

[Try the GitHub Pages preview](https://cm71103.github.io/twiggy-genie-commerce/). It runs a sample menu and demo checkout in the browser without accounts or real orders. GitHub Pages serves static files. Run the Python service separately for live Genie chat, authentication, and the remote MCP endpoint.

Use one application process and a persistent SQLite volume. The Dockerfile serves port 8000. Mount writable storage at /data, set TWIGGY_ALLOWED_HOSTS to the external hostname, and terminate TLS at the reverse proxy. Import into the same TWIGGY_DB file served by the app. Genie defaults to the loopback MCP URL; set TWIGGY_MCP_URL if the backend runs at a different address. Keep model credentials on the server.

## Evaluation status

The challenge catalogue and the 40 official sample intents have not been supplied. Official task success, constraint violations, average tool calls, latency and cost are unmeasured. Development checks do not count toward the required 25 official cases.

In a live Gemini 2.5 Flash smoke run on the fictional catalogue, 2 of 3 cases passed with 0 observed constraint violations. Genie averaged 6.67 traced tool calls and 13.23 seconds per case. The provider did not report USD cost. Its rate limit interrupted the closed-restaurant fallback case. On a retry, Genie kept searching for the original dish rather than applying the fallback. After clarifying how to broaden a search when the customer delegates the choice, the isolated case passed in 16.78 seconds with 6 traced tool calls and 0 observed violations.

Development smoke cases and instructions for running the official inputs are in [EVALS.md](EVALS.md).
