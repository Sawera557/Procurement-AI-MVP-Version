import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="procure-test-")
os.environ.update({
    "PROCURE_DATABASE_URL": f"sqlite:///{_tmp}/test.db",
    "CHECKPOINT_SQLITE_PATH": f"{_tmp}/ckpt.sqlite",
    "UPLOAD_DIR": f"{_tmp}/uploads",
    "SEND_DELAY_MIN": "0", "SEND_DELAY_MAX": "0",
    "ENABLE_SCHEDULER": "false", "ANTHROPIC_API_KEY": "", "GEMINI_API_KEY": "", "NVIDIA_API_KEY": "", "NVIDIA_KIMI_API_KEY": "", "AGENTMAIL_API": "", "AGENTMAIL_API_KEY": "", "NUEXTRACT_API_KEY": "", "NUEXTRACT_URL": "", "DEV_MODE": "true",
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
