"""Refresh public support facts, or check them (the default, also in pytest)."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from brr import support_pages, support_matrix  # noqa: E402
import json

if "--write" in sys.argv:
    for path in support_pages.pages(ROOT):
        text = path.read_text()
        updated = support_pages.refresh(text)
        if updated != text:
            path.write_text(updated)
    (ROOT / "src/frontend/src/lib/supportCatalog.json").write_text(
        json.dumps(support_matrix.public_catalog(), indent=2, ensure_ascii=False) + "\n"
    )
errors = support_pages.check(ROOT)
print("\n".join(errors) if errors else "Public support facts agree with the catalog.")
raise SystemExit(bool(errors))
