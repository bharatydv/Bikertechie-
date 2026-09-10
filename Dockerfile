# ==========================================
# Stage 1: Build the React frontend
# ==========================================
# node 20+ is required: react-router-dom@7 declares engines.node >=20.0.0
FROM node:20-alpine AS frontend-builder
WORKDIR /app/frontend

# Copy dependencies list
COPY frontend/package.json frontend/yarn.lock ./

# Install dependencies using Yarn
RUN yarn install --frozen-lockfile --network-timeout 600000

# Copy frontend source code
COPY frontend/ ./

# Build frontend to build/ directory
RUN yarn build

# ==========================================
# Stage 2: Create the production container
# ==========================================
FROM python:3.11-slim AS production

# Links the published image to the GitHub repo (and inherits its visibility on ghcr.io)
LABEL org.opencontainers.image.source="https://github.com/bharatydv/Bikertechie-"

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8080

WORKDIR /app

# Copy requirements and install dependencies
COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

# Copy backend source code
COPY backend/ ./backend/

# Copy built frontend assets from Stage 1
COPY --from=frontend-builder /app/frontend/build ./frontend/build

# Expose port
EXPOSE 8080

# Command to run backend server
CMD ["sh", "-c", "uvicorn backend.server:app --host 0.0.0.0 --port ${PORT}"]
