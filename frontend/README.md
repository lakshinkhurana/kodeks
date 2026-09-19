# KODEKS Frontend

Next.js App Router frontend for KODEKS (Reconstructive Code Review Engine). It uses Tailwind CSS for styling, custom WebGL procedural shader visual environments, technical reticle tracking, and proxies `/api/*` requests to the local backend on port 8000 via Next.js rewrites.

## Commands

```bash
npm install
npm run dev
npm run lint
npm run build
npm run start
```

The development and production servers run at [http://localhost:3000](http://localhost:3000).

## Architecture

- `app/layout.tsx`: Root layout with font imports, viewport, metadata, and dark theme defaults.
- `app/page.tsx`: Server Component entry point rendering the landing interface and composing modular sections.
- `app/globals.css`: Global design tokens, hardware-accelerated layers, reticle styling, and scrollbars.
- `components/`: Modular Server and Client Components (AST canvas, WebGL shader, reticle, review scenarios, and specification modal).
- `lib/`: Reusable utilities and configuration constants.
- `hooks/`: Client-side telemetry and mission clock hooks.
