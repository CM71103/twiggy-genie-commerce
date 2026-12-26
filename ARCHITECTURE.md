# Architecture

The browser sends authenticated chat turns to FastAPI. Genie opens an official MCP client session scoped to that bearer. External clients connect directly to the same Streamable HTTP endpoint. The REST commerce adapter and all eight MCP tools call commerce.run with the user identity resolved by the server.

## Identity and persistence

```mermaid
flowchart LR
    Browser -->|Authenticated chat| Genie[FastAPI + LangGraph]
    Genie -->|Messages and tool schemas| Mastra
    Mastra -->|Primary| NVIDIA
    Mastra -->|Fallback| Gemini
    Genie -->|User bearer| MCP
    Client[External assistant] -->|Streamable HTTP| MCP
    MCP --> Commerce
    REST --> Commerce
    Commerce --> MongoDB
    MongoDB -->|Order snapshot| Tracking[Status simulator]
    Tracking -->|SSE| Browser
```

The `users` document holds the profile, cart, active preview and optional group invite. Each `purchases` document references its owner by `uid` and stores the checkout snapshot. Dishes reference restaurants by `restaurant_id`. An order retains the price and quantity at checkout even after a catalogue refresh.

MongoDB stores user profiles, token digests, password verifiers, the catalogue, and immutable order snapshots. The cart and active preview live on the user's MongoDB document so competing edits and checkout attempts write to the same document. Password verifiers use scrypt with individual random salts. Each order read and cancellation includes the authenticated user ID in the lookup. Chat context is process-local and resets on restart. Run one worker for conversational continuity.

## Checkout

```mermaid
sequenceDiagram
    actor Customer
    participant Genie
    participant MCP
    participant MongoDB
    Customer->>Genie: Edit a quantity
    Genie->>MCP: add_to_cart with expected quantity
    MCP->>MongoDB: Check constraints, save cart, invalidate previous preview
    Genie->>MCP: preview_order
    MCP-->>Genie: Total, confirmation ID, expiry, high-value flag
    Genie-->>Customer: Show cart and ask for confirmation
    Customer->>Genie: Yes
    opt Total above ₹2,000
        Genie-->>Customer: Ask again
        Customer->>Genie: Yes
    end
    Genie->>MCP: place_order with confirmation ID
    MCP->>MongoDB: Revalidate and consume preview in one transaction
    MCP-->>Genie: Order ID and status
```

Cart controls bypass model inference. A quantity button sends the count and price the customer saw. The transaction rejects a stale count so a guest's edit cannot be overwritten by an old click. A successful edit of a nonempty cart generates a new preview. An empty cart has no approval button.

The service checks dietary eligibility and declared allergens at mutation and checkout. Search applies constraints at dish level. An edit that exceeds the active cart budget needs approval for the exact proposed total. Genie distinguishes permission to change the cart from permission to buy. External clients are responsible for actually presenting confirmation prompts to their users.

A preview stores its random identifier, owner, expiry and cart snapshot in MongoDB. Editing the cart removes the preview. Placement rechecks current eligibility and total, verifies the preview, saves the order and consumes the preview and basket in one MongoDB transaction. Two concurrent attempts cannot both place the same cart. Model output alone cannot manufacture a valid confirmation.

## Timing and catalogue assumptions

ETA combines preparation time with travel distance at a simulated 20 km/h. When only a city is provided, the calculation uses its centre or a centroid of local restaurants. An order advances one stage per elapsed minute. Tracking derives the current stage from its creation timestamp, including after process restarts. Cancellation is available during PLACED or ACCEPTED. Each basket belongs to one restaurant.

## Conversation

LangGraph sends typed food requests to the model service by default. If configured, Mastra tries NVIDIA first and falls back to Gemini when a model step fails. Mastra requires a private `interpret_request` call to classify each free-text request and extract constraints. This tool has no commerce permissions. Python validates the typed result before routing to authenticated MCP tools. Invalid output stops the turn. Explicit approvals and selecting verified dish cards bypass the model. Mastra streams one Gemini step at a time from a private service. It receives tool schemas with no execution handlers and has no commerce credentials. LangGraph excludes placement from the tool list and only invokes it from explicit approval logic. Genie asks a focused question if the item or requested edit is ambiguous. Catalogue descriptions do not enter the model context.

After the model identifies a specific dish order, Genie can prepare a preview directly through MCP for a plain named dish and quantity with an empty cart. This path handles an initial request or a follow-up to a budget-only clarification. It divides the remaining budget by quantity, verifies the dish name independently of restaurant and cuisine matches, and prefers standard portions, then higher dish ratings, shorter ETA and lower price. It rechecks the offer before adding. A recommendation still needs explicit checkout approval.

For simple requests with an empty cart, Genie searches the eligible city catalogue over MCP and ranks related dishes by ingredient and dish family inferred from names, cuisine affinity, dish rating, ETA and price. Variants of one dish are grouped. The catalogue does not provide complete ingredient lists. Saved and explicitly requested diet and allergy filters apply independently of ranking.

For three or more portions, if no affordable match is available, Genie can display over-budget quotes. A quote expires after five minutes. Selecting one rechecks availability and asks for a separate budget approval before editing the cart. The existing checkout approval and additional confirmation above ₹2,000 still apply. Choosing a substitute is a separate customer action. More complex conversations retain model orchestration so prior preferences can inform the next step.

## Group carts, preferences and live tracking

Group links use an expiring, hashed capability on the owner’s user document. A guest request resolves the capability and updates the same cart in one transaction using existing eligibility and budget checks. It cannot produce an order confirmation. Placement consumes the cart and closes the invite in the same transaction.

The preference shortcut ranks dishes from the owner’s 50 most recent non-cancelled orders and rechecks availability, diet, allergies, and the current budget. Live status uses an authenticated server-sent event stream. It reads the same lifecycle as MCP, emits only changes, and ends on delivery or cancellation.
