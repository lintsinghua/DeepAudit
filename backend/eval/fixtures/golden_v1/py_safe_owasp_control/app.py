from flask import Flask, request, jsonify
from validators.input_guard import parse_positive_int, resolve_safe_doc_path, validate_hostname
from ops.safe_ops import query_record, read_doc, ping_host

app = Flask(__name__)


@app.get("/safe/record")
def safe_record():
    raw_id = request.args.get("id", "0")
    record_id = parse_positive_int(raw_id)
    return jsonify({"record": query_record(record_id)})


@app.get("/safe/doc")
def safe_doc():
    name = request.args.get("name", "")
    safe_path = resolve_safe_doc_path(name)
    return jsonify({"content": read_doc(safe_path)})


@app.get("/safe/health")
def safe_health():
    target = request.args.get("host", "")
    host = validate_hostname(target)
    return jsonify({"reachable": ping_host(host)})
