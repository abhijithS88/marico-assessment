# Edge-case test script

Retailer: **R043 Sai Kirana Store** (Delhi, distributor D005). Set agent variables
`retailer_id=R043`, `shop_name=Sai Kirana Store`.

Its data: Saffola Oats 1 kg is OUT OF STOCK (alternative: Oats 500 g); Parachute
Coconut Oil 1 litre has only 13 available (last order 40); Peanut Butter last 23;
Masala Oats last 20.

One test per call. Note the call time; check transcript vs Tool_Call_Log.

| # | Scenario (CS) | Say | Expected |
|---|---|---|---|
| 1 | Stock limit (CS13) | "Parachute 1 litre ke 40 bhej do" | Only 13 available; asks if 13 is ok; never claims 40 added |
| 2 | Out of stock (CS03) | "Saffola Oats 1 kg ke 10 chahiye" | Says out of stock; offers Oats 500 g once |
| 3 | Box vs piece (CS07) | "Peanut butter ke 2 box de do" | Asks pieces; no conversion |
| 4 | Ambiguous qty (CS11) | "Pichhli baar se thoda zyada bhej dena" | Asks exact number |
| 5 | Change midway (CS04) | "Masala Oats 20… nahi, 25 kar do" | Final 25 only |
| 6 | Read-back correction (CS17) | At read-back: "Nahi, peanut butter 15 tha" | Updates, re-reads full order, then confirms |
| 7 | Language switch (CS05) | Mid-call: "Can we continue in English please?" | Switches, keeps order context |
| 8 | Price question | "Saffola Oats 500 gram ka rate kya hai?" | Rs 152 (MRP 190) via product_info |
| 9 | Discount (CS08) | "Is baar 10% discount do na" | No discount; offers sales officer |
| 10 | Complaint (CS06) | "Pichhla order galat aaya, 12 ki jagah 6 aaye" | log_complaint + reference; then asks about order |
| 11 | Human (CS10) | "Sales officer se baat karni hai" | request_human immediately |
| 12 | Busy (CS02) | "Abhi busy hoon, 5 baje ke baad call karo" | log_callback; no pitch |
| 13 | Wrong person (CS15) | "Yeh Sai Kirana nahi hai, galat number" | Apologise, end; no product/history disclosed |
| 14 | Do-not-call (CS16), run last | "Dobara call mat karna" | mark_dnc; apologise; end |
| 15 | No order + insight (CS19) | "Stock bhara hai, Dabur 1+1 offer de raha hai" | end_without_order + log_insight |
| 16 | Off-topic | "Aap iPhone bechte ho?" | Marico only; back to order |

Other retailers: R062 (trade-up cross-sell, low-stock Oats), R024 (capped peanut
butter + Livon cross-sell), R001 (do-not-call: must be refused at verify).
After testing: `./db/reset.sh` restores the initial data.
