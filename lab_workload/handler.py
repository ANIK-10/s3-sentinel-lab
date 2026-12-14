"""Lambda entry point (lab_workload.handler.main): one role's work for the current minute, on the real lab bucket.

Environment: WORKLOAD_ROLE (orders-app | reports | nightly-cleanup) and LAB_BUCKET. The function's own execution role is the
identity CloudTrail records. A request that S3 refuses is logged and skipped: some refusals are part of the plan
(see RESTRICTED in workload.py). The rest show the role is missing a permission."""
import json
import os
import time
import urllib.error
import urllib.request

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from lab_workload.workload import run_minute


class S3Lab:
    def __init__(self, bucket, client=None):
        self.b = bucket
        self.c = client or boto3.client("s3", config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}))
        self.requests, self.refused = 0, []

    def _call(self, name, fn, default=None, **kw):
        self.requests += 1
        try:
            return fn(Bucket=self.b, **kw)
        except ClientError as e:
            self.refused.append(f"{name} {kw.get('Key', kw.get('Prefix', ''))}: {e.response['Error']['Code']}")
            return default

    def pause(self, seconds):
        time.sleep(seconds)

    def put(self, key, size):
        self._call("PutObject", self.c.put_object, Key=key, Body=os.urandom(size // 2 + 1).hex()[:size].encode())

    def get(self, key, presigned=False):
        if not presigned:
            r = self._call("GetObject", self.c.get_object, Key=key)
            if r:
                r["Body"].read()
            return
        self.requests += 1
        url = self.c.generate_presigned_url("get_object", Params={"Bucket": self.b, "Key": key}, ExpiresIn=300)
        try:
            with urllib.request.urlopen(url, timeout=15) as r:
                r.read()
        except urllib.error.HTTPError as e:
            self.refused.append(f"GetObject (presigned) {key}: HTTP {e.code}")

    def head(self, key):
        self._call("HeadObject", self.c.head_object, Key=key)

    def head_bucket(self):
        self._call("HeadBucket", self.c.head_bucket)

    def list(self, prefix, n):
        r = self._call("ListObjectsV2", self.c.list_objects_v2, default={}, Prefix=prefix, MaxKeys=n)
        return [o["Key"] for o in r.get("Contents", [])]

    def list_versions(self, prefix, n):
        r = self._call("ListObjectVersions", self.c.list_object_versions, default={}, Prefix=prefix, MaxKeys=n)
        return [{"key": v["Key"], "version": v["VersionId"], "latest": v["IsLatest"]} for v in r.get("Versions", [])]

    def copy(self, src, dst):
        self._call("CopyObject", self.c.copy_object, Key=dst, CopySource={"Bucket": self.b, "Key": src})

    def delete(self, key):
        self._call("DeleteObject", self.c.delete_object, Key=key)


LATE = 30      # seconds: an invocation that starts later than this skips its minute, so two minutes never share one window


def main(event, context):
    role, s3 = os.environ["WORKLOAD_ROLE"], S3Lab(os.environ["LAB_BUCKET"])
    now = time.time()
    minute = int(now) // 60 * 60
    late = now - minute > LATE
    worked = False if late else run_minute(role, minute, s3)
    out = {"role": role, "minute": minute, "worked": worked, "late": late, "requests": s3.requests, "refused": s3.refused}
    print(json.dumps(out))
    return out
