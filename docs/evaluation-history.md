# Earlier Genie evaluations

These results describe earlier versions of the ordering flow. See the [README](../README.md#evaluation-results) for the latest recorded full run.

### Immediate checkout previews

For explicit requests to order a spicy, mild or light meal, Genie can select a matching dish and show the checkout preview immediately. It still asks for approval before purchase. Budget-only messages still trigger a preference question. The catalogue has no nutrition data, so light meals use dish types such as salad, sprouts, idli and khichdi.

**Earlier full official v1 rerun on commit `1358c48` — 37/40 passed (92.5%).** All 40 original prompts completed with fresh local users, no retries and no simulated selections. Cases 1 and 2 now preview a ₹272 vegetarian dosa and a ₹483 Jain-friendly sprouts chaat. Every previously passing case still passed. Cases 5, 15 and 29 remain unresolved because the supplied Pune and Delhi menus have no biryani.

The run recorded zero observed constraint violations and zero placement attempts. It averaged 2.95 traced tool calls and 29.49 seconds per case with three workers. Estimated model cost was $0.123081 at the rates below. Actual billing is unknown.

### Previous full official v1 results

**35/40 passed (87.5%)** after adding direct previews for unambiguous quantity requests. The run used fresh local profiles and the original prompts. There were zero observed cart or checkout constraint violations and zero placement attempts. Mean latency was 38.56 seconds per case with provider pacing, and the mean was 2.825 traced tool calls. Observed usage cost an estimated $0.118651 at the rates below, including one interrupted attempt on case 33 that completed on retry. Actual billing is unknown.

Cases 8, 22 and 36 now preview two matching portions and wait for approval. Cases 1 and 2 wait for a dish selection. Delhi and Pune have no biryani in the supplied catalogue, so cases 15 and 29 offer related dishes and case 5 cannot reach high-value confirmation. All five remain failures under the original automated checks.

In a separate test with a simulated customer choice, 7 of the 8 previously failing requests reached a preview. The runner checked the selected dish ID, quantity and total. A separate Mumbai regression for ₹2,860 required an additional yes and stopped before purchase. See [evaluation instructions](../EVALS.md).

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

Development smoke cases and instructions for running the official inputs are in [EVALS.md](../EVALS.md).
