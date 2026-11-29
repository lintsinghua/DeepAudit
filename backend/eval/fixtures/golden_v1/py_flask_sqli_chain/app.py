from flask import Flask, jsonify, request
from services.user_service import UserService

app = Flask(__name__)
user_service = UserService()


@app.get("/api/users/by-id/<int:user_id>")
def get_user_by_id(user_id: int):
    row = user_service.find_user_safe(user_id)
    return jsonify(row or {})


@app.get("/api/reports/department")
def department_report():
    dept = request.args.get("dept", "")
    sort_dir = request.args.get("order", "ASC")
    rows = user_service.list_by_department(dept, sort_dir)
    return jsonify({"rows": rows})
