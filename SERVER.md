# AgentCake on a server

On a server that you control, AgentCake receives the visits of all your website's visitors. It runs there as one
process with one SQLite database.

AgentCake can also run on your computer, as `INSTALL.md` describes. There it records only the visits made on that
computer. Your website's visitors can't reach it, so it receives none of their visits.

Your website can stay on its current host, such as WordPress hosting, Shopify, Wix, Vercel, or AWS, including sites behind
Cloudflare.

By default, the dashboard opens only on the server, at http://127.0.0.1:7878/. From your computer, you open it through
an SSH tunnel. You can also open it at a web address of your own, such as `https://agentcake.example.com`, with an
email address and a password. For details, see [The dashboard](#the-dashboard).

Visitor data goes directly from browsers to your server. The data doesn't pass through a relay, a data tunnel, or a
third party. AgentCake also doesn't send telemetry.

## Two setup options

**Subdomain (default):** Your pages load the page script from a subdomain of your site, such as `cake.example.com`.
A DNS record points the subdomain to your server, where Docker Compose runs AgentCake and Caddy. This option works for
any site that can add a script tag to the head of every page.

**Path of your own site (advanced):** This option is for sites that already have a load balancer or a reverse proxy.
The load balancer or reverse proxy sends two paths of your site, `/cake/cake.js` and `/cake/collect`, to AgentCake. For details, see
[A path of your own site (advanced)](#a-path-of-your-own-site-advanced).

| | Subdomain (default) | Path of your own site (advanced) |
|---|---|---|
| Page script URL | `https://cake.example.com/cake/cake.js` | `/cake/cake.js` on your own site |
| Server software | AgentCake and Caddy | AgentCake |
| Installation | Docker Compose or systemd | Docker Compose or systemd |
| Required setup | One DNS record | Path rules in your load balancer |
| HTTPS certificate | Caddy obtains and renews it automatically | Your load balancer manages the certificate for your domain |
| Dashboard | http://127.0.0.1:7878/ on the server, and optionally a web address such as `https://agentcake.example.com` | http://127.0.0.1:7878/ on the server |
| Dashboard access | Through an SSH tunnel, or at the web address with a password | Through an SSH tunnel |

## How it fits together

```text
a visitor's browser on https://www.example.com, after the visitor agreed to analytics
  |  GET  https://cake.example.com/cake/cake.js
  |  POST https://cake.example.com/cake/collect, every 2 s
  v
DNS: cake.example.com -> your server's IP address (on Cloudflare: DNS only)
  v
your server
  :80, :443        Caddy: gets and renews the certificate; sends only /cake/cake.js and /cake/collect on, with the
                   visitor's address in X-Cake-Client-IP; answers 404 to everything else
                   optional: sends https://agentcake.example.com on to the dashboard listener
  127.0.0.1:8080   AgentCake's public listener: the page script, collect and a health check, under /cake
  127.0.0.1:7878   the local page: dashboard, sessions, replay, settings
  127.0.0.1:7879   optional: the dashboard listener, for the dashboard at a web address, with a password
        ^
        +-- your computer: an SSH tunnel to 127.0.0.1:7878, then http://127.0.0.1:7878/
```

## Install with Docker Compose

To set up the subdomain option, follow these eight steps. You need access to your DNS provider's settings for step 2
and to your website for step 7. Complete the other steps on the server and on your computer.

### 1. Get a server

You can ask a coding agent to create this server. The agent uses your cloud provider's command-line tool and reserves
a static IP address. To learn how the agent does this step, see [`INSTALL.md`](INSTALL.md).

Use a Linux server with 1 vCPU, 1 GB of memory, a 20 to 30 GB persistent disk, and a public IPv4 address. Open
ports 80 and 443 to the internet in the server's firewall. Also open them in your cloud provider's firewall or security
group.

Ports 80 and 443 are for HTTPS. Caddy also uses port 80 to obtain its certificate.

Allow SSH on port 22 only from your own IP address. You can also use your cloud provider's SSH access, such as IAP on
Google Cloud.

Install Docker Engine with its Compose plugin. For the steps for your Linux distribution, see
[Docker's guide](https://docs.docker.com/engine/install/). To run AgentCake without containers, see
[Install with systemd](#install-with-systemd).

### 2. Add a DNS record

You can ask a coding agent to add this record. The agent uses your DNS provider's command-line tool or your browser.
To learn how the agent does this step, see [`INSTALL.md`](INSTALL.md).

In your DNS provider's settings, add one record. Your DNS provider is often your domain registrar.

| Type | Name | Value |
|---|---|---|
| A | `cake` | Your server's public IPv4 address |

If the server has an IPv6 address, also add an AAAA record with the same name. A new record can take from a few minutes
to a few hours to take effect.

- Add this record in your own DNS provider account.
- On Cloudflare, set the record's proxy status to **DNS only** (gray cloud). For details, see
  [Cloudflare's guide](https://developers.cloudflare.com/dns/proxy-status/). Visitors then connect to your server
  directly, and AgentCake receives their real IP addresses.
- You can use a name other than `cake`. Don't use words such as analytics, tracking, stats, telemetry, and metrics.
  Content blockers block subdomains that contain these words.
- For a site without its own domain, such as `you.github.io`, or a site that uses Cloudflare's proxy, see
  [Two special cases](#two-special-cases).

### 3. Copy the release to the server

From your computer, copy the release archive and the checksum file to the server. Both files are in the release assets,
next to the files that `INSTALL.md` downloads:

```sh
scp agentcake-<version>.tar.gz SHA256SUMS <you>@<server>:
```

On the server, check the archive, unpack it, and add your subdomain to the Caddyfile:

```sh
sha256sum -c SHA256SUMS --ignore-missing
tar -xzf agentcake-<version>.tar.gz
cd agentcake-<version>
sed -i 's/^cake\.example\.com {/cake.<your-domain> {/' deploy/Caddyfile
```

Make sure that the check prints `OK`. The release folder contains `docker-compose.yml`, `Dockerfile`, `deploy/Caddyfile`,
`deploy/compose.caddyfile`, `deploy/cake.service`, and the wheel in `dist/`.

The last command replaces `cake.example.com` in `deploy/Caddyfile` with your subdomain. With this file, and the global
options in `deploy/compose.caddyfile`, Caddy does the following:

- Caddy obtains an HTTPS certificate for your subdomain from Let's Encrypt and renews the certificate before it expires.
- Caddy forwards `/cake/cake.js` and `/cake/collect` to AgentCake at `127.0.0.1:8080`.
- Caddy returns a 404 error for all other paths.
- Caddy sends each visitor's IP address to AgentCake in the `X-Cake-Client-IP` header.
- Caddy removes any other `X-Cake-` header from visitor requests.
- Caddy forwards the original `Host`, `User-Agent`, and `Accept-Language` headers, which AgentCake checks.
- Over HTTP/1.1 and HTTP/2, Caddy closes the connection when a client takes more than a minute to send a request's
  headers.
- Over any protocol, Caddy closes the connection when a client takes more than a minute to send a request's body.
- Over any protocol, Caddy closes a connection that stays idle for 5 minutes.
- Caddy reads each upload whole before it forwards it, so a slow upload doesn't hold a connection to AgentCake.
- Over any protocol, AgentCake itself drops a request that arrives too slowly. It allows a minute for the request's
  headers. It allows a minute for the body, plus a second for every 500 bytes that arrive.

The file also holds a block for the dashboard at a web address. The block is off by default. To turn it on, see
[At a web address](#at-a-web-address).

### 4. Start AgentCake

```sh
docker compose pull
docker compose up -d
```

The first command downloads AgentCake's image for this release, `ghcr.io/tartini-ai/agentcake:<version>`, and Caddy's
image. The second command starts two services on the server's host network: `agentcake` and `caddy`. Both services
restart automatically after a reboot.

If the first command can't download AgentCake's image, it ends with an error. For example, a new release's image can
take some minutes to appear. The second command then builds the image on the server from the release folder, which
takes a few minutes.

To check AgentCake's image, or to build it on the server on purpose, see [AgentCake's image](#agentcakes-image).

To check the services, run `docker compose ps`. The `agentcake` service shows `healthy` when its local page responds.

To read their logs, run `docker compose logs agentcake` or `docker compose logs caddy`. Docker keeps at most three log
files of 10 MB for each service. So the logs can't fill the disk. For this, `docker-compose.yml` sets Docker's
json-file log driver. If you set a log driver in Docker's `daemon.json`, edit or remove the `logging` blocks in
`docker-compose.yml`.

With Docker Compose, the `agentcake` commands in this guide use the following alias. Run them from the release folder:

```sh
alias agentcake='docker compose exec agentcake python3 -I -m agentcake'
```

In scripts, use the full command instead of the alias. The same applies to coding agents that run one command
at a time.

### 5. Configure AgentCake

Replace `<your-domain>` with your own domain:

```sh
agentcake config set public_listen 127.0.0.1:8080
agentcake config set path_prefix /cake
agentcake config set trust_lb true
agentcake config set site_domain <your-domain>
agentcake config set public_url https://cake.<your-domain>
agentcake secret init
agentcake config get site_key
docker compose restart agentcake
```

- The public listener listens only on 127.0.0.1, where only Caddy on the same server can reach it.
- Use the site key that `config get site_key` shows in your script tag. Site keys start with `ck_`.
- Your pages might already use a site key from AgentCake on your computer. In this case, run
  `agentcake config set site_key <your-site-key>` before the restart.
- To learn what each setting does, see [Settings](#settings).

### 6. Run doctor

```sh
agentcake doctor
```

Run doctor on the server to test the full setup. Doctor shows one line for each of these checks:

- The subdomain points to this server, not through a CDN.
- The HTTPS certificate is valid.
- The page script at the subdomain comes from this AgentCake server.
- The collect endpoint allows cross-origin uploads from your site's pages.
- Doctor sends a test upload in the same way as your site's pages, and the headers arrive unchanged.
- AgentCake receives each visitor's real IP address.
- The subdomain doesn't open the dashboard.
- AgentCake's memory is well under its limit, and AgentCake hasn't restarted itself lately. See [Memory](#memory).
- AgentCake could classify every session. This line shows only as a WARN, when judging some sessions stopped
  AgentCake again and again. See [Memory](#memory).

Each line shows PASS, WARN, FAIL, or SKIP. A FAIL line also explains how to fix the problem.

With the dashboard at a web address, doctor also checks the dashboard. For these checks, see
[At a web address](#at-a-web-address).

### 7. Add the script tag to every page

```html
<script src="https://cake.example.com/cake/cake.js" data-site="ck_…" defer></script>
```

Replace the subdomain and site key with your own. Add the script tag to the head of every page, just before `</head>`.
If your site asks visitors for consent, load the script only after a visitor agrees to analytics.

For platform-specific instructions, see [Where to add the script tag](#where-to-add-the-script-tag). You don't need to
change anything else on your website, such as its hosting, load balancer, or CDN.

### 8. Open the dashboard

By default, the dashboard opens only on the server. On your computer, open an SSH tunnel to the server:

```sh
ssh -N -o ServerAliveInterval=30 -L 127.0.0.1:7878:127.0.0.1:7878 <you>@<server>
```

Then open http://127.0.0.1:7878/. A visit appears a few seconds after a visitor opens a page with the script tag.

To also open the dashboard at a web address of your own, such as `https://agentcake.example.com`, see
[At a web address](#at-a-web-address). For both options, see [The dashboard](#the-dashboard).

## AgentCake's image

Each release publishes AgentCake's image on GitHub's container registry as `ghcr.io/tartini-ai/agentcake:<version>`,
for 64-bit x86 servers (`linux/amd64`) and 64-bit Arm servers (`linux/arm64`). The tag `latest` names the newest
release. The `docker-compose.yml` of each release names that release's version. Once a version's image is published,
it never changes.

GitHub builds the image from the release folder's `Dockerfile` and the wheel in its `dist/`, after it checks both
against the release's `SHA256SUMS`. Built the way GitHub builds it, a release folder always gives the same image, bit
for bit. The `Dockerfile` names its base image, `python:3.14-slim`, by its digest. The build gives the image, and every
file it adds, the release's time; the base image's files keep their own.

Before GitHub publishes the image, it runs the image on both platforms. It also checks that the image holds every file
of the wheel with the wheel's bytes. Only `RECORD`, the wheel's list of its files, is different, because pip writes it
again when it installs the wheel. GitHub then builds the image a second time, from nothing, and publishes the image
only if both builds have the same digest. GitHub also signs a record of how it built the image, its build provenance.

From 0.6.7 on, each release also publishes the source code of the image's parts whose licences require it, such as the
GPL and the LGPL. It's the image `ghcr.io/tartini-ai/agentcake:<version>-source`. Its folder `/source` holds the source of each of
those Debian packages, at the version in the image, and the source of the image's Python. The file `SOURCES.md` in
that folder lists each file with its SHA-256 hash and the address that it came from. GitHub checks each file against
its hash before it publishes the image. To copy the folder to a computer with Docker, run these commands. The download
is a few hundred MB. The image holds only files, so `none` stands in for the command that `docker create` asks for.
Nothing runs. The last command removes the image once the folder is copied.

```sh
docker create --name agentcake-source ghcr.io/tartini-ai/agentcake:<version>-source none
docker cp agentcake-source:/source agentcake-<version>-source
docker rm agentcake-source
docker image rm ghcr.io/tartini-ai/agentcake:<version>-source
```

To check the image that your server runs:

1. On the server, in the release folder, print the digest of the image that the `agentcake` service runs, and the
   version that the published image carries as a label. The digest identifies the image's exact contents.

   ```sh
   docker image inspect \
     --format '{{index .RepoDigests 0}} {{index .Config.Labels "org.opencontainers.image.version"}}' \
     "$(docker inspect --format '{{.Image}}' "$(docker compose ps -q agentcake)")"
   ```

   The command prints the image's name with its digest, and then the version, such as
   `ghcr.io/tartini-ai/agentcake@sha256:… 0.6.6`. If it prints an error instead, or no version after the digest, the
   server built the image itself, because `docker compose pull` couldn't download it. Step 2 doesn't apply to such an
   image. The check of the release archive against `SHA256SUMS` in [step 3](#3-copy-the-release-to-the-server) covers
   it. To run the published image instead, run `docker compose pull` and `docker compose up -d` in the release folder,
   and start again at step 1.

2. On a computer with the [GitHub CLI](https://cli.github.com/), check the build provenance of that digest. The
   GitHub CLI must be signed in to a GitHub account for this check. Any account works (`gh auth login`).

   ```sh
   gh attestation verify oci://ghcr.io/tartini-ai/agentcake@sha256:<digest> --repo tartini-ai/agent-traffic-analytics \
     --cert-identity https://github.com/tartini-ai/agent-traffic-analytics/.github/workflows/image.yml@refs/tags/v<version>
   ```

   The check passes when this repository's workflow `.github/workflows/image.yml` signed the image's build
   provenance, in its run for the release's tag. The command then exits with status 0. In a terminal, it also prints
   `Verification succeeded!`.

To build the image on the server on purpose, for example if the server can't reach ghcr.io, run this command in the
release folder before `docker compose up -d`:

```sh
docker compose build
```

Docker Compose then uses this image and doesn't download one. The build uses only the `Dockerfile` and the wheel in
`dist/`, and Docker downloads the base image that the `Dockerfile` names by its digest from Docker Hub: the one that
the release was tested with, on whatever day you build. Fixes that Debian and Python publish later come with a new
AgentCake release. This image has a digest of its own, because it carries the time when you built it and none of the
published image's labels. So the provenance check doesn't apply to it; check the release archive against `SHA256SUMS`
instead, as in [step 3](#3-copy-the-release-to-the-server). When you upgrade, build the new release's image the same
way, in place of `docker compose pull`, which would replace it with the published one.

To check that the image your server runs is the one that the release folder builds, build the image again as GitHub
builds it, and compare the digests. The commands below are for a 64-bit x86 server; on a 64-bit Arm server, write
`linux/arm64` wherever they say `linux/amd64`. In the release folder:

1. Print the digest for each platform of the image that your server runs, and its labels. Replace `<digest>` with the
   digest that step 1 of the check above printed after `ghcr.io/tartini-ai/agentcake@sha256:`. If your server built
   its image itself, write `:<version>` in place of `@sha256:<digest>`, to check the published image instead.

   ```sh
   docker buildx imagetools inspect ghcr.io/tartini-ai/agentcake@sha256:<digest>
   docker buildx imagetools inspect ghcr.io/tartini-ai/agentcake@sha256:<digest> \
     --format '{{json (index .Image "linux/amd64").Config.Labels}}'
   ```

   The first command lists a manifest for each platform. The digest is at the end of the `Name:` line above
   `Platform: linux/amd64`. The second command prints the image's labels, such as the release's commit in
   `org.opencontainers.image.revision`.

2. Build the image with the BuildKit version that GitHub uses, the release's time, and the same labels. Replace
   `<commit>` with the commit from step 1.

   ```sh
   docker buildx create --name agentcake-rebuild --driver docker-container \
     --driver-opt image=moby/buildkit:v0.35.1@sha256:baf6138eb8c37644800c7c913fba051e840ebb9ba13eaf92d92ef9a1712d0b4c
   SOURCE_DATE_EPOCH="$(stat -c %Y Dockerfile)" docker buildx build --builder agentcake-rebuild --no-cache \
     --platform linux/amd64 --provenance=false \
     --label org.opencontainers.image.source=https://github.com/tartini-ai/agent-traffic-analytics \
     --label org.opencontainers.image.version=<version> --label org.opencontainers.image.revision=<commit> \
     --label org.opencontainers.image.licenses=MIT \
     --output type=oci,dest=/tmp/agentcake-rebuild.tar,rewrite-timestamp=true \
     --metadata-file /tmp/agentcake-rebuild.json .
   grep containerimage.digest /tmp/agentcake-rebuild.json
   docker buildx rm agentcake-rebuild
   ```

   `stat` reads the time of the `Dockerfile`, which `tar` set to the release's time when it unpacked the archive in
   [step 3](#3-copy-the-release-to-the-server). The check passes when `grep` prints the digest from step 1. Then
   delete the two files in `/tmp`.

## Install with systemd

On a small Linux server, you can use systemd instead of Docker to save memory. AgentCake runs as one systemd
service with the system's `python3`, and Caddy runs as another service.

You need systemd, `python3` 3.11 or newer, and Caddy 2.11.6 or newer. Debian 12 has Python 3.11, and Debian 13 has 3.13.
The server doesn't need pip. Caddy 2.11.6 and newer close an upload that sends nothing for a minute, over HTTP/3 too.
An older Caddy keeps such an upload, and up to 1 MB of it in its memory, for as long as its client stays connected.

Debian 12 and 13 include Caddy 2.6.2, and Debian 13's trixie-backports has 2.11.2. Both are older than 2.11.6. Install
the official Caddy package by following [Caddy's guide](https://caddyserver.com/docs/install#debian-ubuntu-raspbian).

The systemd service is named `cake.service` and runs as the user `cake`. The service stores its data in
`/var/lib/cake`.

Follow steps 1 to 3 above, without installing Docker. Then run these commands in the release folder:

```sh
sudo useradd --system --home-dir /var/lib/cake --shell /usr/sbin/nologin cake
sudo install -d -o cake -g cake -m 700 /var/lib/cake
sudo python3 -I -m zipfile -e dist/agentcake-<version>-py3-none-any.whl /opt/cake/app
sudo install -m 644 deploy/cake.service /etc/systemd/system/cake.service
```

A wheel is a zip file of the package. After you unpack it, `/opt/cake/app/agentcake/__main__.py` runs AgentCake without
any other installation. The service's `ExecStart` runs this file.

With systemd, define this alias for the `agentcake` commands in this guide:

```sh
alias agentcake='sudo -u cake env CAKE_HOME=/var/lib/cake python3 -I /opt/cake/app/agentcake/__main__.py'
```

In scripts, use the full command instead of the alias. The same applies to coding agents that run one command
at a time.

Run the commands from step 5, except the last line. Then start AgentCake:

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now cake
curl -s --retry 5 --retry-connrefused --retry-delay 1 http://127.0.0.1:8080/cake/healthz
caddy version
```

Make sure that `healthz` returns `ok` and that `caddy version` shows v2.11.6 or newer.

Then add AgentCake's site to Caddy. Your Caddyfile, `/etc/caddy/Caddyfile`, keeps what it has. These commands save a
copy of it, put AgentCake's Caddyfile next to it as `agentcake.caddyfile`, and add a line at its end that imports that
file. The last one checks the result as the user `caddy`, which runs Caddy. Run them only once: a second run adds the
line again, and replaces the copy with the changed file. AgentCake's file holds its sites only, and no global options:
it changes nothing for your other sites.

If your Caddyfile imports files by a pattern that matches `/etc/caddy/agentcake.caddyfile`, such as
`import *.caddyfile`, leave out the `sed` command: that pattern already imports AgentCake's file. A pattern for
another folder, such as `import sites-enabled/*`, doesn't.

```sh
sudo cp -p /etc/caddy/Caddyfile /etc/caddy/Caddyfile.before-agentcake-$(date +%F)
sudo install -m 644 deploy/Caddyfile /etc/caddy/agentcake.caddyfile
sudo sed -i '$a import agentcake.caddyfile' /etc/caddy/Caddyfile
sudo -u caddy caddy validate --config /etc/caddy/Caddyfile
```

If `caddy validate` prints `Valid configuration`, load the new settings:

```sh
sudo systemctl reload caddy
```

If it prints an error instead, Caddy keeps running with its current settings. Put your Caddyfile back from the copy,
such as with `sudo cp -p /etc/caddy/Caddyfile.before-agentcake-2026-12-05 /etc/caddy/Caddyfile`. Then fix what the
error names, such as a site of your own with the name of AgentCake's, and run the commands again. If your global
options turn off Caddy's admin endpoint with `admin off`, a reload can't reach Caddy: run `sudo systemctl restart caddy`
instead.

Global options apply to every site of the same Caddy, so AgentCake's file has none, and your Caddy keeps its own. With
Docker Compose, AgentCake's own Caddy has three, in `deploy/compose.caddyfile`. Add one to your global options, in a
`timeouts` block of their `servers` block, only if you want it for all your sites:

- `read_header 1m`: Caddy closes a connection whose request headers take more than a minute to arrive, over HTTP/1.1
  and HTTP/2. This is Caddy's default.
- `read_body 1m`: Caddy cuts off a request whose body, such as an upload, takes more than a minute in all. Without it,
  a client that keeps sending a byte a minute keeps its upload in Caddy's memory, up to 1 MB on AgentCake's site, for
  as long as it goes on. Many such clients can use up the server's memory. Add it, even if this Caddy serves AgentCake
  alone. If a site of yours takes requests whose body can last more than a minute, such as large uploads or streams,
  set it to the longest time those requests need instead.
- `idle 5m`: Caddy closes a connection that waits 5 minutes for its next request. This is Caddy's default.

If you decide not to add AgentCake's site, delete `/etc/caddy/agentcake.caddyfile` after you put your Caddyfile back:
a pattern such as `*.caddyfile` would still import it.

On a new server, your Caddyfile holds only Caddy's example site, `:80`. It shows Caddy's welcome page to anyone who
opens the server's address over HTTP. To remove it, delete that site from `/etc/caddy/Caddyfile`, from `:80 {` to its
`}`. Then check and reload Caddy as above.

Then follow steps 6 to 8.

- City database: By default, AgentCake downloads the city database at its first check. To download the database now,
  run `agentcake lists update`. For more information, see [Location](#location-country-region-and-city).
- Logs: Run `journalctl -u cake` for AgentCake and `journalctl -u caddy` for Caddy. AgentCake logs its listening
  addresses at startup and doesn't log requests.
- Memory: `deploy/cake.service` caps AgentCake and the process it starts for the monthly update together at 600 MB
  (`MemoryMax`), for a server with 1 GB. For what AgentCake does near the limit and how to change it, see
  [Memory](#memory).

To install the wheel in a virtual environment instead of unpacking it, run `sudo python3 -m venv /opt/cake/venv`. On
Debian, run `sudo apt install python3-venv` first. Then run
`sudo /opt/cake/venv/bin/pip install --no-index --no-deps dist/agentcake-<version>-py3-none-any.whl`.

In a drop-in file, `/etc/systemd/system/cake.service.d/wheel.conf`, replace `ExecStart` as shown below. Then run
`sudo systemctl daemon-reload`. The alias becomes
`sudo -u cake env CAKE_HOME=/var/lib/cake /opt/cake/venv/bin/python3 -I -m agentcake`.

```ini
[Service]
ExecStart=
ExecStart=/opt/cake/venv/bin/python3 -I -m agentcake serve
```

## Where to add the script tag

Each platform has one place where you can add code to the head of every page. If you have your site's source code, run
`agentcake setup --print --site` in its folder. The command finds the right file and shows the script tag.

To see what AgentCake needs on each hosting platform and what it costs, see [Hosting reference](docs/hosting.md).

| Your site | Where to add the script tag | Requirements | Source |
|---|---|---|---|
| WordPress | AgentCake's WordPress plugin adds the script tag to every page. Set its AgentCake address to `https://cake.example.com/cake`. You can also add the script tag to your theme's header, before `</head>`. | A plan that lets you add plugins or edit the theme | `edge/wordpress/agentcake/README.md` |
| Shopify | Select Online Store > Themes > Edit code, and then add it to `layout/theme.liquid` before `</head>`. | Checkout pages are separate and don't include the script tag | [Shopify: layouts](https://shopify.dev/docs/storefronts/themes/architecture/layouts) |
| Wix | Select Settings > Custom Code > Add Custom Code, and then add it to all pages in Head. | A published site with a connected domain of your own | [Wix: custom code](https://support.wix.com/en/article/wix-editor-embedding-custom-code-on-your-site) |
| Squarespace | Add it under Code Injection > Header. | A Core, Plus, or Advanced plan. Some older plans also include code injection. | [Squarespace: code injection](https://support.squarespace.com/hc/en-us/articles/205815908) |
| Webflow | Select Site settings > Custom code > Head code, add the script tag, and then publish the site. | A paid Site plan or a paid Workspace | [Webflow: custom code](https://help.webflow.com/hc/en-us/articles/33961357265299-Custom-code-in-head-and-body-tags) |
| A static site (GitHub Pages, Netlify, Cloudflare Pages, plain HTML) | The layout or head template that your site generator shares between pages. For plain HTML, add it to every page. | No other requirements | [GitHub Pages](https://docs.github.com/en/pages/getting-started-with-github-pages/what-is-github-pages) |
| Next.js | The root layout (`app/layout.tsx`) or `pages/_app.tsx` | No other requirements | `agentcake setup --print --site` |
| GoDaddy Websites + Marketing | Not supported. Custom code is limited to a single page section that runs in a separate frame. The page script in this frame can't access the main page. | — | [GoDaddy: HTML section](https://www.godaddy.com/help/add-html-or-custom-code-to-my-site-27252) |

On Wix, Squarespace, Webflow, Shopify, and other hosted builders, AgentCake runs only as the page script. The server
middleware and server logs need access to the site's own server.

## Two special cases

### Sites without their own domain

Some sites don't have their own domain and use an address from their platform, such as `you.github.io` or
`you.vercel.app`. You can't add a DNS record to that address.

Instead, you can use a free name from sslip.io for AgentCake's server. The name contains your server's IP address, with
dashes instead of dots. For example, for a server at `203.0.113.10`, the name is `cake.203-0-113-10.sslip.io`.

sslip.io resolves this name to your server's IP address. You don't need to register a domain or add a DNS record.
Skip step 2.

Replace `203-0-113-10` with your server's IP address in the steps below. In step 3, run this command instead of the
last command:

```sh
sed -i 's/^cake\.example\.com {/cake.203-0-113-10.sslip.io {/' deploy/Caddyfile
```

In step 5, set `site_domain` to your site's address, and set `public_url` to the sslip.io name:

```sh
agentcake config set site_domain you.github.io
agentcake config set public_url https://cake.203-0-113-10.sslip.io
```

Caddy obtains an HTTPS certificate for this name from Let's Encrypt and renews it automatically. In step 7, the script
tag loads the script from `https://cake.203-0-113-10.sslip.io/cake/cake.js`.

Use a static IP address for the server.

If the IP address changes, the name also changes. Update the name in the Caddyfile and in `public_url`, and restart
Caddy and AgentCake. Then update the script tag on your pages.

A third party runs sslip.io as a free service. An sslip.io name has the following risks:

- The operators of sslip.io control the DNS records for your name and can obtain certificates for it. If the service
  is compromised, your pages can load a script from another server.
- A script from another server runs on your pages with the same permissions as your own scripts. AgentCake's masking
  doesn't apply to other scripts.
- This script can read page content, form input, browser storage, and cookies that aren't HttpOnly. It can send this
  data to any server.
- Your pages also send their visit data to that server instead of your AgentCake server.
- Scripts from other services, such as chat widgets, have the same risk.
- This risk doesn't affect your AgentCake server or the data that's stored on it while the dashboard opens only on the
  server. The local page (dashboard, sessions, replay, settings) always listens on 127.0.0.1, at `port` (7878 by
  default).
- The dashboard at a web address can use an sslip.io name too. Then the operators of sslip.io could point that name at
  their own server. Your browser would send them your login when you open the dashboard. They could also show a fake
  login page and take your password. For the dashboard, use a domain that you control.
- If sslip.io is unavailable, browsers can't load the script. Your pages still load, but AgentCake doesn't record
  visits.
- Let's Encrypt limits new certificates across all sslip.io names. If this limit is reached, Caddy might not get a
  new certificate. Without a certificate, browsers can't load the script.

An sslip.io name is suitable for a trial. For production, use a domain that you control, such as `example.net`.

Add the record from step 2 to your domain, and use `cake.example.net` in place of the sslip.io name. When the server's
IP address changes, only the DNS record requires an update.

Use a DNS provider that supports CAA records, such as Cloudflare or Amazon Route 53. Add a CAA record for
`letsencrypt.org` to limit which certificate authorities can issue certificates for your domain.

The collect endpoint accepts uploads from any site. AgentCake uses `site_domain` to decide which visits belong to your
site.

### Sites behind Cloudflare's proxy

You can turn on Cloudflare's proxy (orange cloud) for the AgentCake record. For a request from Cloudflare's published
IP address ranges, AgentCake's site in `deploy/Caddyfile` reads the visitor's IP address from `CF-Connecting-IP`. Each
release includes the current list. Other sites of the same Caddy don't read that header unless their own settings say
so.

Set Cloudflare's SSL/TLS encryption mode to Full (strict).

DNS only is the recommended setting. With DNS only, visitors connect directly to your server. In this case, the list of
Cloudflare's IP ranges doesn't need to be up to date.

If most visitor IP addresses look like Cloudflare's, `agentcake doctor` and the dashboard show a warning ("CDN IP
addresses detected"). In this case, AgentCake doesn't use IP addresses to classify sessions. The warning disappears
within a few sessions after AgentCake receives real visitor IP addresses again.

## What the public listener answers

The setting `public_listen` turns on a second listener. Under `path_prefix` it answers only these, and 404 to anything
else:

| Method | Path | Description |
|---|---|---|
| GET | `/cake/cake.js` | The page script |
| GET | `/cake/c.js` | A shorter URL for the page script |
| POST | `/cake/collect` | Uploads from the page script |
| OPTIONS | `/cake/collect` | A browser's CORS preflight. AgentCake responds with status 204 and sets `Access-Control-Allow-Origin` to the request's origin. |
| POST | `/cake/edge` | Page requests from your web server's log. These requests are signed with the server middleware's secret. For details, see Server logs. |
| GET | `/cake/healthz` | A health check that returns `ok` |

- The dashboard, sessions, replay, settings and the JSON API are never served there, under any path.
- The collect endpoint accepts uploads from any site (CORS). All responses set `Access-Control-Allow-Origin` to the
  request's origin and include `Vary: Origin`. AgentCake also sets these headers when it rejects an upload.
- The collect endpoint doesn't accept cookies.
- AgentCake uses `site_domain` to determine which uploads count as visits to your site. AgentCake keeps uploads from
  other sites but excludes them from the dashboard.
- For other paths, AgentCake doesn't send CORS headers and returns a 404 error to preflight requests.
- Limits, all of them settings: a POST over 1 MB is refused (413) before its body is read (`public_max_body_bytes`); a
  session keeps at most 200,000 replay events (`max_events_per_session`); a session is judged at most every 15 s while
  its visits arrive (`public_judge_interval_ms`), and again when you open the dashboard, the sessions or its replay.
- The public listener answers at most 64 connections at once. It answers any more with status 503 and
  `Retry-After: 5`, and the page script sends that upload again later. The dashboard listener has the same limit.
- A client that sends its request slowly is cut off after 3 minutes at most: 1 for its headers and 2 for its upload.
  Behind Caddy or nginx, a slow upload doesn't hold one of these connections at all. With `deploy/Caddyfile`, Caddy
  reads each upload whole, up to 1 MB, before it forwards it (`request_buffers`). nginx does so by default
  (`proxy_request_buffering`). If you use another proxy, check that it does the same. If you raise
  `public_max_body_bytes`, raise each `request_buffers` line in the Caddyfile to match.
- Caddy keeps each upload in its memory while it reads it, up to 1 MB. Caddy 2.11.6 and newer close an upload that
  sends nothing for a minute, over HTTP/1.1, HTTP/2 and HTTP/3 alike. With Docker Compose, Caddy also closes one that
  takes more than a minute in all (`read_body` in `deploy/compose.caddyfile`). With your own Caddy, that limit is one of
  its global options, which apply to every site of the Caddy: see [Install with systemd](#install-with-systemd).
- AgentCake doesn't limit how many requests one client sends. If you want per-client rate limits, set them in the
  reverse proxy in front of AgentCake. Caddy has no rate limit built in; nginx has `limit_req` and `limit_conn`.

## The dashboard

The dashboard shows the sessions, their replays, and the settings. You can open it in one of two ways.

| | On the server only (default) | At a web address |
|---|---|---|
| How you open it | Open an SSH tunnel, and then open http://127.0.0.1:7878/ | Open `https://agentcake.example.com`, and then log in with your email address and password. The first time, you create the account there. |
| Login | None. Only people who can log in to the server can open it. | The dashboard's account: an email address and a password |
| Login page | None | Anyone on the internet can see it |
| What you add | Nothing | A DNS record, the Caddyfile's dashboard block turned on, two settings, and an account |
| Extra cost | None | None. It uses the same server and the same Caddy. |
| Setup options | Subdomain and path | Subdomain only |

The dashboard at a web address doesn't replace the tunnel. The tunnel still opens the dashboard. You can turn the web
address on or off at any time. Your visits and sessions stay as they are.

The dashboard's dates and times are in AgentCake's time zone. By default, that's the server's own time zone, which is
often UTC. The Trends chart names it, such as "Times in UTC". To see your own time zone, choose it under Time zone in
Settings. You can also run `agentcake config set timezone America/Los_Angeles` with your IANA time zone name.

### On the server only (default)

The local page (dashboard, sessions, replay, settings) always listens on 127.0.0.1, at `port` (7878 by default). No
setting makes it listen anywhere else. It has no login: nothing outside the server can reach it, and anyone who can log
in to the server can open it. From your computer, open a tunnel, then http://127.0.0.1:7878/:

```sh
ssh -N -o ServerAliveInterval=30 -L 127.0.0.1:7878:127.0.0.1:7878 <you>@<server>
gcloud compute ssh <vm> --zone=<zone> --tunnel-through-iap --ssh-flag="-N -o ServerAliveInterval=30 -L 127.0.0.1:7878:127.0.0.1:7878"
```

With `-o ServerAliveInterval=30`, ssh checks the connection every 30 seconds. A tunnel that stops working then closes
after about 90 seconds, instead of hanging.

On Windows, gcloud runs PuTTY, which has no `-o` option: leave out `-o ServerAliveInterval=30`. The tunnel then opens
in a PuTTY window and stays open while that window does.

To open the tunnel again each time it closes, run it in a loop:

```sh
while true; do ssh -N -o ServerAliveInterval=30 -o ExitOnForwardFailure=yes -L 127.0.0.1:7878:127.0.0.1:7878 <you>@<server>; sleep 5; done
```

To stop the loop, press Ctrl+C twice: once to close ssh, and once more within 5 seconds to end the loop.

If 7878 is taken on your computer, pick another port on your side: `-L 127.0.0.1:7979:127.0.0.1:7878`, then
http://127.0.0.1:7979/. With Docker, `docker-compose.yml` runs AgentCake on the server's host network. This way, the
tunnel can reach the local page. On a separate Docker network, 127.0.0.1 would refer to the container itself.

### At a web address

You can also open the dashboard at a web address of your own, such as `https://agentcake.example.com`, from any
browser. Anyone on the internet can see its login page. Only the dashboard's account opens the dashboard.

This option needs the subdomain option, with Caddy on the server. With the path option, use the tunnel.

The dashboard gets a subdomain of its own, such as `agentcake.example.com`. Browsers keep the dashboard's pages and its
login cookie to its own name. So a script on your website can't read the dashboard or its login. The subdomain that receives visits,
such as `cake.example.com`, never opens the dashboard.

Let's Encrypt publishes each certificate that it issues in public logs. So the dashboard's name becomes public as soon
as Caddy obtains its certificate. Expect people to try passwords from the first day.

Until an account is set up, the dashboard's page asks for one, as PostHog asks its first user to sign up. Whoever opens
it first creates the account and opens the dashboard. Programs that read the certificate logs can open it before you do.
So open it and create your account right after you restart AgentCake and Caddy in step 4.

To turn it on, follow these steps. Run steps 2 to 6 on the server, in the release folder.

1. Add a DNS record for the dashboard's name, such as `agentcake`, with the same address as the record for your
   subdomain, such as `cake`. On Cloudflare, set it to DNS only. Otherwise, Cloudflare can read the dashboard and its
   password. Behind Cloudflare's proxy, the dashboard would also count failed login attempts by Cloudflare's
   addresses, not by each visitor's. With an sslip.io name, such as `agentcake.203-0-113-10.sslip.io`, skip this
   step. Before you use one, read its risks in [Sites without their own domain](#sites-without-their-own-domain).
2. Add the dashboard's name to `deploy/Caddyfile`, and turn on its block:

   ```sh
   sed -i -e 's/^#dashboard [^ ]* {/#dashboard agentcake.<your-domain> {/' -e 's/^#dashboard //' deploy/Caddyfile
   ```

   With systemd, run it on the file that Caddy reads instead:

   ```sh
   sudo sed -i -e 's/^#dashboard [^ ]* {/#dashboard agentcake.<your-domain> {/' -e 's/^#dashboard //' /etc/caddy/agentcake.caddyfile
   ```

   If AgentCake's site is in `/etc/caddy/Caddyfile` itself, as older releases installed it, run the command on that
   file.

   The block sends requests for that name to AgentCake's dashboard listener, at `127.0.0.1:7879`. Caddy adds each
   visitor's IP address in the `X-Cake-Client-IP` header. AgentCake counts failed login attempts by that address.
3. Set the two settings:

   ```sh
   agentcake config set dashboard_listen 127.0.0.1:7879
   agentcake config set dashboard_url https://agentcake.<your-domain>
   ```

4. Restart AgentCake and Caddy. With Docker Compose, run `docker compose restart agentcake caddy`. With systemd, run
   `sudo systemctl restart cake`, and then check Caddy's settings:

   ```sh
   sudo -u caddy caddy validate --config /etc/caddy/Caddyfile
   ```

   Once it prints `Valid configuration`, run `sudo systemctl reload caddy`, or `sudo systemctl restart caddy` if your
   global options have `admin off`.
5. Right away, open `https://agentcake.<your-domain>` in your browser, and create your account there: your email
   address and a password. Creating it logs you in.
6. Run `agentcake doctor`.

#### The account

The dashboard at a web address has one account: an email address and a password. Only the site owner creates it. A
coding agent never opens the dashboard's page or creates the account for you. It tells you to open the page at once.

- The first time anyone opens the dashboard's page, it asks for an email address and a password. If this AgentCake
  isn't registered yet, the same form registers it, as the local page does. Creating the account logs you in.
- You log in with that email address and password. You type the password once. To check what you typed, select the
  eye button in the field.
- The password needs at least 15 characters. It can't be one character repeated. It can't contain AgentCake's name,
  your site's domain, or the dashboard's name.
- Once an account is set up, the page can't create another one. It asks you to log in instead.
- If the page asks you to log in and you never created an account, someone else created it first. Set a new password
  on the server right away. That ends their login.
- To change the password, use **Change password** in Settings. It asks for the current password. Your browser stays
  logged in, and every other browser is logged out.
- If you forget the password, set it again on the server. On the login page, **Forgot password?** shows how.

To set the password again on the server:

- Run this command in a terminal:

  ```sh
  agentcake dashboard password
  ```

- It shows the account's email address. Press Enter to keep it, or type a new one. Then it asks for the new password
  twice and doesn't show it.
- It doesn't read the password from an argument, a variable, or a pipe. So the password stays out of your shell's
  history.
- From your computer, connect with `ssh -t <you>@<server>`, and then run the command.
- With Docker Compose, the full command is `docker compose exec agentcake python3 -I -m agentcake dashboard password`.
  Run it in the release folder.
- With systemd, the full command is
  `sudo -u cake env CAKE_HOME=/var/lib/cake python3 -I /opt/cake/app/agentcake/__main__.py dashboard password`.
  `sudo` might first ask for your own password on the server. Then the command asks for the email address and the new
  dashboard password.
- The command needs both settings from step 3, and follows the same rules as the page. It doesn't ask for the current
  password: only someone who can run commands on the server can run it.
- The new password works at once, even while AgentCake runs.

#### Logging in

- A login lasts 14 days. Using the dashboard doesn't extend it.
- **Log out** in the dashboard ends that login.
- Setting the password again ends every login. Changing it in Settings ends every login except yours.
- After 5 failed login attempts in a row from one IP address, that address waits 15 minutes. A wrong email address
  counts as a failed attempt, and so does a wrong current password in Settings. The login page doesn't say which one
  was wrong.
- After 100 failed login attempts in a row from anywhere, logging in closes. Anyone on the internet can cause this on
  purpose. To open it again, set the password again on the server. The tunnel still opens the dashboard.
- **Delete all data** in Settings doesn't delete the account or the logins. To delete them, turn off the dashboard at a
  web address.
- If this AgentCake isn't registered when you log in, the dashboard asks you to register, as the local page does.

#### What the dashboard listener answers

- It answers only requests for the name in `dashboard_url`. AgentCake refuses a request for any other name.
- The dashboard's page files load without a login, so that the login page can show. The data in them needs a login,
  such as the sessions, the replays, and the settings.
- Until an account is set up, its page asks for one. Whoever opens it first creates it.
- It accepts changes only from the dashboard's own page.
- It doesn't serve the page script or the collect endpoint. It also doesn't serve the local page's stop command or its
  health check.
- Each response carries security headers. `Strict-Transport-Security` keeps browsers on HTTPS for a year.
  `Content-Security-Policy` lets only the dashboard's own scripts run. `X-Frame-Options` stops other sites from showing
  the dashboard in a frame. Responses with data aren't cached.
- You can't change some settings at the web address, such as `public_listen` and both dashboard settings. Change them
  on the server with `agentcake config set`.

With the dashboard at a web address, `agentcake doctor` also checks these:

- Both settings are set correctly.
- An account is set up, with an email address. Until one is, doctor warns you to open the dashboard's address and
  create it.
- The dashboard's name has a DNS record, and its HTTPS certificate is valid.
- `http://` at that name redirects to `https://`.
- Without a login, the dashboard's API answers with HTTP 401.
- Each response has all the security headers.
- Logging in is open. Doctor warns at 20 or more failed login attempts in a row.

Doctor never logs in. It doesn't know the password, and it doesn't show the email address.

The dashboard at a web address shows the same as the local page. A replay shows what your pages showed, such as the
names and addresses on an order page. To hide them in new recordings, use **Mask elements** in Settings. Don't use
the dashboard's password anywhere else. For what AgentCake keeps and logs about logins, see
[Opening the dashboard at a web address](PRIVACY.md#opening-the-dashboard-at-a-web-address-optional).

To turn it off:

1. Empty both settings, and then restart AgentCake. This deletes the account and every login.

   ```sh
   agentcake config set dashboard_listen ""
   agentcake config set dashboard_url ""
   ```

2. Turn off the dashboard's block. With Docker Compose, run this in the release folder, and then run
   `docker compose restart caddy`:

   ```sh
   sed -i -e '/^agentcake\.[^ ]* {/,/^}/s/^/#dashboard /' deploy/Caddyfile
   ```

   With systemd, run it on the file that Caddy reads instead, and check Caddy's settings:

   ```sh
   sudo sed -i -e '/^agentcake\.[^ ]* {/,/^}/s/^/#dashboard /' /etc/caddy/agentcake.caddyfile
   sudo -u caddy caddy validate --config /etc/caddy/Caddyfile
   ```

   Once it prints `Valid configuration`, run `sudo systemctl reload caddy`, or `sudo systemctl restart caddy` if your
   global options have `admin off`.
3. You can keep or delete the DNS record. Without the block, the name doesn't open the dashboard.

If you turn it on again later, it has no account. As the first time, whoever opens it first creates it. So open it and
create your account right after you restart AgentCake and Caddy.


## Firewall

| Port | Subdomain | Path of your own site |
|---|---|---|
| 80, 443 | Open to everyone (Caddy) | No rule needed |
| 22 (SSH) | Only you | Only you, through IAP on Google Cloud |
| 8080 (public port) | Closed | Only your load balancer |
| 7878 (local page) | Closed | Closed |
| 7879 (dashboard listener) | Closed. Only Caddy on the server connects to it. | Not used |

A closed port listens only on 127.0.0.1. Computers outside the server can't connect to a closed port. The dashboard at
a web address needs no new open port: Caddy receives its requests on port 443. To set up the load
balancer rules, see [Firewall for the path option](#firewall-for-the-path-option).

Each release includes the name lists and published ranges. To check their date, run `agentcake lists`. AgentCake
downloads newer lists and the city database over HTTPS once a month.

These downloads use only the public addresses in `agentcake/data/lists/sources.json` and `agentcake/data/geo.json`.
They don't include any visitor data.

To turn them off, set `lists_auto_update` to `false`. To download them at any time, run `agentcake lists update`. For
more information, see [Location](#location-country-region-and-city).

Caddy connects to Let's Encrypt to obtain its certificate.

## Settings

Run these commands on the server with the `agentcake` alias for your setup option. After you change a setting, restart
AgentCake with `docker compose restart agentcake` or `sudo systemctl restart cake`.

| Setting | Value for a subdomain | Description |
|---|---|---|
| `public_listen` | `127.0.0.1:8080` | The public listener's address and port. If this setting is empty, server mode is off. The setting is empty by default. If you use the path option, set it to `0.0.0.0:8080` so that your load balancer can reach the public listener. |
| `path_prefix` | `/cake` | The path that the public listener uses. To choose one, see Path rules. |
| `public_url` | `https://cake.example.com` | The address where browsers reach AgentCake on a subdomain. The script tag, doctor, and the setup page use this address. If this setting is empty, AgentCake uses the path option. The setting is empty by default. |
| `dashboard_listen` | `127.0.0.1:7879`, for the dashboard at a web address | The address and port of the dashboard listener. Only Caddy on the same server connects to it. The address must be 127.0.0.1 or [::1]. Set it together with `dashboard_url`. If both settings are empty, the dashboard opens only on the server. Both are empty by default. |
| `dashboard_url` | `https://agentcake.example.com` | The address where browsers open the dashboard: `https://` and a name, without a path or a final `/`. Set it together with `dashboard_listen`. |
| `trust_lb` | `true` | If this setting is on, AgentCake reads the visitor's IP address from headers that Caddy or your load balancer sets on the public listener. Off by default. |
| `proxy_hops` | `0` (default) | This setting applies only to the path option. The number of proxies in front of AgentCake that add an address to `X-Forwarded-For`. AgentCake counts that number of entries from the right to find the visitor's address. If the value is 0, AgentCake reads only `X-Cake-Client-IP`. |
| `site_key` | Created on first use | The key in your script tag. The collect endpoint rejects any other key. |
| `site_domain` | `example.com` | Your site's domain. The dashboard uses this domain as its title. The domain also determines which uploads count as visits to your site. AgentCake keeps uploads from other sites but excludes them from the dashboard. |
| `port` | `7878` (default) | The port of the local page, which always uses 127.0.0.1. |
| `budget_mb` | See Disk budget | The disk budget for the database and the replay chunks, in MB. |
| `auto_free` | `true` (default) | When this setting is on and less than 10% of the budget is left, AgentCake deletes the oldest session replays first. AgentCake treats replays of all session types the same way. |
| `disk_min_free_mb` | `10240` (default) | The amount of disk space to keep free. When free disk space falls below this amount, AgentCake stops storing new replays and keeps the existing ones. AgentCake resumes storing replays when enough space is available. For details, see Disk budget. |
| `retention_days` | `0` (default) | The number of days that AgentCake keeps sessions. If you set the value to 30 or 90, AgentCake deletes whole sessions after 30 or 90 days. By default, the value is 0 and AgentCake keeps all sessions. |
| `timezone` | For example, `America/Los_Angeles` | The IANA time zone for the dashboard's dates and times. If it's empty (the default), the dashboard uses the server's time zone. |
| `lists_auto_update` | `true` (default) | When this setting is on, AgentCake downloads the latest name lists, published ranges, and city database once a month. When it's off, AgentCake downloads them only when you run `agentcake lists update`. |
| `public_max_body_bytes` | `1000000` (default) | The maximum size, in bytes, of a POST request that the public listener reads. |
| `max_events_per_session` | `200000` (default) | The maximum number of records that a session keeps in each stream (replay, raw input, and signals). AgentCake counts any additional records but doesn't store them. |
| `public_judge_interval_ms` | `15000` (default) | The minimum time between two classifications of a session that is sending data. |
| `ip_salt_days` | `30` (default) | The number of days before AgentCake replaces the salt that it uses to hash visitor IP addresses. |
| `token_max_age_ms` | `900000` (default) | The maximum age of a server middleware token. AgentCake rejects older tokens. |

`agentcake config get` prints every value in use; `agentcake/defaults.json` lists every setting with its default and
what it does.

## The page script on your site

Use the script tag from step 7 with your site key. To see the site key, run `agentcake config get site_key`. Add the
script tag to your pages after a visitor agrees to analytics in your consent banner.

If you use the path option, the script tag loads the page script from your own site:

```html
<script src="/cake/cake.js" data-site="ck_…" defer></script>
```

When a visitor declines later, call `window.cake.stop()`: recording and sending stop, and the visit id, the visitor id
and its identify hash are forgotten.

If your site has sign-in, it can have each signed-in visitor counted once across browsers and devices: call
`window.cake.identify(user.id)` after they sign in, with an internal ID that is hard to guess (not an e-mail address or
a number that counts up), and `window.cake.reset()` when they sign out. The browser sends only a SHA-256 hash of your
site key and the ID ([`PRIVACY.md`](PRIVACY.md), "Counting a signed-in visitor once").

## A path of your own site (advanced)

Use this option if your site already has a load balancer or a reverse proxy in front of it. With this option, the page
script loads from a path on your own domain, such as `https://example.com/cake/cake.js`.

Your load balancer forwards two paths of your site to AgentCake. This option doesn't require a DNS record or Caddy.
Install AgentCake as described above, and then do the following:

- With Docker Compose, run `docker compose up -d agentcake` to start AgentCake without Caddy.
- With systemd, skip the Caddy steps.
- Set `public_listen` to `0.0.0.0:8080` so that your load balancer can reach the public port. Leave `public_url`
  empty. The other settings are the same as in step 5:

```sh
agentcake config set public_listen 0.0.0.0:8080
agentcake config set path_prefix /cake
agentcake config set trust_lb true
agentcake config set site_domain example.com
```

### Path rules

In your load balancer, send exactly these paths on your site's host to the public port of the AgentCake server, and
leave every other path as it is:

```text
/cake/cake.js
/cake/collect
```

Add `/cake/c.js` only if your pages load the script by that name. The health check goes straight to the server
(`/cake/healthz` on the public port, 200 when it is up) and needs no path rule, and so does `/cake/edge`: the log import
sends to the public port from the load balancer's own machine (Server logs, below). With these rules, `/cake/` and every
other path under it stay your site's own pages, so the dashboard is out of the internet's reach twice over: the load
balancer never forwards it, and AgentCake never serves it publicly.

Choose the path (`path_prefix`) as a path of your own site that says nothing about tracking: `/cake` is fine. Content
blockers already block some AgentCake uploads under `/api`, `/analytics`, or `/stats`. For example, EasyPrivacy has the
rules `/api/collect|`, `/analytics/collect?`, and `/stats/collect?`.

Content blocker lists also target words such as analytics, tracking, telemetry, stats, and metrics. PostHog's guides to serving its script through your own domain give the same
advice for [paths](https://posthog.com/docs/advanced/proxy/cloudflare) and
[subdomains](https://posthog.com/docs/advanced/proxy/managed-reverse-proxy).

Keep the original `Host` header. Agents that sign their requests include your site's host name in the signature.
AgentCake verifies the signature against this host name.

Google Cloud's load balancer and Caddy keep the original header. By default, nginx and Apache replace it, so configure
them as the following examples show.

Google Cloud, global external Application Load Balancer: a path matcher for your site's host in the URL map.

```yaml
pathMatchers:
- name: example-com
  defaultService: <your site's backend service>
  pathRules:
  - paths: [/cake/cake.js, /cake/collect]
    service: <AgentCake's backend service>
```

Configure AgentCake's backend service to use HTTP and an instance group with the named port 8080. Use `/cake/healthz` on
port 8080 as its health check. Add the headers in the next section as custom request headers.

Turn off request logging for this backend service. Otherwise, the log stores each visitor's IP address with every
request. Each visitor sends a collect request every 2 seconds.

If nginx runs in front of your site, add the following lines to your site's `server` block:

```nginx
location ~ ^/cake/(cake\.js|collect)$ {
    proxy_pass http://192.0.2.10:8080;                # the AgentCake server's public listener
    proxy_set_header Host $http_host;                 # your site's own name and port, which signed requests sign
    proxy_set_header X-Cake-Client-IP $remote_addr;
    proxy_set_header X-Cake-Proto $server_protocol;
    proxy_set_header X-Cake-JA4 "";                   # nginx knows no TLS fingerprint: an empty value drops a visitor's own
    client_max_body_size 1m;
}
```

nginx reads each upload whole before it forwards it (`proxy_request_buffering`, on by default), so a slow upload
doesn't hold a connection to AgentCake. Keep that setting on.

If nginx receives requests directly from visitors, `$remote_addr` contains each visitor's IP address. If a CDN or
another proxy is in front of nginx, `$remote_addr` contains the address of that proxy. In this case, make these changes:

- Set `X-Cake-Client-IP` to `""`.
- Add `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`.
- Set `proxy_hops` to `2` to account for both the CDN and nginx. For more information, see
  [Which headers AgentCake trusts](#which-headers-agentcake-trusts).

If Apache is in front of your site, enable `mod_proxy_http` and `mod_headers`. Then add these lines inside your site's
`VirtualHost`:

```apache
ProxyPreserveHost On
ProxyPass "/cake/cake.js" "http://192.0.2.10:8080/cake/cake.js"
ProxyPass "/cake/collect" "http://192.0.2.10:8080/cake/collect"
RequestHeader set X-Cake-Client-IP "expr=%{REMOTE_ADDR}"
RequestHeader set X-Cake-Proto "expr=%{SERVER_PROTOCOL}"
RequestHeader unset X-Cake-JA4
```

If Apache receives requests directly from visitors, `REMOTE_ADDR` contains each visitor's IP address. If a CDN is in
front of Apache, `REMOTE_ADDR` contains the CDN's address.

In this case, unset `X-Cake-Client-IP` and set `proxy_hops` to `2`. Apache automatically adds the CDN's address to
`X-Forwarded-For`.

For AWS CloudFront, create a behavior for the path pattern `/cake/*` with the AgentCake server as its origin. For
**Allowed HTTP methods**, choose **GET, HEAD, OPTIONS, PUT, POST, PATCH, DELETE**. The page script uses POST to send
data to `/cake/collect`. If POST isn't allowed, CloudFront rejects each upload with HTTP status 403.

For **Origin domain**, enter a public DNS name for the server, not an IP address. The public port uses plain HTTP, so
set **Protocol** to **HTTP only** and **HTTP port** to `8080`. Requests from CloudFront to the server aren't encrypted
and travel over the internet.

Create an origin request policy for this behavior. For **Headers**, include all viewer headers except
`X-Cake-Client-IP`, `X-Cake-JA4`, and `X-Cake-Proto`. In the CloudFront API, this header behavior is `allExcept`. For
more information, see
[OriginRequestPolicyHeadersConfig](https://docs.aws.amazon.com/cloudfront/latest/APIReference/API_OriginRequestPolicyHeadersConfig.html).
AgentCake trusts these three headers from a load balancer, so CloudFront must not forward what a visitor sends in them.

Without such a policy, CloudFront removes `Accept-Language` before the request reaches AgentCake. CloudFront also
replaces `User-Agent` and `Host`.

Don't use the managed policies **AllViewer** and **AllViewerExceptHostHeader**. They also forward a visitor's own
`X-Cake-` headers. Don't use **UserAgentRefererHeaders** either. This policy removes the `Signature` headers, so
AgentCake can't verify signed agents.

CloudFront also forwards every header in the behavior's cache key. Keep the `X-Cake-` headers out of its cache policy
too.

If your origin answers only to its own host name, also leave out `Host`. CloudFront then sends the origin's name. As a
result, `agentcake doctor` reports a changed `Host`. AgentCake still verifies signed agents, because it also checks
their signatures against `site_domain`.

With CloudFront's default settings, AgentCake doesn't classify human visitors as agents. The session page lists the
missing `Accept-Language` header as a weak signal. A proxy in front of AgentCake might have removed this header.

CloudFront doesn't set any `X-Cake-` header. Set `proxy_hops` to `1`. If an Application Load Balancer is behind
CloudFront, set `proxy_hops` to `2`.

With Cloudflare's proxy, you need a Worker to send a path of your site to another server. A subdomain doesn't need a
Worker.

### Which headers AgentCake trusts

AgentCake trusts only the headers in the following table. AgentCake trusts these headers only when all of the following
conditions are met:

- The request arrives on the public listener.
- The `trust_lb` setting is on.
- Your load balancer sets the headers.

| Header | Google Cloud custom request header | What AgentCake keeps |
|---|---|---|
| `X-Cake-Client-IP` | `X-Cake-Client-IP:{client_ip_address}` | The location (see [Location](#location-country-region-and-city)). The published range that contains the address. Whether the address belongs to iCloud Private Relay, a CDN, or a cloud provider. `agentcake/data/lists/ip_ranges.json` lists the ranges that AI, search, CDN, and cloud companies publish. A salted hash of the address and a salted hash of its /24 or /48 network. The `ip_salt_days` setting sets how many days AgentCake uses each salt. AgentCake doesn't store the address itself. |
| `X-Cake-JA4` | `X-Cake-JA4:{tls_ja4_fingerprint}` | The TLS fingerprint, shown on the session page |
| `X-Cake-Proto` | `X-Cake-Proto:{client_protocol}` | The HTTP version, shown on the session page |

```sh
gcloud compute backend-services update <AgentCake's backend service> --global \
  --custom-request-header='X-Cake-Client-IP:{client_ip_address}' \
  --custom-request-header='X-Cake-JA4:{tls_ja4_fingerprint}' \
  --custom-request-header='X-Cake-Proto:{client_protocol}'
```

- AgentCake looks up the country, region, and city from the IP address. You can remove the headers that earlier
  versions used: `X-Cake-Region`, `X-Cake-Subdivision`, and `X-Cake-City`.
- Most load balancers can't set `X-Cake-Client-IP`. Instead, they add the visitor's IP address to `X-Forwarded-For`.
  Examples include AWS's Application Load Balancer and CloudFront, Vercel, and Heroku.
- Set `proxy_hops` to the number of these proxies. Each proxy adds the sender's address to the end of the
  header. To find the visitor's address, AgentCake counts `proxy_hops` entries from the right.
- AgentCake doesn't use the leftmost entry. A visitor can set this entry to any value.
- AgentCake ignores the `Forwarded` and `X-Real-IP` headers. When `proxy_hops` is above 0, AgentCake doesn't read
  `X-Cake-Client-IP`.
- If a request has fewer entries than the `proxy_hops` value, AgentCake doesn't use any address from the request. Some
  proxies add a port number to an entry. AgentCake removes this port number.
- AgentCake can trust these headers only when two conditions are met. Your load balancer sets or empties each of them on every request it
  forwards: Google Cloud's custom request headers replace a header of the same name that a client sent, and a header
  that a load balancer neither sets nor empties passes through from the visitor unchanged. And the firewall lets only
  the load balancer reach the public port, so that nobody can connect directly with headers of their own.
- Turn on `trust_lb` only if your load balancer meets both conditions. When `trust_lb` is off, AgentCake doesn't store
  the location, range, JA4, or protocol.
- Without `trust_lb`, AgentCake gets no visitor address from new uploads. For those visits, the Geography table shows
  only time zones and languages. AgentCake keeps neither an address hash nor a network hash from those uploads, and
  doesn't record whether the visitor's address belongs to a relay, a CDN or a cloud provider. It also can't check their
  addresses against published IP ranges, so it can't confirm a name that way or show the company behind an unnamed
  agent. `agentcake logs import` can't match your web server's log lines to those visits. The server middleware's token
  also can't show whether an upload came from the same network as the page request.
- If your load balancer doesn't provide the TLS fingerprint, set `X-Cake-JA4` to an empty value.
- The address is looked up and dropped: it is not stored, not logged and not shown.

### Firewall for the path option

| Port | Who may connect | Google Cloud |
|---|---|---|
| the public port, 8080 | the load balancer only: its proxies and health checks | `35.191.0.0/16` and `130.211.0.0/22` |
| 22, SSH | you; on Google Cloud, IAP only | `35.235.240.0/20` |
| 7878 | nobody: it listens on 127.0.0.1 | no rule |

```sh
gcloud compute firewall-rules create agentcake-from-lb --network=default --direction=INGRESS --action=ALLOW \
  --rules=tcp:8080 --source-ranges=35.191.0.0/16,130.211.0.0/22 --target-tags=agentcake
gcloud compute firewall-rules create agentcake-ssh-from-iap --network=default --direction=INGRESS --action=ALLOW \
  --rules=tcp:22 --source-ranges=35.235.240.0/20 --target-tags=agentcake
```

The first two ranges are where Google's global external Application Load Balancer and its health checks connect from;
the third is IAP's TCP forwarding. On another host, do the same with its firewall: the load balancer's address to the
public port, SSH from where you connect, nothing else.

The server doesn't need an external IP address for incoming connections. The load balancer reaches the server at its
internal IP address, and you connect through IAP.

However, the server needs outbound internet access, through an external IP address or NAT, such as Cloud NAT on Google
Cloud. Docker uses this access to download AgentCake's image from ghcr.io, or, when the server builds that image
itself, its base image from Docker Hub. AgentCake uses it to download the lists and the city database once a month.

If your server runs on AWS behind CloudFront, use its security group as the firewall. Allow the public port only from
the AWS-managed prefix list `com.amazonaws.global.cloudfront.origin-facing`.

## The server middleware

Optional. Your site's server can tell AgentCake what only it saw of a page's request, such as the request's headers and
an agent's signature. It signs a token for each page, `Server-Timing: cake;desc="c1.<payload>.<mac>"` (HMAC-SHA256 with
the secret in `srv_secret`); the page script forwards it; AgentCake accepts each token once, within 15 minutes, and
shows it on the replay page under "Server middleware". For a Node site, `edge/node/` is that middleware (its README says
how to add it). The `agentcake secret init` command in step 5 creates the secret. Hand it to your site's server through
a pipe, never by pasting it; for example, from your computer into Google Cloud's Secret Manager:

```sh
gcloud compute ssh <vm> --zone=<zone> --tunnel-through-iap \
  --command 'sudo -u cake env CAKE_HOME=/var/lib/cake python3 -I /opt/cake/app/agentcake/__main__.py secret print' \
  | gcloud secrets versions add <your secret> --data-file=-
```

With Docker Compose, use `docker compose exec -T agentcake python3 -I -m agentcake secret print` instead. Run this
command in the release folder on the server.

## Server logs

Optional, for a site without the middleware. nginx, Apache and Caddy write every page request into their access log,
with some of what only the server sees: an agent's Web Bot Auth signature, the browser's `Sec-Fetch-*` headers.
`agentcake logs import` reads such a log where it lies and sends its page requests to AgentCake, which matches each
one to the visit it opened and keeps what it says with that visit, as it keeps a page's token.

1. Log the recommended format. AgentCake reads nginx's and Apache's combined format too, but combined has no Host,
   no `Accept-Language`, no `Sec-Fetch-*`, no `Sec-Purpose` and no signature headers, and its time is in whole
   seconds. `docs/nginx.conf.example`, `docs/apache.conf.example` and `docs/Caddyfile.example` hold the lines to add,
   and so does this command:

```sh
agentcake logs formats
```

   The nginx and Apache formats that AgentCake recommended up to 0.6.4 have no `Sec-Purpose`. Caddy's JSON log
   already has every header. If a log filter of yours deletes `Sec-Purpose`, AgentCake reads each page request as sent
   without it. Upgrade AgentCake on your AgentCake server first, and then on the machine that runs `agentcake logs
   import`. An earlier server doesn't keep `Sec-Purpose`, and an earlier import can't read the new lines. AgentCake
   still reads the older formats. To add `Sec-Purpose`, replace the format with the one these files show and reload
   the web server. AgentCake reads the lines from before and after the change in the same file. Once an import from
   AgentCake 0.6.5 or later has run, doctor names `Sec-Purpose` as missing from an older format. When you change from
   another format, such as combined, start a new log file at the change.

2. If another machine, such as your web server or load balancer, writes the log, also install AgentCake on that machine.
   Then run this command on your computer to send the secret through a pipe:

```sh
ssh <the AgentCake server> 'sudo -u cake env CAKE_HOME=/var/lib/cake python3 -I /opt/cake/app/agentcake/__main__.py secret print' \
  | ssh <the web server> 'umask 077; mkdir -p ~/.cake; cat > ~/.cake/srv_secret'
```

3. Import every five minutes, on the machine with the log, from its crontab. Cron's PATH is short: write agentcake's
   full path there (`command -v agentcake` prints it). On the AgentCake server itself, leave out `--to`:

```text
*/5 * * * * agentcake logs import /var/log/nginx/agentcake.log --since 10m --to http://192.0.2.10:8080/cake
```

With the subdomain option, the public port of the AgentCake server listens only on 127.0.0.1. Caddy also doesn't forward
`/cake/edge`. Import the log on the AgentCake server, or connect the web server to the public port through an SSH
tunnel.

To create the tunnel, run `ssh -N -L 127.0.0.1:8080:127.0.0.1:8080 <you>@<the AgentCake server>`. Then add
`--to http://127.0.0.1:8080/cake` to the import command.

Each run prints how many page requests it sent, how many matched a visit and which recommended headers the log
lacks; `agentcake doctor` on the AgentCake server shows the last import. A line sent twice is kept once, so the runs'
`--since` windows may overlap. After the log is rotated, import the rotated file once too (`agentcake.log.1`), for
the lines of its last minutes.

How it works:

- A log has no token. A page request belongs to the visit whose page view sent its first upload from the same address
  and with the same User-Agent at most 30 seconds later (`log_match_window_s`; `log_match_skew_s`, 2 seconds, allows for
  the web server's clock and AgentCake's to differ a little). AgentCake matches log lines by the address that Caddy or
  your load balancer provides. When `trust_lb` is off, AgentCake can't match log lines to visits. The log must record
  the visitor's IP address rather than the address of a CDN. To log the visitor's address behind a CDN, use nginx's
  realip module, Apache's mod_remoteip, or Caddy's `trusted_proxies`.
- A line that matches no visit is dropped, and nothing of it is kept. Most often that visitor never ran the page
  script, because they did not agree to analytics or ran no JavaScript. A page that the browser requested in advance
  and never showed matches no visit, unless a page view from the same address and User-Agent sent its first upload
  within the matching window. That page view can be someone else's, such as a person on the same office network.
- Of a matched line AgentCake keeps what it keeps of an upload: the values of `User-Agent`, `Accept-Language`,
  `Sec-Fetch-*`, `Sec-CH-UA`, `Sec-CH-UA-Mobile`, `Sec-CH-UA-Platform` and the signature headers, the method, the path
  without its query, the status, which published range holds the address, and the two salted hashes of the address;
  and whether a Web Bot Auth signature verifies with the bundled keys, checked at the time the line was logged. It
  also keeps `Sec-Purpose`, as the server middleware's token does. Never the address, the query, cookies or
  credentials.
- The log stays yours: it is read line by line where it lies, never copied, and only page requests leave the machine:
  a GET of a page, not a redirect or a static file.
- `/cake/edge` hears only a sender with the server middleware's secret: each request carries the HMAC of its time and
  body, and anything else gets 403. No path rule forwards it from the internet.

## Location: country, region and city

AgentCake looks up each visitor's country, region, and city on your server, based on the visitor's IP address. It uses
DB-IP's free IP to City Lite database, which is available under the Creative Commons Attribution 4.0 license. On
Windows, AgentCake doesn't support server mode, download the database, or look up locations.

DB-IP publishes a new database on the first day of each month. The download is about 86 MB. On the server, the converted
database takes about 110 MB.

The release and the Docker image don't include the database. By default, AgentCake downloads it at its first check. To
download the database now, run this command after you complete the settings in step 5:

```sh
agentcake lists update
```

By default, AgentCake checks for updates 1 to 15 minutes after it starts, and then once a day. On both setup options,
AgentCake downloads the newest database once a month. It saves the database in the `geo/` folder inside the data folder.

If a download fails, AgentCake keeps using the current database and tries again the next day. Until the first
download succeeds, AgentCake tries again sooner: after 5 minutes, then twice as long after each failure, up to 6
hours. Each wait counts from the end of the failed try. `agentcake doctor` and the settings page warn about them
only once these tries have failed for 20 hours.

AgentCake uses the new database starting with the next visit. You don't need to restart AgentCake.

The `agentcake lists update` command downloads the database only on a server. Before you run the command, set
`public_listen` and `trust_lb`.

On your computer, all visits come from 127.0.0.1. For this reason, the command skips the database and shows a message.

The command also downloads newer name lists and published ranges.

Until AgentCake downloads the database, every session's country is Not set. The Region and City tables are also empty.

Sessions without a country don't appear in either table. Before the first download, `agentcake doctor` shows when
AgentCake downloads the database. If automatic updates are off or a download fails, doctor shows the command to download
the database.

If the region or city of an address is unknown, the dashboard shows Not set. For example, a German address without a
known region or city appears as "Germany – Not set".

AgentCake looks up the IP address and then deletes it. The database is stored on your server. Lookups don't send any
data outside the server.

The database license requires a credit wherever the dashboard shows a location. The credit "IP Geolocation by DB-IP"
appears with a link under the Geography table. The same credit appears on a session's network line.

## The data folder

`CAKE_HOME`: `/var/lib/cake` on a server (`deploy/cake.service` and the image both use it), `~/.cake` on your own
computer. It is the only place AgentCake writes: the service may write nowhere else (`ProtectSystem=strict` with
`ReadWritePaths`), and the container writes only to its volume.

| File | What |
|---|---|
| `config.json`, `config.lock` | the settings. The lock file keeps two changes to the settings from overwriting each other. |
| `owner.lock` | Held by the one AgentCake process that uses the data folder: the server while it runs, or a command that writes the folder itself (`agentcake delete` when AgentCake is not running, `agentcake migrate`, and any command while it upgrades a database an older AgentCake made). It holds that process's id. Another process waits a few seconds for it, then says which process holds it. |
| `cake.db` | the database (SQLite in WAL mode, with `cake.db-wal` and `cake.db-shm` beside it): sessions, classifications, events, the index of the replay chunks, the server middleware's tokens, and, after you delete sessions, the ids of those sessions and their tab sessions until AgentCake has removed those sessions from `backups/` and the lines that name them from `cake.log` |
| `judging.json` | Which sessions AgentCake is judging, and the sessions it set aside because judging them stopped it again and again. See [Memory](#memory). |
| `replays/` | replays as compressed 10-second chunks, appended to `replays/<date>/<hour>.bin` (UTC) |
| `backups/` | copies of `cake.db`: the one `agentcake migrate` makes before it changes anything, and the one AgentCake makes after an upgrade from a version before 0.6.2, before it joins older sessions' tabs into sessions. They are not counted in the disk budget and are not deleted by age: delete them once you no longer need them. Both **Delete session** on the replay page and `agentcake delete` remove a session's data from these backups too. If the replay page warns that cleanup is incomplete, choose **Delete session** again before you leave the page. If the command reports a cleanup problem, follow its message and run the same command again. |
| `srv_secret` | the server middleware's secret, readable by its owner only |
| `cake.log`, `cake.pid` | only with `agentcake start` on your own computer; the service logs to the journal |
| `lists/` | This folder holds the name and address lists that AgentCake downloads once a month or when you run `agentcake lists update`. AgentCake uses the newest lists here that it can read and that one update wrote whole, built the way this version builds them, if they were built on the day the release's lists were built or later. Otherwise it uses the release's lists. So after an upgrade, lists that the version before built differently aren't used. |
| `geo/` | On a server, this folder contains the city database (DB-IP's IP to City Lite) and its notice. The monthly update and `agentcake lists update` download these files. |
| `updates.json`, `updates.lock` | When the lists and the city database were last updated, and whether the update succeeded. The lock file keeps two updates from running at the same time. |
| `restarts.json` | On a server, the last 20 times AgentCake restarted itself, and why. See [Memory](#memory). |
| `work.json` | On a server, only during the first 10 minutes of AgentCake's background work after it starts. See [Memory](#memory). |

## Disk budget

AgentCake records every session and keeps it: nothing is deleted by age unless you choose 30 or 90 days
(`retention_days`; a chosen retention deletes whole sessions, their replay chunks included). AgentCake's data has a
disk budget, `budget_mb`: 10240 (10 GB) by default. It counts the database and the replay chunks.

| Boot disk | `budget_mb` |
|---|---|
| 20 GB | 10240, the default |
| 30 GB | 20480 |
| larger | the disk minus 10 GB |

Debian itself uses about 3 GB of the boot disk. The budget leaves room on the disk for system updates, logs,
Docker images, and the city database. Back up to a snapshot or another disk, not to this one.

- From 80% of the budget, the dashboard and the settings show a warning and how long until it is full at last week's
  pace.
- When less than 10% of the budget is left and `auto_free` is on (the default), AgentCake deletes session replays,
  oldest first, across all session types, until its data is under 90% of the budget (`auto_free_target_ratio`). A
  replay still being recorded (its session active in the last hour) waits until the session is quiet. Only replays
  go: every classification, share, timeline and server middleware record stays, and so do the input timing and
  browser signals the classification was made from; the session page says the replay was deleted to make room. The
  chunk files give the space back at the next upkeep round, within a minute.
- With `auto_free` off, a full AgentCake stops storing new replay events; each visit and its classification are still
  recorded.
- Whatever the budget, AgentCake keeps `disk_min_free_mb` of the disk free (10240, 10 GB, by default). Below it,
  AgentCake stores no new replays and deletes none, since a deletion cannot be undone and would not free a disk other
  files fill; it starts storing them again on its own once there is room. Each visit and its classification are still
  recorded, `/api/health`, the settings page and the dashboard say why (`"replays_stopped"` is `"disk"`), and
  `agentcake doctor` fails its disk line, with the floor and the free space. The floor counts everything on the disk,
  not only AgentCake, so with the sizes above it comes about 3 GB (Debian's share) before the budget is full.

## Memory

On a server, AgentCake runs as one process under a memory limit: 600 MB in `deploy/cake.service` (`MemoryMax`) and in
`docker-compose.yml` (`mem_limit`), for a server with 1 GB. The limit also covers the process that AgentCake starts for
the monthly update. Caddy runs outside it: Caddy keeps each upload in its memory while it reads it, up to 1 MB each,
for a minute at most with Docker Compose.

At the limit, Linux first takes back the pages of the files that AgentCake reads, such as its own code and the
database, and moves other memory to swap if the server has any. It reads them back when they're needed, over and
over. Only when it can take back nothing more does it end
the largest process: the update's, which AgentCake records as a failed update, or AgentCake, which systemd or Docker
then starts again. Until then, AgentCake still runs, but it can wait so long for the disk that it answers nothing.
Neither systemd nor Docker restarts a process that runs. So AgentCake watches itself:

- Every 10 seconds, it sends each of its listeners a request that needs no database. When a listener hasn't answered
  three times in a row, for about a minute, AgentCake stops with exit status 75.
- When its own memory, swap included, reaches 70% of the limit, it gives back what it can of the memory that it holds
  but no longer uses, at most once every 10 minutes. Its log says how much memory it used before and after. This
  usually frees only a few MB.
- When its memory reaches 80% of the limit, it gives back memory again, even within those 10 minutes. If its memory is
  still at 80% or more, it stops with exit status 75 too. This restart is what keeps AgentCake within the limit. The
  update's process isn't counted, so the limit can still be reached while an update runs. Then the first rule applies.
- Before it stops, it writes the reason in its log and in `restarts.json` in the data folder.
- systemd (`Restart=on-failure`) and Docker Compose (`restart: unless-stopped`) then start it again within seconds.
  Started any other way, AgentCake stays stopped.
- Meanwhile, a page that loaded AgentCake's script keeps a limited amount of what it couldn't send. It sends that once
  AgentCake runs again, if the visitor still has a page of your website open in the same tab.
- systemd and Docker start AgentCake again however often it stops. If AgentCake stops 3 times in a row within 10
  minutes of starting its background work, such as judging sessions, it holds that work back at the next start. The
  hold lasts 10 minutes at first. After each further quick stop, it lasts twice as long, up to 6 hours. During the
  hold, AgentCake keeps recording visits.
- A stop that AgentCake can't record itself counts too, such as when Linux or systemd's watchdog ends it. During the
  first 10 minutes of its background work, AgentCake keeps the file `work.json` in the data folder. If that file is
  still there at the next start, the stop that left it counts as a restart.
- Once that work runs for 10 minutes, the count starts again. Raising the memory limit ends the hold, and the count
  starts again.

With `deploy/cake.service`, systemd watches too (`Type=notify`, `WatchdogSec=120`). AgentCake tells systemd when it's
ready, and then every 10 seconds while its listeners answer. If it stops telling systemd for 2 minutes, systemd ends it
and starts it again. Each of its threads' stacks then goes to the journal. Releases before 0.6.6 don't tell systemd,
so they need the unit file of their own release. Docker has no such watchdog: if AgentCake hangs so that its own watch
stops too, Docker doesn't start it again.

On Linux, AgentCake also turns off transparent huge pages for its own process, and glibc's malloc keeps at most 2
arenas for it, as `MALLOC_ARENA_MAX=2` does. Huge pages back memory in 2 MB blocks, even where the process uses little
of a block. Each arena keeps the memory freed in it for later.

`agentcake doctor` shows how much memory AgentCake uses and the limit. It warns when AgentCake uses 60% of the limit,
restarted itself in the last 7 days, or holds its background work back, and then says until when. To see the restarts
that AgentCake made itself, run `journalctl -u cake | grep "started again"`, or
`docker compose logs agentcake | grep "started again"`. When systemd's watchdog ends AgentCake, the journal says
`Watchdog timeout` instead.

Judging a session takes memory in proportion to what AgentCake reads of it. The default `max_events_per_session`
keeps at most 200,000 records in each of a session's streams: input records, replay events and signals. For a session
with that many in each, AgentCake used about 340 MB at most, the whole process, while it judged the session and
answered the dashboard. For a replay alone of 200,000 events, with or without 200,000 signals, it used about 360 MB.
Both stay under the restart at 80% of the default limit, 480 MB. Under a lower limit, lower `max_events_per_session`
to match, as [Settings](#settings) says.

A session can still need more memory than the limit allows, such as a replay of 200,000 events that each hold 10
pointer positions. When judging one session stops AgentCake 2 times in a row, AgentCake sets that session aside. After
the first stop, AgentCake waits 10 minutes before it judges that session again, so that a stop with another cause
doesn't count twice by chance. A stop counts when AgentCake restarts itself for its memory or for a listener that
stopped answering. On Linux, a stop that AgentCake couldn't record counts too, such as Linux ending it at its memory
limit. A stop of your own, such as `agentcake stop` or a restart of the service, doesn't count.

- The session keeps the classification it had. If it had none, the dashboard counts it as human, with the Limited
  evidence tag.
- When the session gets new data, AgentCake tries again once 10 minutes have passed since it set the session aside.
  Each time it sets the same session aside again, it waits twice as long, up to 6 hours.
- If the stops came at the memory limit, AgentCake tries again when it starts with a limit at least 10% higher.
- AgentCake also tries again after an upgrade that changes how it classifies sessions.
- The log names the session. `agentcake doctor` warns how many sessions are set aside, and how many of them at the
  memory limit.
- AgentCake keeps the file `judging.json` in the data folder. It says which sessions AgentCake is judging, so that a
  stop that AgentCake can't record counts too.

On a server with more memory, raise the limit:

- With systemd, run `sudo systemctl set-property cake MemoryMax=800M`. You don't need to edit the file.
- With Docker Compose, change `mem_limit` in `docker-compose.yml`, and then run `docker compose up -d`.

## Backups

- On a cloud server, take disk snapshots (on Google Cloud, a daily snapshot schedule on the boot disk). A snapshot
  catches the database the way a power cut would, and SQLite is built to come back from that.
- Anywhere: stop AgentCake, copy the data folder, start it again. Visits that arrive while it is stopped are not
  recorded.

```sh
sudo install -d -m 700 /var/backups/cake
sudo systemctl stop cake
sudo tar -C /var/lib -czf /var/backups/cake/cake-$(date +%F).tar.gz cake
sudo chmod 600 /var/backups/cake/cake-$(date +%F).tar.gz
sudo systemctl start cake
```

The backup holds `srv_secret` and your visitors' sessions: keep it as private as the server. To restore, stop
AgentCake, put the folder back (owned by `cake`, mode 700) and start it.

With Docker Compose, the data folder is the `agentcake-data` volume, and its files belong to user ID 10001. To create
a backup, run the following commands from the release folder on the server. The `tar` command uses `sudo` to read the
files.

```sh
sudo install -d -m 700 /var/backups/cake
docker compose stop agentcake
sudo tar -C "$(docker volume inspect -f '{{ .Mountpoint }}' agentcake-data)" -czf /var/backups/cake/cake-$(date +%F).tar.gz .
sudo chmod 600 /var/backups/cake/cake-$(date +%F).tar.gz
docker compose start agentcake
```

To restore a backup, stop AgentCake and replace the contents of the volume's folder with the files from the backup.
Make sure that the folder is owned by user ID 10001 and has mode 700. Then start AgentCake.

The archive is saved in `/var/backups/cake`, on the same disk as your data. Copy the archive to another disk or to
your computer.

Only root can read the archive. Use `sudo` on the server to copy it.

Caddy's volume contains only its certificates and its Let's Encrypt account. If the volume is lost, Caddy obtains new
ones automatically.

## Upgrading

A coding agent upgrades AgentCake as [`INSTALL.md`](INSTALL.md) says, from its
[step 1](INSTALL.md#step-1-review-the-website-and-this-computer): it changes nothing here before you approve its plan.

Before you upgrade, back up your data and check the new release against the new `SHA256SUMS`.

With Docker Compose, unpack the new release into a separate folder next to the current one. Then add your subdomain to
its `deploy/Caddyfile`, with the `sed` command in [Copy the release to the server](#3-copy-the-release-to-the-server).
Use the new file, not a copy of your old one: Compose's Caddy doesn't start with a file from before 0.6.7, whose global
options would come after those of `deploy/compose.caddyfile`. If you open the dashboard at a web address, also turn on
the dashboard's block in that file, with the `sed` command in [At a web address](#at-a-web-address). In the new folder,
download the new images while the old containers keep running:

```sh
docker compose pull
```

If it can't download AgentCake's image, it ends with an error. Then run `docker compose build` in the new folder. It
builds the image there while the old containers keep running.

In the old folder, stop the old containers:

```sh
docker compose down
```

Then start the new containers in the new folder. With the path option, start only AgentCake, as when you installed
it: run `docker compose up -d agentcake` in place of `docker compose up -d`.

```sh
docker compose up -d
```

`docker compose down` removes the containers but not the volumes. The `agentcake-data` volume stores your data.
Caddy's volume stores its certificates. The new containers use the same volumes, and AgentCake runs as the same user ID,
10001, so it reads your data as before.

After the upgrade, run the `agentcake` alias in the new release folder.

The previous version's image stays on the server, so you can go back without downloading it again. Releases before
0.6.6 built their image on the server, as `agentcake-agentcake`. When you no longer need to go back, remove the
previous image to free its disk space: `docker image rm ghcr.io/tartini-ai/agentcake:<old version>`, or
`docker image rm agentcake-agentcake` after an upgrade from a release before 0.6.6.

With systemd, also unpack the new release into a separate folder, and run the commands below in it.

If you unpacked the wheel into `/opt/cake/app`, keep the previous program next to the new one:

```sh
sudo systemctl stop cake
sudo mv /opt/cake/app /opt/cake/app-<old version>
sudo python3 -I -m zipfile -e dist/agentcake-<new version>-py3-none-any.whl /opt/cake/app
```

If you installed the wheel in a virtual environment, update it there instead:

```sh
sudo systemctl stop cake
sudo /opt/cake/venv/bin/pip install --no-index --no-deps dist/agentcake-<new version>-py3-none-any.whl
```

If the new release's `deploy/cake.service` differs from the installed one, install it again with
`sudo install -m 644 deploy/cake.service /etc/systemd/system/cake.service`, and run `sudo systemctl daemon-reload`.
Then start the service:

```sh
sudo systemctl start cake
```

If you use Caddy, and the new `deploy/Caddyfile` is different, update AgentCake's site in Caddy.

Before 0.6.7, AgentCake's file began with global options: a `servers` block that applied to every site of your Caddy.
It cut off an upload that took more than a minute in all. It also made Caddy take a visitor's address from
`CF-Connecting-IP` for a request from Cloudflare's ranges. The new file has no global options. Unless you keep their
lines in your own global options, as step 2 says, installing it changes two things:

- An upload to any site of this Caddy, AgentCake's too, is no longer cut off after a minute in all. Caddy 2.11.6 and
  newer still close one that sends nothing for a minute.
- On your own sites behind Cloudflare's proxy, Caddy's logs and the `X-Forwarded-For` header their apps receive name
  Cloudflare's address in place of the visitor's. AgentCake's own site reads Cloudflare's header itself, and needs
  none of the Cloudflare lines.

1. Run `caddy version`. If it shows a version older than v2.11.6, upgrade Caddy first. Debian's own packages are older,
   and so is the 2.11.2 of Debian 13's trixie-backports, which 0.6.6 suggested: `apt upgrade` keeps either. Install
   Caddy from Caddy's own package repository, as
   [Caddy's guide](https://caddyserver.com/docs/install#debian-ubuntu-raspbian) says. An older Caddy keeps an upload
   that sends nothing, and up to 1 MB of it in its memory, for as long as its client stays connected.
2. Before you install the new file, add `read_body 1m` to your own global options, as in the block below. It keeps
   the 1-minute upload limit, on AgentCake's site as on yours, so add it even if this Caddy serves AgentCake alone. If
   a site of yours takes requests whose body can last more than a minute, such as large uploads or streams, set it to
   the longest time those requests need instead.

   Does this Caddy also serve your own sites? If any of them is behind Cloudflare's proxy, also add the
   `trusted_proxies` line, `trusted_proxies_strict` and `client_ip_headers CF-Connecting-IP`: they keep the visitors'
   addresses on those sites. Copy them from the `servers` block at the top of your current
   `/etc/caddy/agentcake.caddyfile`. Releases don't update these lines in your global options. Cloudflare lists its
   current ranges at <https://www.cloudflare.com/ips/>.

   Your global options are the block in braces at the very top of `/etc/caddy/Caddyfile`, with no site name before
   it. If it has none, add one there, above the `import` line. Leave out the last three lines of the `servers` block
   if none of your sites is behind Cloudflare's proxy:

   ```
   {
   	servers {
   		timeouts {
   			read_body 1m
   		}
   		trusted_proxies static <the ranges of that line in your current file>
   		trusted_proxies_strict
   		client_ip_headers CF-Connecting-IP
   	}
   }
   ```

   Until step 3 installs the new file, Caddy can't load your Caddyfile with that block: the old file still begins with
   global options of its own. Check and reload Caddy only after step 3, as below.

   If you moved AgentCake's `servers` block into your global options when you installed it, its lines are there
   already, and stay: delete those you don't want.
3. Add your subdomain to the new file, with the `sed` command in
   [Copy the release to the server](#3-copy-the-release-to-the-server). If you open the dashboard at a web address,
   also turn on the dashboard's block in that file, with the `sed` command in [At a web address](#at-a-web-address).
   Then install the new file again as `/etc/caddy/agentcake.caddyfile`.

Older releases installed AgentCake's Caddyfile as `/etc/caddy/Caddyfile` itself. If yours is that file and you changed
nothing in it but the subdomain, that Caddy serves AgentCake alone: add your subdomain to the new file, install it as
`/etc/caddy/agentcake.caddyfile`, and install `deploy/compose.caddyfile` as `/etc/caddy/Caddyfile`, the two files that
Docker Compose's Caddy has. If you added other sites or options to it, change AgentCake's site in it to match the new
file, and keep or delete the lines of its `servers` block as step 2 says.

Then check the result with `sudo -u caddy caddy validate --config /etc/caddy/Caddyfile`. Once it prints
`Valid configuration`, run `sudo systemctl reload caddy`, or `sudo systemctl restart caddy` if your global options have
`admin off`.

A newer AgentCake brings an older database up to date when it opens it. The way back is the previous program together
with the backup, not the previous program alone. Restore the backup before the previous program starts, as
[Backups](#backups) says.

Back from 0.6.7 to 0.6.6, you don't need to restore the backup: 0.6.6 opens the database as 0.6.7 left it, with the
visits recorded since, and classifies the sessions again. As it does, it needs as much memory as it always did: a long
session, such as one recorded while 0.6.7 ran, can make it restart again and again. With systemd, also leave Caddy as it
is: 0.6.6 works behind 0.6.7's site, and 0.6.6's `deploy/Caddyfile` begins with global options, which Caddy can't load
after those at the top of `/etc/caddy/Caddyfile`.

- With systemd, stop the service, and restore the backup. Then put the previous program back: move `/opt/cake/app` aside
  and `/opt/cake/app-<old version>` back to its place, or install the previous wheel in the virtual environment. If you
  installed the new `deploy/cake.service`, install the previous one again, and run `sudo systemctl daemon-reload`. Then
  start the service. If you updated AgentCake's site or its `servers` lines in Caddy, make them match the previous
  release's `deploy/Caddyfile` again, moving any global options at the top of that file into your own, and then check
  Caddy and reload it, or restart it, as after the upgrade. Each file before 0.6.7 begins with such options, a `servers`
  block, which Caddy can't load after those at the top of `/etc/caddy/Caddyfile`.
- With Docker Compose, the previous program is the previous release folder, which names its own image. Run
  `docker compose down` in the new folder, and restore the backup. Then, in the previous folder, run
  `docker compose up -d`, or `docker compose up -d agentcake` with the path option. A release before 0.6.6 builds its
  image on the server, under one name for every release: in its folder, run `docker compose build` first.

Coming from a version before 0.6.2, which counted each tab as a session of its own: as soon as it starts, AgentCake
joins the tabs of the sessions it already has into sessions across tabs, in the background. First it copies `cake.db`
to `backups/`, which needs free disk of 1.1 times the size of `cake.db` and its `-wal`. While it copies, new uploads
wait and none is lost. Then it joins them all at once, while new uploads keep arriving; 100,000 tab sessions took about
a minute on our test computer. Until it is done, the dashboard and Session replay count each older tab as a session of
its own, so the numbers change as it goes: fewer sessions, more pages per session and longer active time, the same
visitors and page views. Both pages say so at the top, with how many of the tabs it has joined. Without the free disk
for the backup, AgentCake joins nothing: both pages say how much free disk the backup needs, its log says so once, and
it tries again every 30 seconds. If the backup fails for another reason, both pages say so, its log says why, and it
tries again every 30 seconds too.

Coming from 0.3.4, whose replays are rows inside `cake.db`: with the service stopped (`agentcake migrate` refuses to run
while AgentCake runs on the same data folder), run these, then start it again. The first says what would be done; the
second checks there is room, copies `cake.db` to `backups/` and copies the replays into chunk files, keeping the rows.

```sh
agentcake migrate --dry-run
agentcake migrate
```

The release no longer includes `bin/cake` or `cake.py`. If you run commands with either file, use `bin/agentcake`
instead. On a server, use the `agentcake` alias.

If your systemd service runs `cake.py`, install `deploy/cake.service` again, as described above.

AgentCake no longer serves `rrweb-record.min.js`. The page script includes the session recorder. If a page still has a
script tag for this file, remove the tag.

A coding agent that upgrades AgentCake as [`INSTALL.md`](INSTALL.md) says isn't done here: it goes back to INSTALL.md
for [Set the shop's pages](INSTALL.md#set-the-shops-pages), and then for its [step 6](INSTALL.md#step-6-check) and
[step 7](INSTALL.md#step-7-finish-the-setup).

## Upgrading from 0.5.1

Version 0.5.1 supported only a path of your own site.

You don't need to migrate the database. Sessions recorded earlier keep their country, region, and city data.

On a server, choose one of these two options.

### Keep the path option

Upgrade as described in [Upgrading](#upgrading). You don't need to change your load balancer, pages, or settings.

Starting with this version, AgentCake looks up each visitor's location on the server. Your load balancer can stop
sending `X-Cake-Region`, `X-Cake-Subdivision`, and `X-Cake-City`.

With Docker, use `docker-compose.yml` instead of the `docker run` command. Stop and remove the old container with
`docker stop agentcake` and then `docker rm agentcake`.

Then run `docker compose up -d agentcake` to start AgentCake without Caddy. The new container uses the same
`agentcake-data` volume.

### Move to a subdomain

1. Add the DNS record (step 2).
2. Add Caddy. With Docker Compose, run `docker compose up -d`. With systemd, install Caddy as described in
   [Install with systemd](#install-with-systemd).
3. Set `public_url` to your subdomain (step 5), and then run `agentcake doctor`.
4. Update the script tag on your pages to load `https://cake.example.com/cake/cake.js`.
5. After the new script tag is live on every page, set `public_listen` to `127.0.0.1:8080`. Then remove the path rules
   and the firewall rule for the public port.

Your site key stays the same. The dashboard keeps all existing data.

## Python and replay compression

AgentCake needs Python 3.11 or newer and nothing outside Python's standard library. It keeps replays as compressed
chunks: with lzma, which python.org's installers, Debian's and Ubuntu's `python3`, the Docker image and uv's Pythons all
have, otherwise with zlib, which every Python has. After 14 days, at night, the chunks are compressed again, harder; a
server without a battery counts as on mains power for that. zlib takes about 1.2 times the disk that lzma takes, and
1.5 times once the chunks are compressed again. `agentcake doctor` says which compression is in use. Any of these
Pythons reads a data folder another one wrote.

- AgentCake before 0.6.5 used zstd on Python 3.14 (the Docker image, for one), which Python 3.11 to 3.13 can't read.
  On Python 3.14, AgentCake rewrites those replays with lzma at night: from 1 to 6 am (the server's time), every 10
  minutes once no visit has come for 15 minutes and the load per CPU is under 0.5. Each run takes up to 50 sessions,
  shared with the sessions due to be compressed again. `agentcake doctor` says how many chunks and stylesheets are
  left.
- On Python 3.11 to 3.13, a replay still in zstd shows as one this Python can't read, next to the session's verdict and
  timeline. `agentcake doctor` says so, and so does `agentcake start` when it starts the server. To move such a data
  folder to an older Python, run it with Python 3.14 until doctor counts no zstd: the Docker image, or Python 3.14
  installed in a folder every user can read (not under `/root` or `/home`: the service runs with `ProtectHome=true`)
  and named in `ExecStart`.
- A Python built without lzma (a pyenv build without liblzma, for one) can't read the replays a Python with lzma saved.
  They show the same way, and `agentcake doctor` and `agentcake start` say so. Run AgentCake with a Python that has
  lzma.
- To check a Python: `python3 -I -c "import lzma"` prints nothing and exits 0 when it has lzma, and
  `python3 -I -c "import compression.zstd"` does the same when it reads zstd (from Python 3.14, when it was built
  with libzstd).

## Check it

On the server:

```sh
curl -s http://127.0.0.1:8080/cake/healthz
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/cake/
agentcake status
agentcake lists
```

`ok`; then `404`, because the public listener has no dashboard; then `"ok": true` with the session counts and disk use;
then the date of the name lists and published ranges in use. For all other checks, run `agentcake doctor`.

For a subdomain, open `https://cake.example.com/cake/cake.js` from any computer to see the script.
The address `https://cake.example.com/cake/` returns a 404 error.

For the path option, open `https://example.com/cake/cake.js` to see the script. Opening `https://example.com/cake/`
shows your site's 404 page instead of the dashboard.
