# BikerTechie — Azure Deployment Guide

The site is a single container: a FastAPI backend that also serves the built React SPA
as static files. It runs on **Azure Container Apps** and stores data in
**Azure Cosmos DB for MongoDB**.

## Architecture

```
                 ┌──────────────────────────────────────────┐
  Browser  ───►  │  Azure Container Apps (Consumption)       │
   HTTPS         │  bikertechie                             │
                 │                                          │
                 │   uvicorn backend.server:app :8080        │
                 │     ├── /api/*   → FastAPI routes         │
                 │     └── /*       → React build (SPA)      │
                 └────────────────┬─────────────────────────┘
                                  │  MONGO_URL (secret)
                                  ▼
                 ┌──────────────────────────────────────────┐
                 │  Azure Cosmos DB for MongoDB (free tier)  │
                 │  database: bikertechie                    │
                 └──────────────────────────────────────────┘

  Image registry: ghcr.io/bharatydv/bikertechie (public, free)
```

## Why this stack

| Component | Choice | Cost |
|---|---|---|
| Compute | Container Apps, Consumption plan, min replicas 0 | $0 — covered by the monthly free grant (180k vCPU-s, 360k GiB-s, 2M requests) |
| Database | Cosmos DB for MongoDB, free tier | $0 — 1000 RU/s + 25 GB free (one free-tier account per subscription) |
| Registry | GitHub Container Registry, public image | $0 |
| TLS + domain | Container Apps managed FQDN + certificate | $0 |

Container Apps scales to zero when idle, so a quiet site costs nothing. The first
request after an idle period pays a cold start of a few seconds.

## Resource names

| Thing | Value |
|---|---|
| Resource group | `bikertechie-rg` |
| Region | `centralindia` |
| Container Apps environment | `bikertechie-env` |
| Container app | `bikertechie` |
| Cosmos account | `bikertechie-mongo` |
| Database | `bikertechie` |

## Prerequisites

- Azure CLI (`az`) with the `containerapp` extension
- Docker, for building the image locally
- An Azure subscription with the resource providers
  `Microsoft.App`, `Microsoft.OperationalInsights` and `Microsoft.DocumentDB` registered

## One-time provisioning

```bash
az login
az account set --subscription "<SUBSCRIPTION_ID>"

az provider register --namespace Microsoft.App
az provider register --namespace Microsoft.OperationalInsights
az provider register --namespace Microsoft.DocumentDB

az group create --name bikertechie-rg --location centralindia
```

### Database

```bash
az cosmosdb create \
  --name bikertechie-mongo \
  --resource-group bikertechie-rg \
  --kind MongoDB \
  --server-version 4.2 \
  --enable-free-tier true \
  --default-consistency-level Session \
  --locations regionName=centralindia failoverPriority=0 isZoneRedundant=false

az cosmosdb mongodb database create \
  --account-name bikertechie-mongo \
  --resource-group bikertechie-rg \
  --name bikertechie
```

Grab the connection string — it already contains `ssl=true` and `retrywrites=false`,
both of which Cosmos requires:

```bash
az cosmosdb keys list \
  --name bikertechie-mongo \
  --resource-group bikertechie-rg \
  --type connection-strings \
  --query "connectionStrings[0].connectionString" -o tsv
```

### Container Apps environment

```bash
az extension add --name containerapp --upgrade
az containerapp env create \
  --name bikertechie-env \
  --resource-group bikertechie-rg \
  --location centralindia
```

## Build and push the image

```bash
echo "$GITHUB_TOKEN" | docker login ghcr.io -u bharatydv --password-stdin

docker build -t ghcr.io/bharatydv/bikertechie:latest .
docker push ghcr.io/bharatydv/bikertechie:latest
```

The image is public, so Container Apps pulls it without registry credentials.

## Create the container app

```bash
az containerapp create \
  --name bikertechie \
  --resource-group bikertechie-rg \
  --environment bikertechie-env \
  --image ghcr.io/bharatydv/bikertechie:latest \
  --target-port 8080 \
  --ingress external \
  --min-replicas 0 \
  --max-replicas 3 \
  --cpu 0.5 --memory 1.0Gi \
  --secrets "mongo-url=<COSMOS_CONNECTION_STRING>" \
  --env-vars "MONGO_URL=secretref:mongo-url" "DB_NAME=bikertechie"
```

The live URL:

```bash
az containerapp show --name bikertechie --resource-group bikertechie-rg \
  --query properties.configuration.ingress.fqdn -o tsv
```

## Redeploying

Pushing to `main` runs `.github/workflows/azure-deploy.yml`, which rebuilds the image
and rolls the container app onto it. To deploy by hand:

```bash
docker build -t ghcr.io/bharatydv/bikertechie:latest .
docker push ghcr.io/bharatydv/bikertechie:latest
az containerapp update --name bikertechie --resource-group bikertechie-rg \
  --image ghcr.io/bharatydv/bikertechie:latest
```

## GitHub Actions secrets

| Secret | How to produce it |
|---|---|
| `AZURE_CREDENTIALS` | `az ad sp create-for-rbac --name bikertechie-deploy --role contributor --scopes /subscriptions/<SUB_ID>/resourceGroups/bikertechie-rg --json-auth` |

`GITHUB_TOKEN` is provided automatically and is what pushes to ghcr.io.

## Custom domain

```bash
az containerapp hostname add \
  --hostname www.bikertechie.com \
  --name bikertechie --resource-group bikertechie-rg

az containerapp hostname bind \
  --hostname www.bikertechie.com \
  --name bikertechie --resource-group bikertechie-rg \
  --environment bikertechie-env --validation-method CNAME
```

Point a CNAME at the app's FQDN and a TXT record at `asuid.www` with the domain
verification ID first. Managed certificates are free.

## Notes

- `backend/.env` is excluded by `.dockerignore`; production configuration comes from
  Container Apps env vars. `load_dotenv` does not override real environment variables,
  so there is no conflict.
- The React build reads `REACT_APP_BACKEND_URL`, which is unset in the image, so the
  SPA calls `/api` on its own origin. No build argument needed.
- Cosmos DB's Mongo API 4.2 covers the inserts and finds this app performs.
