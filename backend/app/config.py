from functools import lru_cache

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    # Core
    # Named PROCURE_DATABASE_URL on purpose: a generic DATABASE_URL in the machine environment (other projects) must not leak in.
    database_url: str = Field("sqlite:///./data/procure.db", validation_alias=AliasChoices("PROCURE_DATABASE_URL"))  # simple default; PostgreSQL URL supported (see .env.example)
    upload_dir: str = "./data/uploads"
    checkpoint_sqlite_path: str = "./data/checkpoints.sqlite"  # used only when DATABASE_URL is sqlite
    cors_origins: str = "http://localhost:3000"
    api_token: str = ""  # if set, API requires "Authorization: Bearer <token>"
    legal_token: str = ""  # if set, legal decisions require this token
    dev_mode: bool = True  # enables /api/dev/* simulation endpoints
    manager_emails: str = ""  # comma-separated emails allowed to talk to the AI over AgentMail
    legal_email: str = ""  # GMT legal team mailbox
    company_name: str = "GMT"
    require_legal_act_confirmation: bool = False  # gate outreach on Procurement Act 2023 confirmation

    # LLM
    anthropic_api_key: str = ""
    llm_model: str = "claude-sonnet-5-5"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash"
    nvidia_api_key: str = Field("", validation_alias=AliasChoices("NVIDIA_KIMI_API_KEY", "NVIDIA_API_KEY"))
    nvidia_model: str = "nvidia/nemotron-3.5-lightning-30b-a3b"

    # Maton (Gmail / Drive / Sheets gateway)
    maton_api_key: str = ""
    maton_gateway_url: str = "https://gateway.maton.ai"
    maton_connection_id: str = ""

    # Storage backend: "local" (default) or "google" = files in ONE Drive folder, activity log in ONE Google Sheet (via Maton).
    # "google" silently degrades to local if MATON_API_KEY or the ids below are missing.
    storage_backend: str = "local"
    drive_folder_id: str = ""  # the single Drive folder every uploaded/received file goes into
    activity_sheet_id: str = ""  # the single spreadsheet that receives the audit/activity trail

    # AgentMail
    agentmail_api_key: str = Field("", validation_alias=AliasChoices("AGENTMAIL_API_KEY", "AGENTMAIL_API"))
    agentmail_base_url: str = "https://api.agentmail.to/v0"
    agentmail_inbox: str = "procure-ai@agentmail.to"

    # Discovery / enrichment
    google_api_key: str = ""
    google_cse_id: str = ""
    apollo_api_key: str = ""
    find_tender_enabled: bool = True  # UK Find a Tender award notices (public API, no key)
    find_tender_days: int = 45
    company_info_api: str = ""  # Companies House API key (env COMPANY_INFO_API)
    reevol_enabled: bool = True  # Reevol Source supplier database (public, no key), UK suppliers only

    # Extraction
    nuextract_url: str = ""  # OpenAI-compatible endpoint serving NuExtract
    nuextract_model: str = "numind/NuExtract-1.5"
    nuextract_api_key: str = ""
    nuextract_base_url: str = "https://nuextract.ai"  # NuExtract cloud platform (preferred over nuextract_url)

    # Outreach pacing (seconds between messages)
    send_delay_min: float = 2.0
    send_delay_max: float = 3.0

    # Scheduler
    enable_scheduler: bool = True
    response_worker_minutes: int = 5
    evaluation_worker_minutes: int = 10
    agentmail_poll_minutes: int = 2

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def google_storage(self) -> bool:
        return (self.storage_backend.lower() == "google" and bool(self.maton_api_key)
                and bool(self.drive_folder_id) and bool(self.activity_sheet_id))

    @property
    def manager_email_list(self) -> list[str]:
        return [e.strip().lower() for e in self.manager_emails.split(",") if e.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
