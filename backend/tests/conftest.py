import os
import tempfile

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")
# Process environment wins over backend/.env. Blank live keys so tests never call paid APIs.
os.environ["XAI_API_KEY"] = ""
os.environ["AGENTMAIL_API_KEY"] = ""
os.environ["AGENTMAIL_WEBHOOK_SECRET"] = ""
os.environ["MOCK_LLM"] = "1"
os.environ["MOCK_DELAY"] = "0"
os.environ["MAIL_POLL"] = "0"
os.environ["AGENTMAIL_MOCK"] = "0"
# Existing tests cover the original dinner flow. Production-limit tests override these values.
os.environ["REQUIRE_HOST_VERIFICATION"] = "0"
os.environ["MAX_LIVE_DINNERS_PER_HOST_PER_DAY"] = "1000"
os.environ["MAX_GLOBAL_EMAILS_PER_DAY"] = "1000"
os.environ["DAILY_EMAIL_SENDS"] = "1000"
os.environ["MAX_RECIPIENT_INVITES_PER_DAY"] = "1000"
os.environ["MAX_MESSAGES_PER_DINNER"] = "1000"
os.environ["MAX_GLOBAL_MODEL_CALLS_PER_DAY"] = "10000"
os.environ["MAX_LIVE_DINNERS_PER_IP_PER_DAY"] = "1000"
os.environ["MAX_VERIFICATION_ATTEMPTS_PER_HOUR"] = "1000"
os.environ["MAX_VERIFICATION_EMAILS_PER_HOUR"] = "1000"
os.environ["PUBLIC_DEPLOYMENT"] = "0"
os.environ["MAX_GUESTS_PER_DINNER"] = "25"
os.environ["MAX_GUESTS"] = "25"
