# IntelliAttend CI/CD Guide

This document explains the automated pipeline (CI/CD) set up for the IntelliAttend Backend.

## 🚀 How it Works
The pipeline is powered by **GitHub Actions** and is split into two stages:

1.  **Continuous Integration (CI)**: Runs on every `push` or `Pull Request` to `main`.
    *   **Linting**: Uses **Ruff** to check for code style, unused imports, and common bugs.
    *   **Testing**: Runs **Pytest** to ensure no features are broken.
2.  **Continuous Deployment (CD)**: Runs only on `push` to `main` *after* tests pass.
    *   Builds a **Docker image**.
    *   Pushes it to **Google Container Registry (GCR)**.
    *   Deploys it to **Google Cloud Run**.

---

## 🛠️ Setup Instructions (One-time)

To make the deployment work, you must add the following **Secrets** to your GitHub Repository (`Settings > Secrets and variables > Actions > New repository secret`).

### 1. GitHub Secrets Checklist
| Secret Name | Description |
| :--- | :--- |
| `GCP_PROJECT_ID` | Your Google Cloud Project ID (e.g., `intelliattend-a2564`). |
| `GCP_SA_EMAIL` | Service Account email (e.g., `github-actions@...iam.gserviceaccount.com`). |
| `GCP_WIF_PROVIDER` | Workload Identity Provider ID (Required for secure, keyless auth). |
| `JWT_SECRET` | The secret key used for generating student/faculty login tokens. |

---

## 🔐 Secure Authentication (GCP Workload Identity)
We use **Workload Identity Federation** instead of static JSON keys for better security. Follow these steps in your Google Cloud Console:

### Step A: Create Service Account
```bash
gcloud iam service-accounts create "github-actions-sa" --display-name "GitHub Actions Service Account"
```

### Step B: Assign Permissions
Give the service account access to Cloud Run and Registry:
```bash
# Allow building and pushing images
gcloud projects add-iam-policy-binding YOUR_PROJECT_ID --member="serviceAccount:github-actions-sa@YOUR_PROJECT_ID.iam.gserviceaccount.com" --role="roles/storage.admin"
gcloud projects add-iam-policy-binding YOUR_PROJECT_ID --member="serviceAccount:github-actions-sa@YOUR_PROJECT_ID.iam.gserviceaccount.com" --role="roles/artifactregistry.admin"

# Allow deploying to Cloud Run
gcloud projects add-iam-policy-binding YOUR_PROJECT_ID --member="serviceAccount:github-actions-sa@YOUR_PROJECT_ID.iam.gserviceaccount.com" --role="roles/run.admin"
gcloud projects add-iam-policy-binding YOUR_PROJECT_ID --member="serviceAccount:github-actions-sa@YOUR_PROJECT_ID.iam.gserviceaccount.com" --role="roles/iam.serviceAccountUser"
```

### Step C: Configure Workload Identity
This links your GitHub repository to the Google Cloud Service Account.
1. Go to **IAM & Admin > Workload Identity Federation**.
2. Create a new pool named `github-pool`.
3. Add a provider named `github-provider`.
4. Issuer: `https://token.actions.githubusercontent.com`.
5. Attribute mapping: `google.subject=assertion.sub`, `attribute.repository=assertion.repository`.

---

## 📈 Monitoring
*   **Pipeline Status**: Go to the **Actions** tab in your GitHub repository.
*   **Logs**: If a build fails, click on the specific run to see the error (e.g., a failed test or a linting error).
*   **Live App**: Once "Deploy to Cloud Run" is green, your backend is updated!

## 🚦 Staged Rollout (Blue-Green Deployments)

The pipeline implements a staged rollout (blue-green pattern) to catch issues before they reach production traffic:

1. **Tag current revision**: The live revision is tagged `stable` for quick rollback reference.
2. **Deploy with `--no-traffic`**: The new revision is deployed but receives 0% of live traffic.
3. **Health check verification**: The pipeline hits the new revision's `/api/v1/health` endpoint (via the `canary` tag URL) and waits for a `200` response. If the health check fails after 60 seconds, the pipeline aborts — no traffic is migrated.
4. **Traffic migration**: After a successful health check, 100% of traffic is shifted to the latest revision.

## 🔙 Rollback

If a deployment causes issues:

- **Quick rollback**: `gcloud run services update-traffic titan-service --region asia-south1 --to-revisions=titan-service-stable=100`
- This restores the previously tagged `stable` revision instantly — no rebuild, no waiting.
- See `docs/INCIDENT_RUNBOOKS.md` for detailed rollback procedures.

## 💡 Benefits
*   **Zero-Downtime**: Cloud Run handles the switch between the old and new versions automatically.
*   **Staged Rollout**: New revisions are verified on a `canary` tag before receiving traffic.
*   **Fast Rollback**: The previous revision is tagged `stable` for instant traffic revert.
*   **Confidence**: No code goes live unless it passes all tests.
*   **Speed**: Deployments happen in roughly 2-3 minutes.
