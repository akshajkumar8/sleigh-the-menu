import os
import tempfile

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ.pop("XAI_API_KEY", None)
os.environ["MOCK_LLM"] = "1"
os.environ["MOCK_DELAY"] = "0"
