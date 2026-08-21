# smol

React + Vite + shadcn/ui admin UI for the Flask shortener API.
Lives at [smol.is](https://smol.is) once registered.

## Commands

| Command | What it does |
|---------|--------------|
| `pnpm install` | Install dependencies |
| `pnpm dev` | Dev server on :5173 |
| `pnpm build` | Typecheck + production build to `dist/` |
| `pnpm lint` | ESLint |
| `pnpm typecheck` | `tsc --noEmit` |

## API wiring

The Vite dev server proxies `/urls` and `/health` to the Flask backend, so
the browser only ever talks to :5173 and CORS never comes up. Set
`BACKEND_URL` to change the target (defaults to `http://localhost:5001`,
docker-compose sets it to `http://nginx`).

Short links themselves redirect through nginx (:8080 in compose), not
through this SPA. `VITE_SHORT_LINK_BASE` controls what the copy buttons
build; it defaults to the current origin.

## Adding components

```bash
pnpm dlx shadcn@latest add <component>
```
