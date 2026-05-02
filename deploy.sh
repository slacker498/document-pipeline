#!/bin/bash
set -e

# Default configurations. Change these as needed.
PROJECT_ID=$(gcloud config get-value project)
REGION="us-central1"
SERVICE_NAME="document-processor"
BUCKET_NAME="doc-pipeline-upload-${PROJECT_ID}"
BQ_DATASET="document_pipeline"
BQ_TABLE="document_metadata"
PUBSUB_TOPIC="doc-uploads"
PUBSUB_SUBSCRIPTION="doc-processor-sub"

echo "========================================"
echo " Deploying Document Processing Pipeline "
echo "========================================"
echo "Project ID: ${PROJECT_ID}"
echo "Region: ${REGION}"
echo "Bucket: ${BUCKET_NAME}"
echo "----------------------------------------"

if [ -z "$PROJECT_ID" ]; then
    echo "Error: No Google Cloud project configured. Run 'gcloud config set project YOUR_PROJECT_ID'"
    exit 1
fi

# Enable required APIs
echo "Enabling necessary GCP APIs..."
gcloud services enable \
    run.googleapis.com \
    storage.googleapis.com \
    pubsub.googleapis.com \
    bigquery.googleapis.com \
    cloudbuild.googleapis.com

# Create Cloud Storage Bucket
echo "Checking/Creating Cloud Storage Bucket: gs://${BUCKET_NAME}..."
if ! gsutil ls "gs://${BUCKET_NAME}" >/dev/null 2>&1; then
    gsutil mb -l "${REGION}" "gs://${BUCKET_NAME}"
else
    echo "Bucket already exists."
fi

# Create BigQuery Dataset and Table
echo "Creating BigQuery Dataset: ${BQ_DATASET}..."
bq mk --dataset --location="${REGION}" "${PROJECT_ID}:${BQ_DATASET}" || true

echo "Creating BigQuery Table: ${BQ_TABLE}..."
cat << EOF > bq_schema.json
[
    {"name": "filename", "type": "STRING", "mode": "REQUIRED"},
    {"name": "date", "type": "TIMESTAMP", "mode": "REQUIRED"},
    {"name": "tags", "type": "STRING", "mode": "NULLABLE"},
    {"name": "word_count", "type": "INTEGER", "mode": "NULLABLE"}
]
EOF

bq mk --table "${PROJECT_ID}:${BQ_DATASET}.${BQ_TABLE}" bq_schema.json || true
rm bq_schema.json

# Create Pub/Sub Topic
echo "Creating Pub/Sub Topic: ${PUBSUB_TOPIC}..."
gcloud pubsub topics create "${PUBSUB_TOPIC}" || true

# Grant Cloud Storage permission to publish to Pub/Sub
echo "Granting GCS permission to publish to Pub/Sub..."
GCS_SERVICE_ACCOUNT=$(gsutil kms serviceaccount -p "${PROJECT_ID}")
gcloud pubsub topics add-iam-policy-binding "${PUBSUB_TOPIC}" \
    --member="serviceAccount:${GCS_SERVICE_ACCOUNT}" \
    --role="roles/pubsub.publisher"

# Configure Cloud Storage notifications
echo "Configuring GCS notifications to Pub/Sub..."
if ! gsutil notification list "gs://${BUCKET_NAME}" | grep -q "Topic: projects/${PROJECT_ID}/topics/${PUBSUB_TOPIC}"; then
    gsutil notification create -t "${PUBSUB_TOPIC}" -f json -e OBJECT_FINALIZE "gs://${BUCKET_NAME}"
else
    echo "Notification already exists."
fi

# Deploy Cloud Run Service
echo "Deploying Cloud Run Service: ${SERVICE_NAME}..."
cd processor
gcloud run deploy "${SERVICE_NAME}" \
    --source . \
    --region="${REGION}" \
    --no-allow-unauthenticated \
    --set-env-vars="GOOGLE_CLOUD_PROJECT=${PROJECT_ID},BQ_DATASET=${BQ_DATASET},BQ_TABLE=${BQ_TABLE}" \
    --quiet
cd ..

# Get Cloud Run Service URL
SERVICE_URL=$(gcloud run services describe "${SERVICE_NAME}" --region="${REGION}" --format="value(status.url)")
echo "Service deployed at: ${SERVICE_URL}"

# Create Pub/Sub Service Account for push subscription
PUBSUB_INVOKER_SA="pubsub-invoker@${PROJECT_ID}.iam.gserviceaccount.com"
if ! gcloud iam service-accounts describe "${PUBSUB_INVOKER_SA}" >/dev/null 2>&1; then
    echo "Creating service account for Pub/Sub invocation..."
    gcloud iam service-accounts create pubsub-invoker \
        --display-name="Pub/Sub Invoker Service Account"
fi

echo "Granting Pub/Sub Invoker SA permission to invoke Cloud Run..."
gcloud run services add-iam-policy-binding "${SERVICE_NAME}" \
    --region="${REGION}" \
    --member="serviceAccount:${PUBSUB_INVOKER_SA}" \
    --role="roles/run.invoker"

# Create Pub/Sub Push Subscription
echo "Creating Pub/Sub Push Subscription: ${PUBSUB_SUBSCRIPTION}..."
gcloud pubsub subscriptions create "${PUBSUB_SUBSCRIPTION}" \
    --topic="${PUBSUB_TOPIC}" \
    --push-endpoint="${SERVICE_URL}/" \
    --push-auth-service-account="${PUBSUB_INVOKER_SA}" || true

echo "========================================"
echo " Deployment Complete! "
echo "========================================"
echo "To test the pipeline, upload a file to your bucket:"
echo "  gsutil cp sample.txt gs://${BUCKET_NAME}/"
echo ""
echo "Then check BigQuery for the extracted metadata:"
echo "  bq query --nouse_legacy_sql 'SELECT * FROM \`${PROJECT_ID}.${BQ_DATASET}.${BQ_TABLE}\` LIMIT 10'"
