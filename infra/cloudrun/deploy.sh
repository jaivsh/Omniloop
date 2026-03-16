#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
BACKEND_DIR="${REPO_ROOT}/backend"

PROJECT_ID="${PROJECT_ID:-${GOOGLE_CLOUD_PROJECT:-}}"
REGION="${REGION:-${GOOGLE_CLOUD_REGION:-asia-south1}}"
SERVICE_NAME="${SERVICE_NAME:-omniloop-backend}"
AR_REPO="${AR_REPO:-omniloop}"
IMAGE_NAME="${IMAGE_NAME:-backend}"

if [[ -z "${PROJECT_ID}" ]]; then
  echo "Set PROJECT_ID (or GOOGLE_CLOUD_PROJECT) first." >&2
  exit 1
fi

if [[ ! -d "${BACKEND_DIR}" ]]; then
  echo "Could not find backend directory at: ${BACKEND_DIR}" >&2
  exit 1
fi

gcloud config set project "${PROJECT_ID}" >/dev/null

gcloud services enable \
  run.googleapis.com \
  artifactregistry.googleapis.com \
  cloudbuild.googleapis.com \
  aiplatform.googleapis.com

if ! gcloud artifacts repositories describe "${AR_REPO}" --location "${REGION}" >/dev/null 2>&1; then
  gcloud artifacts repositories create "${AR_REPO}" \
    --repository-format=docker \
    --location="${REGION}" \
    --description="OmniLoop images"
fi

IMAGE_URI="${REGION}-docker.pkg.dev/${PROJECT_ID}/${AR_REPO}/${IMAGE_NAME}:$(date +%Y%m%d-%H%M%S)"

gcloud builds submit "${BACKEND_DIR}" --tag "${IMAGE_URI}"

gcloud run deploy "${SERVICE_NAME}" \
  --image "${IMAGE_URI}" \
  --region "${REGION}" \
  --allow-unauthenticated \
  --ingress all \
  --port 8080 \
  --set-env-vars "GOOGLE_GENAI_USE_VERTEXAI=true,GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GOOGLE_CLOUD_LOCATION=us-central1"

URL="$(gcloud run services describe "${SERVICE_NAME}" --region "${REGION}" --format 'value(status.url)')"
echo "Service URL: ${URL}"
echo "Health check: ${URL}/api/healthz"

