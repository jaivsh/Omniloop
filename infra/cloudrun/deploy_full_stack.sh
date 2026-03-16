#!/usr/bin/env bash
set -euo pipefail

# Deploy OmniLoop "full stack" on GCP:
# - Memorystore Redis (for async scoring queue)
# - Cloud Run backend
# - Cloud Run worker (always-on) consuming Redis Streams
#
# Usage:
#   export PROJECT_ID="omniloop-evaluator"
#   export REGION="asia-south1"
#   bash infra/cloudrun/deploy_full_stack.sh

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
BACKEND_DIR="${REPO_ROOT}/backend"

PROJECT_ID="${PROJECT_ID:-${GOOGLE_CLOUD_PROJECT:-}}"
REGION="${REGION:-${GOOGLE_CLOUD_REGION:-asia-south1}}"

AR_REPO="${AR_REPO:-omniloop}"
BACKEND_SERVICE="${BACKEND_SERVICE:-omniloop-backend}"
WORKER_SERVICE="${WORKER_SERVICE:-omniloop-worker}"

# Cloud Run runtime service account (must have Vertex AI permissions)
RUN_SERVICE_ACCOUNT_NAME="${RUN_SERVICE_ACCOUNT_NAME:-omniloop-run}"
RUN_SERVICE_ACCOUNT_EMAIL="${RUN_SERVICE_ACCOUNT_EMAIL:-${RUN_SERVICE_ACCOUNT_NAME}@${PROJECT_ID}.iam.gserviceaccount.com}"

# VPC network to use for connector + Memorystore + PSA peering.
# Accepts env var NETWORK for backwards-compat.
VPC_NETWORK="${NETWORK:-default}"

CONNECTOR_NAME="${CONNECTOR_NAME:-omniloop-connector}"
# If CONNECTOR_RANGE is unset, we auto-try a few safe /28 ranges that are
# unlikely to conflict with the default VPC subnets.
CONNECTOR_RANGE="${CONNECTOR_RANGE:-}"
CONNECTOR_RANGE_CANDIDATES="${CONNECTOR_RANGE_CANDIDATES:-10.200.0.0/28,10.200.0.16/28,10.200.0.32/28,10.200.0.48/28,10.201.0.0/28,10.202.0.0/28,172.16.240.0/28,172.16.240.16/28,172.20.0.0/28,172.20.0.16/28,172.31.0.0/28,192.168.240.0/28,192.168.240.16/28,192.168.250.0/28,192.168.250.16/28}"
CONNECTOR_MIN_INSTANCES="${CONNECTOR_MIN_INSTANCES:-2}"
CONNECTOR_MAX_INSTANCES="${CONNECTOR_MAX_INSTANCES:-3}"
CONNECTOR_MACHINE_TYPE="${CONNECTOR_MACHINE_TYPE:-e2-micro}"
CONNECTOR_WAIT_S="${CONNECTOR_WAIT_S:-420}"

REDIS_INSTANCE="${REDIS_INSTANCE:-omniloop-redis}"
REDIS_TIER="${REDIS_TIER:-basic}"
REDIS_SIZE_GB="${REDIS_SIZE_GB:-1}"

PSA_RANGE_NAME="${PSA_RANGE_NAME:-omniloop-psa-range}"
PSA_PREFIX_LEN="${PSA_PREFIX_LEN:-16}"
PSA_BASE_IP="${PSA_BASE_IP:-10.10.0.0}"

if [[ -z "${PROJECT_ID}" ]]; then
  echo "Set PROJECT_ID (or GOOGLE_CLOUD_PROJECT) first." >&2
  exit 1
fi

gcloud config set project "${PROJECT_ID}" >/dev/null

gcloud services enable \
  run.googleapis.com \
  artifactregistry.googleapis.com \
  cloudbuild.googleapis.com \
  aiplatform.googleapis.com \
  compute.googleapis.com \
  vpcaccess.googleapis.com \
  redis.googleapis.com \
  servicenetworking.googleapis.com

# Ensure Cloud Run runtime SA exists + can call Vertex AI publisher models.
if ! gcloud iam service-accounts describe "${RUN_SERVICE_ACCOUNT_EMAIL}" >/dev/null 2>&1; then
  gcloud iam service-accounts create "${RUN_SERVICE_ACCOUNT_NAME}" \
    --display-name="OmniLoop Cloud Run runtime"
fi

gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:${RUN_SERVICE_ACCOUNT_EMAIL}" \
  --role="roles/aiplatform.user" >/dev/null

if ! gcloud artifacts repositories describe "${AR_REPO}" --location "${REGION}" >/dev/null 2>&1; then
  gcloud artifacts repositories create "${AR_REPO}" \
    --repository-format=docker \
    --location="${REGION}" \
    --description="OmniLoop images"
fi

