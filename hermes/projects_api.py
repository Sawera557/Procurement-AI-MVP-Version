"""Projects API — Plan then Build workflow.

Projects can be:
- Business projects (tied to an entity/business)
- Engineering projects (standalone, no entity)

Each project has a plan (markdown) and can be executed via scheduled tasks or directly.
"""
from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from .config import Config
from .db.connection import cursor
from .businesses import to_entity_slug

log = logging.getLogger("hermes.projects_api")

router = APIRouter(prefix="/api/projects", tags=["projects"])


def _db_disabled() -> bool:
    """Check if database is disabled via HERMES_DISABLE_DB env var."""
    import os
    return os.getenv("HERMES_DISABLE_DB", "").strip().lower() in {"1", "true", "yes", "on"}


def _handle_db_disabled(default_return=None):
    """Handle database disabled case gracefully."""
    if _db_disabled():
        return default_return
    raise RuntimeError("Database error")


class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    slug: str | None = Field(None, pattern=r"^[a-z0-9-]+$")
    kind: str = Field("engineering", pattern="^(business|engineering)$")
    entity_id: str | None = None  # business slug, optional
    description: str | None = None
    plan_md: str | None = None
    category: str | None = None       # category slug or name (created if new)
    category_id: str | None = None    # category uuid, preferred when given


class ProjectUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = None
    plan_md: str | None = None
    status: str | None = Field(None, pattern="^(active|completed|archived)$")
    category: str | None = None
    category_id: str | None = None


class ProjectExecute(BaseModel):
    """Execute a project's plan by creating scheduled tasks."""
    mode: str = Field("scheduled", pattern="^(scheduled|direct)$")
    schedule: dict | None = None  # for scheduled mode


def _resolve_entity_id(entity_slug: str | None) -> uuid.UUID | None:
    if not entity_slug:
        return None
    # First try exact slug match
    with cursor(commit=False) as cur:
        cur.execute("SELECT entity_id FROM entities WHERE slug = %s;", (entity_slug,))
        row = cur.fetchone()
        if row:
            return row[0]
    # If not found, try as UUID directly
    try:
        return uuid.UUID(entity_slug)
    except ValueError:
        return None


def _uuid_or_none(value) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


# ---- Project categories ------------------------------------------------------
# User-defined grouping labels (Business, Content, Engineering, Courses &
# Education, …) created from the UI. They replace the old fixed business /
# engineering `kind` flag as the way projects are organised.


class CategoryCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    slug: str | None = Field(None, pattern=r"^[a-z0-9-]+$")
    emoji: str | None = Field(None, max_length=8)


class CategoryUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=60)
    emoji: str | None = Field(None, max_length=8)
    position: int | None = None


def _slugify(value: str) -> str:
    out = []
    for ch in (value or "").lower().strip():
        out.append(ch if ch.isalnum() else "-")
    slug = "".join(out)
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug.strip("-") or "category"


def _category_dict(row) -> dict:
    if not row:
        return {}
    return {
        "category_id": str(row[0]),
        "slug": row[1],
        "name": row[2],
        "emoji": row[3],
        "position": row[4] if len(row) > 4 else 0,
        "project_count": int(row[5]) if len(row) > 5 and row[5] is not None else 0,
    }


def _resolve_category(value: str | None, *, create: bool = False, strict: bool = True) -> uuid.UUID | None:
    """Category uuid / slug / name -> its uuid.

    create=True  -> make the category when it does not exist yet (used when a
                    project is saved with a brand new category name).
    strict=False -> return None instead of raising for an unknown value.
    """
    if not value:
        return None
    value = str(value).strip()
    if not value:
        return None
    with cursor(commit=False) as cur:
        cur.execute(
            "SELECT category_id FROM project_categories "
            "WHERE category_id = %s OR slug = %s OR lower(name) = lower(%s) LIMIT 1;",
            (_uuid_or_none(value), value, value),
        )
        row = cur.fetchone()
    if row:
        return row[0]
    if not create:
        if strict:
            raise HTTPException(400, f"Unknown category: {value}")
        return None
    name = value
    slug = _slugify(name)
    with cursor() as cur:
        cur.execute(
            "INSERT INTO project_categories (slug, name, position) "
            "VALUES (%s, %s, COALESCE((SELECT max(position) FROM project_categories), 0) + 1) "
            "ON CONFLICT (slug) DO UPDATE SET name = EXCLUDED.name "
            "RETURNING category_id;",
            (slug, name),
        )
        return cur.fetchone()[0]


