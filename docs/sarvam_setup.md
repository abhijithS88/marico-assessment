# Sarvam agent setup: Marico_telecalling

Backend: `https://ongoing-astound-ivy.ngrok-free.dev`

## Every tool uses the same pattern
- Method **POST**, URL `<backend>/tools/<tool_name>`
- **Auth**: API key, header `X-Tool-Secret`, the saved TOOL_SECRET secret
- **Body**: always these two "variable" fields (⚙ → pick from list):
  - `interaction_id` → **Interaction ID**
  - `retailer_id` → **retailer_id**
  …plus the **AI-filled** fields listed per tool below (no ⚙, just a description).
- **Response box (section 3)**: leave empty (the agent then gets the whole response).
- "Send" test returns "Missing interaction id": expected, no real call.

Already done: `verify_identity`, `get_brief`.

## New tools (all "During the conversation")

### set_item
Description: `Set the quantity of one product in the order. Call it every time the retailer says a quantity, or changes one. Quantity 0 removes the product. If it returns needs_clarification, ask the retailer the question instead of guessing.`
| AI field | Description |
|---|---|
| `product` | `The sku_id from get_brief if known, otherwise the product name and pack size exactly as the retailer said it` |
| `quantity` | `The number the retailer said (0 to remove)` |
| `unit` | `The unit the retailer said: piece, packet, bottle, dozen, litre, box, etc. Use piece if they gave none` |

### read_back
Description: `Get the exact order summary to read out before asking for confirmation. Call it after the retailer has finished ordering, and again after any change.`
No AI fields.

### confirm_order
Description: `Place the order. Call only after you have read out the read_back summary and the retailer clearly said yes.`
No AI fields.

### log_callback
Description: `Record that the retailer wants to be called back later (busy, call after 5 pm, etc.).`
| AI field | Description |
|---|---|
| `when` | `When they asked to be called, in their words, e.g. "after 5 pm today"` |
| `callback_time` | `The same time as YYYY-MM-DDTHH:MM, using the current date and time; empty if unclear` |
| `reason` | `Short reason, e.g. busy` |

### log_complaint
Description: `Record a complaint about a previous order or delivery. Always call this when the retailer complains; never ignore it.`
| AI field | Description |
|---|---|
| `category` | `One of: wrong_quantity, wrong_item, damaged, late_delivery, pricing, other` |
| `description` | `What went wrong, in one or two sentences, with product and quantities if mentioned` |

### request_human
Description: `Hand over to a human sales representative: when the retailer asks for a person, or asks something you cannot answer from the tools.`
| AI field | Description |
|---|---|
| `reason` | `Why a human is needed` |
| `when` | `When they want the call, if they said; else empty` |

### mark_dnc
Description: `The retailer asked not to be called again. Call this, apologise and end.`
| AI field | Description |
|---|---|
| `note` | `What they said` |

### log_insight
Description: `Record market information the retailer mentions: competitor offers, prices, demand changes, product feedback.`
| AI field | Description |
|---|---|
| `insight_type` | `One of: competitor_promotion, competitor_pricing, demand_signal, product_feedback, other` |
| `brand` | `Brand mentioned, if any` |
| `details` | `What they said` |

### end_without_order
Description: `Record that the call ends without an order because the retailer declined or is fully stocked.`
| AI field | Description |
|---|---|
| `reason` | `declined or stocked` |

## End-of-call hook
Tool `call_end`, "When the call ends", URL `<backend>/hooks/call_end`.
Body: `interaction_id` → Interaction ID, `retailer_id` → retailer_id, `transcript` → Call Transcript.

## Instructions (paste after adding all tools; re-insert tool names and shop_name with @)
See `docs/agent_prompt.md`.

### product_info
Description: `Look up any Marico product's pack sizes, price and availability when the retailer asks. Answer only from the say line.`
| AI field | Description |
|---|---|
| `query` | `The product the retailer asked about, e.g. "Saffola Oats" or "Livon serum 100 ml"` |
Response box: `@say`
