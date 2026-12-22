# Frontend custom. Build multi-stage -> immagine "standalone"
# minima. Esposto SOLO su loopback dal compose. Non contiene segreti:
# parla con l'API via rete Docker interna (API_INTERNAL_URL).

# --- build ---
FROM node:22-alpine AS builder
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ENV NEXT_TELEMETRY_DISABLED=1
RUN npm run build

# --- run ---
FROM node:22-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1
ENV PORT=3000
ENV HOSTNAME=0.0.0.0

# utente non-root (sicurezza)
RUN addgroup -g 1001 -S nodejs && adduser -S nextjs -u 1001

# output standalone: server + node_modules tracciati, static, asset pubblici
COPY --from=builder /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static

USER nextjs
EXPOSE 3000
CMD ["node", "server.js"]
