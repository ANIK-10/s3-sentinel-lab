"""Ordinary S3 work in the lab bucket, done by three roles on a schedule, so CloudTrail records weeks of real normal activity.

In AWS, three Lambda functions (infra/lab-workload.yaml) run lab_workload/handler.py once a minute, one per role. Each has its
own execution role, so each is a separate identity in CloudTrail. run_minute() decides from the role and the minute alone
whether that role works and what it does, so a given minute always gives the same plan. scripts/check_lab_workload.py runs
this same code against an in-memory bucket, to test offline whether two weeks of it could pass training/personal.py's checks.
Its records are simulated and never go in lab_logs.

Everything happens under PREFIX. Times are UTC (the lab is in ap-south-1: IST = UTC+5:30, so 04:00-13:00 UTC is office hours).
  orders-app       saves 1-6 small order files in a busy minute; busy in weekday office hours, quieter evenings and weekends
  reports          at :05 and :35 in weekday office hours, lists the day's orders, reads some of them and writes a report.
                   At other times someone now and then opens a recent report, sometimes through a presigned link, and
                   rarely asks for a file this role may not read (AccessDenied)
  nightly-cleanup  19:00-19:29 every night: checks the bucket, then archives orders from 3 days ago, 1-4 a minute (copy,
                   then delete). It stays inside the lab's alert policy (sentinel_core/risk.py), under which 5+ deletes in
                   a minute or any request to delete a version alerts whoever does it. Old versions are left for S3 to
                   expire, which is what a lifecycle rule is for.
"""
import datetime as dt
import random

PREFIX = "lab-workload/"
ROLES = ("orders-app", "reports", "nightly-cleanup")
RESTRICTED = PREFIX + "restricted/"          # no role may read here: the occasional AccessDenied is part of normal work


def _utc(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc)


def chance(role, minute):
    """Probability that `role` does any work in the minute starting at `minute` (epoch seconds, UTC)."""
    d = _utc(minute)
    h, weekday = d.hour + d.minute / 60, d.weekday() < 5
    if role == "orders-app":
        if 4 <= h < 13:
            return 0.40 if weekday else 0.10
        if 2.5 <= h < 16.5:
            return 0.12 if weekday else 0.04
        return 0.01
    if role == "reports":
        if weekday and d.minute in (5, 35) and 3.5 <= h < 13.5:
            return 0.95
        if 4 <= h < 13:
            return 0.10 if weekday else 0.03
        return 0.004
    if role == "nightly-cleanup":
        return 1.0 if d.hour == 19 and d.minute < 30 else 0.0
    raise ValueError(f"unknown role {role!r}")


def run_minute(role, minute, s3):
    """Do `role`'s work for the minute starting at `minute`. s3: an object with the methods S3Lab has (lab_workload/handler.py)."""
    minute -= minute % 60
    rng = random.Random(f"{role}:{minute}")
    if rng.random() >= chance(role, minute):
        return False
    {"orders-app": _orders, "reports": _reports, "nightly-cleanup": _cleanup}[role](rng, _utc(minute), s3)
    return True


def _orders(rng, d, s3):
    day = f"{PREFIX}orders/{d:%Y/%m/%d}/"
    keys = []
    for _ in range(min(1 + int(rng.expovariate(0.7)), 6)):
        s3.pause(rng.uniform(1, 7))
        k = day + "%012x.json" % rng.getrandbits(48)
        s3.put(k, rng.randint(300, 4000))
        keys.append(k)
        if rng.random() < 0.4:
            s3.head(k)
    if rng.random() < 0.15:
        s3.pause(rng.uniform(1, 4))
        s3.list(day, 50)
    if rng.random() < 0.10:
        s3.pause(rng.uniform(1, 4))
        s3.get(rng.choice(keys))


def _reports(rng, d, s3):
    if d.weekday() < 5 and d.minute in (5, 35):                       # the scheduled report run
        orders = s3.list(f"{PREFIX}orders/{d:%Y/%m/%d}/", 200)
        if d.hour < 6:                                                # early runs also look at yesterday
            orders += s3.list(f"{PREFIX}orders/{d - dt.timedelta(days=1):%Y/%m/%d}/", 200)
        for k in rng.sample(orders, min(len(orders), rng.randint(3, 12))):
            s3.pause(rng.uniform(0.5, 3))
            s3.get(k)
        s3.pause(rng.uniform(1, 4))
        s3.put(f"{PREFIX}reports/{d:%Y-%m-%d}/{d:%H%M}.csv", rng.randint(2000, 20000))
        return
    reports = []                                                      # someone opens a recent report
    for back in range(4):
        reports = s3.list(f"{PREFIX}reports/{d - dt.timedelta(days=back):%Y-%m-%d}/", 50)
        if reports:
            break
    for k in rng.sample(reports, min(len(reports), rng.randint(1, 3))):
        s3.pause(rng.uniform(2, 10))
        s3.get(k, presigned=rng.random() < 0.3)
    if rng.random() < 0.05:
        s3.pause(rng.uniform(1, 5))
        s3.get(f"{RESTRICTED}payroll-{d:%Y-%m}.csv")                  # not allowed: AccessDenied


def _cleanup(rng, d, s3):
    if d.minute == 0:
        s3.head_bucket()
        s3.list_versions(PREFIX + "archive/", 100)                    # how much is archived, for the job's own log
    old = s3.list(f"{PREFIX}orders/{d - dt.timedelta(days=3):%Y/%m/%d}/", 1000)
    for k in rng.sample(old, min(len(old), rng.randint(1, 4))):      # under 5 deletes a minute: see the docstring
        s3.pause(rng.uniform(0.5, 3))
        s3.copy(k, PREFIX + "archive/" + k[len(PREFIX):])
        s3.delete(k)
