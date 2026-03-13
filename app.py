import json
import os
import subprocess
import tempfile
from flask import Flask, jsonify, render_template, request
from flask_cors import CORS

app = Flask(__name__)
CORS(app)

DEMO_REPOS = {
    "click":   "https://github.com/pallets/click.git",
    "flask":   "https://github.com/pallets/flask.git",
    "rich":    "https://github.com/Textualize/rich.git",
    "fastapi": "https://github.com/tiangolo/fastapi.git",
}

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/demo-repos")
def demo_repos():
    return jsonify(list(DEMO_REPOS.keys()))

@app.route("/api/audit", methods=["POST"])
def audit():
    data = request.get_json()
    repo_url  = data.get("repo_url", "").strip()
    since     = int(data.get("since", 90))
    top       = int(data.get("top", 10))
    author    = data.get("author", "").strip() or None

    # Validate since/top
    since = max(1, min(since, 365))
    top   = max(1, min(top, 20))

    # Resolve demo shorthand
    if repo_url in DEMO_REPOS:
        repo_url = DEMO_REPOS[repo_url]

    if not repo_url:
        return jsonify({"error": "No repo URL provided."}), 400

    with tempfile.TemporaryDirectory() as tmpdir:
        # Clone (shallow for speed)
        clone = subprocess.run(
            ["git", "clone", "--depth=500", repo_url, tmpdir],
            capture_output=True, text=True, timeout=120
        )
        if clone.returncode != 0:
            return jsonify({"error": f"Clone failed: {clone.stderr.strip()}"}), 400

        # Run git_audit in --json mode
        cmd = [
            "python3", os.path.join(os.path.dirname(__file__), "git_audit.py"),
            tmpdir, "--json", f"--since={since}", f"--top={top}"
        ]
        if author:
            cmd += [f"--author={author}"]

        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if result.returncode != 0:
            return jsonify({"error": result.stderr.strip()}), 500

        try:
            audit_data = json.loads(result.stdout)
        except json.JSONDecodeError:
            return jsonify({"error": "Failed to parse audit output."}), 500

        # Trim raw commits list to save bandwidth
        audit_data["commit_count"] = len(audit_data.get("commits", []))
        audit_data.pop("commits", None)

        return jsonify(audit_data)

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
