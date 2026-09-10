#!/usr/bin/env bash
# One-time Azure provisioning for BikerTechie.
#
#   ./scripts/provision-azure.sh <SUBSCRIPTION_ID>
#
# Creates the resource group, Cosmos DB (Mongo API), Container Apps environment
# and the container app itself, then stores the deploy credentials in GitHub as
# AZURE_CREDENTIALS. Safe to re-run: every step checks for an existing resource
# first, so a partial run can simply be repeated.
#
# Prerequisites: az login   (and gh auth login, for the final step)
set -euo pipefail

SUBSCRIPTION_ID="${1:-}"
if [[ -z "$SUBSCRIPTION_ID" ]]; then
  echo "usage: $0 <SUBSCRIPTION_ID>" >&2
  echo "list them with: az account list --query '[].{name:name,id:id}' -o table" >&2
  exit 64
fi

RESOURCE_GROUP=bikertechie-rg
LOCATION=centralindia
COSMOS_ACCOUNT=bikertechie-mongo
DATABASE=bikertechie
ENVIRONMENT=bikertechie-env
APP=bikertechie
IMAGE=ghcr.io/bharatydv/bikertechie:latest

step() { printf '\n\033[1m==> %s\033[0m\n' "$1"; }

step "Selecting subscription"
az account set --subscription "$SUBSCRIPTION_ID"
az account show --query '{subscription:name, tenant:tenantId}' -o table

step "Registering resource providers (idempotent, may take a few minutes)"
for ns in Microsoft.App Microsoft.OperationalInsights Microsoft.DocumentDB; do
  echo "  $ns: $(az provider show --namespace "$ns" --query registrationState -o tsv 2>/dev/null || echo NotRegistered)"
  az provider register --namespace "$ns" --wait
done

step "Resource group: $RESOURCE_GROUP"
if az group show --name "$RESOURCE_GROUP" >/dev/null 2>&1; then
  echo "  already exists"
else
  az group create --name "$RESOURCE_GROUP" --location "$LOCATION" -o none
  echo "  created"
fi

step "Cosmos DB account: $COSMOS_ACCOUNT (this is the slow one, ~5-10 min)"
if az cosmosdb show --name "$COSMOS_ACCOUNT" --resource-group "$RESOURCE_GROUP" >/dev/null 2>&1; then
  echo "  already exists"
else
  # --enable-free-tier fails if the subscription already spent its one free
  # account. Fall back to a paid (still cheap, serverless) account in that case.
  if ! az cosmosdb create \
      --name "$COSMOS_ACCOUNT" --resource-group "$RESOURCE_GROUP" \
      --kind MongoDB --server-version 4.2 \
      --enable-free-tier true \
      --default-consistency-level Session \
      --locations regionName="$LOCATION" failoverPriority=0 isZoneRedundant=false \
      -o none 2>/dev/null; then
    echo "  free tier unavailable on this subscription; creating a serverless account instead"
    az cosmosdb create \
      --name "$COSMOS_ACCOUNT" --resource-group "$RESOURCE_GROUP" \
      --kind MongoDB --server-version 4.2 \
      --capabilities EnableServerless \
      --default-consistency-level Session \
      --locations regionName="$LOCATION" failoverPriority=0 isZoneRedundant=false \
      -o none
  fi
  echo "  created"
fi

step "Mongo database: $DATABASE"
if az cosmosdb mongodb database show --account-name "$COSMOS_ACCOUNT" \
     --resource-group "$RESOURCE_GROUP" --name "$DATABASE" >/dev/null 2>&1; then
  echo "  already exists"
else
  az cosmosdb mongodb database create --account-name "$COSMOS_ACCOUNT" \
    --resource-group "$RESOURCE_GROUP" --name "$DATABASE" -o none
  echo "  created"
fi

step "Reading the connection string"
# Never echoed: it goes straight into a Container Apps secret.
MONGO_URL="$(az cosmosdb keys list --name "$COSMOS_ACCOUNT" --resource-group "$RESOURCE_GROUP" \
  --type connection-strings --query "connectionStrings[0].connectionString" -o tsv)"
