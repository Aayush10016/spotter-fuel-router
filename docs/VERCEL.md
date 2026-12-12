# Vercel deployment

This Django application requires persistent PostgreSQL on Vercel. Local SQLite remains available for development; Vercel's temporary filesystem is not used to store stations or saved routes.

The `fuel-router` service in `vercel.json` runs migrations and the idempotent fuel-station loader during each build. Native Django deployment collects static assets for the CDN. Python 3.12 is specified in `.python-version`.

## Environment

- `DATABASE_URL`: PostgreSQL connection URL, injected by the Neon integration. Connections require TLS and are not retained between requests.
- `DJANGO_SECRET_KEY`: Private generated production secret.
- `DJANGO_DEBUG`: `False` in production (also defaults to false on Vercel).
- `DJANGO_ALLOWED_HOSTS`: Optional comma-separated custom domains; Vercel subdomains are allowed when deployed there.
- `ROUTING_PROVIDER`: `osrm` by default; no external API key required.

Do not commit environment values. `.vercel/` and `.env.*` are ignored, except the placeholder `.env.example`.

## Deploy and verify

```sh
npx vercel@latest deploy --prod
```

Verify the public home page, `/api/v1/health/` (6,626 stations), a real `POST /api/v1/routes/optimize/`, and retrieval of the returned route ID from a separate request. The saved route and its map should survive separate serverless invocations because they are stored in PostgreSQL.

The supplied fuel prices are assessment data, not live pump prices. Offline station coordinates are city centroids, as documented in the main README.
