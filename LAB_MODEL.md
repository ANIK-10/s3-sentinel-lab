# Lab model: S3 Sentinel fitted to an AWS lab and deployed on GitHub

This repository is S3 Sentinel (with the lab patch described in `LAB_PATCH_README.md`) plus one model fitted to a small AWS lab. A
workflow retrains it, checks it, and deploys it on every push of new logs.

**Live model: https://anik-10.github.io/s3-sentinel-lab/**, also at https://s3-sentinel-lab.vercel.app (Vercel builds the same
site from `main` with `scripts/build_site.py`, without the workflow's own scoring line). The page shows the deployment checks and
runs the model in your browser with the Lambda's own code. Choose CloudTrail files (they are never uploaded), or score the lab
attack logs with one click.

## What is here

| Path | What it is |
|---|---|
| `lab_logs/normal/` | Normal activity the model learns from. Now: `ML_Normal_Validation.json`, 144 S3 data events from one Lambda role (about 45 minutes, 2026-12-08) |
| `lab_logs/attacks/` | Console batch deletions by the account's root user (2026-12-08 and 09). Scored, never learned from |
| `artifacts/lab_universal/` | The model: universal v2 fitted to `lab_logs/normal/` (`manifest.json` + `model.npz`) |
| `reports_lab/universal.md` | The training report, with the deployment checks |
| `scripts/score_lab_logs.py` | Replays CloudTrail logs through `lambda_fn/ml_scoring_handler.score_window` with the pinned model |
| `scripts/pack_normal_logs.py` | Packs logs downloaded by `scripts/collect_aws.py` into one file per day for `lab_logs/normal/` |
| `.github/workflows/deploy-lab-model.yml` | Retrains, scores and deploys on GitHub |
| `site/`, `scripts/build_site.py` | The Pages site: the same scorer running in the browser through Pyodide |
| `lab_workload/`, `infra/lab-workload.yaml` | The lab's normal activity: three Lambda roles doing ordinary S3 work, and a trail that records it |
| `scripts/deploy_lab_workload.sh` | Deploys the workload stack and its code with the AWS CLI |
| `.github/workflows/collect-lab-logs.yml` | Every day: copies the trail's logs into `lab_logs/normal/` and starts a retrain |
| `scripts/check_lab_workload.py` | Offline: would weeks of the workload pass the checks? Simulated records, never committed |

The pinned manifest hash (`EXPECTED_MANIFEST_SHA256`) is printed by training: see the latest commit that changed
`artifacts/lab_universal/`, the "Training" section of the workflow run, or the page.

## The deployment

On every push that changes the logs, the model, the training or scoring code, or the site, and on "Run workflow" in the Actions tab:

1. **train**: `training/personal.py --logs lab_logs/normal` fits universal v2 to the normal logs and runs the project's deployment
   checks. If the model changed, the workflow commits it back to `main` (`Retrain the lab model from lab_logs/normal`).
2. **score**: the attack logs in `lab_logs/attacks/` are turned into counters with `sentinel_core.events.normalize_event` (the
   Behaviour Detector's function) and each 1-minute window is scored with the Lambda's own `score_window`, with the model loaded only
   if its manifest has the pinned hash. The Lambda's settings from `infra/template.yaml` apply (10-minute cooldown, alert at medium
   risk or above). The alerts it would publish to SNS go to the run summary, to warnings and to `alerts.json`. The Lambda scores one
   window at a time (about 0.1 s each), so weeks of normal logs are not replayed on every push. Their false alarms are measured by
   **train** on the last 30% of the period. To replay everything, run the workflow by hand with `lab_logs`.
3. **pages**: builds the site and deploys it to GitHub Pages (the `github-pages` environment, listed under Deployments).

The site holds only the files the scorer imports, the model and the attack logs. Python, numpy and pandas come from the Pyodide CDN
(v314.0.8: Python 3.14, numpy 2.4, pandas 3.0). On the attack logs the page shows its own result next to the workflow's.
Nothing in the workflow or on the page contacts AWS.

## Making the model deployable

The badge says "Not deployable" because the model learned from 45 minutes of one role's activity. `training/personal.py` calls a
model deployable only when all of these pass on the account's own normal traffic:

| Check | Needed | Now |
|---|---|---|
| Normal one-minute windows | 2,000+ | 45 |
| Active days | 14+ | 1 |
| Weekdays seen | all 7 | 1 |
| False alarms on the last 30% of the period (habits learned from the first 70%) | at most 1%, pooled and per user | not measured (needs 60+ windows) |
| Clock check, identity check | pass | not run |

There is no shortcut: lowering these limits or adding made-up activity would make the badge claim something nobody has checked.
The model has to learn from weeks of real CloudTrail logs, so the lab runs a workload and records it.

### The lab workload

A lab has no real users, so its normal activity is a scheduled workload, as the 45-minute file already was (`S3NormalActivitygenerator`).
`lab_workload/` does ordinary S3 work under `lab-workload/` in the lab bucket. It runs as three roles, each with its own Lambda function
and execution role, so CloudTrail records three identities. Each role runs once a minute and decides from the time whether it has work:

