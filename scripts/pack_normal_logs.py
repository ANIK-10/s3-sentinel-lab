"""Pack CloudTrail logs downloaded by scripts/collect_aws.py into one file per day, ready to commit under lab_logs/normal/.

  python scripts/collect_aws.py download                         # -> raw_aws/AWSLogs/<account>/CloudTrail/<region>/YYYY/MM/DD/*.json.gz
  python scripts/pack_normal_logs.py raw_aws lab_logs/normal     # -> lab_logs/normal/YYYY-MM-DD.json.gz

Keeps every S3 record exactly as CloudTrail wrote it (eventSource s3.amazonaws.com), drops other services, removes duplicates by
eventID and sorts by time. A day that is already packed is rewritten with the union of its old and new records, so running this again
after more downloads is safe. Everything packed here is learned as NORMAL: do not run attack tests on the logged buckets while
collecting, or remove those days before committing."""
import argparse, gzip, json, os


def records(path):
    opener = gzip.open if path.lower().endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8-sig") as f:
        o = json.load(f)
    return o.get("Records", []) if isinstance(o, dict) else o if isinstance(o, list) else []


def files(root):
    for d, _, names in os.walk(root):
        for n in sorted(names):
            if n.lower().endswith((".json", ".json.gz")):
                yield os.path.join(d, n)


def main(argv=None):
    ap = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    ap.add_argument("src", help="folder with CloudTrail .json.gz / .json files (e.g. raw_aws)")
    ap.add_argument("out", help="folder for the daily files (e.g. lab_logs/normal)")
    a = ap.parse_args(argv)
    days, seen, read = {}, {}, 0
    for p in files(a.src):
        for r in records(p):
            read += 1
            if not isinstance(r, dict) or r.get("eventSource") != "s3.amazonaws.com" or not r.get("eventTime"):
                continue
            day = str(r["eventTime"])[:10]
            key = r.get("eventID") or json.dumps(r, sort_keys=True)
            if key not in seen.setdefault(day, set()):
                seen[day].add(key)
                days.setdefault(day, []).append(r)
    os.makedirs(a.out, exist_ok=True)
    for day, recs in sorted(days.items()):
        path = os.path.join(a.out, f"{day}.json.gz")
        if os.path.exists(path):                                   # merge with what was packed before
            for r in records(path):
                key = r.get("eventID") or json.dumps(r, sort_keys=True)
                if key not in seen[day]:
                    seen[day].add(key)
                    recs.append(r)
        recs.sort(key=lambda r: (str(r["eventTime"]), str(r.get("eventID", ""))))
        with open(path, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as g:   # same input -> same bytes
            g.write(json.dumps({"Records": recs}, separators=(",", ":")).encode("utf-8"))
        print(f"{path}: {len(recs)} S3 records")
    print(f"read {read} records; {sum(map(len, days.values()))} S3 records in {len(days)} day(s)")


if __name__ == "__main__":
    main()
