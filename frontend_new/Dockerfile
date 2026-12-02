# VidhanAI frontend Dockerfile
# Build stage
FROM node:20-alpine AS builder
WORKDIR /app
COPY frontend_new/package.json frontend_new/package-lock.json ./
RUN npm install
COPY frontend_new/ .
RUN npm run build

# Serve stage
FROM nginx:alpine
COPY --from=builder /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
