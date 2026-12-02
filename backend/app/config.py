from functools import lru_cache

from urllib.parse import quote

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    # Core
    # Named PROCURE_DATABASE_URL on purpose: a generic DATABASE_URL in the machine environment (other projects) must not leak in.
    database_url: str = Field("sqlite:///./data/procure.db", validation_alias=AliasChoices("PROCURE_DATABASE_URL"))  # simple default; PostgreSQL URL supported (see .env.example)
    # Supabase: set SUPABASE_DB_HOST (+ SUPABASE_DB_USER) with SUPABASE_DB_PASSWORD to use its PostgreSQL; the URL is built here so a
    # password containing @ : / # needs no manual escaping. SUPABASE_URL + SUPABASE_SECRET_KEY enable file storage (STORAGE_BACKEND=supabase).
    supabase_db_host: str = ""
    supabase_db_user: str = "postgres"
    supabase_db_port: int = 5432
    supabase_db_name: str = "postgres"
    supabase_db_password: str = ""
    supabase_url: str = ""
    supabase_secret_key: str = ""
    supabase_bucket: str = "procurement-files"
    upload_dir: str = "./data/uploads"
    checkpoint_sqlite_path: str = "./data/checkpoints.sqlite"  # used only when DATABASE_URL is sqlite
    run_migrations: bool = False  # true: start-up applies Alembic migrations instead of create_all (set in production)
    cors_origins: str = "http://localhost:3000"
    api_token: str = ""  # if set, API requires "Authorization: Bearer <token>"
    legal_token: str = ""  # if set, legal decisions require this token
    dev_mode: bool = False  # enables /api/dev/* simulation endpoints and tolerates an unset API token (local development only)
    manager_emails: str = ""  # comma-separated emails allowed to talk to the AI over AgentMail
    legal_email: str = ""  # GMT legal team mailbox
    company_name: str = "GMT"
    demo_redirect_email: str = ""  # DEMO ONLY: every vendor email is actually delivered to this one address (subject tagged with the vendor). Empty = off.
    require_legal_act_confirmation: bool = True  # gate outreach on Procurement Act 2023 confirmation (secure by default)

    # LLM
    anthropic_api_key: str = ""
    llm_model: str = "claude-sonnet-5-5"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash"
    nvidia_api_key: str = Field("", validation_alias=AliasChoices("NVIDIA_KIMI_API_KEY", "NVIDIA_API_KEY"))
    nvidia_model: str = "nvidia/nemotron-3.5-lightning-30b-a3b"
    # NVIDIA model pool (OpenAI-compatible, one key serves them all). Checked live 2026-11-28; the catalogue changes, so edit here/in .env.
    # "fast" models answer in ~1-5 s (extraction, scoring); "strong" models write/reason (requirements, negotiation, summaries).
    nvidia_fast_models: str = "nvidia/nemotron-3.5-bolt-e4b,poolside/laguna-xs-2.1,nvidia/nemotron-3.5-super-vl-120b-a12b"
    nvidia_strong_models: str = ("poolside/laguna-xs-2.1,nvidia/nemotron-3.5-bolt-e4b,minimaxai/minimax-m3.1-flash,"
                                 "nvidia/nemotron-3-ultra-550b-a55b")
    llm_race: int = 3  # providers asked at the same time; the first good answer wins
    llm_timeout: float = 20.0

    # Maton gateway. TWO separate keys, never mixed:
    #  - The client's own Maton key is entered PER PROJECT in the dashboard (stored encrypted); Gmail only: outreach, replies, negotiation.
    #  - MATON_API_KEY: the platform key. Used ONLY for Drive storage, Sheets (activity log / vendor import). Never touches Gmail.
    maton_api_key: str = ""
    maton_connection_id: str = ""
    maton_gateway_url: str = "https://gateway.maton.ai"
    secrets_key: str = ""  # Fernet key that encrypts per-project Maton keys; if empty a key file is created beside the database

    # Storage backend: "local" (default) or "google" = files in ONE Drive folder, activity log in ONE Google Sheet (via Maton).
    # "google" silently degrades to local if MATON_API_KEY or the ids below are missing.
    storage_backend: str = "local"
    drive_folder_id: str = ""  # the single Drive folder every uploaded/received file goes into
    activity_sheet_id: str = ""  # the single spreadsheet that receives the audit/activity trail

    # Sign in with Google (client's own Gmail for outreach)
    google_client_id: str = ""
    google_client_secret: str = ""
    public_base_url: str = ""  # e.g. https://your-app.vercel.app; else taken from the request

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

    # Due diligence screen (GMT policy; comma-separated, case-insensitive)
    blocked_countries: str = "russia,belarus,iran,north korea,syria,cuba,myanmar"  # never contact: sanctions / embargo regimes
    review_countries: str = "china,turkey,united arab emirates,india,pakistan"  # allowed, but flagged for a human look
    watchlist_names: str = ""  # companies GMT must not deal with (internal watch list), matched against supplier names
    baseline_certifications: str = ""  # e.g. "ISO 9001,CE": a quoted supplier offering none of these is flagged

    # Reading a specification: time boxes so one slow AI provider cannot hold the manager up
    read_budget_seconds: int = 90  # sections the models have not answered by then are read by the rule-based reader instead
    review_budget_seconds: int = 45  # the second-opinion review is skipped (the requirements are kept) if it takes longer than this

    # Outreach pacing (seconds between messages)
    send_delay_min: float = 2.0
    send_delay_max: float = 3.0

    chase_after_days: int = 5  # a supplier that has not replied this long after our last email is due a chaser draft

    # Scheduler
    enable_scheduler: bool = Field(default_factory=lambda: not __import__("os").environ.get("VERCEL"))  # background jobs cannot run in a serverless function
    response_worker_minutes: int = 5
    evaluation_worker_minutes: int = 10
    agentmail_poll_minutes: int = 2

    @model_validator(mode="after")
    def _supabase_url(self):
        explicit = any(k in __import__("os").environ for k in ("PROCURE_DATABASE_URL",)) or self.database_url != "sqlite:///./data/procure.db"
        if self.supabase_db_host and self.supabase_db_password and not explicit:
            self.database_url = (f"postgresql+psycopg://{quote(self.supabase_db_user, safe='.')}:{quote(self.supabase_db_password, safe='')}"
                                 f"@{self.supabase_db_host}:{self.supabase_db_port}/{self.supabase_db_name}?sslmode=require")
        return self

    @property
    def supabase_storage(self) -> bool:
        return self.storage_backend.lower() == "supabase" and bool(self.supabase_url) and bool(self.supabase_secret_key)

    @field_validator("database_url")
    @classmethod
    def _driver(cls, v: str) -> str:
        """Hosts hand out postgres:// or postgresql:// URLs; this app uses the psycopg 3 driver."""
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+psycopg://" + v[len(prefix):]
        return v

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
