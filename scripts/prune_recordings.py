"""Keep the newest recorded sessions within a size budget (Actions cache limit)."""
import shutil
import sys
from pathlib import Path

root = Path(sys.argv[1] if len(sys.argv) > 1 else "data/recordings")
budget = float(sys.argv[2] if len(sys.argv) > 2 else 3.0) * 1024 ** 3
sessions = sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True) if root.exists() else []
used = 0
for s in sessions:
    size = sum(f.stat().st_size for f in s.rglob("*") if f.is_file())
    if used + size > budget:
        print(f"pruning {s.name} ({size / 1e6:.1f} MB)")
        shutil.rmtree(s)
    else:
        used += size
print(f"recordings kept: {used / 1e6:.1f} MB")
