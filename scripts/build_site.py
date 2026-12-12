"""Build the GitHub Pages site that runs the lab model in the browser (Pyodide).

  python scripts/build_site.py --out _site --sha <EXPECTED_MANIFEST_SHA256> [--report attacks.json]

The site is site/ plus, under repo/, exactly the files the scorer imports, the model and the attack logs (lab_logs/attacks; the normal
logs the model learns from can grow to weeks and stay out of the browser). The model's manifest must have the pinned hash, or nothing
is built. --report: the workflow's own scoring of the same attack logs, shown on the page next to the browser's."""
import argparse, hashlib, json, os, re, shutil

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CODE = ["sentinel_core/*.py", "lambda_fn/__init__.py", "lambda_fn/ml_scoring_handler.py", "lambda_fn/store.py", "training/__init__.py",
        "training/logs.py", "training/adapters.py", "training/windows.py", "scripts/score_lab_logs.py"]
SETTINGS = {"COOLDOWN_SECONDS": "600", "ALERT_MIN_RISK": "medium", "INCLUDE_RULE_ONLY": "0"}     # infra/template.yaml


def thresholds():
    """What training/personal.py requires before it calls a model deployable (shown on the page as progress)."""
    q = open(os.path.join(ROOT, "training", "quality.py"), encoding="utf-8").read()
    p = open(os.path.join(ROOT, "training", "personal.py"), encoding="utf-8").read()
    m, f = re.search(r"^MIN_FIT, MIN_STABLE, MIN_DAYS = (\d+), (\d+), (\d+)", q, re.M), re.search(r"^MAX_FALSE = ([0-9.]+)", p, re.M)
    if not (m and f):
        return None
    return {"min_windows": int(m.group(2)), "min_days": int(m.group(3)), "weekdays": 7, "max_false": float(f.group(1)), "min_split": 60}


def expand(pattern):
    d, _, name = pattern.rpartition("/")
    if name.startswith("*"):
        return sorted(f"{d}/{f}" for f in os.listdir(os.path.join(ROOT, d)) if f.endswith(name[1:]))
    return [pattern]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", required=True)
    ap.add_argument("--sha", required=True)
    ap.add_argument("--model", default="artifacts/lab_universal")
    ap.add_argument("--logs", default="lab_logs/attacks")
    ap.add_argument("--report")
    a = ap.parse_args(argv)
    with open(os.path.join(ROOT, a.model, "manifest.json"), "rb") as f:
        if hashlib.sha256(f.read()).hexdigest() != a.sha:
            raise SystemExit(f"{a.model}/manifest.json does not have the pinned hash {a.sha}")
    if os.path.exists(a.out):
        shutil.rmtree(a.out)
    shutil.copytree(os.path.join(ROOT, "site"), a.out)
    logs = sorted(os.path.relpath(os.path.join(d, f), ROOT).replace(os.sep, "/") for d, _, names in os.walk(os.path.join(ROOT, a.logs))
                  for f in names if f.lower().endswith((".json", ".jsonl", ".gz")))
    files = [p for c in CODE for p in expand(c)] + [f"{a.model}/manifest.json", f"{a.model}/model.npz"] + logs
    for p in files:
        os.makedirs(os.path.dirname(os.path.join(a.out, "repo", p)), exist_ok=True)
        shutil.copyfile(os.path.join(ROOT, p), os.path.join(a.out, "repo", p))
    config = {"sha": a.sha, "model_dir": a.model, "logs_dir": a.logs, "thresholds": thresholds(),
              "lambda_settings": {k: os.environ.get(k, v) for k, v in SETTINGS.items()}}
    with open(os.path.join(a.out, "repo", "site-config.json"), "w", encoding="utf-8") as f:
        json.dump(config, f, indent=1)
    with open(os.path.join(a.out, "files.json"), "w", encoding="utf-8") as f:
        json.dump({"files": files + ["site-config.json"], "lab_logs": logs, "commit": os.environ.get("GITHUB_SHA", "")[:7],
                   "repo": os.environ.get("GITHUB_REPOSITORY", "")}, f, indent=1)
    if a.report:
        shutil.copyfile(a.report, os.path.join(a.out, "lab-report.json"))
    open(os.path.join(a.out, ".nojekyll"), "w").close()                 # serve __init__.py as it is
    print(f"built {a.out}: {len(files)} files, model {a.model} ({a.sha[:12]}...)")


if __name__ == "__main__":
    main()