connector_state="$(gcloud compute networks vpc-access connectors describe "${CONNECTOR_NAME}" --region "${REGION}" --format='value(state)' 2>/dev/null || true)"
if [[ -n "${connector_state}" ]]; then
  echo "VPC connector ${CONNECTOR_NAME} exists (state=${connector_state})."
  if [[ "${connector_state}" == "FAILED" || "${connector_state}" == "ERROR" ]]; then
    echo "Connector is ${connector_state}. Deleting and recreating..."
    gcloud compute networks vpc-access connectors delete "${CONNECTOR_NAME}" --region "${REGION}" --quiet
    connector_state=""
  fi
fi

if [[ -z "${connector_state}" ]]; then
  echo "Creating VPC connector ${CONNECTOR_NAME}..."
  if [[ -n "${CONNECTOR_RANGE}" ]]; then
    ranges="${CONNECTOR_RANGE}"
  else
    ranges="${CONNECTOR_RANGE_CANDIDATES}"
  fi

  IFS=',' read -r -a range_list <<< "${ranges}"
  created="false"
  for r in "${range_list[@]}"; do
    r="$(echo "${r}" | xargs)"
    if [[ -z "${r}" ]]; then
      continue
    fi
    echo "  trying range: ${r}"
    set +e
    out="$(
      gcloud compute networks vpc-access connectors create "${CONNECTOR_NAME}" \
        --region "${REGION}" \
        --network "${VPC_NETWORK}" \
        --range "${r}" \
        --min-instances "${CONNECTOR_MIN_INSTANCES}" \
        --max-instances "${CONNECTOR_MAX_INSTANCES}" \
        --machine-type "${CONNECTOR_MACHINE_TYPE}" 2>&1
    )"
    rc=$?
    set -e
    if [[ $rc -eq 0 ]]; then
      created="true"
      break
    fi

    # If the range conflicts, the connector may be left behind; delete and retry.
    if [[ "${out}" == *"conflicts with an existing subnetwork"* || "${out}" == *"Invalid IP CIDR range"* ]]; then
      echo "  range conflict; deleting connector and trying next range..."
      gcloud compute networks vpc-access connectors delete "${CONNECTOR_NAME}" --region "${REGION}" --quiet >/dev/null 2>&1 || true
      continue
    fi

    echo "${out}" >&2
    exit $rc
  done

  if [[ "${created}" != "true" ]]; then
    echo "Failed to create VPC connector. All candidate ranges conflicted." >&2
    echo "Tip: set CONNECTOR_RANGE to a free /28 and rerun." >&2
    echo "  gcloud compute networks subnets list --network ${VPC_NETWORK} --format='table(name,region,ipCidrRange)'" >&2
    exit 1
  fi
fi

# Wait until connector is READY so Cloud Run deploy doesn't fail.
echo "Waiting for VPC connector to become READY..."
deadline=$(( $(date +%s) + CONNECTOR_WAIT_S ))
while true; do
  st="$(gcloud compute networks vpc-access connectors describe "${CONNECTOR_NAME}" --region "${REGION}" --format='value(state)' 2>/dev/null || true)"
  if [[ "${st}" == "READY" ]]; then
    echo "VPC connector READY."
    break
  fi
  if [[ "${st}" == "FAILED" || "${st}" == "ERROR" ]]; then
    echo "VPC connector FAILED. Diagnose with:" >&2
    echo "  gcloud compute networks vpc-access connectors describe ${CONNECTOR_NAME} --region ${REGION}" >&2
    echo "  gcloud compute regions describe ${REGION} --format='table(quotas.metric,quotas.usage,quotas.limit)'" >&2
    echo "Common fix: switch REGION to us-central1 and rerun this script." >&2
    exit 1
  fi
  now="$(date +%s)"
  if (( now >= deadline )); then
    echo "Timed out waiting for VPC connector (state=${st})." >&2
    echo "Diagnose with:" >&2
    echo "  gcloud compute networks vpc-access connectors describe ${CONNECTOR_NAME} --region ${REGION}" >&2
    echo "  gcloud compute regions describe ${REGION} --format='table(quotas.metric,quotas.usage,quotas.limit)'" >&2
    echo "Common fix: switch REGION to us-central1 and rerun this script." >&2
    exit 1
  fi
  echo "  state=${st:-unknown} (waiting...)"
  sleep 10
done

if ! gcloud compute addresses describe "${PSA_RANGE_NAME}" --global >/dev/null 2>&1; then
  gcloud compute addresses create "${PSA_RANGE_NAME}" \
    --global \
    --purpose=VPC_PEERING \
    --addresses="${PSA_BASE_IP}" \
    --prefix-length="${PSA_PREFIX_LEN}" \
    --network="${VPC_NETWORK}"
fi