[[ -n "$MONGO_URL" ]] || { echo "could not read connection string" >&2; exit 1; }
echo "  ok (${#MONGO_URL} chars, not printed)"

step "Container Apps environment: $ENVIRONMENT"
az extension add --name containerapp --upgrade --only-show-errors -o none
if az containerapp env show --name "$ENVIRONMENT" --resource-group "$RESOURCE_GROUP" >/dev/null 2>&1; then
  echo "  already exists"
else
  az containerapp env create --name "$ENVIRONMENT" --resource-group "$RESOURCE_GROUP" \
    --location "$LOCATION" -o none
  echo "  created"
fi

step "Container app: $APP"
if az containerapp show --name "$APP" --resource-group "$RESOURCE_GROUP" >/dev/null 2>&1; then
  echo "  already exists; refreshing MONGO_URL/DB_NAME"
  az containerapp secret set --name "$APP" --resource-group "$RESOURCE_GROUP" \
    --secrets "mongo-url=$MONGO_URL" -o none
  az containerapp update --name "$APP" --resource-group "$RESOURCE_GROUP" \
    --set-env-vars "MONGO_URL=secretref:mongo-url" "DB_NAME=$DATABASE" -o none
else
  # backend/server.py reads os.environ['MONGO_URL'] and ['DB_NAME'] directly, so
  # both must exist or the container exits on startup.
  az containerapp create \
    --name "$APP" --resource-group "$RESOURCE_GROUP" --environment "$ENVIRONMENT" \
    --image "$IMAGE" \
    --target-port 8080 --ingress external \
    --min-replicas 0 --max-replicas 3 \
    --cpu 0.5 --memory 1.0Gi \
    --secrets "mongo-url=$MONGO_URL" \
    --env-vars "MONGO_URL=secretref:mongo-url" "DB_NAME=$DATABASE" \
    -o none
  echo "  created"
fi

step "GitHub deploy credentials"
# Creating the service principal needs permission to register an application in
# Entra ID, which a subscription owner does not necessarily have. Fail soft: the
# infrastructure above is what matters, and the app can always be deployed with
# "az containerapp update", which needs no GitHub credentials at all.
if ! SP_JSON="$(az ad sp create-for-rbac --name bikertechie-deploy \
      --role contributor \
      --scopes "/subscriptions/$SUBSCRIPTION_ID/resourceGroups/$RESOURCE_GROUP" \
      --json-auth 2>&1)"; then
  echo "  SKIPPED - could not create the service principal:"
  printf '%s\n' "$SP_JSON" | sed 's/^/    /'
  echo
  echo "  This only blocks deploy-on-push from GitHub Actions; it does not stop"
  echo "  a deploy. To ship the current image right now:"
  echo "    az containerapp update --name $APP --resource-group $RESOURCE_GROUP --image $IMAGE"
  echo "  To fix it, an Entra ID admin must allow app registrations for your user."
# gh being installed is not enough: Cloud Shell ships it unauthenticated.
elif command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1; then
  printf '%s' "$SP_JSON" | gh secret set AZURE_CREDENTIALS
  echo "  AZURE_CREDENTIALS stored"
else
  echo "  gh unavailable or not logged in - printing the credential instead."
  echo
  echo "  Copy EVERYTHING between the markers, braces included, into a new"
  echo "  repository secret named exactly: AZURE_CREDENTIALS"
  echo "  at https://github.com/bharatydv/Bikertechie-/settings/secrets/actions/new"
  echo
  echo "----------------- COPY FROM HERE -----------------"
  printf '%s\n' "$SP_JSON"
  echo "------------------ TO HERE -----------------------"
  echo
  echo "  This is a credential: paste it into GitHub, then run 'clear'."
fi

FQDN="$(az containerapp show --name "$APP" --resource-group "$RESOURCE_GROUP" \
  --query properties.configuration.ingress.fqdn -o tsv)"
printf '\n\033[1mDone.\033[0m Live URL: https://%s\n' "$FQDN"
echo "Push to main (or run the Azure workflow) to deploy the current code."
