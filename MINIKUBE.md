# Local Development with Minikube

Run the full stack — FastAPI app, Nginx, Helm, HPA — on your local machine.

---

## Prerequisites

| Tool | Check | Install |
|---|---|---|
| minikube | `minikube version` | Already installed |
| kubectl | `kubectl version --client` | `brew install kubectl` |
| helm | `helm version` | `brew install helm` |
| docker | `docker info` | Docker Desktop |

---

## Quick Start (TL;DR)

```bash
# Apple Silicon Mac
minikube start --driver qemu --cpus 2 --memory 4096

# Intel Mac / Linux with Colima
export DOCKER_HOST=unix://${HOME}/.colima/default/docker.sock
minikube start --driver docker --cpus 2 --memory 4096

minikube addons enable metrics-server
eval $(minikube docker-env)
docker build -t csv-processor:local .
kubectl create namespace csv-processor
kubectl create secret generic aws-credentials -n csv-processor \
  --from-literal=AWS_ACCESS_KEY_ID=<your-key> \
  --from-literal=AWS_SECRET_ACCESS_KEY=<your-secret>
helm upgrade --install csv-processor helm/csv-processor \
  -n csv-processor \
  -f helm/csv-processor/values.local.yaml \
  --set env.S3_BUCKET_NAME=<your-bucket>
minikube service csv-processor -n csv-processor
```

---

## Step-by-Step

### 1. Start Minikube

#### Apple Silicon Mac (recommended — QEMU driver)

The `qemu` driver runs minikube directly via QEMU without going through Docker or
Colima, so there is no arm64/amd64 architecture mismatch. QEMU must be installed
(`brew install qemu` if missing).

```bash
minikube start --driver qemu --cpus 2 --memory 4096
```

#### Linux / Intel Mac (Docker driver with Colima)

Set `DOCKER_HOST` first — Colima uses its own socket, not `/var/run/docker.sock`:

```bash
export DOCKER_HOST=unix://${HOME}/.colima/default/docker.sock
minikube start --driver docker --cpus 2 --memory 4096
```

Add the export to `~/.zshrc` to persist it across terminals.

Enable the **metrics-server** addon — required for HPA to read CPU/memory:

```bash
minikube addons enable metrics-server
```

Verify it's running before deploying:

```bash
kubectl top nodes   # should return CPU/memory values, not an error
```

---

### 2. Get the image into Minikube

Pick **one** of the two options below.

#### Option A — pull from Docker Hub (easiest)

The published image is multi-arch (`linux/amd64` + `linux/arm64`), so Docker
picks the right layer for your chip automatically.

```bash
# Pull into Minikube's image store directly
minikube image pull your-dockerhub-username/csv-processor:latest
```

Then in `values.local.yaml` change:

```yaml
image:
  repository: your-dockerhub-username/csv-processor
  tag: latest
  pullPolicy: IfNotPresent   # pull once, reuse
```

#### Option B — build locally and load into Minikube

Point your Docker CLI at Minikube's daemon so the image lands where Kubernetes
can find it — no registry required.

```bash
eval $(minikube docker-env)          # redirect docker to minikube's daemon
docker build -t csv-processor:local .
```

`values.local.yaml` already has `pullPolicy: Never` and `tag: local` for this path.

> Every new terminal needs `eval $(minikube docker-env)` again.
> Run `eval $(minikube docker-env --unset)` to go back to your host Docker.

Confirm the image is visible inside Minikube:

```bash
docker images csv-processor
```

---

### 3. Create namespace

```bash
kubectl create namespace csv-processor
```

---

### 4. Create the AWS credentials secret

IRSA does not exist outside EKS, so we supply credentials via a Kubernetes
Secret. The Helm chart mounts it as environment variables on the app container.

```bash
kubectl create secret generic aws-credentials \
  --namespace csv-processor \
  --from-literal=AWS_ACCESS_KEY_ID=<your-access-key-id> \
  --from-literal=AWS_SECRET_ACCESS_KEY=<your-secret-access-key>
```

The secret name (`aws-credentials`) matches the `existingAwsSecret` value in
`helm/csv-processor/values.local.yaml`. Change both if you prefer a different name.

