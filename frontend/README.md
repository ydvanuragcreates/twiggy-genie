# Twiggy Genie: web app

Next.js 16 (App Router) + TypeScript + Tailwind. See the repository [README](../README.md) for setup and
[ARCHITECTURE.md](../ARCHITECTURE.md#web-app-phase-9) for how it works.

```bash
cp .env.example .env.local   # NEXT_PUBLIC_API_URL: the backend's base URL (fixed at build time)
npm install
npm run dev                  # http://localhost:3000
npm test                     # unit tests
npm run e2e                  # browser smoke test (needs a running backend with an LLM key)
```
