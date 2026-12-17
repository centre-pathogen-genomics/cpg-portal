# FastAPI Project - Deployment

You can deploy the project using Docker Compose to a remote server.

This project expects you to have a Traefik proxy handling communication to the outside world and HTTPS certificates.

You can use CI/CD (continuous integration and continuous deployment) systems to deploy automatically, there are already configurations to do it with GitHub Actions.

But you have to configure a couple things first. 🤓

## Preparation

* Have a remote server ready and available.
* Configure the DNS records of your domain to point to the IP of the server you just created.
* Configure a wildcard subdomain for your domain, so that you can have multiple subdomains for different services, e.g. `*.fastapi-project.example.com`. This will be useful for accessing different components, like `dashboard.fastapi-project.example.com`, `api.fastapi-project.example.com`, `traefik.fastapi-project.example.com`, `adminer.fastapi-project.example.com`, etc. And also for `staging`, like `dashboard.staging.fastapi-project.example.com`, `adminer.staging.fastapi-project.example.com`, etc.
* Install and configure [Docker](https://docs.docker.com/engine/install/) on the remote server (Docker Engine, not Docker Desktop).

## Public Traefik

We need a Traefik proxy to handle incoming connections and HTTPS certificates.

You need to do these next steps only once.

### Traefik Docker Compose

* Create a remote directory to store your Traefik Docker Compose file:

```bash
mkdir -p /root/code/traefik-public/
```

Copy the Traefik Docker Compose file to your server. You could do it by running the command `rsync` in your local terminal:

```bash
rsync -a compose.traefik.yml root@your-server.example.com:/root/code/traefik-public/
```

### Traefik Public Network

This Traefik will expect a Docker "public network" named `traefik-public` to communicate with your stack(s).

This way, there will be a single public Traefik proxy that handles the communication (HTTP and HTTPS) with the outside world, and then behind that, you could have one or more stacks with different domains, even if they are on the same single server.

To create a Docker "public network" named `traefik-public` run the following command in your remote server:

```bash
docker network create traefik-public
```

### Traefik Environment Variables

The Traefik Docker Compose file expects some environment variables to be set in your terminal before starting it. You can do it by running the following commands in your remote server.

* Create the username for HTTP Basic Auth, e.g.:

```bash
export USERNAME=admin
```

* Create an environment variable with the password for HTTP Basic Auth, e.g.:

```bash
export PASSWORD=changethis
```

* Use openssl to generate the "hashed" version of the password for HTTP Basic Auth and store it in an environment variable:

```bash
export HASHED_PASSWORD=$(openssl passwd -apr1 $PASSWORD)
```

To verify that the hashed password is correct, you can print it:

```bash
echo $HASHED_PASSWORD
```

* Create an environment variable with the domain name for your server, e.g.:

```bash
export DOMAIN=fastapi-project.example.com
```

* Create an environment variable with the email for Let's Encrypt, e.g.:

```bash
export EMAIL=admin@example.com
```

**Note**: you need to set a different email, an email `@example.com` won't work.

### Start the Traefik Docker Compose

Go to the directory where you copied the Traefik Docker Compose file in your remote server:

```bash
cd /root/code/traefik-public/
```

Now with the environment variables set and the `compose.traefik.yml` in place, you can start the Traefik Docker Compose running the following command:

```bash
docker compose -f compose.traefik.yml up -d
```

## Deploy the FastAPI Project

Now that you have Traefik in place you can deploy your FastAPI project with Docker Compose.

**Note**: You might want to jump ahead to the section about Continuous Deployment with GitHub Actions.

## Copy the Code

```bash
rsync -av --filter=":- .gitignore" ./ root@your-server.example.com:/root/code/app/
```

Note: `--filter=":- .gitignore"` tells `rsync` to use the same rules as git, ignore files ignored by git, like the Python virtual environment.

## Environment Variables

You need to set some environment variables first.

### Generate secret keys

Some environment variables in the `.env` file have a default value of `changethis`.

You have to change them with a secret key, to generate secret keys you can run the following command:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Copy the content and use that as password / secret key. And run that again to generate another secure key.

### Required Environment Variables

Set the `ENVIRONMENT`, by default `local` (for development), but when deploying to a server you would put something like `staging` or `production`:

```bash
export ENVIRONMENT=production
```

Set the `DOMAIN`, by default `localhost` (for development), but when deploying you would use your own domain, for example:

```bash
export DOMAIN=fastapi-project.example.com
```

Set the `POSTGRES_PASSWORD` to something different than `changethis`:

```bash
export POSTGRES_PASSWORD="changethis"
```

Set the `SECRET_KEY`, used to sign tokens:

```bash
export SECRET_KEY="changethis"
```

Note: you can use the Python command above to generate a secure secret key.

Set the `FIRST_SUPER_USER_PASSWORD` to something different than `changethis`:

```bash
export FIRST_SUPERUSER_PASSWORD="changethis"
```

Set the `BACKEND_CORS_ORIGINS` to include your domain:

```bash
export BACKEND_CORS_ORIGINS="https://dashboard.${DOMAIN?Variable not set},https://api.${DOMAIN?Variable not set}"
```

Set the credentials of Redis and NATS, which carry the task queue and the live
output of runs. Anything on the Docker network can reach those ports, so a
compromised tool run could otherwise read them (see the tool sandbox section):

```bash
export NATS_USER=portal
export REDIS_PASSWORD="changethis"
export NATS_PASSWORD="changethis"
```

Docker Compose builds `REDIS_URI` and `NATS_URIS` from these, so the services and
the backend always use the same credentials. Use the `python` command above to
generate secure values.

You can set several other environment variables:

* `PROJECT_NAME`: The name of the project, used in the API for the docs and emails.
* `STACK_NAME`: The name of the stack used for Docker Compose labels and project name, this should be different for `staging`, `production`, etc. You could use the same domain replacing dots with dashes, e.g. `fastapi-project-example-com` and `staging-fastapi-project-example-com`.
* `BACKEND_CORS_ORIGINS`: A list of allowed CORS origins separated by commas.
* `FIRST_SUPERUSER`: The email of the first superuser.

The superuser account is created only by the server-side bootstrap at startup
from `FIRST_SUPERUSER` + `FIRST_SUPERUSER_PASSWORD` — deliberately **not** through
the API. There is a single superuser and the API cannot create, promote, demote,
modify, or delete it:

* the `users` create and update schemas carry no `is_superuser` field, so no
  request can mint or promote one (a payload that includes it is ignored);
* `PATCH /api/v1/users/{id}` and `DELETE /api/v1/users/{id}` return `403` when
  the target row is the superuser, so a `users:update`/`users:delete` holder
  cannot take it over, lock it out, or remove it;
* a partial unique index (`uq_user_single_superuser`) enforces *at most one*
  superuser row at the database level.

Admin-level capabilities that are not superuser-related (creating and editing
ordinary accounts, per-user quotas) are handled by the RBAC permissions
(`users:create`, `users:update`, ...) and the admin UI.

To change the superuser — e.g. transfer it to another account or recover a lost
one — edit the `user` table directly (`UPDATE "user" SET is_superuser = false
WHERE ...; UPDATE "user" SET is_superuser = true WHERE ...`) or re-seed on a
fresh database. There is intentionally no API path for this.
* `SMTP_HOST`: The SMTP server host to send emails, this would come from your email provider (E.g. Mailgun, Sparkpost, Sendgrid, etc).
* `SMTP_USER`: The SMTP server user to send emails.
* `SMTP_PASSWORD`: The SMTP server password to send emails.
* `EMAILS_FROM_EMAIL`: The email account to send emails from.
* `POSTGRES_SERVER`: The hostname of the PostgreSQL server. You can leave the default of `db`, provided by the same Docker Compose. You normally wouldn't need to change this unless you are using a third-party provider.
* `POSTGRES_PORT`: The port of the PostgreSQL server. You can leave the default. You normally wouldn't need to change this unless you are using a third-party provider.
* `POSTGRES_USER`: The Postgres user, you can leave the default.
* `POSTGRES_DB`: The database name to use for this application. You can leave the default of `app`.
* `REDIS_PASSWORD`: Password of the Redis service, compose uses it to build `REDIS_URI`.
* `NATS_USER`, `NATS_PASSWORD`: Credentials of the NATS service, compose uses them to build `NATS_URIS`.
* `SANDBOX_ENABLED`, `SANDBOX_IMAGE`, `SANDBOX_NETWORK`, `SANDBOX_DNS`, `SANDBOX_DATA_PATH`: See the tool sandbox section.
* `RUNNER_ARTIFACTS_DIR`, `RUNNER_ARTIFACTS_PATH`, `RUNNER_RUNTIME_TAG`, `RUNNER_PUBLIC_BASE_URL`: See the local runner section.
* `TOTAL_CPUS`: CPUs the worker hands out to runs, `0` detects them. See the CPUs section.
* `SENTRY_DSN`: The DSN for Sentry, if you are using it.

## GitHub Actions Environment Variables

There are some environment variables only used by GitHub Actions that you can configure:

* `LATEST_CHANGES`: Used by the GitHub Action [latest-changes](https://github.com/tiangolo/latest-changes) to automatically add release notes based on the PRs merged. It's a personal access token, read the docs for details.
* `SMOKESHOW_AUTH_KEY`: Used to handle and publish the code coverage using [Smokeshow](https://github.com/samuelcolvin/smokeshow), follow their instructions to create a (free) Smokeshow key.

### Deploy with Docker Compose

With the environment variables in place, you can deploy with Docker Compose:

```bash
cd /root/code/app/
docker compose -f compose.yml build
docker compose -f compose.yml up -d
```

For production you wouldn't want to have the overrides in `compose.override.yml`, that's why we explicitly specify `compose.yml` as the file to use.

## Tool Sandbox (Apptainer)

Tool commands are arbitrary pipelines defined by tool authors, so the worker
does not execute them directly. Every run is executed inside an
[Apptainer](https://apptainer.org/) container that only sees the run's working
directory (read-write), its input files (read-only), a scratch directory
(read-write, used as `/tmp`) and the tool's conda environment (read-only). See
`backend/app/sandbox.py`.

The reference data directory (`SANDBOX_DATA_PATH`, `/DB` by default, i.e. the
`./DB` directory of the httpOnly stack) is mounted read-only into every run at
the same path, so tools can read curated databases without copying them. Keep
secrets out of it.

Nothing else is visible: a tool command has to work with its inputs, the
reference data, files it creates in the working directory, and its conda
environment. Tools that reach for other paths fail at runtime.

`SANDBOX_NETWORK` in `.env` decides what a run can reach:

* `none` (default): its own network namespace with a loopback interface only, so
  it cannot reach the database, redis, nats, other containers or the internet.
* `internet`: its own network namespace, masqueraded out of the worker so it can
  download from the internet, while every private address is dropped. Tools like
  "Download Genome" (NCBI Datasets) work; the database, redis and nats stay out
  of reach. `SANDBOX_DNS` (default `1.1.1.1`) is the resolver runs use, and it
  stays reachable even when it lives on a private address.
* `host`: the worker's network namespace, i.e. everything the worker can reach.
  Only useful for debugging a tool.

The worker applies the `internet` rules before it starts, from
`scripts/sandbox_setup.sh` in its command, whatever `SANDBOX_NETWORK` is set
to: that setting only picks the default for runs. They match traffic from the
sandbox subnet only, so the worker keeps its own access to the database, redis
and nats while a run is in progress.

Install-time commands run in the same sandbox, with `internet` access. A
tool's post-install command sees only its own conda environment, read-write;
before it runs, the files the environment shares with conda's package cache
are replaced by copies of their own, so an environment with a post-install
command takes its full size on disk. A database's install command sees only
its staging and config directories, and gets its install variables but none of
the worker's environment.

Creating a conda environment itself (`mamba env create`) still runs on the
worker, as root, so whoever may create or edit tools can run code there through
package install scripts and pip source builds: keep `tools:create` and
`tools:update` for administrators. To narrow what an environment can pull in,
a tool's environment may only use the channels in `CONDA_ALLOWED_CHANNELS`
(default `conda-forge`, `bioconda`, `defaults`), pip installs PyPI packages
only as wheels, and a `git+` pip requirement must start with one of
`PIP_ALLOWED_GIT_SOURCES` (JSON lists in `.env`). A tool that breaks these
rules cannot be saved, and an existing one is refused when it is installed
again; tools already installed keep running.

A tool can override the portal's mode with its own "Network access" setting
(Admin tab of the tool config): *Portal default* follows `SANDBOX_NETWORK`,
*Internet access* forces `internet`, *No internet access* forces `none`. New
tools are offline by default — internet access is granted per tool, never
assumed — and a run refuses to start when its tool asks for `internet` on a
worker without the rules applied.

Whichever mode you use, the neighbouring services are the next line of defence:
Postgres, Redis and NATS all require credentials that are not part of a run's
environment (see [Required Environment Variables](#required-environment-variables)).
Prefer fetching reference data while a tool is installed, or placing it in a
read-only volume, over giving runs network access.

This requires:

* The `worker` service to be privileged (`privileged: true` in `compose.yml`):
  Apptainer needs `SYS_ADMIN` and the loop devices of the host to create the
  container, and inside Docker there is no way around it - a user namespace
  nested in the worker's cannot mount `/proc`, which Apptainer needs, even with
  seccomp and AppArmor relaxed, `/dev/fuse` given and `newuidmap` available. The
  container it creates runs without privileges, as the unprivileged user
  `nobody` (uid 65534) rather than root, with a read-only root filesystem,
  private namespaces and a cleaned environment, so tool code never runs with
  those privileges: the worker itself is the only process that has them. The
  `sandbox-image` service needs them too, because building the image does.
* A sandbox image in the `app-sandbox-data` volume. The `sandbox-image` service
  builds it: it runs once on every `docker compose up`, hands the image over in
  the volume and exits, and the worker waits for it before starting. It compares
  the image's `.sha256` with `backend/container/runtime.def` and skips the build
  when they match, so it does nothing on a stack whose image is already current,
  and rebuilds by itself when the definition changes.

Until the image exists, runs fail with `Sandbox image '/apptainer/runtime.sif'
was not found`. `SANDBOX_ENABLED=false` in `.env` runs tool commands directly on
the worker again (not recommended), and `SANDBOX_IMAGE` points the worker at a
different image, e.g. one pulled from a registry with `apptainer pull`.

Tools that need system packages which are neither in the sandbox image nor in
their conda environment fail at runtime; add them to
`backend/container/runtime.def` and rebuild.

## Local Runner (desktop app)

`Run locally` on a tool page downloads that tool's pack, which runs the tool on
the visitor's own machine instead of on the worker, in a Linux runtime the app
brings itself (no Docker): a Lima VM on macOS, a WSL 2 distro on Windows, and
bubblewrap directly on Linux. The download is
split in two so that the application is paid for once and shared by every tool;
the app itself comes from `Local Runner` in the menu, next to `About`, a page
that explains the flow and offers every platform:

* the **app**, one per host platform (macOS Apple silicon and Intel, Windows and
  Linux), roughly 140 MB (190 MB on macOS, which bundles Lima's `limactl`),
  containing Electron, the renderer and the Python sidecar;
* a **tool pack**, one per tool, a single JSON document of a few kilobytes with
  `tool.json`, `runner.json` (the platform and the Linux runtime's architecture,
  URL and checksum), `environment.yml` when the tool has a conda environment,
  and a README.

The visitor downloads the app once; every later tool is a pack they double-click
(or drop on the app, or import from the tool list). The app keeps the imported
tools under its own data directory — on macOS
`~/Library/Application Support/cpg-runner/tools/<tool id>/` — and starts one
sidecar per tool when that tool is opened. Nothing but the two downloads ever
leaves the machine, and the downloads carry no credentials: the Linux runtime,
the app and the pack are all public, and a pack is the tool's configuration,
which the portal already shows.

`runner:download` is the switch for the portal side of the feature: without it
the menu's `Local Runner` entry and a tool page's `Run locally` button are
hidden, and the page redirects to the tool list. It is not part of the default
`researcher` role — that role is server-managed — so grant it in Access Control
to a role or to a single user; superusers always have it. The permission is
static (`STATIC_PERMISSIONS`), not derived from a route: `runner-pack` and the
app archive stay public because the app has no portal session, and a pack holds
nothing the tool pages do not show.

Three endpoints serve the download, all from `RUNNER_ARTIFACTS_PATH` inside the
backend container, which compose mounts read-only from `RUNNER_ARTIFACTS_DIR`
(`./runner/artifacts` by default):

* `GET /api/v1/runner/app/<platform>` serves the app archive unchanged, with
  `Cache-Control: public, max-age=31536000, immutable` and an ETag, so a browser
  (and any proxy in front of it) downloads one build of it once and reuses it
  for every tool. Platforms are `mac-arm64`, `mac-x64`, `win-x64` and
  `linux-x64`.
* `GET /api/v1/tools/name/<tool>/runner-pack?platform=<platform>` returns the
  pack. It is built in memory from the tool's configuration; no app archive is
  copied or rewritten, which is also why a macOS signature never has to survive
  an append.
* `GET /api/v1/runner/runtime-rootfs/<arch>` serves the Linux root filesystem
  the app extracts before its first run (`linux-arm64` or `linux-amd64`), with
  its checksum in `X-Checksum-SHA256`. It is public and contains no secrets.
* `GET /api/v1/runner/runtime-image/<arch>` serves the same runtime as a Docker
  image for 1.0.x apps, which still run tools in Docker. Packs carry it as
  `runtime_image` only while its checksum file exists.

The artifact directory layout is:

```
runtime/linux-arm64.rootfs.tar.gz          docker export of the runtime image, gzipped
runtime/linux-arm64.rootfs.tar.gz.sha256   lowercase hex, one line, no filename
runtime/linux-amd64.rootfs.tar.gz
runtime/linux-amd64.rootfs.tar.gz.sha256
runtime/linux-arm64.tar          docker save output for 1.0.x apps
runtime/linux-arm64.tar.sha256
runtime/linux-amd64.tar
runtime/linux-amd64.tar.sha256
apps/mac-arm64.zip               signed and notarized electron-builder output
apps/mac-x64.zip
apps/win-x64.zip
apps/linux-x64.zip
```

An app keys its extracted runtime by the archive's checksum, so a new runtime
reaches existing installs as soon as a newly downloaded pack names it.
`RUNNER_ROOTFS_TAG` (`cpg-runner-rootfs:1`) is only a display name.
`RUNNER_RUNTIME_TAG` (`cpg-runner-runtime:1`) is the tag 1.0.x apps load the
Docker image under; bump it when that image changes.

`RUNNER_PUBLIC_BASE_URL` is the origin written into `runner.json` as the runtime
URLs and into the URLs the `/runner/app/<platform>/latest` manifest hands out.
Leave it empty when the backend sees the proxy's `X-Forwarded-Proto` and
`X-Forwarded-Host` headers, which it does behind the bundled Traefik; set it to
something like `https://portal.example.org` when a proxy strips them, otherwise
app installs fail with a download error. The CPG HTTP-only stack
(`docker-compose.httpOnly.yml`) is exactly that case — TLS terminates outside
it and the backend only ever sees plain HTTP — so that compose sets it to
`https://${DOMAIN}` itself. When the variable is missing there, the browser
blocks the app download as mixed content: the manifest names an `http://` URL,
whose redirect to HTTPS an HTTPS page is not allowed to follow.

Until the artifacts exist, the pack download fails with
`Runner artifacts are not configured` (503), since it reads the root filesystem's
checksum; an app archive that was never built makes the `Local Runner` page say
that platform's build is not published, because `GET /runner/app/<platform>`
answers 404 `App not available for <platform>`. Build them once per release:

```
bash runner/runtime/build.sh                     # runtime/linux-{arm64,amd64}.{rootfs.tar.gz,tar}
# Each app must be built on its own OS: the Python sidecar cannot be
# cross-compiled, and a macOS binary shipped in a Linux app fails at startup
# with `Syntax error: "(" unexpected`. build-apps.sh refuses a platform for
# another OS; the release workflow builds each on a matching runner.
bash runner/scripts/build-apps.sh mac-arm64 mac-x64   # on macOS
bash runner/scripts/build-apps.sh linux-x64           # on Linux
bash runner/scripts/build-apps.sh win-x64             # on Windows
```

`runner/runtime/build.sh` pins the `condaforge/miniforge3` base image by digest in
`runner/runtime/image.lock` on its first run and reuses that pin afterwards. It
builds both architectures, which needs QEMU/binfmt on a machine that is not
natively one of them: `docker run --privileged --rm tonistiigi/binfmt --install all`.

A macOS app only opens with a double-click when it is signed with a Developer ID
Application certificate and notarized, which needs an Apple Developer Program
membership. `build-apps.sh` fails a macOS build unless `CSC_LINK` (base64
`.p12`), `CSC_KEY_PASSWORD`, `APPLE_ID`, `APPLE_APP_SPECIFIC_PASSWORD` and
`APPLE_TEAM_ID` are set, so a release cannot ship an app macOS quarantines.
`--allow-unsigned` ad-hoc signs and skips notarization instead, for a manual
build without the secrets; `--unsigned` forces that even when they are set.
Either way macOS only opens such an app via right-click → Open. Windows builds
are unsigned unless `CSC_LINK` and `CSC_KEY_PASSWORD` hold an Authenticode
certificate, so SmartScreen may warn on first start; Linux builds are not
signed.

`.github/workflows/runner-release.yml` runs this on every published release: it
builds the four platforms on matching runners, builds both runtimes with QEMU
on `ubuntu-22.04`, and attaches the archives to the release. The runtime is
only rebuilt when `runner/runtime/` changed since the previous runner release;
otherwise that release's runtime archives are attached again
(`runner/scripts/reuse-release-runtime.sh`). A rebuild is not reproducible, and
a pack pins the checksum of the runtime served when it was downloaded, so
needless rebuilds would break the runtime download of every installed tool.
The portal also sends the served archive's checksum in `X-Checksum-SHA256`,
which apps from 1.0.7 verify against instead of the pinned one. The macOS jobs
need the five signing secrets above as repository secrets. A manual
`workflow_dispatch` run does the same builds without publishing a release and
leaves the archives as workflow artifacts; it also passes `--allow-unsigned`
(and `--unsigned` when its `unsigned` input is checked), so a manual run works
without the signing secrets.

A release tag must name the runner version the app reports, because the
`<platform>.json` the portal announces is written from `runner/package.json`.
Runner releases use a `runner-` tag prefix (`runner-1.0.3`, also accepted as
`runner-v1.0.3`); a `runner-unsigned-` tag (`runner-unsigned-1.0.3`) builds the
macOS apps ad-hoc signed instead, without the signing secrets, and the portal
then serves apps macOS only opens via right-click → Open. The workflow only
builds for those tags and refuses a version mismatch before building anything.
So the order is: bump `runner/package.json`,
commit, then publish a release tagged `runner-1.0.3`; check locally with
`runner/scripts/check-release-version.sh runner-1.0.3`. Portal releases keep
their own tags and do not rebuild the runner.

The portal serves whatever is in `RUNNER_ARTIFACTS_DIR`, so a build is not
linked to a deployment until its archives are placed there. Install a published
release's artifacts on the host:

```
runner/scripts/fetch-release-artifacts.sh                     # latest runner- tag
runner/scripts/fetch-release-artifacts.sh --tag runner-1.0.4  # a chosen release
```

It downloads the release's `<platform>.zip`/`<platform>.json` and runtime
tarballs, verifies the runtime checksums before replacing anything, keeps the
app build it replaces in `apps/previous` (for `GET /runner/app/<platform>/previous`),
and installs the rest in place. The backend reads the directory per request, so
no restart is needed. Pass `--dir` when the compose volume points elsewhere.
Manual workflow runs are not release assets, so this script only handles
published releases; their archives have to be downloaded from the Actions run.

What the app does on the visitor's machine is deliberately unprivileged, and it
needs no Docker. A tool runs in the runtime's root filesystem under bubblewrap:
read-only system, its inputs read-only at `/inputs`, its conda environment at
`/conda/<tool id>`, databases under `/data`, no network unless the run allows
it. Where that Linux comes from depends on the OS:

* **macOS 13 or later**: the app bundles Lima and creates its own small VM
  (Virtualization.framework, Ubuntu 24.04 minimal cloud image) under its data
  directory, sharing the home folder and `/Volumes`. No admin rights. Quitting
  the app stops the VM.
* **Windows**: the app imports the root filesystem as its own WSL 2 distro,
  `cpg-runner`. When WSL itself is off, the app offers to enable it, which asks
  for administrator approval once and needs a restart; that is the only step
  needing admin rights.
* **Linux**: the tool runs on the host. It uses the system `bwrap` or the one in
  the root filesystem; if the distribution blocks unprivileged user namespaces
  (Ubuntu 23.10 or later without a `bwrap` profile), the app says which
  `sysctl` to change.

A run is not capped at its CPU count, unlike Docker's `--cpus`: the count is
what the tool's command is told to use. Runs still end when the app quits.

A tool that reads the reference database (`/DB`) is not runnable locally and the
bundle README says so. A tool's own "Network access" setting travels in its
pack: *No internet access* runs the app's per-run network switch off the first
time the tool is installed, *Internet access* runs it on, and *Portal default*
leaves the app's own choice alone. New tools are offline by default.

Tools added with a 1.x app carry a pack without the Linux runtime. A 2.x app
fetches the same tool and version from the portal again at startup; a tool the
portal no longer offers says to remove it and add it again. Docker images and
volumes a 1.x app left behind are not removed; delete them in Docker Desktop.

## Signup Protection (Cloudflare Turnstile)

The signup form can carry a [Cloudflare Turnstile](https://www.cloudflare.com/products/turnstile)
challenge, which keeps automated signups and bots out. It is off until you
supply keys, so an existing deployment is unaffected:

| Variable | Where | Meaning |
| --- | --- | --- |
| `TURNSTILE_SITE_KEY` | host env, feeding the frontend build arg | the public key the signup form shows |
| `TURNSTILE_SECRET_KEY` | backend env or secret manager | what the backend verifies each token with |
| `TURNSTILE_HOSTNAMES` | backend env react | comma-separated frontend hostnames a token may come from; required once a secret key is set |
| `TURNSTILE_ACTION` | backend env | the action the widget names, `signup` by default |
| `VITE_TURNSTILE_ACTION` | host env, feeding the frontend build arg | the same action on the widget side |

Add a widget at <https://dash.cloudflare.com/> (Turnstile > Add site), give it
every hostname you serve from (including `localhost` and `127.0.0.1` for local
work), then:

```bash
TURNSTILE_SITE_KEY=<site key> docker compose up -d --build frontend
TURNSTILE_SECRET_KEY=<secret key> TURNSTILE_HOSTNAMES=dashboard.example.org \
  docker compose up -d --build backend worker
```

All three live in `.env`, and ship empty so a fresh deployment runs without a
challenge. The site key is public; if your `.env` is committed (it is here),
feed the secret from your deployment environment, your CI secrets, or your
secret manager rather than writing it into the file. Compose also accepts the
three from the shell, so
`TURNSTILE_SECRET_KEY=... TURNSTILE_HOSTNAMES=... docker compose up -d backend worker`
works without touching `.env`.

With a secret key set, `POST /users/signup` refuses a request when the token is
missing or oversized, when Cloudflare rejects it, when Cloudflare cannot be
reached, when the verified `action` is not the one this deployment expects, or
when the verified `hostname` is not in `TURNSTILE_HOSTNAMES` - the door fails
shut rather than open. A production `TURNSTILE_HOSTNAMES` must not contain
`localhost` or `127.0.0.1`.

Cloudflare publishes [testing keys](https://developers.cloudflare.com/turnstile/troubleshooting/testing/)
that answer without a challenge: the always-pass pair is site key
`1x00000000000000000000AA` with secret `1x0000000000000000000000000000000AA`,
and `2x0000000000000000000000000000000AA` always fails. They report
`hostname: example.com`, so local runs pair them with
`TURNSTILE_HOSTNAMES=example.com`.

Only the signup route is guarded; login and password recovery are untouched.

## Run Profiler

While a run works, the worker samples the command's process tree with psutil - CPU percent,
resident memory, process and thread counts, and bytes read and written - and
stores the readings on the run, where the run page charts them. A tool that
shells out to other programs is counted as one run, sandbox or not. The sandbox's
own runtime is skipped: apptainer's starter and the container's init are Go
programs with a handful of threads each, and counting them would describe the
sandbox rather than the tool. The thread count is the OS threads of that tree, so
a command that goes through a shell to start something - a tool with a conda
environment, say, whose activation is prepended - reports one more than the
CPUs it was given; the CPUs a run reserved are the separate `cpus` figure,
and that is the one the run form sets.

| Variable | Default | Meaning |
| --- | --- | --- |
| `RUN_METRICS_INTERVAL` | `5.0` | seconds between readings; `0` turns sampling off |
| `RUN_METRICS_MAX_SAMPLES` | `720` | cap on readings kept per run; the series is halved whenever it passes it, so an hour at the default interval fits, and a long run keeps its shape without growing the row |

Readings live in the `run.metrics` JSON column, so they travel with the run's
history and add nothing to the runs list payload.

## Admin Statistics

The admin dashboard's numbers are generated from the `run` table: the runs a
user owns, with their tools, statuses and timings. A user deleting their runs
takes them out of those numbers with them.

## Public Tool Pages (Prerendering)

Tool pages (`/tools/<name>`) are prerendered into the directory nginx serves, so
crawlers and social scrapers - which never run JavaScript - get each tool's own
title, description, image, canonical URL and a summary listing its versions,
tags, parameters and links (home page, documentation, GitHub repository, DOI,
license and citation). Each file
is the app's own shell, so a browser loads the SPA over it and hydrates: visitors
always read the live catalogue from the API, and adding or editing a tool needs
no rebuild.

The frontend container runs `frontend/scripts/prerender.py` at start and then
every `PRERENDER_INTERVAL_SECONDS` (default 21600, six hours). It writes
`/tools/<name>.html` for every tool name, plus `sitemap.xml` and `robots.txt`,
into `/usr/share/nginx/html`; nginx serves `/tools/<name>` from the matching
`<name>.html` file and falls back to the app for everything else.

| Variable | Default | Meaning |
| --- | --- | --- |
| `PRERENDER_ENABLED` | `true` | `false` skips prerendering altogether |
| `PRERENDER_API_URL` | `http://backend:8000/api/v1` | where the catalogue is read from |
| `PRERENDER_SITE_URL` | - | public origin, e.g. `https://dashboard.example.org`. Without it pages carry no canonical URL and no sitemap is written |
| `PRERENDER_INTERVAL_SECONDS` | `21600` | refresh interval; `0` prerenders once and exits |
| `PRERENDER_SITE_DIR` | `/usr/share/nginx/html` | the served directory |

`compose.yml`, `docker-compose.httpOnly.yml` and `compose.override.yml` set
`PRERENDER_SITE_URL` already. To refresh sooner than the interval, restart the
container or run a single pass:

```bash
docker compose restart frontend
docker compose exec -e PRERENDER_INTERVAL_SECONDS=0 frontend /usr/local/bin/prerender.py
```

## CPUs and Scheduling

Every run reserves a number of CPUs, and the worker only hands out
`TOTAL_CPUS` of them (`0` detects the CPUs available to the worker):

* each tool has `max_cpus` (the most a run of that tool may use) and
  `default_cpus` (used when the user picks nothing),
* each user has `max_cpus`, a limit per job,
* a run may ask for 1 up to `min(tool.max_cpus, user.max_cpus)` CPUs, and gets
  `min(tool.default_cpus, that maximum)` when it asks for nothing,
* a tool that fixes its count, i.e. `min_cpus == max_cpus`, runs with that many
  whatever the user's `max_cpus` says, since it cannot run with fewer. Give such
  a tool a `default_cpus` of the same number and the run form offers no choice,
* when a tool names no `default_cpus`, a run starts at the tool's minimum, plus
  the `cpus_per_file` of each file parameter that names one. A file parameter
  without it adds nothing, so files only scale a default where a tool asks for
  it,
* runs stay `pending` until the CPUs they asked for are free: three runs of 5
  CPUs on a 10 CPU worker start two and leave the third queued until one of
  them finishes,
* each container gets exactly those CPUs through `apptainer exec --cpus N`.

`scripts/sandbox_setup.sh`, which the worker runs before it starts, delegates
the container's cgroup controllers so apptainer can apply that limit (the worker
container has no systemd, and the image sets `systemd cgroups = no`). A worker
started without it fails runs with "This worker cannot limit runs to their CPUs"
instead of running them unlimited.

Existing tools and users start at one and four threads; raise them per tool and
per user, for example with `PATCH /api/v1/tools/{id}` and
`PATCH /api/v1/users/{id}`.

## Continuous Deployment (CD)

You can use GitHub Actions to deploy your project automatically. 😎

You can have multiple environment deployments.

There are already two environments configured, `staging` and `production`. 🚀

### Install GitHub Actions Runner

* On your remote server, create a user for your GitHub Actions:

```bash
sudo adduser github
```

* Add Docker permissions to the `github` user:

```bash
sudo usermod -aG docker github
```

* Temporarily switch to the `github` user:

```bash
sudo su - github
```

* Go to the `github` user's home directory:

```bash
cd
```

* [Install a GitHub Action self-hosted runner following the official guide](https://docs.github.com/en/actions/hosting-your-own-runners/managing-self-hosted-runners/adding-self-hosted-runners#adding-a-self-hosted-runner-to-a-repository).

* When asked about labels, add a label for the environment, e.g. `production`. You can also add labels later.

After installing, the guide would tell you to run a command to start the runner. Nevertheless, it would stop once you terminate that process or if your local connection to your server is lost.

To make sure it runs on startup and continues running, you can install it as a service. To do that, exit the `github` user and go back to the `root` user:

```bash
exit
```

After you do it, you will be on the previous user again. And you will be on the previous directory, belonging to that user.

Before being able to go the `github` user directory, you need to become the `root` user (you might already be):

```bash
sudo su
```

* As the `root` user, go to the `actions-runner` directory inside of the `github` user's home directory:

```bash
cd /home/github/actions-runner
```

* Install the self-hosted runner as a service with the user `github`:

```bash
./svc.sh install github
```

* Start the service:

```bash
./svc.sh start
```

* Check the status of the service:

```bash
./svc.sh status
```

You can read more about it in the official guide: [Configuring the self-hosted runner application as a service](https://docs.github.com/en/actions/hosting-your-own-runners/managing-self-hosted-runners/configuring-the-self-hosted-runner-application-as-a-service).

### Configure GitHub Environments

The deployment workflows use [GitHub Environments](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments) for `staging` and `production`. This enables environment-specific secrets, deployment protection rules (e.g. required reviewers, wait timers), and deployment status tracking.

To configure them, go to your repository's **Settings** > **Environments** and create the `staging` and `production` environments.

### Set Secrets

For each GitHub Environment (`staging` and `production`), configure the required secrets as [environment secrets](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets#creating-secrets-for-an-environment). Environment secrets are preferred over [repository secrets](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets#creating-secrets-for-a-repository) because they are scoped to the specific environment, reducing exposure and aligning with any protection rules you configure.

The current Github Actions workflows expect these secrets:

* `DOMAIN_PRODUCTION`
* `DOMAIN_STAGING`
* `STACK_NAME_PRODUCTION`
* `STACK_NAME_STAGING`
* `EMAILS_FROM_EMAIL`
* `FIRST_SUPERUSER`
* `FIRST_SUPERUSER_PASSWORD`
* `POSTGRES_PASSWORD`
* `REDIS_PASSWORD`
* `NATS_PASSWORD`
* `SECRET_KEY`
* `LATEST_CHANGES`
* `SMOKESHOW_AUTH_KEY`

## GitHub Action Deployment Workflows

There are GitHub Action workflows in the `.github/workflows` directory already configured for deploying to the environments (GitHub Actions runners with the labels):

* `staging`: after pushing (or merging) to the branch `master`.
* `production`: after publishing a release.

Both workflows are associated with their respective GitHub Environments, so deployments will be visible in the repository's **Environments** section and will respect any protection rules you configure.

If you need to add extra environments you could use those as a starting point.

## URLs

Replace `fastapi-project.example.com` with your domain.

### Main Traefik Dashboard

Traefik UI: `https://traefik.fastapi-project.example.com`

### Production

Frontend: `https://dashboard.fastapi-project.example.com`

Backend API docs: `https://api.fastapi-project.example.com/docs`

Backend API base URL: `https://api.fastapi-project.example.com`

Adminer: `https://adminer.fastapi-project.example.com`

### Staging

Frontend: `https://dashboard.staging.fastapi-project.example.com`

Backend API docs: `https://api.staging.fastapi-project.example.com/docs`

Backend API base URL: `https://api.staging.fastapi-project.example.com`

Adminer: `https://adminer.staging.fastapi-project.example.com`
