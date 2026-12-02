from __future__ import annotations

from .. import security
from ..config import get_settings
from ..integrations import google_oauth, agentmail, maton
from .common import public, router


@public.get("/health")
def health():
    s = get_settings()
    return {"ok": True, "integrations": {"llm": bool(s.anthropic_api_key or s.gemini_api_key or s.nvidia_api_key), "maton_platform": maton.live(),
                                         "agentmail": agentmail.live(), "google_oauth": google_oauth.configured(), "google_search": bool(s.google_api_key and s.google_cse_id),
                                         "google_maps": bool(s.google_api_key), "apollo": bool(s.apollo_api_key),
                                         "nuextract": bool(s.nuextract_url or s.nuextract_api_key), "uk_find_a_tender": s.find_tender_enabled, "reevol": s.reevol_enabled, "companies_house": bool(s.company_info_api)},
            "legal_act_gate": s.require_legal_act_confirmation, "dev_mode": s.dev_mode,
            "security_ok": not any(f["severity"] == "critical" for f in security.findings())}


@router.get("/security")
def security_report():
    """What is unsafe in the current configuration and how to fix it (no secret values are ever returned)."""
    return {"findings": security.findings()}


@router.get("/ai/usage")
def ai_usage():
    """How the AI providers have behaved since the last restart: calls, failures, speed and tokens. No prompt text."""
    from .. import llm
    return llm.usage_summary()


@router.get("/integrations/check")
def integrations_check():
    """Make one real, read-only call per configured integration, so 'configured' is not mistaken for 'working'."""
    return {"results": security.probe_integrations()}
