#!/usr/bin/env bash
# Put the trading bot on AWS. See "AWS" in README.md.
set -euo pipefail
cd "$(dirname "$0")/.."
BOT=algo-trading-bot
REPO=algo-trading-images
export AWS_PAGER=""

die() { echo "Error: $*" >&2; exit 1; }

# Read settings as plain text; nothing in the file is run as code.
setting() { sed -n "s/^$1=//p" infra/deploy.env | tail -1 | tr -d '\r' | sed 's/[[:space:]]*$//'; }

load() {
  command -v aws >/dev/null || die "Install the AWS CLI first: brew install awscli"
  [ -f infra/deploy.env ] || die "Run: cp infra/deploy.env.example infra/deploy.env, then edit it"
  AWS_REGION=$(setting AWS_REGION); ALERT_EMAIL=$(setting ALERT_EMAIL)
  STRATEGY=$(setting STRATEGY); MODE=$(setting MODE); SCHEDULE=$(setting SCHEDULE)
  [ -n "$AWS_REGION" ] || die "Set AWS_REGION in infra/deploy.env"
  export AWS_REGION AWS_DEFAULT_REGION="$AWS_REGION"
  ACCOUNT=$(aws sts get-caller-identity --query Account --output text) || die "Sign in to AWS first"
}

output() {
  aws cloudformation describe-stacks --stack-name "$1" --output text \
    --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue"
}

confirm() {
  local answer
  read -r -p "Type $1 to continue: " answer || true
  [ "$answer" = "$1" ] || die "Stopped. Nothing was changed"
}

deploy() {
  case "$STRATEGY" in rsi|vwap) ;; *) die "STRATEGY must be rsi or vwap";; esac
  case "$MODE" in dry-run|paper|live) ;; *) die "MODE must be dry-run, paper or live";; esac
  case "$SCHEDULE" in ENABLED|DISABLED) ;; *) die "SCHEDULE must be ENABLED or DISABLED";; esac
  case "$ALERT_EMAIL" in *@*) ;; *) die "Set ALERT_EMAIL in infra/deploy.env";; esac
  [ -z "$(git status --porcelain)" ] || die "Commit your changes first, so AWS runs saved code"
  docker info >/dev/null 2>&1 || die "Start Docker first"
  echo "AWS account $ACCOUNT, region $AWS_REGION"
  echo "Strategy: $STRATEGY   Mode: $MODE   Schedule: $SCHEDULE"
  if [ "$MODE" = live ]; then
    echo "WARNING: this trades REAL MONEY."
    confirm live
  else
    confirm yes
  fi

  aws cloudformation deploy --stack-name "$REPO" --template-file infra/ecr.yaml \
    --no-fail-on-empty-changeset
  local uri tag
  uri=$(output "$REPO" RepositoryUri)
  tag=$(git rev-parse --short=12 HEAD)
  if aws ecr describe-images --repository-name algo-trading --image-ids imageTag="$tag" >/dev/null 2>&1; then
    echo "This version's image is already on AWS"
  else
    aws ecr get-login-password | docker login --username AWS --password-stdin "${uri%%/*}"
    docker build --platform linux/arm64 --provenance=false -t "$uri:$tag" .
    docker push "$uri:$tag"
  fi
  aws cloudformation deploy --stack-name "$BOT" --template-file infra/bot.yaml \
    --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset --parameter-overrides \
    "ImageUri=$uri:$tag" "AlertEmail=$ALERT_EMAIL" "Strategy=$STRATEGY" "Mode=$MODE" \
    "Schedule=$SCHEDULE"
  echo "Done. Strategy: $STRATEGY   Mode: $MODE   Schedule: $SCHEDULE"
}

keys() {
  local id
  id=$(output "$BOT" KeysId) || die "Run deploy first"
  [ -n "$id" ] || die "Run deploy first"
  [ -f .env ] || die "Put your Alpaca keys in .env first"
  echo "This copies the Alpaca keys from .env to AWS account $ACCOUNT"
  confirm yes
  # A private temporary file keeps the keys out of the process list.
  KEYFILE=$(mktemp); trap 'rm -f "$KEYFILE"' EXIT
  python3 - "$KEYFILE" <<'PY' || die "ALPACA_API_KEY or ALPACA_SECRET_KEY is blank in .env"
import json, sys
found = {}
for line in open(".env", encoding="utf-8"):
    name, sep, value = line.strip().partition("=")
    if sep and name in ("ALPACA_API_KEY", "ALPACA_SECRET_KEY"):
        found[name] = value.strip().strip("\"'")
if len(found) != 2 or not all(found.values()):
    sys.exit(1)
json.dump(found, open(sys.argv[1], "w"))
PY
  aws secretsmanager put-secret-value --secret-id "$id" --secret-string "file://$KEYFILE" >/dev/null
  echo "Keys saved"
}

run() {
  local task cluster subnets firewall
  cluster=$(output "$BOT" Cluster) || die "Run deploy first"
  task=$(output "$BOT" TaskArn); subnets=$(output "$BOT" Subnets); firewall=$(output "$BOT" Firewall)
  echo "This starts the bot now, using the settings from the last deploy:"
  aws cloudformation describe-stacks --stack-name "$BOT" --output text \
    --query "Stacks[0].Parameters[?ParameterKey=='Mode' || ParameterKey=='Strategy'].[ParameterKey,ParameterValue]"
  confirm yes
  local result
  result=$(aws ecs run-task --cluster "$cluster" --task-definition "$task" --launch-type FARGATE \
    --network-configuration "awsvpcConfiguration={subnets=[$subnets],securityGroups=[$firewall],assignPublicIp=ENABLED}" \
    --query "[tasks[0].taskArn, failures[0].reason]" --output text)
  case "$result" in arn:*) ;; *) die "AWS did not start the bot: $result";; esac
  echo "Started. To watch: infra/deploy.sh logs"
}

logs() { aws logs tail "$(output "$BOT" LogGroup)" --since 1d --follow; }

case "${1:-}" in
  deploy|keys|run|logs) load; "$1";;
  *) echo "Usage: infra/deploy.sh deploy | keys | run | logs"; exit 1;;
esac
