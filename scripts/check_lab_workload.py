"""OFFLINE ONLY. Would two weeks of the lab workload (lab_workload/) pass training/personal.py's checks? Find out before running it.

  python scripts/check_lab_workload.py                         # 16 days from tomorrow, plus the real logs in lab_logs/normal
  python scripts/check_lab_workload.py --days 21 --start 2027-01-04 --keep C:/tmp/workload-check

Runs lab_workload.workload.run_minute, the same code the Lambda functions run, against an in-memory bucket. That writes
CloudTrail-shaped records for every request, trains a throwaway model on them with training/personal.py, and prints its
verdict. The records are SIMULATED: account 111122223333, addresses in 192.0.2.0/24, files named SIMULATED_*. They live in a
temporary folder and never go in lab_logs, because the model must learn from real CloudTrail logs only.
Passing here only means the plan can work. The real logs decide."""
import argparse, datetime as dt, json, os, random, shutil, sys, tempfile, uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from lab_workload.workload import PREFIX, RESTRICTED, ROLES, run_minute      # noqa: E402

ACCOUNT, REGION, BUCKET = "111122223333", "ap-south-1", "simulated-lab-bucket"
AGENT = ("[Boto3/1.42.97 md/Botocore#1.42.97 ua/2.1 os/linux md/arch#x86_64 lang/python#3.12 md/pyimpl#CPython "
         "exec-env/AWS_Lambda_python3.12 Botocore/1.42.97]")


