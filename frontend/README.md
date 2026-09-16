# KODEKS Frontend

This is the Vite + React frontend for KODEKS (Reconstructive Code Review Engine). It uses Tailwind CSS for styling, custom WebGL procedural shader visual environments, technical reticle tracking, and proxies `/api` requests to the local backend on port 8000 during development.

## Commands

```bash
npm install
npm run dev
npm run lint
npm run build
```

The development server runs at [http://localhost:3000](http://localhost:3000).

The Vite entry point is `src/main.tsx`. Shared global styles live in
`src/index.css`, and the landing-page components are rendered via `src/App.tsx`.
