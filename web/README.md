# Property Readiness — web app (React)

Team app for the Readiness API: sign in, properties, inspections, what needs buying, purchase approvals,
delivery tracking, vendors, catalog and team.

## Run locally

```bash
npm install
copy .env.example .env      # set VITE_API_URL to your API (default http://localhost:8010)
npm run dev                 # http://localhost:5173
```

The API must allow this address: set `ALLOWED_ORIGINS=http://localhost:5173` on the API.

## Build

```bash
npm run build               # output in dist/
```

On Render this is a static site (see `render.yaml`); `VITE_API_URL` is set there.
