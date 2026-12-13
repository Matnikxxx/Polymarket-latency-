"""DuckDB access over the Parquet lake (no data copied into memory unless queried)."""
from __future__ import annotations

from pathlib import Path

import duckdb


def connect(db_path: Path | None = None) -> duckdb.DuckDBPyConnection:
    if db_path:
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        return duckdb.connect(str(db_path))
    return duckdb.connect()


def glob(root: Path, *parts: str) -> str:
    return str(Path(root).joinpath(*parts))


def query_df(sql: str, params: list | None = None, con: duckdb.DuckDBPyConnection | None = None):
    con = con or connect()
    return con.execute(sql, params or []).df()


def coverage(root: Path) -> list[dict]:
    """Rows / time coverage per historical dataset directory."""
    out = []
    root = Path(root)
    if not root.exists():
        return out
    con = connect()
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        files = list(d.rglob("*.parquet"))
        if not files:
            continue
        cols = con.execute(f"DESCRIBE SELECT * FROM read_parquet('{d}/**/*.parquet', union_by_name=true)").df()["column_name"].tolist()
        tcol = next((c for c in ("exch_ts", "ts", "recv_ts", "t") if c in cols), None)
        if tcol:
            r = con.execute(f"SELECT count(*), min({tcol}), max({tcol}) FROM read_parquet('{d}/**/*.parquet', union_by_name=true)").fetchone()
        else:
            r = (con.execute(f"SELECT count(*) FROM read_parquet('{d}/**/*.parquet', union_by_name=true)").fetchone()[0], None, None)
        out.append({"dataset": d.name, "files": len(files), "rows": int(r[0]), "start": r[1], "end": r[2]})
    return out
