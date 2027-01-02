#!/usr/bin/env python3
"""Extract inline JavaScript from index.html and syntax-check each block with Node."""
import re
import subprocess
import tempfile
from pathlib import Path

html = Path("index.html").read_text(encoding="utf-8")
blocks = re.findall(r"<script\b[^>]*>([\s\S]*?)</script\s*>", html, flags=re.I)
if not blocks:
    raise SystemExit("No inline script blocks found")
with tempfile.TemporaryDirectory() as temp:
    for index, block in enumerate(blocks):
        path = Path(temp) / f"inline-{index}.js"
        path.write_text(block, encoding="utf-8")
        subprocess.run(["node", "--check", str(path)], check=True)
print(f"JavaScript syntax OK: {len(blocks)} inline script block(s)")
