# Architecture

The browser sends authenticated chat turns to FastAPI. Genie opens an official MCP client session scoped to that bearer. External clients connect directly to the same Streamable HTTP endpoint. The REST commerce adapter and all eight MCP tools call commerce.run with the user identity resolved by the server.

## Identity and persistence

SQLite stores user profiles, token digests, password verifiers, the catalogue, carts, previews and immutable order snapshots. Password verifiers use scrypt with individual random salts. Each order read and cancellation includes the authenticated user ID in the lookup. Chat context is process-local and resets on restart. Run one worker for conversational continuity.

## Checkout

The service checks dietary eligibility and declared allergens at mutation and checkout. Search applies constraints at dish level. An edit that exceeds the active cart budget needs approval for the exact proposed total. Genie distinguishes permission to change the cart from permission to buy. External clients are responsible for actually presenting confirmation prompts to their users.

A preview stores its random identifier, owner, expiry and serialized cart snapshot in SQLite. Editing the cart removes the preview. Placement rechecks current eligibility and total, verifies the preview, saves the order and consumes the preview and basket inside one transaction. Two concurrent attempts cannot both place the same cart. Model output alone cannot manufacture a valid confirmation.

## Timing and catalogue assumptions

ETA combines preparation time with travel distance at a simulated 20 km/h. When only a city is provided, the calculation uses its centre or a centroid of local restaurants. An order advances one stage per elapsed minute. Tracking derives the current stage from its creation timestamp, including after process restarts. Cancellation is available during PLACED or ACCEPTED. Each basket belongs to one restaurant.

## Conversation

Genie can search directly when the request delegates a choice. It asks a focused question if the item or requested edit is ambiguous. The model can request tools, while application code owns the final placement call. Catalogue descriptions do not enter the model context. Inspect the visible tool trace and final cart when evaluating multi-turn references and constraint handling.
