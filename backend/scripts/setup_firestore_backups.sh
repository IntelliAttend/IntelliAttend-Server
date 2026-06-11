#!/bin/bash
# Firestore Automated Backup Setup (Gap 7.2)
# This script creates a Cloud Scheduler job to export Firestore to GCS daily.

PROJECT_ID=$(gcloud config get-value project)
BUCKET_NAME="gs://${PROJECT_ID}-firestore-backups"
REGION="us-central1"

echo "🚀 Setting up Firestore backups for project: $PROJECT_ID"

# 1. Create a GCS bucket for backups if it doesn't exist
gsutil mb -l $REGION $BUCKET_NAME || echo "Bucket already exists"

# 2. Grant Firestore service account access to the bucket
# Usually: service-[PROJECT_NUMBER]@gcp-sa-firestore.iam.gserviceaccount.com
PROJECT_NUMBER=$(gcloud projects describe $PROJECT_ID --format="value(projectNumber)")
FIRESTORE_SA="service-${PROJECT_NUMBER}@gcp-sa-firestore.iam.gserviceaccount.com"

echo "🔐 Granting Storage Admin role to: $FIRESTORE_SA"
gsutil iam ch "serviceAccount:${FIRESTORE_SA}:roles/storage.objectAdmin" $BUCKET_NAME

# 3. Create a Cloud Scheduler job
echo "🕒 Creating Cloud Scheduler job 'daily-firestore-export'..."
gcloud scheduler jobs create http daily-firestore-export \
    --schedule="0 2 * * *" \
    --uri="https://firestore.googleapis.com/v1/projects/${PROJECT_ID}/databases/(default):exportDocuments" \
    --http-method=POST \
    --oauth-service-account-email="${FIRESTORE_SA}" \
    --message-body="{\"outputUriPrefix\": \"${BUCKET_NAME}\"}" \
    --location=$REGION

echo "✅ Backup automation setup complete."
echo "Restore Drill: To test restoration, use 'gcloud firestore import ${BUCKET_NAME}/[BACKUP_PATH]'"
