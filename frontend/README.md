# Codin-Cool frontend

This is the Vite + React frontend for Codin-Cool. It uses Tailwind CSS 3 for
utility generation and proxies `/api` requests to the local backend on port
8000 during development.

## Commands

```bash
npm install
npm run dev
npm run lint
npm run build
```

The development server runs at [http://localhost:3000](http://localhost:3000).

The Vite entry point is `src/main.tsx`. Shared global styles live in
`src/index.css`, and the landing-page components are imported by `src/App.tsx`.
