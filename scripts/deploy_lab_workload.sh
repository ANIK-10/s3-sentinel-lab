#!/usr/bin/env bash
# Deploy the lab workload: infra/lab-workload.yaml with the code in lab_workload/. Needs the AWS CLI, signed in to the lab account.
#
#   scripts/deploy_lab_workload.sh <lab-bucket> [region]        # region defaults to $AWS_REGION, then ap-south-1
#   scripts/deploy_lab_workload.sh <lab-bucket> [region] --pause  # stop the workload; the trail keeps recording the bucket
#
# Run it again after changing lab_workload/: it updates the stack and the code. Delete the stack s3-sentinel-lab-workload to
# remove everything except the log bucket. Do not run attack tests on the lab bucket while it collects: whatever the trail
# records is learned as NORMAL.
set -euo pipefail
BUCKET=${1:?usage: scripts/deploy_lab_workload.sh <lab-bucket> [region] [--pause]}
REGION=${2:-${AWS_REGION:-ap-south-1}}
STATE=ENABLED; [ "${3:-}" = "--pause" ] && STATE=DISABLED
STACK=s3-sentinel-lab-workload
ROLES="orders-app reports nightly-cleanup"
cd "$(dirname "$0")/.."
aws() { command aws --region "$REGION" "$@"; }
win() { command -v cygpath >/dev/null && cygpath -w "$1" || echo "$1"; }     # Git Bash on Windows: aws.exe wants C:\ paths
PY=$(command -v python3 || command -v python)

echo "account $(aws sts get-caller-identity --query Account --output text), region $REGION, lab bucket $BUCKET"
aws s3api head-bucket --bucket "$BUCKET"
[ "$(aws s3api get-bucket-versioning --bucket "$BUCKET" --query Status --output text)" = Enabled ] ||
  echo "note: versioning is off on $BUCKET, so the nightly cleanup will find no old versions to remove"

# The account can have only one GitHub identity provider. Keep this stack's own choice; otherwise create one only if none exists.
OIDC=$(aws cloudformation describe-stacks --stack-name "$STACK" --query \
  "Stacks[0].Parameters[?ParameterKey=='CreateGitHubOidcProvider'].ParameterValue" --output text 2>/dev/null || true)
if [ -z "$OIDC" ] || [ "$OIDC" = None ]; then
  if aws iam list-open-id-connect-providers --query 'OpenIDConnectProviderList[].Arn' --output text | tr '\t' '\n' |
     grep -q '/token.actions.githubusercontent.com$'; then OIDC=false; else OIDC=true; fi
fi

deploy() {
  aws cloudformation deploy --stack-name "$STACK" --template-file "$(win infra/lab-workload.yaml)" --capabilities CAPABILITY_NAMED_IAM \
    --no-fail-on-empty-changeset --parameter-overrides "LabBucket=$BUCKET" "CreateGitHubOidcProvider=$OIDC" "WorkloadState=$1"
}
echo "1/4 stack (workload paused while the code goes up)"
deploy DISABLED

echo "2/4 code"
ZIP=$(mktemp -d)/lab_workload.zip
"$PY" - "$(win "$ZIP")" <<'EOF'
import sys, zipfile
with zipfile.ZipFile(sys.argv[1], "w", zipfile.ZIP_DEFLATED) as z:
    for f in ("__init__.py", "workload.py", "handler.py"):
        z.write(f"lab_workload/{f}", f"lab_workload/{f}")
EOF
for r in $ROLES; do
  aws lambda update-function-code --function-name "s3-sentinel-lab-$r" --zip-file "fileb://$(win "$ZIP")" --query LastModified --output text
  aws lambda wait function-updated --function-name "s3-sentinel-lab-$r"
done

echo "3/4 one test call per role (most minutes a role has nothing to do: worked=false is fine, refused should be empty)"
OUT=$(mktemp -d)
for r in $ROLES; do
  aws lambda invoke --function-name "s3-sentinel-lab-$r" --cli-read-timeout 90 "$(win "$OUT/$r.json")" --query FunctionError --output text
  cat "$OUT/$r.json"; echo
done

echo "4/4 schedules: $STATE"
deploy "$STATE"
aws cloudformation describe-stacks --stack-name "$STACK" --query 'Stacks[0].Outputs[].[OutputKey,OutputValue]' --output text
echo "Set these as GitHub repository variables: LAB_LOG_BUCKET, LAB_LOG_ROLE_ARN, LAB_REGION (Settings > Secrets and variables > Actions > Variables)."