| Role | When (UTC; IST = UTC+5:30) | What |
|---|---|---|
| `orders-app` | busy 04:00-13:00 on weekdays, quieter in the evening and at weekends | saves 1-6 small order files a minute, sometimes checks or re-reads one |
| `reports` | :05 and :35 in weekday office hours, and now and then | reads some of the day's orders and writes a report; opens recent reports, sometimes through a presigned link; rarely asks for a file it may not read (AccessDenied) |
| `nightly-cleanup` | 19:00-19:29 every night | archives orders from 3 days ago, 1-4 a minute (copy, then delete) |

The workload stays inside the lab's alert policy (`sentinel_core/risk.py`). Five or more deletes by one identity in a minute, or any
request to delete a version, alerts whoever does it, so no amount of learning can make such work normal. The first version of the
cleanup archived up to 6 orders a minute and removed old versions. The offline check below showed those rules flagging 18% of its
windows, so it was changed. Old versions are left for S3 to expire, which is a lifecycle rule's job.

### Setting it up (once)

1. Sign in the AWS CLI to the lab account (`aws login` or `aws configure`), then run:

       scripts/deploy_lab_workload.sh s3-data-protection-lab-keshav2999 ap-south-1

   This deploys `infra/lab-workload.yaml`:
   - a trail of its own that records the lab bucket's S3 data events, and nothing else, into a new private log bucket (logs are
     kept 90 days);
   - the three functions, each with its own role and a once-a-minute schedule;
   - a role that GitHub Actions can use to read those logs, only from this repository's `main` branch.

   It then uploads the code, calls each function once and switches the schedules on.
2. Set the three repository variables it prints (Settings > Secrets and variables > Actions > Variables): `LAB_LOG_ROLE_ARN`,
   `LAB_LOG_BUCKET`, `LAB_REGION`.

From then on `.github/workflows/collect-lab-logs.yml` runs every day at 00:40 UTC. It copies the trail's logs and packs them into
`lab_logs/normal/YYYY-MM-DD.json.gz` (`scripts/pack_normal_logs.py`). Then it commits them and starts **deploy lab model**, which
retrains the model and updates both sites. The badge can turn green after about 15 days, once two weeks and every weekday are in.

- **Cost:** about 1,100 S3 data events a day (CloudTrail charges $0.10 per 100,000), a few thousand small S3 requests and a few MB
  of storage. The Lambda calls stay within the free tier.
- **To pause:** `scripts/deploy_lab_workload.sh <bucket> <region> --pause`. **To remove everything** except the log bucket, delete
  the stack `s3-sentinel-lab-workload`.
- **Attack tests:** run them on another bucket while this collects. Everything the trail records in the lab bucket is learned as
  normal.

### Offline check

`scripts/check_lab_workload.py` runs the same workload code against an in-memory bucket and writes a CloudTrail record for every
request. The records are simulated: account 111122223333, addresses in 192.0.2.0/24, a temporary folder, never `lab_logs`. It then
trains a throwaway model on them plus the real logs in `lab_logs/normal`. Results:

| | First cleanup | Final workload, 16 days | Final workload, 21 days |
|---|---|---|---|
| Windows / active days / weekdays | 4,605 / 17 / 7 | 4,893 / 17 / 7 | 6,225 / 22 / 7 |
| False alarms on the last 30% | 13 of 1,382, all from the cleanup's deletes (users' mean 6.0%) | 0 of 1,468 | 0 of 1,869 |
| Identity check: attacks caught as learned roles / as a new identity | 0.711 / 0.565 | 0.697 / 0.565 | 0.711 / 0.565 |
| Clock check | pass | pass | pass |
| Deployable | no | **yes** | **yes** |

**Passing offline is not a promise.** The identity check allows a gap of 0.15 between the two catch rates and passes here at
0.13-0.15. Real logs differ from the simulation in delivery timing, client details and anything else that touches the bucket, and
they can tip it either way. The real logs decide. If they fail, the report says which check failed, and the badge stays as it is.

## Results on the lab logs

| | |
|---|---|
| Windows scored | 62 (45 normal, 17 with root deletions; replayed with `lab_logs`) |
| Normal windows flagged | 0 of 45 (in-sample: these windows were also learned from) |
| Root deletion windows flagged | 17 of 17, all medium risk |
| Alerts that would be published | 10 (7 held back by the cooldown) |
| Windows where the ML itself alerted | 0 |

## Limits

- **Every alert comes from a rule, not from the ML.** The lab patch's rule "root destructive activity" flags any deletion by root.
  Isolation Forest scores the deletions (0.44-0.46) below its threshold (0.645). Stage 2 ranks them above normal traffic but far
  below its threshold (0.81). Fitting to an account can only raise thresholds, so more normal data will not make the ML alert.
- **If the deleter were not root**, only windows with 5 or more deletes would be flagged.
- **Version deletions cannot be recognised in these logs.** No record carries a version ID: the DeleteObjects parent's object
  list is empty and the per-object child records only carry the object ARN.
- **Counting differs between training and the Lambda.** With the lab patch, training drops a DeleteObjects parent when its child
  records are present, but the Lambda path counts it, so the Lambda sees one more delete per batch request.
- **The per-object child records have eventType `AwsServiceEvent`.** A Behaviour Detector fed only "AWS API Call via CloudTrail"
  events would never receive them.

## Data in this repository

The lab logs and the model are public here. They contain the AWS account ID, the Lambda role name, source IP addresses,
temporary access key IDs (no secret keys or session tokens) and the bucket name. Logs pushed later will contain the same kinds of data.
