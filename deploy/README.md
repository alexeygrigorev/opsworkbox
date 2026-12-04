# Deploy OpsWorkbox

The Compose project runs OpsWorkbox on a host with a Coolify Traefik proxy, its external `coolify` Docker network, the `http` and `https` entrypoints, and a `letsencrypt` resolver. It routes only `app.opsworkbox.com` and publishes no application port on the host.

On the deployment host, check out the desired commit of this repository. Add a private `deploy/.env` file with a unique random `DJANGO_SECRET_KEY` and any enabled Google or email credentials. Keep that file readable only by the deploy operator. Compose sets the database URL, production mode, hostname, and proxy settings.

```sh
docker compose -f deploy/compose.yaml config --quiet
docker compose -f deploy/compose.yaml up -d --build --wait
docker compose -f deploy/compose.yaml ps
```

The web container applies migrations before serving traffic. The recurrence service starts after the web container is healthy. Both use the same persistent `opsworkbox_state` volume. Use SQLite’s online backup API to take a consistent database snapshot, including changes in the journal. Keep the volume when replacing or restarting containers.

Wire the `app` DNS record to the deployment host so Traefik can complete the HTTPS challenge. An unauthenticated HTTPS request to `/` renders the public application landing, while an authenticated request redirects to Cards. The sign-in and signup routes are linked from the landing, and the data API endpoints return 401 without a token. The production reverse proxy and web process omit routine access logs for this hostname because an invitation URL can contain a sign-up code.
