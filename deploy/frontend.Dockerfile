# syntax=docker/dockerfile:1
#
# Frontend image: builds the Next.js app and serves it with `next start` on port 3000.
# Build from the project root (docker-compose.yml does this for you):
#   docker build -f deploy/frontend.Dockerfile --build-arg NEXT_PUBLIC_API_URL=https://api.example.com -t dubbing-frontend .
#
# NEXT_PUBLIC_API_URL is the address the *browser* uses to reach the backend. Next.js inlines it into
# the JavaScript at build time, so changing it means rebuilding this image (setting it at run time
# has no effect).

# ---- dependencies ------------------------------------------------------------------------------
FROM node:22-alpine AS deps
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json* ./
RUN if [ -f package-lock.json ]; then npm ci; else npm install; fi

# ---- build -------------------------------------------------------------------------------------
FROM node:22-alpine AS build
WORKDIR /app
ARG NEXT_PUBLIC_API_URL=http://localhost:8000
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL \
    NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /app/node_modules ./node_modules
COPY frontend/ ./
RUN npm run build && rm -rf .next/cache

# ---- run ---------------------------------------------------------------------------------------
# Keeps the full node_modules so `next start` (and next.config.ts) work without changing the app.
# For a smaller image, set `output: "standalone"` in next.config.ts and copy .next/standalone instead.
FROM node:22-alpine AS run
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0
COPY --from=build --chown=node:node /app ./
USER node
EXPOSE 3000
CMD ["/app/node_modules/.bin/next", "start", "--hostname", "0.0.0.0", "--port", "3000"]