---

### 5. Deploy with Helm

```bash
helm upgrade --install csv-processor helm/csv-processor \
  --namespace csv-processor \
  --values helm/csv-processor/values.local.yaml \
  --set env.S3_BUCKET_NAME=<your-bucket-name> \
  --set env.AWS_DEFAULT_REGION=us-east-1
```

`values.local.yaml` already sets:
- `image.pullPolicy: Never` — use the locally built image
- `replicaCount: 1` — lighter on your laptop
- `hpa.minReplicas: 1` — don't require 2 pods locally
- `existingAwsSecret: aws-credentials` — inject AWS creds from the secret

Check rollout status:

```bash
kubectl rollout status deployment/csv-processor -n csv-processor
kubectl get pods -n csv-processor
```

Expected output:

```
NAME                             READY   STATUS    RESTARTS
csv-processor-<hash>             2/2     Running   0
```

`2/2` = both the **app** container and the **nginx** container are running.

---

### 6. Access the app

```bash
kubectl port-forward svc/csv-processor 8080:80 -n csv-processor
# → http://localhost:8080
```

> `minikube service` does not work with the QEMU driver's builtin network.
> `kubectl port-forward` works with every driver and is the recommended approach.

---

### 7. (Optional) Deploy via Ansible instead of Helm directly

Add a local cluster entry to `ansible/inventory/clusters.yml`:

```yaml
local:
  hosts:
    minikube:
      kubeconfig_path: "~/.kube/config"
      k8s_context: "minikube"
      environment: staging    # reuses ansible/environments/staging.yml
      helm_namespace: csv-processor
```

Add a `local` environment file:

```bash
cp ansible/environments/staging.yml ansible/environments/local.yml
# edit local.yml: set image tag, bucket name, account id, etc.
```

Deploy to only the local cluster:

```bash
cd ansible
ansible-playbook playbooks/deploy.yml --limit minikube
```

---

## Verify Labels

Check that all five `commonLabels` appear on every object:

```bash
kubectl get all -n csv-processor --show-labels
```

Check pod labels specifically:

```bash
kubectl get pods -n csv-processor -o jsonpath='{.items[0].metadata.labels}' | jq
```

Expected:

```json
{
  "app": "csv-processor",
  "app.kubernetes.io/instance": "csv-processor",
  "app.kubernetes.io/name": "csv-processor",
  "cluster": "minikube",
  "env": "local",
  "region": "us-east-1",
  "account": "000000000000"
}
```

---

## Test HPA

Generate load in a separate terminal:

```bash
kubectl run -it load --rm --image=busybox --restart=Never -n csv-processor -- \
  sh -c "while true; do wget -q -O- http://csv-processor/; done"
```

Watch the HPA respond:

```bash
kubectl get hpa -n csv-processor -w
```

---

## Useful Commands

```bash
# Live pod logs (both containers)
kubectl logs -f deployment/csv-processor -c app   -n csv-processor
kubectl logs -f deployment/csv-processor -c nginx -n csv-processor

# Describe the HPA
kubectl describe hpa csv-processor -n csv-processor

# Re-render Helm manifests without deploying (dry-run)
helm template csv-processor helm/csv-processor \
  -f helm/csv-processor/values.local.yaml \
  --set env.S3_BUCKET_NAME=my-bucket

# Delete the release
helm uninstall csv-processor -n csv-processor

# Stop / delete Minikube
minikube stop
minikube delete
```

---

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `ErrImageNeverPull` | Image not found in Minikube | Rebuild inside Minikube: `eval $(minikube docker-env) && docker build -t csv-processor:local .` |
| `0/1 nodes available` | Not enough CPU/memory | `minikube stop && minikube start --cpus 2 --memory 4096` |
| HPA shows `<unknown>` metrics | metrics-server not ready | `minikube addons enable metrics-server`, wait ~60 s |
| S3 upload fails | Wrong credentials or bucket | Check secret: `kubectl get secret aws-credentials -n csv-processor -o yaml` |
| `2/2` never reached | nginx not healthy | `kubectl describe pod <name> -n csv-processor` → check `nginx-config` volume mount |
