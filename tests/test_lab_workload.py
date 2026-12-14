"""The lab workload (lab_workload/): its schedule, the real handler against emulated S3 (moto), the offline check's simulated
records, and the CloudFormation template."""
import datetime as dt, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import boto3
import pytest
from moto import mock_aws

from lab_workload import handler
from lab_workload.workload import PREFIX, RESTRICTED, ROLES, chance, run_minute
from scripts import check_lab_workload as check
from sentinel_core.events import normalize_event

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TUE = int(dt.datetime(2026, 12, 15, tzinfo=dt.timezone.utc).timestamp())          # a Tuesday
SAT = TUE + 4 * 86400


def at(day, hh, mm):
    return day + hh * 3600 + mm * 60


def test_schedule():
    assert chance("orders-app", at(TUE, 6, 0)) > chance("orders-app", at(SAT, 6, 0)) > chance("orders-app", at(TUE, 22, 0))
    assert chance("reports", at(TUE, 6, 5)) > 0.9 and chance("reports", at(SAT, 6, 5)) < 0.1
    assert [m for m in range(0, 86400, 60) if chance("nightly-cleanup", TUE + m)] == [at(TUE, 19, m) - TUE for m in range(30)]
    with pytest.raises(ValueError):
        chance("intruder", TUE)


def simulated(days, start=TUE):
    s3 = check.FakeS3()
    for minute in range(start - 3 * 86400, start + days * 86400, 60):
        for role in ROLES:
            run_minute(role, minute, s3.act(role, minute))
    return s3.records


def test_same_minute_same_plan():
    key = lambda rs: [(r["eventName"], r["requestParameters"].get("key"), r["eventTime"]) for r in rs]
    assert key(simulated(1)) == key(simulated(1))


def test_simulated_records_count_like_real_ones():
    rs = simulated(4)
    assert all(r["requestParameters"].get("key", PREFIX).startswith(PREFIX) for r in rs)
    assert all(r["recipientAccountId"] == "111122223333" for r in rs)                  # never mistaken for the lab's logs
    ev = [normalize_event(r) for r in rs]
    assert all(ev)
    total = {c: sum(e[c] for e in ev) for c in ("put_count", "get_count", "delete_count", "list_count",
                                                 "recon_count", "head_count", "denied_count", "qs_count", "bytes_in", "bytes_out")}
    assert all(total.values()), total
    # inside the lab's alert policy (sentinel_core/risk.py): no version deletes, under 5 deletes per identity and minute
    assert not any(e["delete_version_count"] for e in ev)
    per_minute = {}
    for e in ev:
        per_minute[(e["principal"], e["ts"] // 60)] = per_minute.get((e["principal"], e["ts"] // 60), 0) + e["delete_count"]
    assert 0 < max(per_minute.values()) < 5
    assert {e["principal"].rsplit("/", 1)[1] for e in ev} == {f"s3-sentinel-lab-{r}-role" for r in ROLES}
    denied = [r for r in rs if r.get("errorCode") == "AccessDenied"]
    assert denied and all(r["requestParameters"]["key"].startswith(RESTRICTED) for r in denied)


def test_offline_check_never_writes_into_lab_logs():
    with pytest.raises(SystemExit, match="lab_logs"):
        check.main(["--keep", os.path.join(ROOT, "lab_logs", "normal", "sim")])
    assert not os.path.exists(os.path.join(ROOT, "lab_logs", "normal", "sim"))


@mock_aws
def test_handler_does_each_roles_work_on_s3(monkeypatch):
    for k, v in {"AWS_ACCESS_KEY_ID": "x", "AWS_SECRET_ACCESS_KEY": "x"}.items():  # set here, not at import: other tests pick regions
        monkeypatch.setenv(k, v)
    s3c = boto3.client("s3", region_name="ap-south-1")
    s3c.create_bucket(Bucket="lab", CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
    s3c.put_bucket_versioning(Bucket="lab", VersioningConfiguration={"Status": "Enabled"})
    monkeypatch.setattr(handler.S3Lab, "pause", lambda self, s: None)
    lab = handler.S3Lab("lab", client=s3c)
    fetched = []

    class Page:                                       # the presigned link is fetched with urllib, outside moto
        def __init__(self, url, timeout):
            fetched.append(url)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b""
    monkeypatch.setattr(handler.urllib.request, "urlopen", Page)
    for minute in range(TUE - 3 * 86400, TUE + 86400, 60):
        for role in ROLES:
            run_minute(role, minute, lab)
    keys = [o["Key"] for p in s3c.get_paginator("list_object_versions").paginate(Bucket="lab") for o in p.get("Versions", [])]
    assert keys and all(k.startswith(PREFIX) for k in keys)
    assert any(k.startswith(PREFIX + "archive/") for k in keys) and any(k.startswith(PREFIX + "reports/") for k in keys)
    assert fetched and all("X-Amz-Signature=" in u for u in fetched)
    assert all("NoSuchKey" in r for r in lab.refused), lab.refused[:5]          # moto has no IAM: no AccessDenied here

    monkeypatch.setenv("WORKLOAD_ROLE", "orders-app")
    monkeypatch.setenv("LAB_BUCKET", "lab")
    monkeypatch.setattr(handler.boto3, "client", lambda *a, **k: s3c)
    monkeypatch.setattr(handler.time, "time", lambda: at(TUE, 6, 0) + 1)
    out = handler.main({}, None)
    assert out["role"] == "orders-app" and out["minute"] == at(TUE, 6, 0) and not out["late"] and out["refused"] == []
    monkeypatch.setattr(handler.time, "time", lambda: at(TUE, 6, 0) + handler.LATE + 1)
    assert handler.main({}, None)["late"] is True


def test_template_lints():
    cfnlint = pytest.importorskip("cfnlint")
    with open(os.path.join(ROOT, "infra", "lab-workload.yaml"), encoding="utf-8") as f:
        found = [str(m) for m in cfnlint.lint_all(f.read()) if m.rule.id[0] in "EW"]       # errors and warnings, not hints
    assert not found, found
