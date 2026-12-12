# Lab model: S3 Sentinel fitted to an AWS lab and deployed on GitHub

This repository is S3 Sentinel (with the lab patch described in `LAB_PATCH_README.md`) plus one model fitted to a small AWS lab. A
workflow retrains it, checks it, and deploys it on every push of new logs.

**Live model: https://anik-10.github.io/s3-sentinel-lab/**. The page shows the deployment checks and runs the model in your
browser with the Lambda's own code. Choose CloudTrail files (they are never uploaded), or score the lab attack logs with one click.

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
| False alarms on the last 30% of the period (habits learned from the first 70%) | at most 1% | not measured (needs 60+ windows) |
| Clock check, identity check | pass | not run |

There is no shortcut: lowering these limits or adding made-up activity would make the badge claim something nobody has checked.
To collect the real activity:

1. Keep the normal-activity Lambda (`S3NormalActivitygenerator`) running on its schedule for at least 14 days, so every weekday is
   covered. Do not run attack tests on the logged bucket during that time: everything collected is learned as normal.
2. Record and download the bucket's S3 data events with the project's collector (it creates one trail and one private log bucket,
   changes nothing else, and CloudTrail charges for data events):

       python scripts/collect_aws.py plan   --buckets <your-bucket>         # shows what it would do
       python scripts/collect_aws.py enable --buckets <your-bucket> --yes
       python scripts/collect_aws.py status                                  # days collected so far
       python scripts/collect_aws.py download                                # -> raw_aws/ (ignored by git)

3. Pack the download into one file per day and push it:

       python scripts/pack_normal_logs.py raw_aws lab_logs/normal
       git add lab_logs/normal && git commit -m "Add normal activity" && git push

The workflow then retrains, commits the new model and redeploys the page, whose progress table shows each check. Two weeks of this
lab's activity is about 20,000 windows and about 11 MB packed. Training on that took about 8 minutes on a laptop.

**More data may still not be enough.** As a timing test, the 45-minute file was copied across 14 days (never committed). Every data
check and the false-alarm check passed, but the **identity check failed**. Synthetic attacks were caught 90% of the time when done
as the learned Lambda role and 57% when done by a new identity, and the check allows a 15-point gap. With only one identity to
learn from, real data may fail the same way. More varied normal activity by more identities gives it a better chance.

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
