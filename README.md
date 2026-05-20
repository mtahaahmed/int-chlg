# CSV Processor

A lightweight web application that parses CSV files, displays their contents in the browser, and archives them to Amazon S3 with an automatic Glacier transition.

---

## App Flow

```mermaid
flowchart TD
    A([User]) -->|Select & submit CSV| B[Web UI\nFastAPI + Jinja2]
    B -->|POST /upload| C[CSV Parser\nauto-detects delimiter\n& header row]
    C -->|Render table| B
    B -->|PUT object| D[(Amazon S3\ncsv/ prefix)]
    B -->|INSERT metadata| E[(SQLite\nfiles.db)]
    D -->|Lifecycle rule\nafter 30 days| F[S3 Glacier]
    E -->|SELECT on page load| B
    B -->|File history table| A
```

---

## Kubernetes Deployment Flow

```mermaid
flowchart TD
    AN([Ansible]) -->|renders values.yaml per cluster| HM[Helm]
    HM -->|helm upgrade --install| K8S[Kubernetes Cluster]

    subgraph Pod [Pod — same pod, shared volume]
        IC[Init Container\ncopy-static] -->|emptyDir| SV[(Shared Volume\nstatic files)]
        NG[Nginx :80] -->|reads| SV
        NG -->|proxy_pass localhost:8000| AP[FastAPI App :8000]
    end

    K8S --> Pod
    K8S --> SVC[Service\nClusterIP :80]
    K8S --> HPA[HPA\nmin/max replicas]
    K8S --> SA[ServiceAccount\nIRSA annotation]
    SA -->|AssumeRoleWithWebIdentity| IAM[(AWS IAM Role)]
    IAM --> S3[(Amazon S3)]
    AP --> S3
```

---

## Project Structure

```
.
├── app/
│   ├── main.py              # FastAPI routes
│   ├── s3.py                # S3 client + Glacier lifecycle
│   ├── database.py          # SQLite helpers
│   ├── static/
│   │   └── style.css        # Served by Nginx directly (shared emptyDir volume)
│   └── templates/
│       └── index.html
├── helm/
│   └── csv-processor/
│       ├── Chart.yaml
│       ├── values.yaml      # Default values — see "IRSA" section below
│       └── templates/
│           ├── _helpers.tpl
│           ├── deployment.yaml
│           ├── service.yaml
│           ├── hpa.yaml
│           ├── configmap-nginx.yaml
│           └── serviceaccount.yaml
├── ansible/
│   ├── ansible.cfg
│   ├── requirements.yml
│   ├── inventory/
│   │   ├── clusters.yml       # One host = one cluster
│   │   └── group_vars/all.yml
│   ├── environments/
│   │   ├── prod.yml           # Production overrides
│   │   └── staging.yml        # Staging overrides
│   ├── playbooks/
│   │   └── deploy.yml
│   └── roles/csv-processor/
│       ├── defaults/main.yml
│       ├── tasks/main.yml
│       └── templates/values.yaml.j2
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── .env.example
```

---

## Features

| Feature | Details |
|---|---|
| CSV upload | Any `.csv` file; auto-detects comma/tab delimiter and header row |
| Browser display | Full table rendered after upload |
| S3 archival | File stored under `csv/<timestamp>_<name>` on every upload |
| Glacier transition | Lifecycle rule applied at startup — objects move to Glacier after **30 days** |
| File history | SQLite tracks every processed file (name, row count, S3 key, timestamp) |
| Secure credentials | boto3 credential chain — env vars → `~/.aws/credentials` → IAM role |

---

## Docker Hub

Both **linux/amd64** (Intel/AMD) and **linux/arm64** (Apple Silicon, AWS Graviton) are included in a single multi-arch manifest — Docker pulls the right layer for your chip automatically.

```bash
docker pull your-dockerhub-username/csv-processor:latest
```

To inspect which architectures are in the manifest:

```bash
docker buildx imagetools inspect your-dockerhub-username/csv-processor:latest
```

### Build and push multi-arch manually

Requires Docker + Buildx. If you are using **Colima**, point Docker at its socket first:

```bash
export DOCKER_HOST=unix://${HOME}/.colima/default/docker.sock
```

Create a multi-platform builder (once):

```bash
docker buildx create --use --name multiarch --driver docker-container
```

Build and push:

```bash
docker buildx build \
  --platform linux/amd64,linux/arm64 \
  --provenance=false \
  -t your-dockerhub-username/csv-processor:latest \
  --push .
```

> `--provenance=false` disables OCI attestation blobs that newer buildx versions
> attach by default — Docker Hub rejects them with a `400 Bad Request` in some
> Buildx/Colima configurations.

**ARM64 emulation requires QEMU binfmt handlers** in the Colima VM. If you see
`exec format error` for `linux/arm64`, register the handler first (re-run after Colima restart):

```bash
docker run --privileged --rm tonistiigi/binfmt --install arm64
```

To build amd64 only (no emulation needed):

```bash
docker buildx build \
  --platform linux/amd64 \
  --provenance=false \
  -t your-dockerhub-username/csv-processor:latest \
  --push .
```

---

## Running Locally (Docker)

```bash
cp .env.example .env
# fill in S3_BUCKET_NAME + AWS credentials
docker compose up --build
# → http://localhost:8000
```

---

## Kubernetes — Helm

### Prerequisites

- `kubectl` configured for your cluster
- `helm` >= 3.12

### Install directly

```bash
helm upgrade --install csv-processor helm/csv-processor \
  --namespace csv-processor --create-namespace \
  --set image.repository=your-registry/csv-processor \
  --set image.tag=1.0.0 \
  --set env.S3_BUCKET_NAME=your-bucket \
  --set serviceAccount.iamRoleArn=arn:aws:iam::111122223333:role/csv-processor-s3-role
```

### Render manifests without installing

```bash
helm template csv-processor helm/csv-processor --values helm/csv-processor/values.yaml
```

---

## Kubernetes — IAM Role for Service Account (IRSA)

> **Where to enter the IAM role ARN:**
> Set `serviceAccount.iamRoleArn` in `helm/csv-processor/values.yaml`,
> or pass it as `--set serviceAccount.iamRoleArn=<ARN>` at install time,
> or set `csv_processor_iam_role_arn` in the relevant `ansible/environments/*.yml` file.

The Helm chart annotates the ServiceAccount with the ARN so the EKS pod identity webhook can inject temporary credentials automatically — no static keys needed inside the pod.

### 1. Create the IAM role

```bash
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
CLUSTER_NAME=your-cluster
OIDC=$(aws eks describe-cluster --name $CLUSTER_NAME \
  --query "cluster.identity.oidc.issuer" --output text | sed 's|https://||')

aws iam create-role \
  --role-name csv-processor-s3-role \
  --assume-role-policy-document "{
    \"Version\": \"2012-10-17\",
    \"Statement\": [{
      \"Effect\": \"Allow\",
      \"Principal\": { \"Federated\": \"arn:aws:iam::${ACCOUNT_ID}:oidc-provider/${OIDC}\" },
      \"Action\": \"sts:AssumeRoleWithWebIdentity\",
      \"Condition\": {
        \"StringEquals\": {
          \"${OIDC}:sub\": \"system:serviceaccount:csv-processor:csv-processor\"
        }
      }
    }]
  }"
```

### 2. Attach the S3 policy

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:PutObject", "s3:PutLifecycleConfiguration"],
      "Resource": [
        "arn:aws:s3:::your-bucket-name",
        "arn:aws:s3:::your-bucket-name/*"
      ]
    }
  ]
}
```

```bash
aws iam put-role-policy \
  --role-name csv-processor-s3-role \
  --policy-name csv-processor-s3 \
  --policy-document file://policy.json
```

### 3. Wire up in Helm

```yaml
# helm/csv-processor/values.yaml  ← or ansible/environments/prod.yml
serviceAccount:
  iamRoleArn: "arn:aws:iam::111122223333:role/csv-processor-s3-role"
