FROM oven/bun:1.4.5
WORKDIR /app
COPY package.json bun.lock ./
RUN bun install --frozen-lockfile --production
COPY src ./src
USER bun
ENV PHOENIX_GATEWAY_HOST=0.0.0.0
CMD ["bun", "src/server.ts"]
