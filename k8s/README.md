# Kubernetes manifests for VidhanAI
# Deploy with: kubectl apply -f k8s/
#
# Prerequisites:
#   - kubectl configured to your cluster
#   - GROQ_API_KEY available (set via kubectl create secret or edit k8s/secret.yaml)
#   - Backend image built and pushed to a registry (edit k8s/backend-deployment.yaml image)
#   - Frontend image built and pushed to a registry (edit k8s/frontend-deployment.yaml image)
