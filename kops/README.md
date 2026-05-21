# Kops Cluster

## Architecture

```
csv-processor.k8s.local  (gossip DNS — no Route53 required)
├── masters  (3 × t3.medium, one per AZ, on-demand only)
└── workers
    ├── nodes-general   (m5/m6i/m4 large — mixed: 80% spot + 20% on-demand)
    ├── nodes-spot      (m5/c5/r5 xlarge — 100% spot, scale to 0, PreferNoSchedule taint)
    └── nodes-ondemand  (m5.large — 100% on-demand, min 1, for stateful workloads)
```

```mermaid
flowchart TD
    CA[Cluster Autoscaler] -->|scales| IG1[nodes-general\nmixed 80/20]
    CA -->|scales| IG2[nodes-spot\n100% spot]
    CA -->|scales| IG3[nodes-ondemand\n100% on-demand]
    CA -->|scales| IG4[masters x3\non-demand]
    IG1 & IG2 & IG3 --> K8S[Kubernetes Workers]
    IG4 --> CP[Control Plane]
```

## Instance Groups

| IG                        | Role   | Min | Max | Lifecycle         | Purpose             |
|---------------------------|--------|-----|-----|-------------------|---------------------|
| `master-us-east-1{a,b,c}` | Master | 1   | 1   | On-demand         | Control plane HA    |
| `nodes-general`           | Node   | 2   | 10  | 80% spot + 20% OD | Default workloads   |
| `nodes-spot`              | Node   | 0   | 20  | 100% spot         | Burst / batch       |
| `nodes-ondemand`          | Node   | 1   | 5   | 100% on-demand    | Stateful / critical |

## Prerequisites

```bash
brew install kops awscli
```

Required AWS permissions: EC2, VPC, S3, IAM, Route53 (or gossip DNS), AutoScaling.

## Setup

### 1. Create S3 state store buckets

```bash
aws s3api create-bucket --bucket kops-state-csv-processor --region us-east-1
aws s3api put-bucket-versioning \
  --bucket kops-state-csv-processor \
  --versioning-configuration Status=Enabled

# OIDC discovery store for IRSA
aws s3api create-bucket --bucket kops-oidc-csv-processor --region us-east-1
aws s3api put-bucket-policy \
  --bucket kops-oidc-csv-processor \
  --policy '{"Statement":[{"Effect":"Allow","Principal":"*","Action":"s3:GetObject","Resource":"arn:aws:s3:::kops-oidc-csv-processor/*"}]}'
```

### 2. Set environment variables

```bash
export KOPS_STATE_STORE=s3://kops-state-csv-processor
export AWS_DEFAULT_REGION=us-east-1
# Optional: set in ~/.zshrc to persist
```

### 3. Create the cluster

```bash
# Apply cluster definition
kops create -f kops/cluster.yaml

# Apply all instance groups
kops create -f kops/ig-masters.yaml
kops create -f kops/ig-nodes-general.yaml
kops create -f kops/ig-nodes-spot.yaml
kops create -f kops/ig-nodes-ondemand.yaml

# Generate SSH key (or provide your own)
kops create secret sshpublickey admin -i ~/.ssh/id_rsa.pub

# Preview what will be created
kops update cluster csv-processor.k8s.local

# Apply — provisions all AWS resources
kops update cluster csv-processor.k8s.local --yes
```

### 4. Wait for the cluster to be ready (~10 min)

```bash
kops validate cluster --wait 10m
kubectl get nodes -o wide
```

## Day-2 Operations

### Update the cluster config

```bash
# Edit and re-apply
kops replace -f kops/cluster.yaml
kops update cluster csv-processor.k8s.local --yes
kops rolling-update cluster csv-processor.k8s.local --yes
```

### Scale an instance group manually

```bash
kops edit ig nodes-general --name csv-processor.k8s.local
# change minSize/maxSize, then:
kops update cluster csv-processor.k8s.local --yes
```

### Validate cluster health

```bash
kops validate cluster csv-processor.k8s.local
```

### Delete the cluster

```bash
kops delete cluster csv-processor.k8s.local --yes
```

## Cluster Autoscaler

The autoscaler is deployed automatically by kops (configured in `cluster.yaml`).
It discovers instance groups via these AWS tags on each ASG (set in every `ig-*.yaml`):

```
k8s.io/cluster-autoscaler/enabled                        = "true"
k8s.io/cluster-autoscaler/csv-processor.k8s.local        = "owned"
```

Scale-up triggers when pods are `Pending` due to insufficient resources.
Scale-down triggers when a node's utilization stays below `50%` for `10m`.

## Scheduling Workloads by Lifecycle

```yaml
# Pin to on-demand nodes (stateful/critical workloads)
nodeSelector:
  node-lifecycle: on-demand

# Prefer spot, fall back to general if unavailable
affinity:
  nodeAffinity:
    preferredDuringSchedulingIgnoredDuringExecution:
      - weight: 80
        preference:
          matchExpressions:
            - key: node-lifecycle
              operator: In
              values: [spot]
tolerations:
  - key: spot
    operator: Equal
    value: "true"
    effect: PreferNoSchedule
```

## Customise

| What to change | Where |
|---|---|
| Cluster name | `metadata.name` in all files |
| Region / AZs | `subnets` + `ig-*.yaml` subnet names |
| Kubernetes version | `spec.kubernetesVersion` in `cluster.yaml` |
| Instance types | `mixedInstancesPolicy.instances` in each IG |
| Spot / on-demand ratio | `onDemandBase` + `onDemandAboveBase` |
| Autoscaler thresholds | `clusterAutoscaler.*` in `cluster.yaml` |
| Min / max node counts | `minSize` / `maxSize` per IG |