```

---

## Ansible — Multi-Cluster Deployments

Ansible is the **single source of truth for cluster-specific configuration**. It renders environment-aware Helm values and calls `helm upgrade --install` against each cluster. The app code and Helm chart stay environment-agnostic.

### Install dependencies

```bash
cd ansible
pip install ansible
ansible-galaxy collection install -r requirements.yml
```

### Deploy to all clusters

```bash
ansible-playbook playbooks/deploy.yml
```

### Deploy to a specific group or cluster

```bash
# All production clusters (prod-eu-west-1 AND prod-us-east-1)
ansible-playbook playbooks/deploy.yml --limit production

# Single cluster
ansible-playbook playbooks/deploy.yml --limit prod-eu-west-1

# Dry-run (no changes applied)
ansible-playbook playbooks/deploy.yml --check
```

### Adding a new cluster

1. Add a kubeconfig for the new cluster to `~/.kube/`
2. Add a host entry to `ansible/inventory/clusters.yml`:

```yaml
production:
  hosts:
    prod-ap-southeast-1:
      kubeconfig_path: "~/.kube/prod-ap-southeast-1.yaml"
      k8s_context: "arn:aws:eks:ap-southeast-1:111122223333:cluster/prod-csv-ap"
      environment: prod         # maps to ansible/environments/prod.yml
      helm_namespace: csv-processor
```

3. Run `ansible-playbook playbooks/deploy.yml --limit prod-ap-southeast-1`

No other files need to change. The same `prod.yml` environment values are reused automatically.

### How config flows

```
ansible/environments/prod.yml       ← canonical config source
        │
        ▼
roles/csv-processor/templates/values.yaml.j2   ← Jinja2 renders per-cluster values
        │
        ▼
/tmp/csv-processor-values-<cluster>.yaml        ← temp file, deleted after deploy
        │
        ▼
helm upgrade --install csv-processor            ← applies to the cluster
```

---

## Pod Architecture (Nginx + App in same pod)

```
┌─────────────────────────────────────────────────────┐
│  Pod                                                │
│                                                     │
│  ┌─────────────────┐                                │
│  │  Init Container │  cp app/static/ → emptyDir     │
│  └────────┬────────┘                                │
│           │ emptyDir (static-files)                 │
│    ┌──────┴───────┐      ┌─────────────────────┐    │
│    │  Nginx :80   │─────▶│  FastAPI App :8000  │    │
│    │              │      │                     │    │
│    │ /static/*    │      │  /upload  POST      │    │
│    │ served from  │      │  /        GET       │    │
│    │ emptyDir     │      │                     │    │
│    └──────────────┘      └─────────────────────┘    │
│                                                     │
│  Volumes:                                           │
│    static-files  emptyDir  (Nginx ← init container) │
│    db-data       emptyDir  (SQLite — see note)      │
│    nginx-config  ConfigMap (nginx default.conf)     │
└─────────────────────────────────────────────────────┘
```

> **Note on SQLite persistence:** `db-data` is an `emptyDir` — the file history resets on pod restart and is not shared across replicas. For production, replace SQLite with an external database (e.g. RDS PostgreSQL) and remove the `db-data` volume.

---

## Auto Scaling (HPA)

The HPA watches CPU and memory on the Deployment and scales between `minReplicas` and `maxReplicas`:

| Parameter | Default | Override via |
|---|---|---|
| `minReplicas` | `2` | `values.yaml` / Ansible env file |
| `maxReplicas` | `10` | `values.yaml` / Ansible env file |
| CPU target | `70%` | `hpa.cpuUtilization` |
| Memory target | `80%` | `hpa.memoryUtilization` |

Requires [metrics-server](https://github.com/kubernetes-sigs/metrics-server) installed in the cluster.

---

## Environment Variables

| Variable | Required | Description |
|---|---|---|
| `S3_BUCKET_NAME` | Yes | Target S3 bucket |
| `AWS_ACCESS_KEY_ID` | No* | AWS access key |
| `AWS_SECRET_ACCESS_KEY` | No* | AWS secret key |
| `AWS_DEFAULT_REGION` | No | AWS region (default: `us-east-1`) |
| `DB_PATH` | No | SQLite path (default: `data/files.db`) |

*Not required when using IAM roles or a shared credentials file.
