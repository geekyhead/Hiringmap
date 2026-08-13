# apps/web

Next.js App Router frontend. Phase 0 is scaffold: a placeholder landing page
that exercises the build, Tailwind, and the shared-types workspace link.

## Running

```bash
pnpm install     # from the repo root
pnpm dev
```

Needs `NEXT_PUBLIC_API_BASE_URL` at minimum. Copy `.env.example` from the repo
root to `.env.local` here, or export the variables.

## Notes

**Tailwind v4 is CSS-first.** There is no `tailwind.config.ts`. Design tokens
live in `@theme inline` in `app/globals.css`, and `components.json` points
shadcn/ui at that file.

**Environment access goes through `getEnv()`,** not `process.env` directly. It
validates once, lazily, and throws a readable error instead of letting
`undefined` end up inside a request URL. It is lazy so importing the module in a
test does not require the variables to be set.

**Adding shadcn/ui components:**

```bash
pnpm dlx shadcn@latest add button
```

## Coming in Phase 2

`/map` with MapLibre GL, the company drawer, the apply redirect, and auth.
Routes are deliberately absent until the pins API exists.
