#!/usr/bin/env bash
# Deploy RackSide to Cloud Run. Run from Cloud Shell inside this folder.
#   PROJECT_ID=<your project> ./deploy.sh
set -euo pipefail
: "${PROJECT_ID:?set PROJECT_ID}"
REGION="${REGION:-asia-south1}"            # Cloud Run + Firestore near Chennai
LIVE_LOCATION="${LIVE_LOCATION:-us-central1}"  # Vertex AI region that serves the Live model
LIVE_MODEL="${LIVE_MODEL:-gemini-live-2.5-flash-native-audio}"
GEMINI_MODEL="${GEMINI_MODEL:-gemini-3.8-flash}"
SIGNING_KEY="${RACKSIDE_SIGNING_KEY:-}"

gcloud config set project "$PROJECT_ID" >/dev/null
# Cloud Shell sometimes drops the active account after a reconnect; pick the signed-in one again.
if ! gcloud config get-value account 2>/dev/null | grep -q @; then
  ACC="$(gcloud auth list --filter=status:ACTIVE --format='value(account)' 2>/dev/null | head -1)"
  [ -n "$ACC" ] && gcloud config set account "$ACC" >/dev/null
fi
gcloud run services list --region "$REGION" --limit 1 >/dev/null 2>&1 || { echo "gcloud is not signed in: run 'gcloud auth login' and retry"; exit 1; }
# Keep the existing token across redeploys so links stay valid; make a new one only on first deploy.
EXISTING_TOKEN="$(gcloud run services describe rackside --region "$REGION" --project "$PROJECT_ID" \
  --format='value(spec.template.spec.containers[0].env)' 2>/dev/null | tr ';' '\n' | sed -n "s/.*'name': 'DEMO_TOKEN', 'value': '\([^']*\)'.*/\1/p" || true)"
DEMO_TOKEN="${DEMO_TOKEN:-${EXISTING_TOKEN:-$(openssl rand -hex 8)}}"
SA="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')-compute@developer.gserviceaccount.com"
for role in roles/aiplatform.user roles/datastore.user roles/run.builder; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" --member="serviceAccount:$SA" --role="$role" --quiet >/dev/null
done

ENV_VARS="STORE=firestore,GOOGLE_CLOUD_PROJECT=$PROJECT_ID,LIVE_LOCATION=$LIVE_LOCATION,GEMINI_LOCATION=$LIVE_LOCATION"
ENV_VARS+=",LIVE_MODEL=$LIVE_MODEL,GEMINI_MODEL=$GEMINI_MODEL,DEMO_TOKEN=$DEMO_TOKEN,SCENARIO=freeze"
[ -n "$SIGNING_KEY" ] && ENV_VARS+=",RACKSIDE_SIGNING_KEY=$SIGNING_KEY"

# One instance: live sessions and approvals share in-process state; CPU always on for audio streaming.
gcloud run deploy rackside --source . --region "$REGION" \
  --allow-unauthenticated --min-instances 1 --max-instances 1 --no-cpu-throttling \
  --session-affinity --timeout 3600 --memory 1Gi --cpu 1 \
  --set-env-vars "$ENV_VARS"

URL="$(gcloud run services describe rackside --region "$REGION" --format='value(status.url)')"
echo
echo "Technician : $URL/?token=$DEMO_TOKEN"
echo "Console    : $URL/console?token=$DEMO_TOKEN"
echo "L2 approver: $URL/approve?token=$DEMO_TOKEN"
