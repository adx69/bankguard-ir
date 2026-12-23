# Deployment (optional)

The project runs locally with `uv` (see the README). Deployment is optional. These notes cover running it as a
private service.

The intended deployment is a private [Dokploy](https://dokploy.com/) **Docker Compose** application that points at the repository's `compose.yaml`. Dokploy builds and runs it; nothing needs to be started by hand on the server.

- **What it runs:** one CPU-only service. The first start seeds and trains the demo data into the `bankguard-data` volume, which persists across restarts and redeploys. It runs as a non-root user with a read-only root filesystem.
- **Reaching it:** either keep the `127.0.0.1:8000` port mapping and tunnel with `ssh -L 8000:127.0.0.1:8000 <server>`, or add a domain in Dokploy for service `bankguard`, container port `8000`, and remove the `ports` lines.
- **Hostname:** if you use a domain, set `BANKGUARD_ALLOWED_HOSTS` in Dokploy's environment to `127.0.0.1,localhost,<your domain>`. Requests for any other Host are refused.
- **Access control:** there is no login. Keep the domain private, behind your own access control. Never publish it to the internet.
- **Network:** building needs network access once, for the base image and pinned wheels; running needs none. No model weights are included or downloaded.

To try the image locally for a test: `docker compose up -d --build`, then `docker compose down -v` to remove it and its volume.