@router.get("/categories")
async def list_categories():
    """Every category with how many projects sit in it."""
    if _db_disabled():
        return {"categories": []}
    with cursor(commit=False) as cur:
        cur.execute(
            "SELECT c.category_id, c.slug, c.name, c.emoji, c.position, "
            "       (SELECT count(*) FROM projects pc WHERE pc.category_id = c.category_id) "
            "FROM project_categories c ORDER BY c.position, c.name;"
        )
        rows = cur.fetchall()
    return {"categories": [_category_dict(r) for r in rows]}


@router.post("/categories")
async def create_category(body: CategoryCreate):
    if _db_disabled():
        raise HTTPException(503, "Database is disabled — cannot create categories")
    name = body.name.strip()
    slug = (body.slug or _slugify(name)).lower()
    with cursor() as cur:
        cur.execute(
            "SELECT category_id FROM project_categories "
            "WHERE slug = %s OR lower(name) = lower(%s);",
            (slug, name),
        )
        if cur.fetchone():
            raise HTTPException(409, f"A category named '{name}' already exists.")
        cur.execute(
            "INSERT INTO project_categories (slug, name, emoji, position) "
            "VALUES (%s, %s, %s, COALESCE((SELECT max(position) FROM project_categories), 0) + 1) "
            "RETURNING category_id, slug, name, emoji, position;",
            (slug, name, body.emoji),
        )
        row = cur.fetchone()
    return {"category": _category_dict(row)}