peer="$(
  gcloud services vpc-peerings list \
    --network="${VPC_NETWORK}" \
    --filter="name=servicenetworking-googleapis-com" \
    --format="value(name)" 2>/dev/null || true
)"
if [[ -z "${peer}" ]]; then
  gcloud services vpc-peerings connect \
    --service=servicenetworking.googleapis.com \
    --network="${VPC_NETWORK}" \
    --ranges="${PSA_RANGE_NAME}"
fi

if ! gcloud redis instances describe "${REDIS_INSTANCE}" --region "${REGION}" >/dev/null 2>&1; then
  gcloud redis instances create "${REDIS_INSTANCE}" \
    --region "${REGION}" \
    --tier "${REDIS_TIER}" \
    --size "${REDIS_SIZE_GB}" \
    --redis-version redis_7_0 \
    --network "${VPC_NETWORK}"
fi

REDIS_HOST="$(gcloud redis instances describe "${REDIS_INSTANCE}" --region "${REGION}" --format='value(host)')"
REDIS_PORT="$(gcloud redis instances describe "${REDIS_INSTANCE}" --region "${REGION}" --format='value(port)')"
REDIS_URL="redis://${REDIS_HOST}:${REDIS_PORT}/0"
echo "Redis: ${REDIS_URL}"

ENV_VARS="GOOGLE_GENAI_USE_VERTEXAI=true,GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GOOGLE_CLOUD_LOCATION=us-central1,REDIS_URL=${REDIS_URL}"

# Optional email settings (recommended to configure via env + Secret Manager).
if [[ -n "${OMNILOOP_ADMIN_EMAIL:-}" ]]; then ENV_VARS+=",OMNILOOP_ADMIN_EMAIL=${OMNILOOP_ADMIN_EMAIL}"; fi
if [[ -n "${OMNILOOP_SMTP_HOST:-}" ]]; then ENV_VARS+=",OMNILOOP_SMTP_HOST=${OMNILOOP_SMTP_HOST}"; fi
if [[ -n "${OMNILOOP_SMTP_PORT:-}" ]]; then ENV_VARS+=",OMNILOOP_SMTP_PORT=${OMNILOOP_SMTP_PORT}"; fi
if [[ -n "${OMNILOOP_SMTP_USER:-}" ]]; then ENV_VARS+=",OMNILOOP_SMTP_USER=${OMNILOOP_SMTP_USER}"; fi
if [[ -n "${OMNILOOP_SMTP_FROM:-}" ]]; then ENV_VARS+=",OMNILOOP_SMTP_FROM=${OMNILOOP_SMTP_FROM}"; fi
if [[ -n "${OMNILOOP_ADMIN_TOKEN:-}" ]]; then ENV_VARS+=",OMNILOOP_ADMIN_TOKEN=${OMNILOOP_ADMIN_TOKEN}"; fi

SMTP_SECRET_ARG=()
if [[ -n "${OMNILOOP_SMTP_PASS_SECRET:-}" ]]; then
  SMTP_SECRET_ARG=(--set-secrets "OMNILOOP_SMTP_PASS=${OMNILOOP_SMTP_PASS_SECRET}:latest")
fi

IMAGE_URI="${REGION}-docker.pkg.dev/${PROJECT_ID}/${AR_REPO}/backend:$(date +%Y%m%d-%H%M%S)"
gcloud builds submit "${BACKEND_DIR}" --tag "${IMAGE_URI}"

gcloud run deploy "${BACKEND_SERVICE}" \
  --image "${IMAGE_URI}" \
  --region "${REGION}" \
  --allow-unauthenticated \
  --ingress all \
  --port 8080 \
  --service-account "${RUN_SERVICE_ACCOUNT_EMAIL}" \
  --vpc-connector "${CONNECTOR_NAME}" \
  --vpc-egress private-ranges-only \
  --set-env-vars "${ENV_VARS}" \
  "${SMTP_SECRET_ARG[@]}"

gcloud run deploy "${WORKER_SERVICE}" \
  --image "${IMAGE_URI}" \
  --region "${REGION}" \
  --allow-unauthenticated \
  --ingress all \
  --port 8080 \
  --min-instances 1 \
  --service-account "${RUN_SERVICE_ACCOUNT_EMAIL}" \
  --vpc-connector "${CONNECTOR_NAME}" \
  --vpc-egress private-ranges-only \
  --set-env-vars "${ENV_VARS}" \
  "${SMTP_SECRET_ARG[@]}" \
  --command="python" \
  --args=-m,uvicorn,worker_service:app,--host,0.0.0.0,--port,8080

BACKEND_URL="$(gcloud run services describe "${BACKEND_SERVICE}" --region "${REGION}" --format 'value(status.url)')"
WORKER_URL="$(gcloud run services describe "${WORKER_SERVICE}" --region "${REGION}" --format 'value(status.url)')"

echo "Backend URL: ${BACKEND_URL}"
echo "Backend health: ${BACKEND_URL}/api/healthz"
echo "Worker URL: ${WORKER_URL}"
echo "Worker health: ${WORKER_URL}/api/healthz"

