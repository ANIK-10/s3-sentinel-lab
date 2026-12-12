# Lab model: S3 Sentinel fitted to an AWS lab and deployed on GitHub Actions

This repository is S3 Sentinel (with the lab patch described in `LAB_PATCH_README.md`) plus one model fitted to a small AWS lab, and
a workflow that runs that model the way the ML Scoring Lambda would.

**Live model: https://anik-10.github.io/s3-sentinel-lab/**. The page runs the model in your browser with the Lambda's own code. Choose
CloudTrail files (they are never uploaded), or score the lab logs with one click.

## What is here

| Path | What it is |
|---|---|
| `lab_logs/ML_Normal_Validation.json` | 144 CloudTrail S3 data events from one Lambda role doing normal work (about 45 minutes, 2026-12-08) |
| `lab_logs/ML_Bulk_Deletion.json`, `ML_Version_Deletion.json`, `ML_Mass_Deletion.json` | Console batch deletions by the account's root user (2026-12-08 and 09) |
| `artifacts/lab_universal/` | The model: universal v2 fitted to the normal file (`manifest.json` + `model.npz`) |
| `reports_lab/universal.md` | The training report |
| `scripts/score_lab_logs.py` | Replays CloudTrail logs through `lambda_fn/ml_scoring_handler.score_window` with the pinned model |
| `.github/workflows/deploy-lab-model.yml` | Runs that replay on GitHub Actions, then publishes the GitHub Pages site |
| `site/`, `scripts/build_site.py` | The Pages site: the same scorer running in the browser through Pyodide |

Pinned manifest hash (`EXPECTED_MANIFEST_SHA256`): `7b1d934ed75a0458b0e60828341c814d0b781b9544e819ff70483598ec65e88c`

## How it was trained

    python training/personal.py --logs lab_logs/ML_Normal_Validation.json --name lab --base artifacts/universal --out artifacts/lab_universal --report reports_lab

Only the normal file is learned from. The deletion files come from a different identity (root), so they would add nothing to it.

## The deployment

On every push that changes the logs, the model or the scoring code, and on "Run workflow" in the Actions tab, the workflow:

1. loads the model and refuses it unless its manifest has the pinned hash, as the Lambda does;
2. turns every CloudTrail record into counters with `sentinel_core.events.normalize_event`, the function the Behaviour Detector Lambda uses;
3. scores each 1-minute window with the Lambda's own `score_window`, using an in-memory table in place of DynamoDB and the Lambda's
   settings from `infra/template.yaml` (10-minute cooldown, alert at medium risk or above);
4. writes the alerts that would be published to SNS into the run summary, as warnings, and as `alerts.json` (a run artifact);
5. builds the site and deploys it to GitHub Pages (the `github-pages` environment, listed under Deployments).

The site copies only the files the scorer imports, the model and the lab logs. Python, numpy and pandas come from the Pyodide CDN
(v314.0.8: Python 3.14, numpy 2.4, pandas 3.0). On the lab logs the page gives the same result as the workflow and shows both.

To score other logs, commit them under `lab_logs/` and push, run the workflow by hand with another folder, or choose them on the page.
Nothing in the workflow or on the page contacts AWS.

## Results on the lab logs

| | |
|---|---|
| Windows scored | 62 (45 normal, 17 with root deletions) |
| Normal windows flagged | 0 of 45 |
| Root deletion windows flagged | 17 of 17, all medium risk |
| Alerts that would be published | 10 (7 held back by the cooldown) |
| Windows where the ML itself alerted | 0 |

## Limits

- **Not deployable by the project's own checks.** The training data is 45 one-minute windows from one identity on one day. The
  project asks for 14+ days, all 7 weekdays and 2,000+ normal windows. False alarms on later data could not be measured.
- **Every alert comes from a rule, not from the ML.** The lab patch's rule "root destructive activity" flags any deletion by root.
  Isolation Forest scores the deletions (0.44-0.46) below its threshold (0.645). Stage 2 ranks them above normal traffic but far
  below its threshold (0.81). Fitting to an account can only raise thresholds, so more normal data will not change this.
- **If the deleter were not root**, only windows with 5 or more deletes would be flagged.
- **Version deletions cannot be recognised in these logs.** No record carries a version ID: the DeleteObjects parent's object
  list is empty and the per-object child records only carry the object ARN.
- **Counting differs between training and the Lambda.** With the lab patch, training drops a DeleteObjects parent when its child
  records are present, but the Lambda path counts it, so the Lambda sees one more delete per batch request.
- **The per-object child records have eventType `AwsServiceEvent`.** A Behaviour Detector fed only "AWS API Call via CloudTrail"
  events would never receive them.

## Data in this repository

The lab logs and the model are public here. They contain the AWS account ID, the Lambda role name, source IP addresses,
temporary access key IDs (no secret keys or session tokens) and the bucket name.