@router.patch("/categories/{category_id}")
async def update_category(category_id: str, body: CategoryUpdate):
    if _db_disabled():
        raise HTTPException(503, "Database is disabled — cannot update categories")
    updates, params = [], []
    for field, value in body.model_dump(exclude_unset=True).items():
        if value is None:
            continue
        if field == "name":
            updates.append("name = %s")
            params.append(value.strip())
            continue
        updates.append(f"{field} = %s")
        params.append(value)
    if not updates:
        raise HTTPException(400, "No fields to update")
    params.extend([_uuid_or_none(category_id), category_id])
    with cursor() as cur:
        cur.execute(
            f"UPDATE project_categories SET {', '.join(updates)} "
            "WHERE category_id = %s OR slug = %s "
            "RETURNING category_id, slug, name, emoji, position;",
            tuple(params),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(404, "Category not found")
    return {"category": _category_dict(row)}


@router.delete("/categories/{category_id}")
async def delete_category(category_id: str):
    """Delete a category. Its projects become uncategorized, not deleted."""
    if _db_disabled():
        raise HTTPException(503, "Database is disabled — cannot delete categories")
    with cursor() as cur:
        cur.execute(
            "DELETE FROM project_categories WHERE category_id = %s OR slug = %s "
            "RETURNING category_id;",
            (_uuid_or_none(category_id), category_id),
        )
        if not cur.fetchone():
            raise HTTPException(404, "Category not found")
    return {"status": "deleted", "category_id": category_id}


@router.post("")
async def create_project(body: ProjectCreate):
    """Create a new project with an optional plan."""
    if _db_disabled():
        raise HTTPException(503, "Database is disabled — cannot create projects")

    entity_id = None
    if body.entity_id:
        entity_id = _resolve_entity_id(body.entity_id)
        if not entity_id:
            raise HTTPException(400, f"Unknown business: {body.entity_id}")

    slug = body.slug or body.name.lower().replace(" ", "-").replace("_", "-")
    slug = "".join(c for c in slug if c.isalnum() or c == "-")
    if not slug:
        slug = "project"

    category_uuid = _resolve_category(body.category_id) if body.category_id else None
    if category_uuid is None and body.category:
        # Brand new category typed in the editor -> create it on the fly.
        category_uuid = _resolve_category(body.category, create=True)

    # Ensure unique slug
    with cursor() as cur:
        cur.execute("SELECT 1 FROM projects WHERE slug = %s;", (slug,))
        if cur.fetchone():
            slug = f"{slug}-{uuid.uuid4().hex[:6]}"

    with cursor() as cur:
        cur.execute("""
            INSERT INTO projects (slug, name, kind, entity_id, description, plan_md, category_id, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'active')
            RETURNING project_id, slug, name, kind, entity_id, description, plan_md, status, created_at, updated_at;
        """, (slug, body.name, body.kind, entity_id, body.description, body.plan_md, category_uuid))
        row = cur.fetchone()

    return {"project": _row_to_dict(row)}


@router.get("")
async def list_projects(
    kind: str | None = Query(None, pattern="^(business|engineering)$"),
    status: str | None = Query(None, pattern="^(active|completed|archived)$"),
    entity_id: str | None = None,
    category: str | None = Query(None, description="category uuid, slug or name"),
):
    """List projects with optional filters."""
    # entity_id="all" (or omitted) means "every project, every business".
    entity_uuid = None
    if entity_id and entity_id != "all":
        entity_uuid = _resolve_entity_id(entity_id)
    category_uuid = _resolve_category(category, strict=False) if category else None

    conditions = []
    params = []
    if kind:
        conditions.append("p.kind = %s")
        params.append(kind)
    if status:
        conditions.append("p.status = %s")
        params.append(status)
    if entity_uuid:
        conditions.append("p.entity_id = %s")
        params.append(entity_uuid)
    elif entity_id == "none":
        conditions.append("p.entity_id IS NULL")
    if category_uuid:
        conditions.append("p.category_id = %s")
        params.append(category_uuid)

    where = "WHERE " + " AND ".join(conditions) if conditions else ""

    if _db_disabled():
        return {"projects": []}

    with cursor(commit=False) as cur:
        cur.execute(f"""
            SELECT p.project_id, p.slug, p.name, p.kind, p.entity_id, p.description,
                   p.plan_md, p.status, p.created_at, p.updated_at,
                   e.slug as entity_slug, e.name as entity_name,
                   c.category_id, c.slug, c.name, c.emoji
            FROM projects p
            LEFT JOIN entities e ON p.entity_id = e.entity_id
            LEFT JOIN project_categories c ON p.category_id = c.category_id
            {where}
            ORDER BY c.position NULLS LAST, p.updated_at DESC;
        """, tuple(params))
        rows = cur.fetchall()

    return {"projects": [_row_to_dict(r, include_entity=True, include_category=True) for r in rows]}


@router.get("/{project_id}")
async def get_project(project_id: str):
    """Get a single project by ID or slug."""
    if _db_disabled():
        raise HTTPException(404, "Project not found")
    with cursor(commit=False) as cur:
        cur.execute("""
            SELECT p.project_id, p.slug, p.name, p.kind, p.entity_id, p.description,
                   p.plan_md, p.status, p.created_at, p.updated_at,
                   e.slug as entity_slug, e.name as entity_name,
                   c.category_id, c.slug, c.name, c.emoji
            FROM projects p
            LEFT JOIN entities e ON p.entity_id = e.entity_id
            LEFT JOIN project_categories c ON p.category_id = c.category_id
            WHERE p.project_id = %s OR p.slug = %s;
        """, (project_id, project_id))
        row = cur.fetchone()

    if not row:
        raise HTTPException(404, "Project not found")
    return {"project": _row_to_dict(row, include_entity=True, include_category=True)}


@router.patch("/{project_id}")
async def update_project(project_id: str, body: ProjectUpdate):
    """Update a project (name, description, plan, status)."""
    if _db_disabled():
        raise HTTPException(503, "Database is disabled — cannot update projects")

    updates = []
    params = []

    data = body.model_dump(exclude_unset=True)
    cat_ref = data.pop("category_id", None)
    cat_name = data.pop("category", None)

    if cat_ref:
        updates.append("category_id = %s")
        params.append(_resolve_category(cat_ref))
    elif cat_name is not None:
        # "" clears the category; anything else creates it when new.
        value = str(cat_name).strip()
        updates.append("category_id = %s")
        params.append(_resolve_category(value, create=True) if value else None)

    for field, value in data.items():
        if value is not None:
            updates.append(f"{field} = %s")
            params.append(value)

    if not updates:
        raise HTTPException(400, "No fields to update")

    params.append(project_id)
    params.append(project_id)

    with cursor() as cur:
        cur.execute(f"""
            UPDATE projects SET {", ".join(updates)}, updated_at = now()
            WHERE project_id = %s OR slug = %s
            RETURNING project_id, slug, name, kind, entity_id, description, plan_md, status, created_at, updated_at;
        """, tuple(params))
        row = cur.fetchone()

    if not row:
        raise HTTPException(404, "Project not found")
    return {"project": _row_to_dict(row)}


@router.delete("/{project_id}")
async def delete_project(project_id: str):
    """Delete a project."""
    if _db_disabled():
        raise HTTPException(503, "Database is disabled — cannot delete projects")
    with cursor() as cur:
        cur.execute("DELETE FROM projects WHERE project_id = %s OR slug = %s;", (project_id, project_id))
        if cur.rowcount == 0:
            raise HTTPException(404, "Project not found")
    return {"status": "deleted", "project_id": project_id}


@router.post("/{project_id}/execute")
async def execute_project(project_id: str, body: ProjectExecute):
    """Execute a project's plan by creating scheduled tasks from the plan."""
    from .db import scheduled_tasks as tasks_db

    if _db_disabled():
        raise HTTPException(503, "Database is disabled — cannot create scheduled tasks. Enable database or use HERMES_DISABLE_DB=false.")

    try:
        with cursor(commit=False) as cur:
            cur.execute("""
                SELECT p.project_id, p.slug, p.name, p.kind, p.entity_id, p.description,
                       p.plan_md, p.status, p.created_at, p.updated_at,
                       e.slug as entity_slug, e.name as entity_name,
                       c.category_id, c.slug, c.name, c.emoji
                FROM projects p
                LEFT JOIN entities e ON p.entity_id = e.entity_id
                LEFT JOIN project_categories c ON p.category_id = c.category_id
                WHERE p.project_id = %s OR p.slug = %s;
            """, (project_id, project_id))
            row = cur.fetchone()

        if not row:
            raise HTTPException(404, "Project not found")

        project = _row_to_dict(row, include_entity=True, include_category=True)
        plan = project.get("plan_md") or ""

        if not plan:
            raise HTTPException(400, "Project has no plan to execute")

        # Parse plan into tasks (simple markdown task list parsing)
        tasks = _parse_plan_to_tasks(plan)
        if not tasks:
            raise HTTPException(400, "No executable tasks found in plan")

        created = []
        for i, task_data in enumerate(tasks):
            schedule = body.schedule or {"frequency": "daily", "times": ["09:00"]}
            tz = "America/Chicago"

            task_id = tasks_db.create_task(
                entity_slug=project.get("entity_slug"),
                name=f"{project['name']}: {task_data['title']}",
                prompt=task_data["prompt"],
                schedule=schedule,
                timezone_name=tz,
                allowed_apps=task_data.get("allowed_apps"),
                autonomy=task_data.get("autonomy", "readonly"),
                enabled=True,
                notify_to=None,
            )

            if task_id:
                created.append({"task_id": task_id, "title": task_data["title"]})

        return {
            "project_id": project["project_id"],
            "project_name": project["name"],
            "created_tasks": len(created),
            "tasks": created,
        }
    except HTTPException:
        raise
    except Exception as e:
        log.exception("execute_project failed")
        raise HTTPException(500, f"Execute failed: {e}")


def _parse_plan_to_tasks(plan_md: str) -> list[dict]:
    """Parse a markdown plan into executable tasks.
    
    Expected format:
    ## Task Title
    - prompt: What to do
    - allowed_apps: [gmail, drive]
    - autonomy: readonly
    
    Or simple checkbox list:
    - [ ] Task title
      Details...
    """
    tasks = []
    lines = plan_md.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        
        # Check for markdown header (## Title)
        if line.startswith("## "):
            title = line[3:].strip()
            i += 1
            task = {"title": title, "prompt": "", "allowed_apps": None, "autonomy": "readonly"}
            
            # Parse properties
            while i < len(lines) and not lines[i].strip().startswith("## "):
                sub = lines[i].strip()
                if sub.startswith("- prompt:") or sub.startswith("- prompt:"):
                    task["prompt"] = sub.split(":", 1)[1].strip()
                elif sub.startswith("- allowed_apps:"):
                    apps_str = sub.split(":", 1)[1].strip()
                    try:
                        import json
                        task["allowed_apps"] = json.loads(apps_str)
                    except:
                        task["allowed_apps"] = [a.strip() for a in apps_str.strip("[]").split(",")]
                elif sub.startswith("- autonomy:"):
                    task["autonomy"] = sub.split(":", 1)[1].strip()
                elif sub.startswith("- "):
                    # Treat as part of prompt
                    if task["prompt"]:
                        task["prompt"] += "\n" + sub[2:]
                    else:
                        task["prompt"] = sub[2:]
                i += 1
            
            if task["title"] and task["prompt"]:
                tasks.append(task)
            continue
        
        # Check for checkbox list items
        if line.startswith("- [ ] ") or line.startswith("- [x] "):
            title = line[6:].strip()
            i += 1
            details = []
            while i < len(lines) and lines[i].startswith("  "):
                details.append(lines[i].strip())
                i += 1
            prompt = f"Execute: {title}\n\nDetails:\n" + "\n".join(details) if details else f"Execute: {title}"
            tasks.append({
                "title": title,
                "prompt": prompt,
                "allowed_apps": None,
                "autonomy": "readonly"
            })
            continue
        
        i += 1
    
    return tasks


def _row_to_dict(row, include_entity=False, include_category=False) -> dict:
    if not row:
        return {}
    cols = [
        "project_id", "slug", "name", "kind", "entity_id", "description",
        "plan_md", "status", "created_at", "updated_at"
    ]
    d = dict(zip(cols, row[:10]))
    idx = 10
    if include_entity and len(row) > idx + 1:
        d["entity_slug"] = row[idx]
        d["entity_name"] = row[idx + 1]
        idx += 2
    if include_category and len(row) > idx + 3:
        d["category_id"] = str(row[idx]) if row[idx] else None
        d["category_slug"] = row[idx + 1]
        d["category_name"] = row[idx + 2]
        d["category_emoji"] = row[idx + 3]
    # Convert UUIDs to strings
    for k in ["project_id", "entity_id"]:
        if d.get(k):
            d[k] = str(d[k])
    return d