import sqlite3
import subprocess


def query_record(record_id: int):
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE IF NOT EXISTS items (id INTEGER PRIMARY KEY, title TEXT)")
    cur = conn.cursor()
    cur.execute("SELECT id, title FROM items WHERE id = ?", (int(record_id),))
    return cur.fetchone()


def read_doc(safe_abs_path: str) -> str:
    # Only receives paths strictly allowlisted and realpath-confined upstream
    with open(safe_abs_path, "r", encoding="utf-8") as fh:
        return fh.read(4096)


def ping_host(allowlisted_host: str) -> bool:
    # shell=False with argv list and strict allowlist upstream
    res = subprocess.run(
        ["ping", "-c", "1", "-W", "1", allowlisted_host],
        shell=False,
        capture_output=True,
        check=False,
        timeout=3,
    )
    return res.returncode == 0
