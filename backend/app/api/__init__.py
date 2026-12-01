"""HTTP API, split by area. Modules register their routes on the shared routers in `common` (import order = route order)."""
from . import approved, gates, pipeline, core, projects, documents, requirements, vendors, outreach, approvals, monitoring, selection, chat, webhook, dev  # noqa: F401
from .common import check_legal_token, public, require_token, router  # noqa: F401
