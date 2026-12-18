FROM node:24-bookworm-slim AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1

COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci

COPY web/next/next.config.mjs web/next/
COPY web/next/app/ web/next/app/
ARG CURIO_API_ORIGIN=http://backend:8000
ENV CURIO_API_ORIGIN=${CURIO_API_ORIGIN}
RUN npm run build:web

FROM node:24-bookworm-slim
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1
COPY --from=build --chown=node:node /app/package.json /app/package-lock.json ./
COPY --from=build --chown=node:node /app/node_modules/ node_modules/
COPY --from=build --chown=node:node /app/web/next/ web/next/

USER node
EXPOSE 3000
CMD ["node", "node_modules/next/dist/bin/next", "start", "web/next", "--hostname", "0.0.0.0"]
