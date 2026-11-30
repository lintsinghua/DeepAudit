from db.query_builder import QueryBuilder


class UserService:
    def __init__(self):
        self.qb = QueryBuilder()

    def find_user_safe(self, user_id: int):
        return self.qb.fetch_by_id(user_id)

    def list_by_department(self, department: str, sort_dir: str = "ASC"):
        cleaned = department.strip()
        direction = "DESC" if sort_dir.upper() == "DESC" else "ASC"
        return self.qb.run_report_query(cleaned, direction)
