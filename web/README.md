# Telegram-115Bot Web Console

Read-only React control console for directory/time resource summaries, task status, subscriptions, and logs.

## Development

```bash
npm install
npm run dev
```

Vite proxies `/api` to `http://127.0.0.1:8000`.

## Validation

```bash
npm run lint
npm run build
```

Production assets are generated automatically by the root multi-stage Dockerfile.
