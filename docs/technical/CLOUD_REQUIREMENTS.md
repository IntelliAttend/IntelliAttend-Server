# IntelliAttend: Cloud Infrastructure Requirements

Based on the architecture of the **Titan Backend** and **Presence Service**, the following infrastructure requirements are necessary to ensure 99.9% availability and high-performance attendance processing during peak "Rush Hour" (class transitions).

## 1. Compute Requirements (The "Brain")
The system is divided into bursty API logic and persistent presence tracking.

*   **Processor (CPU)**: 
    *   **Type**: Compute-Optimized (e.g., AWS `c6g`, GCP `c2`, Azure `F-Series`).
    *   **Reasoning**: The **Titan Handshake** uses HMAC-SHA256 cryptography for every attendance mark. High clock speeds reduce the latency of these handshakes.
    *   **vCPUs**: Minimum 2 for staging; 4-8 for production clusters.
*   **Memory (RAM)**: 
    *   **Size**: Minimum 4GB for staging; 8GB-16GB for production.
    *   **Reasoning**: The **Presence Service** maintains active state for all ongoing sessions. More RAM allows the service to handle more concurrent student connections without swapping.

## 2. Networking & Connectivity
This is the most critical area for a "smooth" experience.

*   **WebSocket/gRPC Support**: The Load Balancer must support **Sticky Sessions** and long-lived connections for the Presence service.
*   **Egress Throughput**: High-speed outbound connectivity to **Firebase/Firestore**. 
    *   *Note*: If using GCP, internal VPC peering makes this significantly faster.
*   **CDN/Edge**: Not strictly required for the API, but highly recommended for the **Docs Site** and any static assets.

## 3. Managed Services (Dependencies)
To run "efficiently," we move the heavy lifting to managed providers:

*   **Redis**: 
    *   **Requirement**: Managed Redis (e.g., ElastiCache, MemoryStore).
    *   **Role**: Sub-second caching of session secrets and OTPs.
    *   **Size**: 1GB-2GB is sufficient for millions of records.
*   **Database**: 
    *   **Requirement**: Firestore (Native Mode).
    *   **Role**: Global data synchronization and mobile-client listeners.

## 4. Security & Compliance
*   **Identity Management**: The cloud provider must support **OIDC / Workload Identity**. This allows the server to talk to Firebase *without* needing a `serviceAccountKey.json` file on disk (Standard for Professional Security).
*   **Secret Management**: Managed vault (AWS Secrets Manager, GCP Secret Manager) for storing JWT keys and database credentials.

## 5. Scaling Strategy
*   **Horizontal Scaling**: The architecture is stateless. We require **Horizontal Pod Autoscaling (HPA)** based on CPU usage (target 70%).
*   **Cold Start Optimization**: If using Serverless (Cloud Run/Lambda/Azure Functions), set a **Min Instances = 1** during school hours (e.g., 8 AM - 5 PM) to avoid latency on the first student's scan.

---

### Comparison of Top Tiers
| Requirement | GCP (Recommended) | AWS | Azure |
|-------------|-------------------|-----|-------|
| **Compute** | Cloud Run / GKE | Fargate / EKS | Container Apps / AKS |
| **Auth** | Workload Identity | IAM Roles for K8s | Managed Identity |
| **Database**| Native Firestore | - (Use GCP) | - (Use GCP) |
| **Caching** | Memorystore | ElastiCache | Azure Cache for Redis |

> [!TIP]
> **Staff Pick**: Since you are already using **Firestore**, **GCP (Google Cloud Platform)** is the most professional and cost-effective path. It provides the lowest latency to your data and eliminates the need for managing complex cross-cloud security keys.