class FakeS3:
    """Same methods as lab_workload.handler.S3Lab. Keeps objects and versions in memory and writes one record per request."""

    def __init__(self):
        self.objects, self.records, self.rng = {}, [], random.Random(7)

    def act(self, role, minute):
        self.role, self.t = role, minute + self.rng.uniform(0.3, 2.5)      # the scheduled invocation starts a moment late
        return self

    def pause(self, seconds):
        self.t += seconds

    def _rec(self, name, key=None, params=None, extra=None, resp=None, error=None, read=True, prefix=None):
        fn = f"s3-sentinel-lab-{self.role}"
        rp = {"bucketName": BUCKET, "Host": f"{BUCKET}.s3.{REGION}.amazonaws.com", **({"key": key} if key else {}), **(params or {})}
        res = [{"accountId": ACCOUNT, "type": "AWS::S3::Bucket", "ARN": f"arn:aws:s3:::{BUCKET}"}]
        if key:
            res.append({"type": "AWS::S3::Object", "ARN": f"arn:aws:s3:::{BUCKET}/{key}"})
        elif prefix is not None:
            res.append({"type": "AWS::S3::Object", "ARNPrefix": f"arn:aws:s3:::{BUCKET}/{prefix}"})
        ae = {"SignatureVersion": "SigV4", "AuthenticationMethod": "AuthHeader", "bytesTransferredIn": 0, "bytesTransferredOut": 0,
              "httpStatusCode": 403 if error == "AccessDenied" else 404 if error else 200, **(extra or {})}
        r = {"eventVersion": "1.11",
             "userIdentity": {"type": "AssumedRole", "principalId": f"AROASIMULATED{ROLES.index(self.role)}:{fn}",
                              "arn": f"arn:aws:sts::{ACCOUNT}:assumed-role/{fn}-role/{fn}", "accountId": ACCOUNT,
                              "accessKeyId": "ASIASIMULATED", "sessionContext": {"sessionIssuer": {
                                  "type": "Role", "principalId": f"AROASIMULATED{ROLES.index(self.role)}",
                                  "arn": f"arn:aws:iam::{ACCOUNT}:role/{fn}-role", "accountId": ACCOUNT, "userName": f"{fn}-role"}}},
             "eventTime": dt.datetime.fromtimestamp(int(self.t), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "eventSource": "s3.amazonaws.com", "eventName": name, "awsRegion": REGION,
             "sourceIPAddress": f"192.0.2.{10 + ROLES.index(self.role)}", "userAgent": AGENT, "requestParameters": rp,
             "responseElements": resp, "additionalEventData": ae, "requestID": uuid.uuid4().hex[:16].upper(),
             "eventID": str(uuid.uuid4()), "readOnly": read, "resources": res, "eventType": "AwsApiCall",
             "managementEvent": False, "recipientAccountId": ACCOUNT, "eventCategory": "Data"}
        if error:
            r["errorCode"], r["errorMessage"] = error, "Access Denied" if error == "AccessDenied" else "The specified key does not exist."
        self.records.append(r)
        self.t += self.rng.uniform(0.02, 0.2)

    def _latest(self, key):
        v = self.objects.get(key)
        return v[-1] if v and not v[-1]["marker"] else None

    def _new_version(self, key, size, marker=False):
        v = {"version": uuid.uuid4().hex, "size": size, "marker": marker}
        self.objects.setdefault(key, []).append(v)
        return v

    def put(self, key, size):
        v = self._new_version(key, size)
        self._rec("PutObject", key, extra={"bytesTransferredIn": size, "objectSize": size}, read=False,
                  resp={"x-amz-server-side-encryption": "AES256", "x-amz-version-id": v["version"]})

    def get(self, key, presigned=False):
        auth = {"AuthenticationMethod": "QueryString"} if presigned else {}
        if key.startswith(RESTRICTED):
            return self._rec("GetObject", key, extra=auth, error="AccessDenied")
        v = self._latest(key)
        if not v:
            return self._rec("GetObject", key, extra=auth, error="NoSuchKey")
        self._rec("GetObject", key, extra={**auth, "bytesTransferredOut": v["size"], "objectSize": v["size"]})

    def head(self, key):
        self._rec("HeadObject", key, error=None if self._latest(key) else "NoSuchKey")

    def head_bucket(self):
        self._rec("HeadBucket")

    def list(self, prefix, n):
        keys = sorted(k for k in self.objects if k.startswith(prefix) and self._latest(k))[:n]
        self._rec("ListObjects", params={"list-type": "2", "prefix": prefix, "max-keys": str(n), "encoding-type": "url"},
                  extra={"bytesTransferredOut": 300 + 180 * len(keys)}, prefix=prefix)
        return keys

    def list_versions(self, prefix, n):
        out = []
        for k in sorted(k for k in self.objects if k.startswith(prefix)):
            vs = self.objects[k]
            out += [{"key": k, "version": v["version"], "latest": i == len(vs) - 1}
                    for i, v in reversed(list(enumerate(vs))) if not v["marker"]]
            if len(out) >= n:
                break
        out = out[:n]
        self._rec("ListObjectVersions", params={"versions": "", "prefix": prefix, "max-keys": str(n), "encoding-type": "url"},
                  extra={"bytesTransferredOut": 300 + 260 * len(out)}, prefix=prefix)
        return out

    def copy(self, src, dst):
        v = self._latest(src)
        if not v:
            return self._rec("CopyObject", dst, params={"x-amz-copy-source": f"{BUCKET}/{src}"}, error="NoSuchKey", read=False)
        n = self._new_version(dst, v["size"])
        self._rec("CopyObject", dst, params={"x-amz-copy-source": f"{BUCKET}/{src}"}, read=False,
                  resp={"x-amz-version-id": n["version"], "x-amz-server-side-encryption": "AES256"})

    def delete(self, key):
        m = self._new_version(key, 0, marker=True)
        self._rec("DeleteObject", key, read=False, resp={"x-amz-delete-marker": "true", "x-amz-version-id": m["version"]},
                  extra={"httpStatusCode": 204})


def simulate(start, days, out):
    s3 = FakeS3()
    t0 = int(dt.datetime.combine(start, dt.time(), dt.timezone.utc).timestamp())
    for minute in range(t0 - 3 * 86400, t0 + days * 86400, 60):      # 3 days of warm-up so cleanup has old orders on day 1
        for role in ROLES:
            run_minute(role, minute, s3.act(role, minute))
    by_day = {}
    for r in s3.records:
        if r["eventTime"] >= start.isoformat():
            by_day.setdefault(r["eventTime"][:10], []).append(r)
    for d, rs in by_day.items():
        rs.sort(key=lambda r: r["eventTime"])
        with open(os.path.join(out, f"SIMULATED_{d}.json"), "w", encoding="utf-8") as f:
            json.dump({"Records": rs}, f)
    return sum(map(len, by_day.values()))


def main(argv=None):
    ap = argparse.ArgumentParser(formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__)
    ap.add_argument("--days", type=int, default=16)
    ap.add_argument("--start", type=dt.date.fromisoformat, default=dt.date.today() + dt.timedelta(days=1))
    ap.add_argument("--real", nargs="*", default=[os.path.join(ROOT, "lab_logs", "normal")], help="real normal logs to add")
    ap.add_argument("--keep", help="folder for the simulated logs, model and report (default: a temporary folder, deleted)")
    a = ap.parse_args(argv)
    work = os.path.abspath(a.keep or tempfile.mkdtemp(prefix="workload-check-"))
    if os.path.commonpath([work, os.path.join(ROOT, "lab_logs")]) == os.path.join(ROOT, "lab_logs"):
        sys.exit("refusing to write simulated logs under lab_logs: the model must learn from real logs only")
    sim = os.path.join(work, "simulated_logs")
    os.makedirs(sim, exist_ok=True)
    n = simulate(a.start, a.days, sim)
    print(f"simulated {n} requests over {a.days} days from {a.start} in {sim}")
    from training.personal import main as train                     # numpy / pandas / scikit-learn: imported only now
    try:
        r = train(["--logs", sim, *a.real, "--name", "workload_check", "--out", os.path.join(work, "model"),
                   "--report", os.path.join(work, "report")])
    finally:
        if not a.keep:
            shutil.rmtree(work, ignore_errors=True)
    q, f, i = r["quality"], r["false_alarms"] or {}, r["identity"] or {}
    print(json.dumps({"deployable": q["deployable"], "not_deployable_because": q["not_deployable_because"],
                      "windows": q["windows"], "active_days": q["active_days"], "weekdays": q["weekdays"],
                      "principals": q["principals"], "blind_to": q["blind_to"], "trivially_separable": q.get("trivially_separable"),
                      "false_alarms_later": {k: v for k, v in f.items() if k != "by_user"},
                      "identity": {k: i.get(k) for k in ("as_recorded", "known_mean", "new_identity", "fpr", "fpr_new_identity", "stable")},
                      "clock_stable": q["clock_stable"]}, indent=1, default=str))
    return 0 if q["deployable"] else 1


if __name__ == "__main__":
    sys.exit(main())
