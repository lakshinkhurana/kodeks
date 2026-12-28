# KODEKS Frontend

Next.js App Router landing page for KODEKS (Reconstructive Code Review Engine). It uses Tailwind CSS, a pointer-reactive WebGL background, and interactive examples of a call graph and a pull request review. Unless `KODEKS_STATIC_EXPORT=1` is set, Next.js rewrites proxy API, dashboard, and auth paths (`/api/*`, `/dashboard/*`, `/dashboard-assets/*`, `/login`, `/login/github`, `/logout`, and `/auth/callback`) to the backend at `http://127.0.0.1:18756` by default, with `KODEKS_BACKEND_URL` optional to override the target origin.

## Commands

```bash
npm install
npm run dev
npm run lint
npm run build
npm run start
```

The development and production servers run at [http://localhost:3000](http://localhost:3000).

GitHub Pages is built from `main` by the `Deploy Pages` workflow. Run it after CI passes to publish the static export to `/kodeks/`.

## Architecture

- `app/layout.tsx`: Root layout, fonts, viewport, metadata, and dark theme defaults.
- `app/page.tsx`: Server Component entry point composing the landing page sections.
- `app/globals.css`: Global design tokens, hardware-accelerated layers, reticle styling, and scrollbars.
- `components/`: Server and Client Components (AST canvas, WebGL shader, reticle, review scenarios, specification modal).
- `lib/`: Reusable utilities and configuration constants.
- `hooks/`: Wheel scrolling behavior.
