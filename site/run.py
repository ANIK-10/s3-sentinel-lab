"""Runs in the browser (Pyodide). app.js writes the repository files under /repo and the chosen logs under /logs, then calls score().
The scoring is scripts/score_lab_logs.py: the ML Scoring Lambda's own score_window with the model pinned by its manifest hash."""
import json, os, sys

sys.path[:0] = ["/repo", "/repo/scripts"]
CONFIG = json.load(open("/repo/site-config.json"))
os.environ.update(CONFIG["lambda_settings"])            # the Lambda's own settings (infra/template.yaml)
import score_lab_logs


def score(folder="/logs"):
    out = "/tmp/alerts.json"
    score_lab_logs.main(["--model", "/repo/" + CONFIG["model_dir"], "--sha", CONFIG["sha"], "--logs", folder, "--out", out])
    with open(out, encoding="utf-8") as f:
        return f.read()
