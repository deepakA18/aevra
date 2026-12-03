# Aevra development

Use the global Codex `solana-dev` skill when implementing and testing Solana integrations. For Phoenix work, consult the local `PHOENIX.md` reference when available.

Verify SDK methods and units against the gateway's locked version and the official [Rise SDK](https://docs.phoenix.trade/sdk/rise), [API](https://docs.phoenix.trade/api), and [CLI](https://docs.phoenix.trade/cli) references. Gateway tests run from `services/phoenix-gateway` with `bun test` and `bun run typecheck`.

Use coss UI for shared frontend controls. Registry components live in `frontend/src/components/ui`. From `frontend/`, add components with `bunx shadcn@latest add @coss/<name>` and use Aevra’s theme tokens for colors.
