# -*- coding: utf-8 -*-
"""Package verification: text-only, UTF-8, size limits, no credentials, no caches."""
import re
import sys
from pathlib import Path

root = Path(sys.argv[1] if len(sys.argv) > 1 else "submission")
files = [p for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts and ".git" not in p.parts]
total = sum(p.stat().st_size for p in files)
print(f"files={len(files)} total_bytes={total} (limits: 50 files, 500KB each, 2MB total)")
bad_ext, bad_utf8, creds, big = [], [], [], []
pat = re.compile(r"asp_[A-Za-z0-9]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9]{20,}|Bearer\s+[A-Za-z0-9._-]{16,}|PLAYGROUND_TOKEN\s*=")
for p in sorted(files):
    rel = str(p.relative_to(root)).replace("\\", "/")
    size = p.stat().st_size
    if size > 500_000:
        big.append(rel)
    if p.suffix.lower() not in {".md", ".py", ".json", ".csv", ".txt", ".yaml", ".yml", ".sql", ".tsv"}:
        bad_ext.append(rel)
    try:
        t = p.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        bad_utf8.append(rel)
        continue
    if pat.search(t):
        creds.append(rel)
    print(f"{size:>8}  {rel}")
print("NON-TEXT:", bad_ext)
print("NON-UTF8:", bad_utf8)
print("CREDENTIALS:", creds)
print("TOO-BIG:", big)
ok = not (bad_ext or bad_utf8 or creds or big) and len(files) <= 50 and total <= 2_000_000
print("PACKAGE_OK" if ok else "PACKAGE_PROBLEM")
