#!/usr/bin/env bash
set -euo pipefail

echo "Deprecated: use infra/cloudrun/deploy_full_stack.sh instead." >&2
exec bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/deploy_full_stack.sh"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
BACKEND_DIR="${REPO_ROOT}/backend"

PROJECT_ID="${PROJECT_ID:-${GOOGLE_CLOUD_PROJECT:-}}"
REGION="${REGION:-${GOOGLE_CLOUD_REGION:-asia-south1}}"

AR_REPO="${AR_REPO:-omniloop}"
BACKEND_SERVICE="${BACKEND_SERVICE:-omniloop-backend}"
WORKER_SERVICE="${WORKER_SERVICE:-omniloop-worker}"

CONNECTOR_NAME="${CONNECTOR_NAME:-omniloop-connector}"
CONNECTOR_RANGE="${CONNECTOR_RANGE:-10.8.0.0/28}"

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

# Artifact Registry repo
if ! gcloud artifacts repositories describe "${AR_REPO}" --location "${REGION}" >/dev/null 2>&1; then
  gcloud artifacts repositories create "${AR_REPO}" \
    --repository-format=docker \
    --location="${REGION}" \
    --description="OmniLoop images"
fi

# Serverless VPC connector (for Cloud Run -> Memorystore)
if ! gcloud compute networks vpc-access connectors describe "${CONNECTOR_NAME}" --region "${REGION}" >/dev/null 2>&1; then
  gcloud compute networks vpc-access connectors create "${CONNECTOR_NAME}" \
    --region "${REGION}" \
    --network default \
    --range "${CONNECTOR_RANGE}"
fi

# Private Service Access range (required by Memorystore)
if ! gcloud compute addresses describe "${PSA_RANGE_NAME}" --global >/dev/null 2>&1; then
  gcloud compute addresses create "${PSA_RANGE_NAME}" \
    --global \
    --purpose=VPC_PEERING \
    --addresses="${PSA_BASE_IP}" \
    --prefix-length="${PSA_PREFIX_LEN}" \
    --network=default
fi

# Connect service networking if not already connected
if ! gcloud services vpc-peerings list --network=default --format="value(name)" | grep -q "servicenetworking-googleapis-com"; then
  gcloud services vpc-peerings connect \
    --service=servicenetworking.googleapis.com \
    --network=default \
    --ranges="${PSA_RANGE_NAME}"
fi

# Memorystore Redis
if ! gcloud redis instances describe "${REDIS_INSTANCE}" --region "${REGION}" >/dev/null 2>&1; then
  gcloud redis instances create "${REDIS_INSTANCE}" \
    --region "${REGION}" \
    --tier "${REDIS_TIER}" \
    --size "${REDIS_SIZE_GB}" \
    --redis-version redis_7_0 \
    --network default
fi

REDIS_HOST="$(gcloud redis instances describe "${REDIS_INSTANCE}" --region "${REGION}" --format='value(host)')"
REDIS_PORT="$(gcloud redis instances describe "${REDIS_INSTANCE}" --region "${REGION}" --format='value(port)')"
REDIS_URL="redis://${REDIS_HOST}:${REDIS_PORT}/0"

echo "Redis: ${REDIS_URL}"

# Build backend image once (used by backend + worker)
IMAGE_URI="${REGION}-docker.pkg.dev/${PROJECT_ID}/${AR_REPO}/backend:$(date +%Y%m%d-%H%M%S)"
gcloud builds submit "${BACKEND_DIR}" --tag "${IMAGE_URI}"

# Deploy backend (with VPC connector so it can reach Redis)
gcloud run deploy "${BACKEND_SERVICE}" \
  --image "${IMAGE_URI}" \
  --region "${REGION}" \
  --allow-unauthenticated \
  --ingress all \
  --port 8080 \
  --vpc-connector "${CONNECTOR_NAME}" \
  --vpc-egress private-ranges-only \
  --set-env-vars "GOOGLE_GENAI_USE_VERTEXAI=true,GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GOOGLE_CLOUD_LOCATION=us-central1,REDIS_URL=${REDIS_URL}"

# Deploy worker as a Cloud Run service that also exposes health endpoints.
gcloud run deploy "${WORKER_SERVICE}" \
  --image "${IMAGE_URI}" \
  --region "${REGION}" \
  --allow-unauthenticated \
  --ingress all \
  --port 8080 \
  --min-instances 1 \
  --vpc-connector "${CONNECTOR_NAME}" \
  --vpc-egress private-ranges-only \
  --set-env-vars "GOOGLE_GENAI_USE_VERTEXAI=true,GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GOOGLE_CLOUD_LOCATION=us-central1,REDIS_URL=${REDIS_URL}" \
  --command "python" \
  --args "-m,uvicorn,worker_service:app,--host,0.0.0.0,--port,8080"

BACKEND_URL="$(gcloud run services describe "${BACKEND_SERVICE}" --region "${REGION}" --format 'value(status.url)')"
WORKER_URL="$(gcloud run services describe "${WORKER_SERVICE}" --region "${REGION}" --format 'value(status.url)')"

echo "Backend URL: ${BACKEND_URL}"
echo "Backend health: ${BACKEND_URL}/api/healthz"
echo "Worker URL: ${WORKER_URL}"
echo "Worker health: ${WORKER_URL}/api/healthz"

