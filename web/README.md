# JIHAD Web — Mission Control UI

Vue 3 + Vite + TypeScript + Tailwind + PrimeVue (unstyled) frontend for the m13 rocket
simulation platform. See `docs/DESIGN_VISION.md` for the full multi-phase design.

## Quick start

```bash
# Install dependencies (first time)
npm install

# Run dev server (proxies /api and /ws to FastAPI on :8000)
npm run dev

# Type-check + production build
npm run build

# Preview built bundle
npm run preview
```

The dev server listens on `http://127.0.0.1:5173` and proxies:

- `/api/*`  → `http://127.0.0.1:8000/api/*`  (Phase 4 FastAPI)
- `/ws/*`   → `ws://127.0.0.1:8000/ws/*`     (telemetry stream)

Start the backend separately before opening the UI:

```bash
PYTHONPATH=py_glue python3 -m uvicorn m13_py.server:app --port 8000
```

## Sub-phase status

| Sub-phase | Scope                                                       | Status |
| --------- | ----------------------------------------------------------- | ------ |
| 5a        | Project skeleton + design system + shell + auth scaffolding | 🚧 in progress (5a.1) |
| 5b₀       | 3D Rocket Composer engine                                   | ⏳     |
| 5b        | Stage 1 — Vehicle (Library Hub + Wizard + 9 pages)          | ⏳     |
| 5c–5j     | Stages 2–8 + Live GCS                                       | ⏳     |

## Layout

```
src/
├── api/           # axios + WS clients for the FastAPI backend
├── components/    # reusable UI building blocks
├── layouts/       # MainLayout, future cinematic shells
├── router/        # vue-router config (auto-generated stage routes)
├── stores/        # Pinia stores
├── styles/        # Tailwind layers + design tokens
├── types/         # shared TS types (StageId, …)
└── views/         # route-level pages
```

## Design tokens

See `tailwind.config.ts`. The palette is graphite/cyan/amber with `Inter` for body
text and `JetBrains Mono` for telemetry — per `docs/DESIGN_VISION.md` §14.
