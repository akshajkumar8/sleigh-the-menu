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
