#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
FRONTEND_DIR="${REPO_ROOT}/frontend"

PROJECT_ID="${PROJECT_ID:-${GOOGLE_CLOUD_PROJECT:-}}"
# Region where the frontend Cloud Run service will be deployed.
FRONTEND_REGION="${FRONTEND_REGION:-${REGION:-${GOOGLE_CLOUD_REGION:-asia-south1}}}"
# Region where the backend Cloud Run service lives (used to resolve BACKEND_URL).
BACKEND_REGION="${BACKEND_REGION:-${FRONTEND_REGION}}"
SERVICE_NAME="${SERVICE_NAME:-omniloop-web}"
AR_REPO="${AR_REPO:-omniloop}"
IMAGE_NAME="${IMAGE_NAME:-frontend}"
BACKEND_SERVICE="${BACKEND_SERVICE:-omniloop-backend}"

if [[ -z "${PROJECT_ID}" ]]; then
  echo "Set PROJECT_ID (or GOOGLE_CLOUD_PROJECT) first." >&2
  exit 1
fi

if [[ ! -d "${FRONTEND_DIR}" ]]; then
  echo "Could not find frontend directory at: ${FRONTEND_DIR}" >&2
  exit 1
fi

gcloud config set project "${PROJECT_ID}" >/dev/null

gcloud services enable \
  run.googleapis.com \
  artifactregistry.googleapis.com \
  cloudbuild.googleapis.com

if ! gcloud artifacts repositories describe "${AR_REPO}" --location "${FRONTEND_REGION}" >/dev/null 2>&1; then
  gcloud artifacts repositories create "${AR_REPO}" \
    --repository-format=docker \
    --location="${FRONTEND_REGION}" \
    --description="OmniLoop images"
fi

BACKEND_URL="$(gcloud run services describe "${BACKEND_SERVICE}" --region "${BACKEND_REGION}" --format 'value(status.url)')"
if [[ -z "${BACKEND_URL}" ]]; then
  echo "Could not resolve backend URL. Is ${BACKEND_SERVICE} deployed in ${BACKEND_REGION}?" >&2
  exit 1
fi

WS_URL="${BACKEND_URL/https:/wss:}/ws"

IMAGE_URI="${FRONTEND_REGION}-docker.pkg.dev/${PROJECT_ID}/${AR_REPO}/${IMAGE_NAME}:$(date +%Y%m%d-%H%M%S)"

gcloud builds submit "${FRONTEND_DIR}" \
  --config "${SCRIPT_DIR}/cloudbuild_frontend.yaml" \
  --substitutions "_IMAGE_URI=${IMAGE_URI},_API_BASE=${BACKEND_URL},_WS_URL=${WS_URL}"

gcloud run deploy "${SERVICE_NAME}" \
  --image "${IMAGE_URI}" \
  --region "${FRONTEND_REGION}" \
  --allow-unauthenticated \
  --ingress all \
  --port 8080

URL="$(gcloud run services describe "${SERVICE_NAME}" --region "${FRONTEND_REGION}" --format 'value(status.url)')"
echo "Frontend URL: ${URL}"
echo "Backend URL: ${BACKEND_URL}"

