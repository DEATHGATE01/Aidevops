#!/bin/bash
# Deploy VidhanAI to Kubernetes
# Usage: ./deploy-k8s.sh [namespace]
#
# Prerequisites:
#   1. kubectl configured to your cluster
#   2. Docker images built and pushed to a registry:
#      docker build -t <registry>/vidhanai-backend:latest backend/
#      docker build -t <registry>/vidhanai-frontend:latest frontend_new/
#      docker push <registry>/vidhanai-backend:latest
#      docker push <registry>/vidhanai-frontend:latest
#   3. Update image tags in k8s/backend-deployment.yaml and k8s/frontend-deployment.yaml
#   4. Set your GROQ_API_KEY in k8s/secret.yaml (or via kubectl create secret)

set -e

NAMESPACE="${1:-vidhanai}"

echo "=== VidhanAI Kubernetes Deployment ==="
echo ""

# Apply namespace
echo "[1/6] Creating namespace..."
kubectl apply -f k8s/namespace.yaml

# Apply secrets
echo "[2/6] Applying secrets..."
kubectl apply -f k8s/secret.yaml

# Apply backend
echo "[3/6] Deploying backend..."
kubectl apply -f k8s/backend-deployment.yaml
kubectl apply -f k8s/backend-service.yaml

# Apply frontend
echo "[4/6] Deploying frontend..."
kubectl apply -f k8s/frontend-deployment.yaml

# Apply ingress (optional - requires nginx-ingress controller)
echo "[5/6] Applying ingress..."
kubectl apply -f k8s/ingress.yaml || echo "  (skipped - ensure nginx-ingress is installed)"

# Wait for rollout
echo "[6/6] Waiting for rollout..."
kubectl rollout status deployment/vidhanai-backend -n "$NAMESPACE" --timeout=120s
kubectl rollout status deployment/vidhanai-frontend -n "$NAMESPACE" --timeout=120s

echo ""
echo "=== Deployment complete ==="
echo "Backend:  kubectl port-forward svc/vidhanai-backend 5000:5000 -n $NAMESPACE"
echo "Frontend: kubectl port-forward svc/vidhanai-frontend 80:80 -n $NAMESPACE"
echo ""
echo "Set GROQ_API_KEY: kubectl set env deployment/vidhanai-backend -n $NAMESPACE GROQ_API_KEY=<your-key>"
