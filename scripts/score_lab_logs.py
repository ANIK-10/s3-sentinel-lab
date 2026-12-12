"""Replay CloudTrail logs through the ML Scoring Lambda's own code with a pinned model: what a deployment would alert on.

  python scripts/score_lab_logs.py --model artifacts/lab_universal --sha <EXPECTED_MANIFEST_SHA256> --logs lab_logs/

Every record goes through sentinel_core.events.normalize_event (what the Behaviour Detector Lambda writes to DynamoDB), counters are
summed per (principal, 1-minute window), and each minute is scored by lambda_fn.ml_scoring_handler.score_window against an in-memory
table (lambda_fn.store.LocalStore) in place of DynamoDB. Alerts that would be published to SNS are collected in a list.
The model is loaded the way the Lambda loads it: the manifest must have the pinned SHA-256.
Settings come from the Lambda's own environment variables (BUDGET_PCT, S2_BUDGET_PCT, COOLDOWN_SECONDS, ALERT_MIN_RISK, INCLUDE_RULE_ONLY)."""
import argparse, bisect, collections, json, os, sys
from datetime import datetime, timezone
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pandas as pd
from lambda_fn import ml_scoring_handler as H
from lambda_fn.store import LocalStore
from sentinel_core import contract as C
from sentinel_core.events import normalize_event
from sentinel_core.model_io import load_artifact
from training.logs import _expand, _read
from training.windows import build_items


def load_windows(paths):
    """-> (window items in time order, {(principal, window_start): log file names})"""
    rows = []
    for p in _expand(paths):
        for rec in _read(p):
            ev = normalize_event(rec)
            if ev:
                ev.update(label=None, attack_name=None, source=os.path.basename(p))
                rows.append(ev)
    if not rows:
        raise SystemExit("no S3 data events found in the logs")
    ev = pd.DataFrame(rows).sort_values("ts", kind="stable").reset_index(drop=True)
    src = ev.assign(ws=ev.ts - ev.ts % C.WINDOW_SECONDS).groupby(["principal", "ws"]).source.agg(lambda s: ", ".join(sorted(set(s)))).to_dict()
    items = []
    for i in build_items(ev.drop(columns="source")).to_dict("records"):
        f = i.get("flags")
        items.append(dict(i, flags=list(f) if isinstance(f, (list, tuple, set)) else [], label=0))
    return sorted(items, key=lambda i: (int(i["window_start"]), i["principal"])), src


class IndexedStore(LocalStore):
    """lambda_fn.store.LocalStore with indexes by window and by principal: the same methods and answers (copies out, history in time
    order, both ends inclusive), but weeks of windows replay in seconds instead of scanning every item for every minute."""
    def __init__(self):
        super().__init__()
        self.by_ws, self.by_p = collections.defaultdict(list), collections.defaultdict(list)

    def put(self, item):
        p, ws = item["principal"], int(item["window_start"])
        self.items[(p, ws)] = dict(item)
        self.by_ws[ws].append(p)
        bisect.insort(self.by_p[p], ws)

    def items_in_window(self, ws):
        return [dict(self.items[(p, ws)]) for p in self.by_ws.get(ws, ())]

    def history(self, principal, start_ts, end_ts):
        w = self.by_p.get(principal, [])
        return [dict(self.items[(principal, x)]) for x in w[bisect.bisect_left(w, start_ts):bisect.bisect_right(w, end_ts)]]


def who(principal, ptype):
    return ptype if ptype == "root" or "/" not in principal else f"{ptype}: {principal.rsplit('/', 1)[-1]}"


