import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="procure-test-")
os.environ.update({
    "PROCURE_DATABASE_URL": f"sqlite:///{_tmp}/test.db",
    "CHECKPOINT_SQLITE_PATH": f"{_tmp}/ckpt.sqlite",
    "UPLOAD_DIR": f"{_tmp}/uploads",
    "STORAGE_BACKEND": "local", "MATON_API_KEY": "",
    "SEND_DELAY_MIN": "0", "SEND_DELAY_MAX": "0",
    "ENABLE_SCHEDULER": "false", "ANTHROPIC_API_KEY": "", "GEMINI_API_KEY": "", "NVIDIA_API_KEY": "", "NVIDIA_KIMI_API_KEY": "", "AGENTMAIL_API": "", "AGENTMAIL_API_KEY": "", "NUEXTRACT_API_KEY": "", "NUEXTRACT_URL": "", "DEV_MODE": "true",
    # Hermetic: real keys in ../.env must never be reachable from tests (no real Gmail, search or enrichment calls)
    "MATON_API_KEY": "", "MATON_CONNECTION_ID": "", "GOOGLE_API_KEY": "", "GOOGLE_CSE_ID": "", "APOLLO_API_KEY": "",
    "COMPANY_INFO_API": "", "REEVOL_ENABLED": "false", "FIND_TENDER_ENABLED": "false", "STORAGE_BACKEND": "local",
    "API_TOKEN": "", "REQUIRE_LEGAL_ACT_CONFIRMATION": "true", "TAVILY_API_KEY": "", "SUPABASE_DB_HOST": "", "SUPABASE_URL": "", "SUPABASE_SECRET_KEY": "",
    "LEGAL_TOKEN": "legal-secret", "MANAGER_EMAILS": "boss@gmt.test",
})

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(scope="session")
def client():
    from app.main import app
    from app.services import workflow
    workflow.SYNC = True
    with TestClient(app) as c:
        yield c
