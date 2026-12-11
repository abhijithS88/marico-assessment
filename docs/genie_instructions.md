Paste this into Genie (in the Sarvam dashboard, with the Marico_telecalling agent open):

---

Add these API tools to this agent. Copy the existing tool "Verify Identity" for the setup: method POST, the same Auth (API key secret, header X-Tool-Secret), "During the conversation", and the same two body fields set from variables: interaction_id = Interaction ID, retailer_id = the retailer_id variable. Leave the response template empty. Base URL: https://ongoing-astound-ivy.ngrok-free.dev/tools/

Each tool below: name, URL path, description, then extra body fields that the LLM fills (name: description).

1. set_item, path set_item. "Set the quantity of one product in the order. Call it every time the retailer says or changes a quantity. Quantity 0 removes the product. If it returns needs_clarification, ask the retailer instead of guessing." Fields: product: "sku_id from get_brief if known, else the product name and pack size as the retailer said it"; quantity: "the number the retailer said, 0 to remove"; unit: "unit the retailer said: piece, packet, bottle, dozen, litre, box; piece if none".
2. read_back, path read_back. "Get the exact order summary to read out before asking for confirmation. Call after the retailer finishes ordering and again after any change." No extra fields.
3. confirm_order, path confirm_order. "Place the order. Only after reading out the read_back summary and the retailer clearly said yes." No extra fields.
4. log_callback, path log_callback. "Record that the retailer wants a call back later." Fields: when: "when they asked, in their words"; callback_time: "same time as YYYY-MM-DDTHH:MM, empty if unclear"; reason: "short reason".
5. log_complaint, path log_complaint. "Record a complaint about a previous order or delivery. Always call this when the retailer complains." Fields: category: "one of wrong_quantity, wrong_item, damaged, late_delivery, pricing, other"; description: "what went wrong, with product and quantities if mentioned".
6. request_human, path request_human. "Hand over to a human sales representative when asked, or when you can't answer from the tools." Fields: reason: "why a human is needed"; when: "when they want the call, if said".
7. mark_dnc, path mark_dnc. "The retailer asked not to be called again." Fields: note: "what they said".
8. log_insight, path log_insight. "Record market information the retailer mentions: competitor offers, prices, demand, feedback." Fields: insight_type: "one of competitor_promotion, competitor_pricing, demand_signal, product_feedback, other"; brand: "brand mentioned"; details: "what they said".
9. end_without_order, path end_without_order. "Record that the call ends without an order." Fields: reason: "declined or stocked".

Also add a tool call_end that runs "When the call ends": POST https://ongoing-astound-ivy.ngrok-free.dev/hooks/call_end, same Auth, body fields interaction_id = Interaction ID, retailer_id = retailer_id variable, transcript = Call Transcript.
