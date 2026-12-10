import datetime
import os

from dotenv import load_dotenv

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(ROOT, ".env"))

DB = dict(
    host=os.environ.get("DB_HOST", "localhost"),
    port=int(os.environ.get("DB_PORT", "3306")),
    database=os.environ.get("DB_NAME", "marico"),
    user=os.environ["DB_USER"],
    password=os.environ["DB_PASSWORD"],
)

SARVAM_API_KEY = os.environ.get("SARVAM_API_KEY", "")  # general APIs (translate, STT, TTS)
# Separate key for the Voice Agent platform (agent config, Web SDK sessions).
# Server-side only: never send it to the browser.
SARVAM_VOICE_AGENT_API_KEY = os.environ.get("SARVAM_VOICE_AGENT_API_KEY", "")
# Identify the agent the browser SDK connects to (app_id = the agent's id).
SARVAM_ORG_ID = os.environ.get("SARVAM_ORG_ID", "")
SARVAM_WORKSPACE_ID = os.environ.get("SARVAM_WORKSPACE_ID", "")
SARVAM_APP_ID = os.environ.get("SARVAM_APP_ID", "")

# Shared secret the voice platform sends with every tool/hook request, either as
# an X-Tool-Secret header or a ?key= query param. Empty = auth disabled (local dev).
TOOL_SECRET = os.environ.get("TOOL_SECRET", "")

# The synthetic dataset is a snapshot: Days_Since_Last_Order and inventory are
# both as of this date. All "how overdue is this SKU" logic is relative to it.
DATA_AS_OF = datetime.date.fromisoformat(os.environ.get("DATA_AS_OF", "2026-11-20"))

# Inventory status thresholds, inferred from the data (Low stock = 1..15 units).
LOW_STOCK_MAX = 15
