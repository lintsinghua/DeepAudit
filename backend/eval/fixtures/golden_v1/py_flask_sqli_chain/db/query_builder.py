import sqlite3


class QueryBuilder:
    def __init__(self, dsn: str = ":memory:"):
        self.conn = sqlite3.connect(dsn)
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, name TEXT, department TEXT)"
        )

    def fetch_by_id(self, user_id: int):
        cur = self.conn.cursor()
        cur.execute("SELECT id, name, department FROM users WHERE id = ?", (user_id,))
        return cur.fetchone()

    def run_report_query(self, department: str, direction: str):
        sql = (
            "SELECT id, name, department FROM users "
            f"WHERE department = '{department}' ORDER BY name {direction}"
        )
        cur = self.conn.cursor()
        cur.execute(sql)
        return cur.fetchall()
