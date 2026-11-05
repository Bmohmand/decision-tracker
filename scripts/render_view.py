"""Render the alpha web view to a static HTML file without running the server.
Used for screenshots: python scripts/render_view.py <repo> out.html [path-filter]"""

import sys
from pathlib import Path

from decision_tracker import pipeline, view
from decision_tracker.models import Approval

repo, out = Path(sys.argv[1]), Path(sys.argv[2])
flt = sys.argv[3] if len(sys.argv) > 3 else ""
ds = pipeline.scan(repo)
for d in ds:  # show one approved decision so both states are visible
    if d.snippet == "urllib3<2":
        d.approval, d.approved_by = Approval.APPROVED, "NoahSabb"
out.write_text(view.render_index(ds, flt))
print(out)
