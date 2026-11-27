"""Smoke-test the new project-category endpoints without the HTTP layer."""
import asyncio
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")

from hermes.projects_api import list_categories, create_category, CategoryCreate


async def main():
    out = await list_categories()
    print("list_categories ->", len(out["categories"]), "categories")
    for c in out["categories"]:
        print("   ", c)


try:
    asyncio.run(main())
except Exception as exc:  # noqa: BLE001
    import traceback
    traceback.print_exc()
    print("list_categories FAILED:", exc)
