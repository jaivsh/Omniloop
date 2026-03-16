# Cloud Run deployment (automation)

This folder is the “automation proof” for Devpost: a repeatable deployment script for OmniLoop’s backend to Google Cloud Run.

## Prereqs

- `gcloud` installed and authenticated
- Vertex AI API enabled in your project (script enables required APIs)
- A billing-enabled Google Cloud project

## Deploy (one command)

From repo root:

```bash
export PROJECT_ID="omniloop-evaluator"
export REGION="asia-south1"

bash infra/cloudrun/deploy.sh
```

On success, it prints the Cloud Run URL and `/healthz`.

## Devpost proof recording (quick)

Record your screen while running:

```bash
gcloud run services list --region "$REGION"
gcloud run services describe omniloop-backend --region "$REGION" --format 'value(status.url)'
curl -s "$(gcloud run services describe omniloop-backend --region "$REGION" --format 'value(status.url)')/healthz"
gcloud run services logs tail omniloop-backend --region "$REGION"
```

