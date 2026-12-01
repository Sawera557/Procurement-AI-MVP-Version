"""Security posture checks and real integration probes.

`findings()` is evaluated from live configuration, so the dashboard and the logs always say what is unsafe right now.
`probe_integrations()` makes one cheap, read-only call per configured service so "configured" is never mistaken for "works".
"""
import logging
from pathlib import Path

import httpx

from .config import get_settings

log = logging.getLogger(__name__)
PLACEHOLDERS = {"", "change-me", "changeme", "secret", "password", "token", "test"}


def findings() -> list[dict]:
    """[{code, severity: critical|warning, message, fix}] for the current configuration. Never contains secret values."""
    s = get_settings()
    out: list[dict] = []

    def add(code: str, severity: str, message: str, fix: str):
        out.append({"code": code, "severity": severity, "message": message, "fix": fix})

    if not s.api_token:
        add("api_token_unset", "warning" if s.dev_mode else "critical",
            "API authentication token is not set." + (" (Allowed only because DEV_MODE is on.)" if s.dev_mode else " All /api routes are refused until it is set."),
            "Set API_TOKEN to a long random value (for example `python -c \"import secrets;print(secrets.token_urlsafe(32))\"`).")
    elif len(s.api_token) < 24 or s.api_token.lower() in PLACEHOLDERS:
        add("api_token_weak", "critical", "API_TOKEN is short or a placeholder.", "Use at least 32 random characters.")
    if s.legal_token.lower() in PLACEHOLDERS or (s.legal_token and len(s.legal_token) < 16):
        add("legal_token_weak", "critical" if not s.dev_mode else "warning",
            "LEGAL_TOKEN is unset, short or still the example value, so anyone could record legal decisions.",
            "Set LEGAL_TOKEN to a long random value and give it only to GMT legal.")
    if s.dev_mode:
        add("dev_mode_on", "warning", "DEV_MODE is on: simulation endpoints are exposed and an unset API token is tolerated.",
            "Set DEV_MODE=false outside local development.")
    if not s.require_legal_act_confirmation:
        add("legal_gate_off", "critical", "The Procurement Act 2023 gate is disabled, so outreach can start before legal has classified the purchase.",
            "Set REQUIRE_LEGAL_ACT_CONFIRMATION=true.")
    env_files = [p for p in (Path(".env"), Path("../.env")) if p.exists()]
    if env_files and not s.dev_mode:
        add("secrets_in_env_file", "warning", "Secrets are being read from a .env file on disk.",
            "Inject them as real environment variables from a secret manager (Docker/Kubernetes secrets, Azure Key Vault, AWS Secrets Manager) and delete the .env file.")
    for p in env_files:
        if _tracked_by_git(p):
            add("env_in_git", "critical", f"{p} appears to be tracked by git, which publishes every secret in it.",
                "Remove it from history, rotate every key in it, and keep .env in .gitignore.")
    if s.cors_origins.strip() in ("*", ""):
        add("cors_open", "critical", "CORS allows every origin.", "List the dashboard origin(s) explicitly in CORS_ORIGINS.")
    return out


def _tracked_by_git(path: Path) -> bool:
    d = path.resolve().parent
    for _ in range(4):
        if (d / ".git").exists():
            import subprocess
            try:
                r = subprocess.run(["git", "ls-files", "--error-unmatch", str(path.resolve())], cwd=d, capture_output=True, timeout=5)
                return r.returncode == 0
            except (OSError, subprocess.SubprocessError):
                return False
        d = d.parent
    return False


def log_findings() -> None:
    for f in findings():
        (log.error if f["severity"] == "critical" else log.warning)("SECURITY %s: %s", f["code"], f["message"])


# ----------------------------------------------------------------------------- live integration probes
def _probe(name: str, configured: bool, fn) -> dict:
    if not configured:
        return {"name": name, "configured": False, "ok": None, "detail": "Not configured"}
    try:
        return {"name": name, "configured": True, "ok": True, "detail": str(fn() or "Reachable and authenticated")[:200]}
    except Exception as exc:
        return {"name": name, "configured": True, "ok": False, "detail": f"{type(exc).__name__}: {str(exc)[:180]}"}


def probe_integrations() -> list[dict]:
    """One cheap read-only call per configured integration. Costs nothing and sends nothing."""
    from .integrations import agentmail, companies_house, discovery, maton

    s = get_settings()

    def platform():
        r = httpx.get(f"{s.maton_gateway_url.rstrip('/')}/google-drive/drive/v3/about", params={"fields": "user"},
                      headers=maton._headers("google-drive"), timeout=15)
        if r.status_code >= 400:
            raise RuntimeError(f"HTTP {r.status_code}")
        return "Platform key reaches Google Drive"

    def ch():
        r = httpx.get(f"{companies_house.BASE}/search/companies", params={"q": "gov", "items_per_page": 1},
                      auth=(s.company_info_api, ""), timeout=15)
        if r.status_code in (401, 403):
            raise RuntimeError(f"Key rejected (HTTP {r.status_code})")
        r.raise_for_status()

    def apollo():
        r = httpx.get("https://api.apollo.io/v1/auth/health", headers={"x-api-key": s.apollo_api_key}, timeout=15)
        if r.status_code >= 400:
            raise RuntimeError(f"HTTP {r.status_code}")

    def google():
        rows = discovery.google_search("industrial pump manufacturer", 1)
        if not rows:
            raise RuntimeError("Search returned nothing, check the key and Search Engine ID")

    def am():
        r = httpx.get(f"{s.agentmail_base_url.rstrip('/')}/inboxes", headers={"Authorization": f"Bearer {s.agentmail_api_key}"}, timeout=15)
        if r.status_code >= 400:
            raise RuntimeError(f"HTTP {r.status_code}")

    from . import llm
    return [
        _probe("maton_platform", maton.live(), platform),
        _probe("companies_house", companies_house.configured(), ch),
        _probe("apollo", bool(s.apollo_api_key), apollo),
        _probe("google_search", discovery.search_configured(), google),
        _probe("agentmail", agentmail.live(), am),
        _probe("llm", llm.available(), lambda: "Provider(s): " + ", ".join(llm.providers())),
    ]
