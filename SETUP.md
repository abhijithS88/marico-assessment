# SETUP.md: bring this project up on a new PC

**Audience:** Claude Code on the new machine. The owner moved this project here as a zip from another PC they also own. Follow the steps below in order. Run each check before going on to the next step.

Some steps need `sudo`: installing packages and the MySQL root setup. You usually can't run those yourself. Give the owner the exact command to run in their own terminal, then continue once they say it's done.

**The project:** a take-home placement assignment for Marico, an AI telecalling voice agent.
- **Sarvam Voice Agent** (hosted in Sarvam's cloud) talks to the retailer and calls this project's **FastAPI backend** over HTTPS. The backend is exposed through an **ngrok** tunnel on a fixed domain.
- The backend stores everything in a local **MySQL** database `marico`.
- A local web console at `http://localhost:8000` (`frontend/`) starts calls in the browser using Sarvam's web SDK.

---

## 0. What is in the zip

| Path | What it is |
|---|---|
| `.env` | All config and secrets (DB credentials, Sarvam IDs and key, tool secret, ngrok token and domain). Already filled in. Keep it unchanged. |
| `backend/` | FastAPI app. `main.py` holds the tool endpoints Sarvam calls; `console.py` holds the local-only console API; `brief.py` and `orders.py` hold the business logic. |
| `db/` | `build_seed.py` turns the Excel into `seed.sql`. `ops_schema.sql` creates the operational tables. `create_app_user.sql` creates the MySQL user. `reset.sh` rebuilds the DB. |
| `frontend/` | `index.html` + `src/app.js`, bundled to `dist/` with esbuild. `node_modules` is not shipped. |
| `docs/` | Sarvam dashboard setup, agent prompt, test script. |
| `tests/` | pytest suite (39 tests), run against the real local DB. |
| `start.sh` | Starts the backend and the ngrok tunnel together. |
| `Marico_Synthetic_Data.xlsx`, `Marico_Candidate_Challenge (002).docx` | The assignment data and brief. |

`.venv/`, `frontend/node_modules/` and `bin/` (the ngrok binary) are **not** in the zip. They are rebuilt below.

---

## 1. Install prerequisites

These steps assume Ubuntu/Debian Linux. On another OS, see the notes at the end.

```bash
sudo apt update
sudo apt install -y mysql-server curl unzip
curl -LsSf https://astral.sh/uv/install.sh | sh     # Python manager; no sudo needed
# Node.js 20+ (only needed to rebuild the frontend bundle):
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash - && sudo apt install -y nodejs
sudo systemctl enable --now mysql
```

**Check:** `mysql --version` reports 8.x, `node --version` ≥ 20, and `uv --version` works.

---

## 2. Python environment

The original used Python 3.14; any version ≥ 3.11 works.

```bash
cd <project dir>
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -r requirements.txt
```

**Check:** `.venv/bin/python -c "import fastapi, pymysql, httpx, openpyxl"` runs without errors.

---

## 3. MySQL database and app user

On Ubuntu, MySQL `root` uses socket auth, so this one step needs `sudo` (the owner runs it):

```bash
sudo mysql < db/create_app_user.sql
```

This creates the database `marico` and the user `marico_app`, with the same password that is in `.env`. If MySQL rejects the password with "ERROR 1819 … policy", the validate_password policy is stricter on this machine. In that case:
1. Generate a new password with upper, lower, digit and special characters.
2. Put it in both `db/create_app_user.sql` and `.env` (`DB_PASSWORD`).
3. Re-run the command above.

Then load the data. This runs as `marico_app`, so no sudo is needed:

```bash
./db/reset.sh
```

**Check:**
```bash
set -a; . ./.env; set +a
MYSQL_PWD=$DB_PASSWORD mysql -u $DB_USER marico -e "SELECT COUNT(*) FROM Retailer_Master; SHOW TABLES;"
```
This should print 100 retailers, the 5 master tables (Retailer_Master, Product_Master, Purchase_History, Distributor_Inventory, Retailer_Preferences) and the operational tables (Calls, Cart_Items, Orders, Order_Lines, Callbacks, Complaints, Escalations, DNC_Requests, Market_Insights, Tool_Call_Log).

`reset.sh` restores the original Excel data and empties all call and order history. Run it again whenever a clean demo state is needed.

---

## 4. Tests

```bash
.venv/bin/python -m pytest -q
```

**Check:** 39 tests pass. The tests use the real DB and clean up after themselves.

---

## 5. Frontend bundle

```bash
cd frontend
npm install
node_modules/.bin/esbuild src/app.js --bundle --format=esm --target=es2020 --outfile=dist/app.js
cp index.html dist/
cd ..
```

`dist/` is already in the zip, so this is only needed after editing `src/app.js` or `index.html`. It's still worth running once to confirm the toolchain works.

---

## 6. ngrok (the public tunnel Sarvam calls)

Download the ngrok binary into `bin/`:

```bash
mkdir -p bin
curl -sSL https://bin.equinox.io/c/bNyj1mQVY4c/ngrok-v3-stable-linux-amd64.tgz | tar -xz -C bin
chmod +x bin/ngrok
```

On an ARM machine, use `ngrok-v3-stable-linux-arm64.tgz` instead.

`.env` already contains `NGROK_AUTHTOKEN` and `NGROK_DOMAIN`. The domain is a fixed free ngrok domain, and every tool URL in the Sarvam dashboard points to it. **Keep the same domain**, so Sarvam needs no changes.

**Important:** a free ngrok domain can be online from only one machine at a time. Make sure `start.sh` / ngrok is **stopped on the old PC**. Otherwise the tunnel here fails with "endpoint is already online".

---

## 7. Run

```bash
./start.sh
```

This:
1. checks that MySQL is reachable;
2. starts uvicorn on `127.0.0.1:8000`;
3. starts ngrok on the fixed domain;
4. prints `public health OK` once the tunnel is up.

Leave the script running. Ctrl+C stops both the backend and the tunnel.

**Checks:**
- `curl localhost:8000/health` returns `{"ok":true,"retailers":100}`.
- `curl https://$NGROK_DOMAIN/health` returns the same result through the tunnel.
- `curl https://$NGROK_DOMAIN/` returns **403**. That's expected: the console is local-only by design.
- Open `http://localhost:8000` in Chrome. It shows the call plan, call panel and live order panel. Pick R043 (Sai Kirana Store), click **Call** and allow the mic. The agent (Aparna) should greet you.

If MySQL isn't running after a reboot, run `sudo systemctl start mysql`. Running `sudo systemctl enable mysql` once makes it start automatically.

---

## 8. Things that are already set up and shouldn't be changed

- **Sarvam dashboard** (agent `Marico_telecalling`): all 12 tools plus the `call_end` hook point to `https://<NGROK_DOMAIN>/tools/...` and `/hooks/call_end`.
  - Auth: header `X-Tool-Secret` = `TOOL_SECRET` from `.env`.
  - Each tool's response template is `@say`.
  - Nothing in Sarvam depends on which PC runs the backend.
- **`.env` keys:** DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD, SARVAM_VOICE_AGENT_API_KEY, TOOL_SECRET, NGROK_AUTHTOKEN, NGROK_DOMAIN, SARVAM_ORG_ID, SARVAM_WORKSPACE_ID, SARVAM_APP_ID.
  - `SARVAM_APP_ID` is the agent's app id (starts with `marico…`). An older value starting with `sk_` was wrong and gave 404 "App not found for the interaction type".
- **The voice key stays server-side.** The browser fetches the signed call URL through the local proxy `/api/sarvam/...`, which only answers on localhost.

---

## 9. Lessons learned on the old PC (read before debugging)

1. **The agent invents things when tool results don't reach it.**
   - Every backend response has a one-sentence `say` field with the facts, and in Sarvam each tool's response box is `@say`.
   - If the agent starts claiming quantities or stock that the backend refused, check two things in the Sarvam dashboard:
     - that the tools still have the `X-Tool-Secret` auth attached. Editing tools (or Sarvam's assistant "Genie" editing them) once silently removed it, and every call came back 401;
     - that the `@say` template is set.
   - Check the uvicorn output for `401`, or the `Tool_Call_Log` table.
2. **Audit a test call** by comparing the transcript in `Calls.End_Payload` (stored by the call_end hook) with the rows in `Tool_Call_Log` for that `Call_ID`. The 401s are rejected before logging, so they only show in the uvicorn output.
3. **Network:**
   - Campus networks may block Cloudflare tunnels (port 7844). ngrok over 443 works, which is why ngrok is used.
   - If ngrok is blocked too, a phone hotspot works.
4. **Sarvam:**
   - The dashboard's "Test agent" uses the default values of the agent variables (`retailer_id`, `shop_name`).
   - The local console passes them per call instead.
   - Calls from the console use the **committed** agent version, so commit in Sarvam after prompt or tool edits.
5. **Edge-case script:** `docs/test_script.md` (retailer R043 has an out-of-stock item and a low-stock item). Test 14 (do-not-call) changes data, so run `./db/reset.sh` afterwards.

---

## 10. Remaining assignment work (not done yet)

The deadline is Dec 10. Still to do:
- Architecture write-up (Sarvam STT→LLM→TTS → tools → FastAPI → MySQL; identity gate; read-back hash; stock lock in confirm_order).
- Business logic doc (due/lapsed ratios 0.75/2.5, suggested quantity = median of last, previous and average monthly, capped at stock; same-product-other-size alternatives; one cross-sell).
- Impact assessment and roadmap (scaling to 5 lakh outlets a day).
- README, deck and demo video.

---

## Other OS notes

- **macOS:**
  - `brew install mysql node uv`, then `brew services start mysql`.
  - Root has no socket auth, so run `mysql -u root < db/create_app_user.sql`.
  - ngrok: `brew install ngrok`, then `ln -s "$(which ngrok)" bin/ngrok`.
- **Windows:** use WSL2 (Ubuntu) and follow the Linux steps exactly. Open `http://localhost:8000` from the Windows browser.