def main(argv=None):
    ap = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    ap.add_argument("--model", required=True, help="folder with manifest.json and model.npz")
    ap.add_argument("--sha", required=True, help="EXPECTED_MANIFEST_SHA256 printed by training")
    ap.add_argument("--logs", nargs="+", required=True, help="CloudTrail files or folders (any shape training/logs.py reads)")
    ap.add_argument("--out", help="write every flagged window as JSON here")
    ap.add_argument("--summary", help="append a markdown report here (in GitHub Actions: $GITHUB_STEP_SUMMARY)")
    a = ap.parse_args(argv)

    with open(os.path.join(a.model, "manifest.json"), "rb") as f, open(os.path.join(a.model, "model.npz"), "rb") as g:
        art = load_artifact(f.read(), g.read(), a.sha)               # refuses any other manifest, exactly like the Lambda
    items, src = load_windows(a.logs)
    store, cfg, sent, rows = IndexedStore(), H.cfg(), [], []
    by_ws = collections.defaultdict(list)
    for i in items:
        by_ws[int(i["window_start"])].append(i)
    for ws in sorted(by_ws):
        for i in by_ws[ws]:
            store.put(i)
        for r in H.score_window(store, art, ws, cfg, sent.append):
            if r["risk"] in ("medium", "high"):
                rows.append(dict(window_utc=datetime.fromtimestamp(ws, timezone.utc).strftime("%Y-%m-%d %H:%M"), principal=r["principal"],
                                 who=who(r["principal"], store.items[(r["principal"], ws)]["ptype"]), logs=src.get((r["principal"], ws), ""),
                                 risk=r["risk"], sent=bool(r["alerted"]), deletes=int(r["counters"].get("delete_count", 0)),
                                 total=int(r["counters"].get("total", 0)), if_score=round(r["score"], 4), if_threshold=round(r["threshold"], 4),
                                 s2_prob=None if r["s2_prob"] is None else round(r["s2_prob"], 4), ml_alert=bool(r["ml_alert"]), reasons=r["reasons"]))
    q = art.m.get("quality") or {}
    scored = sum(1 for v in store.items.values() if v.get("ml_scored"))
    head = dict(model=art.version, manifest_sha256=a.sha, deployable=q.get("deployable"), not_deployable_because=q.get("not_deployable_because") or [],
                trained_on=dict((k, (art.m.get("training") or {}).get(k)) for k in ("source", "windows", "principals", "first_window", "last_window")),
                windows_scored=scored, flagged=len(rows),
                alerts_sent=len(sent), held_by_cooldown=sum(not r["sent"] for r in rows), ml_alerts=sum(r["ml_alert"] for r in rows),
                settings={k: cfg[k] for k in ("cooldown", "min_risk", "include_rule_only")})
    print(json.dumps(head, indent=1))
    for r in rows:
        print(f"{r['window_utc']} UTC  {r['who']:28s} deletes {r['deletes']:3d}  {r['risk']:6s} {'SENT' if r['sent'] else 'held'}  {'; '.join(r['reasons'])}")
        if os.environ.get("GITHUB_ACTIONS") == "true" and r["sent"]:
            print(f"::warning title=S3 Sentinel {r['risk'].upper()} alert::{r['window_utc']} UTC {r['who']}: {'; '.join(r['reasons'])}")
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(dict(head, flagged_windows=rows), f, indent=1)
    if a.summary:
        md = [f"## S3 Sentinel: model `{art.version}` replayed through the ML Scoring Lambda", "",
              f"Manifest SHA-256 `{a.sha}` (pinned, verified). Marked deployable by training: **{'yes' if q.get('deployable') else 'NO'}**"
              + ("" if q.get("deployable") else f" ({'; '.join(q.get('not_deployable_because') or [])})") + ".", "",
              f"**{scored}** windows scored, **{len(rows)}** flagged, **{len(sent)}** alerts would be published to SNS "
              f"({head['held_by_cooldown']} held back by the {cfg['cooldown'] // 60}-minute cooldown). "
              f"Windows where the ML itself alerted: {head['ml_alerts']}.", ""]
        if rows:
            md += ["| window (UTC) | who | log file | deletes | risk | SNS | reasons |", "|---|---|---|---:|---|---|---|"]
            md += [f"| {r['window_utc']} | {r['who']} | {r['logs']} | {r['deletes']} | {r['risk']} | {'sent' if r['sent'] else 'held'} | "
                   f"{'<br>'.join(x.replace('|', '/') for x in r['reasons'])} |" for r in rows]
        else:
            md.append("No window was flagged.")
        with open(a.summary, "a", encoding="utf-8") as f:
            f.write("\n".join(md) + "\n")
    return head


if __name__ == "__main__":
    main()
