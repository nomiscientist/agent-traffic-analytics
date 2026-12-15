# Install AgentCake yourself

**English** · [简体中文](locales/zh-CN/manual-install.md)

This guide shows how to install AgentCake without a coding agent. To have a coding agent install it for you, paste the
instructions from README's [Install](../README.md#install) section into Claude Code or Codex.

We recommend running AgentCake on a server. There, it receives the visits of all your website's visitors. On your own
computer, AgentCake records only the visits made on that computer, such as your visits to a website that you run on
it. It receives none of your website's visits. This guide installs AgentCake on your computer first, and then on a
server.

## Before you begin

You need a Mac, a Linux computer, or a Windows 10 or 11 computer. It needs uv, or Python 3.11 or later.

On Windows, run the commands of this guide in PowerShell, which comes with Windows. Where a step shows a command for
Windows, run that one. In the other commands:

- Type `curl.exe` in place of `curl`.
- `~` is your user folder, such as `C:\Users\<name>`. Type `$env:USERPROFILE` in its place, and put the whole path
  in double quotes, such as `"$env:USERPROFILE\.cake"` for `~/.cake`.
- To empty a setting, type `' '`, a space in single quotes, in place of `""`.

To check for uv, run this command in a terminal:

```sh
uv --version
```

If it prints a version, you can install with uv. If it doesn't, check for Python:

```sh
python3 --version
```

On Windows, check for Python even if you have uv, with this command in place of `python3 --version`. It lists each
installed Python, by its version and path:

```powershell
py -0p
```

If it prints Python 3.11 or later, or lists version 3.11 or later on Windows, you can install with Python. On Windows,
if you have both, install with Python: Smart App Control, when it's on, blocks the Python that uv downloads. If you
have neither, install one of them:

- [uv](https://docs.astral.sh/uv/getting-started/installation/), which downloads the Python that AgentCake needs. With
  Homebrew, run `brew install uv`.
- [Python](https://www.python.org/downloads/). On Windows, install the
  [Python install manager](https://www.python.org/downloads/windows/), and then run `py install 3.14`.

### What it costs

AgentCake is free and open source, under the MIT license.

To record the visits of a public website, AgentCake runs on a Linux server with 1 vCPU, 1 GB of memory, and a 20 to
30 GB disk. Your website stays where it is. These are the cheapest plans with 1 GB of memory and a public IPv4 address:

| Provider | Plan | Price per month |
|---|---|---|
| [Oracle Cloud](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm) | Always Free VM | $0 |
| [Google Cloud](https://cloud.google.com/free/docs/free-cloud-features#compute) | Free e2-micro VM | $3.65 |
| [Vultr](https://www.vultr.com/pricing/) | Regular Performance | $5 |
| [Akamai Linode](https://www.linode.com/pricing/) | Nanode 1 GB | $5 |
| [Hetzner Cloud](https://www.hetzner.com/cloud/regular-performance) | CPX02 in Helsinki | €5.49 |
| [DigitalOcean](https://www.digitalocean.com/pricing/droplets) | Basic Droplet | $6 |
| [Amazon Lightsail](https://aws.amazon.com/lightsail/pricing/) | Linux instance with IPv4 | $7 |
| [Amazon EC2](https://aws.amazon.com/ec2/pricing/on-demand/) | t4g.micro with disk and IPv4 | $12.18 |

These prices are from each provider's website or public price list on November 20, 2026. Prices can change. The
source is the [hosting reference](hosting.md#server-costs). Its notes under the same table say what each price
includes. For example, Google Cloud's price is for the IPv4 address, and Oracle can reclaim an idle server.

Some setups have other costs. These prices are from the same source and date:

- A domain. If AgentCake uses a subdomain of your website's domain, such as `cake.example.com`, it needs one more DNS
  record, which is free. A new .com domain from Cloudflare Registrar costs $11.17 a year, or $0.93 a month.
- Your site builder's plan. If your plan doesn't allow the script tag, an upgrade costs $4 to $17 a month, billed
  yearly. For example, upgrading a free site costs $4 a month on WordPress.com and $17 a month on Wix.

For every cost, see [What AgentCake costs](hosting.md#what-agentcake-costs).

## Install AgentCake on your computer

If AgentCake is already on your computer, first run the command that you use for it with `--version`, such as
`agentcake --version`, or `python3 ~/agentcake/agentcake.pyz --version` for the one-file version. On Windows, that
one starts with `&` and the path of `python.exe`, as in [step 2](#2-install-agentcake). Use that command
wherever this guide says `agentcake`. If it prints `agentcake 0.6.7`, the version of this guide, skip steps 1 and
2. If it prints an older version, follow [Upgrade AgentCake](#upgrade-agentcake) instead. If it prints a
newer version, follow the guide of that version instead.

If you removed an earlier AgentCake but kept its data folder, copy that folder before you start AgentCake, as step 4
of [Upgrade AgentCake](#upgrade-agentcake) says. A new release brings the database up to date when it opens it.

### 1. Download AgentCake and check it

Create a new, empty folder for the download, such as `~/agentcake`, and open it in your terminal. Run the commands of
this step in that folder.

On Windows, type `curl.exe` in place of `curl` in these commands.

First, download the checksum file:

```sh
curl -fsSLO https://github.com/tartini-ai/agent-traffic-analytics/releases/download/v0.6.7/SHA256SUMS
```

With uv, download the wheel:

```sh
curl -fsSLO https://github.com/tartini-ai/agent-traffic-analytics/releases/download/v0.6.7/agentcake-0.6.7-py3-none-any.whl
```

With Python, download the one-file version instead:

```sh
curl -fsSLO https://github.com/tartini-ai/agent-traffic-analytics/releases/download/v0.6.7/agentcake.pyz
```

To set up a server later, also download the release archive:

```sh
curl -fsSLO https://github.com/tartini-ai/agent-traffic-analytics/releases/download/v0.6.7/agentcake-0.6.7.tar.gz
```

Then check what you downloaded:

```sh
shasum -a 256 -c SHA256SUMS --ignore-missing
```

On Linux without `shasum`, run this command instead:

```sh
sha256sum -c SHA256SUMS --ignore-missing
```

On Windows, check each file that you downloaded with its own command. The wheel:

```powershell
if ((certutil.exe -hashfile agentcake-0.6.7-py3-none-any.whl SHA256)[1] -eq (-split (Select-String -Path SHA256SUMS -SimpleMatch -Pattern '  agentcake-0.6.7-py3-none-any.whl').Line)[0]) { 'agentcake-0.6.7-py3-none-any.whl: OK' } else { 'agentcake-0.6.7-py3-none-any.whl: FAILED' }
```

The one-file version:

```powershell
if ((certutil.exe -hashfile agentcake.pyz SHA256)[1] -eq (-split (Select-String -Path SHA256SUMS -SimpleMatch -Pattern '  agentcake.pyz').Line)[0]) { 'agentcake.pyz: OK' } else { 'agentcake.pyz: FAILED' }
```

The release archive:

```powershell
if ((certutil.exe -hashfile agentcake-0.6.7.tar.gz SHA256)[1] -eq (-split (Select-String -Path SHA256SUMS -SimpleMatch -Pattern '  agentcake-0.6.7.tar.gz').Line)[0]) { 'agentcake-0.6.7.tar.gz: OK' } else { 'agentcake-0.6.7.tar.gz: FAILED' }
```

The wheel or `agentcake.pyz` must show `OK`, and so must the release archive if you downloaded it. If a file shows
`FAILED`, or the command says that no file was verified, don't install or run that file. Delete it and download it
again.

### 2. Install AgentCake

With uv, install the `agentcake` command. Run this command in the same folder:

```sh
uv tool install --python 3.14 ./agentcake-0.6.7-py3-none-any.whl
```

If your computer doesn't have Python 3.14, uv downloads it. Python 3.14 keeps replays smaller. On Windows, if uv's
Python, or the `agentcake.exe` that uv installs, fails with `os error 4551` ("An Application Control policy has
blocked this file" on an English Windows), install with Python instead. To see the folder that holds the command,
run:

```sh
uv tool dir --bin
```

If uv says that this folder isn't on your PATH, type the command's full path, such as `~/.local/bin/agentcake`.
On Windows, type `&` and the full path in double quotes, such as `& "$env:USERPROFILE\.local\bin\agentcake.exe"`.

With Python, there's nothing to install. The command is `python3` and the path of the file, such as
`python3 ~/agentcake/agentcake.pyz`. Keep the file where it is: it's AgentCake. On Windows, the command is `&`, then
the path of the `python.exe` that `py -0p` showed, and then the path of the file, each in single quotes, such as
`& 'C:\Users\<name>\AppData\Local\Python\pythoncore-3.14-64\python.exe' 'C:\Users\<name>\agentcake\agentcake.pyz'`.
If a path has a `'` in it, type that `'` twice.

In the rest of this guide, `agentcake` stands for your command. To check it, run `agentcake --version`. It prints
`agentcake 0.6.7`.

### 3. Start AgentCake

```sh
agentcake start
```

AgentCake starts in the background. It prints the address of its local page, which is http://127.0.0.1:7878/ by
default. It runs until you stop it or restart your computer. After a restart, run `agentcake start` again.

If it says that AgentCake is already running, run `agentcake status`. Your data folder is `~/.cake`, or the folder in
`CAKE_HOME` if you set one. `agentcake status` shows it in full, such as `/Users/<name>/.cake` on macOS,
`/home/<name>/.cake` on Linux, or `C:\\Users\\<name>\\.cake` on Windows, where it writes each `\` twice.
If `agentcake status` shows another folder as its `"home"`, another AgentCake answers
on its port, such as your server's through an SSH tunnel: close that tunnel, or stop that AgentCake, and then start
AgentCake again. If it shows your data folder and an older version, an earlier AgentCake uses your data folder: stop
it, copy the data folder, and start AgentCake again, as steps 3, 4 and 6 of [Upgrade AgentCake](#upgrade-agentcake)
say. If it shows your data folder and a newer version, follow the guide of that version instead.

If it says that AgentCake is taking longer than usual to start, wait: `agentcake start` waits up to a minute for it.
If it then says that AgentCake is still starting, a slow or busy disk may be delaying it. A minute later, open the
address that it names, or run `agentcake status`, which prints AgentCake's details, such as its `"version"`, once
AgentCake is up. If AgentCake never comes up, or `start` says that it did not come up, open the log file that `start`
named. `Address already in use` in the log, or `WinError 10048` on Windows, means that another program uses port
7878. On Windows, `WinError 10013` means that Windows reserved the port. Choose another port, such as with
`agentcake config set port 7879`. Then start AgentCake again.

### 4. Open the local page

In your browser, open the address that `agentcake start` printed, such as http://127.0.0.1:7878/ for the default
port. The local page has the dashboard, the sessions with their replays, and the settings. Only this computer can
open it.

The first time you open it, the page asks you to register. Enter your email address, and your company if you want.
Product update emails are a separate choice. Then select **Register and continue**. This sends your registration
details to Tartini AI once. AgentCake on a server asks too, because it has a data folder of its own. If the page says
"Registration not sent", select **Continue**. The page asks again the next time that you open it. AgentCake records
visits before you register too. For details, see
[Registration](../PRIVACY.md#registration-once-when-you-first-open-the-dashboard).

After you register, the page shows how to connect your website.

### 5. Check that it works

```sh
agentcake doctor
```

Each check's line starts with `[PASS]`, `[FAIL]`, `[WARN]`, or `[SKIP]`. On a new installation, "Visit received" fails
until AgentCake receives a visit. To send a test visit, run:

```sh
agentcake ping
```

Then run `agentcake doctor` again. "Visit received" now passes. When no check fails, the last line says "All checks
passed". AgentCake never counts a test visit as a real visit.

If another check fails, its line says what's wrong. WARN and SKIP aren't failures: read what such a line says. The
line "Your own website" says that your website isn't connected yet. That's expected.

## Record the visits of a public website

Visitors to a public website can't reach your computer. To record their visits, set up AgentCake on a Linux server
that you control, as [AgentCake on a server](../SERVER.md) describes. The server uses the release archive and the
checksum file that [step 1](#1-download-agentcake-and-check-it) downloads.

In SERVER.md, skip step 7, which adds the script tag to your pages. Add it as
[Connect your website](#connect-your-website) says instead: that part also covers consent and your privacy notice.

By default, you open the server's dashboard through an SSH tunnel, on port 7878 of your computer. If AgentCake still
runs on your computer, stop it first with `agentcake stop`, or use another port, as SERVER.md says. You can also open
the dashboard at a web address of your own, such as `https://agentcake.example.com`, with a password. See
[At a web address](../SERVER.md#at-a-web-address).

## Connect your website

AgentCake records a page when the page loads AgentCake's page script. One script tag in each page loads it.

Connect a website that runs on your computer to AgentCake on your computer, and don't publish that change: your
visitors' browsers can't reach your computer. Connect a public website to AgentCake on your server. A site builder
changes your public website, so connect it only to AgentCake on a server.

If you already added the script tag with step 7 of SERVER.md, check it with the steps below, and change it where it
differs, such as for consent.

### 1. Get the script tag

Run this command where AgentCake runs. On a server, use the `agentcake` alias that SERVER.md gives for
[Docker Compose](../SERVER.md#4-start-agentcake) or [systemd](../SERVER.md#install-with-systemd).

```sh
agentcake snippet
```

If your website asks visitors for consent, add `data-consent="required"` to the script tag before you add the tag to
your pages. Then make your consent banner call `window.cake.start()` when a visitor agrees, and `window.cake.stop()`
when they refuse. Until then, the script does nothing. If the banner's code can run before the script loads, it can
queue the call instead: `window.cake = window.cake || []; window.cake.push('start')`, or `'stop'`. For details, see
[Consent](../PRIVACY.md#consent).

### 2. Update your privacy notice

Before the script tag goes live, mention session recording in your website's privacy notice. To write it, start from
the [privacy notice template](privacy-notice-template.md). Publish the notice with the script tag.

### 3. Add the script tag to every page

Add the script tag to the head of every page, just before `</head>`. Use your site builder or your website's code,
whichever your website is made with.

On WordPress, AgentCake's plugin adds a script tag of its own, without `data-consent`. This applies to both ways
below: `agentcake setup --print --site` also has you install the plugin. If your website asks visitors for
consent, turn off the plugin's **cake.js line** before you first save its settings. Then add the script tag from
step 1 to your theme's header.

#### With a site builder

Each platform has one place for the script tag. For WordPress, Shopify, Wix, and others, see
[Where to add the script tag](../SERVER.md#where-to-add-the-script-tag). If that place already has code, add the script
tag on a new line at the end. If it already has an AgentCake script tag, change that tag instead of adding another.

On some builders, saving already changes your live website, such as in Shopify's published theme. On Shopify,
duplicate the published theme first, so that you have a backup.

#### With your website's code

AgentCake can show you where the script tag goes.

If AgentCake runs on a server, first copy the server's settings to AgentCake on this computer. This way, the steps
below connect your website to the server. The visits that AgentCake recorded on this computer before stay on it. To
see the server's settings, run `agentcake config get` on the server. Then, on this computer, run
`agentcake config set site_key` followed by the server's site key. Set the server's `path_prefix` the same way, and
for the subdomain option its `public_url` too. With the path option, leave `public_url` empty. If this computer has
one from before, run `agentcake config set public_url ""`, on Windows `agentcake config set public_url ' '`. Copy
only these settings: the server's other settings, such as `public_listen`, are for the server. If this computer has a
`public_listen` from before, run `agentcake stop`, and then `agentcake config set public_listen ""`, on Windows
`agentcake config set public_listen ' '`. These commands show example values.
The second one is for the subdomain option only:

```sh
agentcake config set path_prefix /cake
```

```sh
agentcake config set public_url https://cake.example.com
```

Then run this command in the code's folder:

```sh
agentcake setup --print --site
```

It detects your framework and prints the steps: the settings to save, the file to change, and the line to add. If
your website asks visitors for consent, add `data-consent="required"` to that line, as in step 1. In its first step,
`site_domain` is your website's domain. If it shows another domain or a placeholder, save yours with that step's
command, and run setup again. Its step 4 asks you to save a `site_url`, the address of a page of your website as it
runs on your computer. If your website can't run on your computer, skip that, and empty any `site_url` that you
saved before with `agentcake config set site_url ""`, on Windows `agentcake config set site_url ' '`.

For a website with server code, it also prints the server middleware. The middleware is optional. It adds what only
your website's server sees to each visit, such as an agent's signature. For details, see
[The server middleware](../SERVER.md#the-server-middleware).

If AgentCake runs on a server, the middleware needs the server's secret: the value that `agentcake secret print`
prints on the server. On WordPress, put it in the `define` line that setup prints for `wp-config.php`, or in the
environment variable `CAKE_SERVER_TIMING_SECRET` with no such line left: the plugin reads the `define` first. Other
frameworks read it from that environment variable. Never commit the secret.

If AgentCake runs on a server, the first five lines of step 4's `agentcake doctor`, down to "Replay storage", and its
"Free disk space" line say SKIP: the server runs those checks. The lines under "Your own website" check the website.
If the page's response has a token made with the server's secret, the token line there says SKIP too, because only
the server can check that token. After the change is published, check a page of the website with
`agentcake doctor --url https://www.example.com/` on this computer and on the server. On this computer, the token
line says FAIL when the middleware's token is missing. The server checks the token itself.

### 4. Publish the change and check it

If AgentCake runs only on your computer, don't publish the change. Publish it after AgentCake runs on a server, with
the server's script tag in place of your computer's.

Publish the change to your website. Then, where AgentCake runs, check one of your website's pages with its address:

```sh
agentcake doctor --url https://www.example.com/
```

Doctor downloads the page and checks it for the script tag and the site key. That doesn't count as a visit. To make
one, open a page of your website in your browser, and agree on its consent banner if it has one. Then run
`agentcake doctor` again. The "Visit received" line shows 1 session or more.

If your website is a shop whose pages have uncommon addresses, such as `/pay` for checkout, name them in Settings, under
Your shop, so that Likely intent recognizes them.

## Upgrade AgentCake

A coding agent upgrades AgentCake as [`INSTALL.md`](../INSTALL.md) says, from its
[step 1](../INSTALL.md#step-1-review-the-website-and-this-computer): it changes nothing here before you approve its
plan.

Before you upgrade, read the new release's notes on the
[Releases](https://github.com/tartini-ai/agent-traffic-analytics/releases) page. They say what changes when you upgrade.

On your computer:

1. Create a new folder. Download the new release into it, and check it, as in
   [step 1](#1-download-agentcake-and-check-it). Use the commands of the new release's guide: they name the new version.
2. Your data folder is `~/.cake`, or the folder in `CAKE_HOME` if you set one. `agentcake status` shows it in full,
   such as `/Users/<name>/.cake` on macOS, `/home/<name>/.cake` on Linux, or `C:\\Users\\<name>\\.cake` on
   Windows, where it writes each `\` twice. Run `agentcake status`. If
   `agentcake status` shows another folder as its `"home"`, another AgentCake answers on its port, such as your
   server's through an SSH tunnel: close that tunnel, or stop that AgentCake, and then run `agentcake status` again.
   If it says that AgentCake is not running, skip step 3.
3. Stop AgentCake with `agentcake stop`. If it says anything other than that AgentCake stopped or was not running,
   do what it says, and run `agentcake stop` again. Then run `agentcake status` again, and go on once it says that
   AgentCake is not running. If it still shows AgentCake's details, restart your computer, and then run
   `agentcake status` again.
4. A new release brings the database up to date when it opens it. To be able to go back to the older release later,
   copy your data folder now into a new folder, such as with `cp -R ~/.cake ~/agentcake-backup-$(date +%F-%H%M%S)`.
   On Windows, run
   `Copy-Item -Recurse "$env:USERPROFILE\.cake" "$env:USERPROFILE\agentcake-backup-$(Get-Date -Format yyyy-MM-dd-HHmmss)"`.
   If you set `CAKE_HOME`, copy its folder instead. If the command prints an error, don't go on.
5. Install the new release. With uv, run the install command of step 2 from the new release's guide, in the new
   folder. uv replaces the older version. With Python, move the new `agentcake.pyz` to where the old one was.
6. Run `agentcake --version`. It prints the new release's version. If you stopped AgentCake in step 3, start it
   again with `agentcake start`, and then run `agentcake status`: its `"version"` is the new release's too.

Your visits and settings stay in the data folder, and the new release reads them. With Python, the data folder keeps a
copy of each release that you ran in its `pyz` folder. You can delete the copies of older releases.

On a server, follow [Upgrading](../SERVER.md#upgrading).

A coding agent that upgrades AgentCake as [`INSTALL.md`](../INSTALL.md) says isn't done here: it goes back to
INSTALL.md for [Set the shop's pages](../INSTALL.md#set-the-shops-pages), and then for its
[step 6](../INSTALL.md#step-6-check) and [step 7](../INSTALL.md#step-7-finish-the-setup).

## Stop AgentCake

On your computer:

```sh
agentcake stop
```

To start it again, run `agentcake start`.

On a server, use the commands of your setup:

| Setup | Stop | Start again |
|---|---|---|
| Docker Compose, in the release folder | `docker compose stop` | `docker compose start` |
| systemd | `sudo systemctl stop cake` | `sudo systemctl start cake` |

With Docker Compose, AgentCake stays stopped when the server restarts. With systemd, it starts again with the server.

On a server, AgentCake also stops when it hasn't answered for about a minute or its memory nears its limit, and
systemd or Docker starts it again. For details, see [Memory](../SERVER.md#memory).

While AgentCake is stopped, your pages still load, but AgentCake receives nothing from them. Some of it can still
arrive later: a page that loaded AgentCake's script keeps a limited amount of what it couldn't send. It sends that
once AgentCake runs again, if the visitor still has a page of your website open in the same tab.

## Uninstall AgentCake

Uninstalling removes the program. You decide whether to keep its data folder. The data folder holds the recorded
visits, the settings, and the site key.

First, take AgentCake out of your website, and publish the change:

- Remove the script tag, and any code that calls `window.cake`, such as consent code or `window.cake.identify()`.
- If you added the server middleware, remove it, and delete its secret from your website's settings.
- With the path option of SERVER.md, remove the path rules from your load balancer.

If you import server logs, remove the import from the crontab of the machine that runs it. If you added a log for
AgentCake to your web server, such as `/var/log/nginx/agentcake.log`, remove its lines from the web server's settings,
and reload the web server. Then delete that log and its rotated copies: they hold your visitors' addresses. If the
import runs on a machine other than AgentCake's server, uninstall AgentCake there too, as on your computer. If you
keep its data folder there, delete the copy of the server's secret in it, `~/.cake/srv_secret`.

Stop the SSH tunnels that you opened for AgentCake, such as the one for the dashboard.

### On your computer

1. Your data folder is `~/.cake`, or the folder in `CAKE_HOME` if you set one. `agentcake status` shows it in full,
   such as `/Users/<name>/.cake` on macOS, `/home/<name>/.cake` on Linux, or `C:\\Users\\<name>\\.cake` on
   Windows, where it writes each `\` twice. Run `agentcake status`. If
   `agentcake status` shows another folder as its `"home"`, another AgentCake answers on its port, such as your
   server's through an SSH tunnel: close that tunnel, or stop that AgentCake, and then run `agentcake status` again.
   If it says that AgentCake is not running, go on to step 2. Otherwise, stop AgentCake:

   ```sh
   agentcake stop
   ```

   If it says anything other than that AgentCake stopped or was not running, do what it says, and run
   `agentcake stop` again. Then run `agentcake status` again, and go on once it says that AgentCake is not running.
   If it still shows AgentCake's details, restart your computer, and then run `agentcake status` again.

2. Remove the program. With uv, run this command:

   ```sh
   uv tool uninstall agentcake
   ```

   If uv downloaded Python 3.14 only for AgentCake, you can remove it too, with `uv python uninstall 3.14`. If you keep
   the data folder, a later installation needs Python 3.14 or newer to play the replays that AgentCake recorded with
   it.

   With Python, delete `agentcake.pyz`.

3. Keep or delete your data folder, `~/.cake`, or the folder in `CAKE_HOME` if you set one.
   - To install AgentCake again later, keep the data folder. A new installation reads its visits and settings. With
     Python, you can still delete the copies of the program in its `pyz` folder.
   - To delete the data folder with all the recorded visits, run this command. If you set `CAKE_HOME`, use its folder
     in place of `~/.cake`, and first move out any files of your own that it holds. You can't undo it.

     ```sh
     rm -rf ~/.cake
     ```

     On Windows:

     ```powershell
     Remove-Item -Recurse -Force "$env:USERPROFILE\.cake"
     ```

     Copies of the data folder hold visits too, such as the ones that you made when you upgraded. Delete them as well.

4. Delete the files that you downloaded, such as `SHA256SUMS` and the release archive. If you created a folder only
   for them, such as `~/agentcake`, you can delete that folder, unless it holds the data folder that you keep.

### On a server with Docker Compose

Run these commands on the server, in the release folder.

1. Remove AgentCake's and Caddy's containers and their images:

   ```sh
   docker compose down --rmi all
   ```

   The data stays in Docker's volumes.

   The images of earlier releases stay on the server if you kept them after an upgrade. To list them, run
   `docker image ls ghcr.io/tartini-ai/agentcake`. Remove each one with
   `docker image rm ghcr.io/tartini-ai/agentcake:<version>`. Older releases built their image on the server, as
   `agentcake-agentcake`. To remove it, run `docker image rm agentcake-agentcake`.

2. Keep or delete the data. The volume `agentcake-data` holds the recorded visits, the settings, and the site key. To
   delete it, run this command. You can't undo it.

   ```sh
   docker volume rm agentcake-data
   ```

   Caddy's volumes hold its certificates, its Let's Encrypt account, and its settings. To delete them too:

   ```sh
   docker volume rm agentcake-caddy-data agentcake-caddy-config
   ```

   Backups hold the visits and the secret too, such as the ones in `/var/backups/cake`. If you delete the data, delete
   the backups as well.

3. Delete the release folder, the release archive, and `SHA256SUMS`.

4. Delete the DNS records that you added for AgentCake, such as the A and AAAA records for `cake.example.com`. With
   an sslip.io name, there are none.
   If you opened the dashboard at a web address, also delete its records, such as for `agentcake.example.com`.

5. Remove the firewall rules that you added for AgentCake, such as for ports 80 and 443, or for the public port with
   the path option. Keep a rule if another program on the server uses its port, or if other servers use the rule.

### On a server with systemd

1. Stop AgentCake, and keep it from starting with the server:

   ```sh
   sudo systemctl disable --now cake
   ```

2. Remove the service:

   ```sh
   sudo rm /etc/systemd/system/cake.service
   ```

   If you added the folder `/etc/systemd/system/cake.service.d`, delete it too. Then reload systemd:

   ```sh
   sudo systemctl daemon-reload
   ```

3. Remove the program, with the older releases that upgrades kept:

   ```sh
   sudo rm -rf /opt/cake
   ```

4. Take AgentCake's site out of Caddy. With the path option, there's no Caddy: skip this step.
   - If you installed Caddy for AgentCake and it serves none of your own sites, remove it with your package manager,
     such as with `sudo apt purge caddy`. This also deletes its settings, its log folder, its certificates, and its
     Let's Encrypt account. Its lines in the system journal stay until the journal removes old lines.
   - Otherwise, remove the line `import agentcake.caddyfile` from `/etc/caddy/Caddyfile`, and delete
     `/etc/caddy/agentcake.caddyfile`. If you moved its `servers` block into your own global options, remove the lines
     that came from it. Older releases installed AgentCake's Caddyfile as `/etc/caddy/Caddyfile` itself. If yours is
     that file, remove AgentCake's site and the lines of its `servers` block from it instead.

     Then check the result with `sudo -u caddy caddy validate --config /etc/caddy/Caddyfile`. Once it prints
     `Valid configuration`, run `sudo systemctl reload caddy`, or `sudo systemctl restart caddy` if your global options
     have `admin off`. The copy of your Caddyfile that the installation saved, such as
     `/etc/caddy/Caddyfile.before-agentcake-2026-12-05`, can go too.

5. Keep or delete the data folder, `/var/lib/cake`. To delete it and its user, `cake`, run these commands. You can't
   undo them.

   ```sh
   sudo rm -rf /var/lib/cake
   ```

   ```sh
   sudo userdel cake
   ```

   Backups hold the visits and the secret too, such as the ones in `/var/backups/cake`. If you delete the data, delete
   the backups as well.

6. Delete the release folder, the release archive, and `SHA256SUMS`.

7. Delete the DNS records that you added for AgentCake, such as the A and AAAA records for `cake.example.com`. With
   an sslip.io name, there are none.
   If you opened the dashboard at a web address, also delete its records, such as for `agentcake.example.com`.

8. Remove the firewall rules that you added for AgentCake, such as for ports 80 and 443, or for the public port with
   the path option. Keep a rule if another program on the server uses its port, or if other servers use the rule.

### A server that you created for AgentCake

You can delete the whole server at your provider instead. This deletes its data too. To keep a copy of the data
first, see [Backups](../SERVER.md#backups).

1. Delete the DNS records that point to the server, such as the A and AAAA records for `cake.example.com`. With an
   sslip.io name, there are no records to delete. Instead, make sure that no page loads the script from that name
   anymore, cached pages included.
2. Wait until the records' TTL passes.
3. Delete the server, and release its static IP address. A reserved address that you don't use can still cost money.
   So can the server's snapshots and extra disks: delete them too, unless you keep them as a backup. Firewall rules
   that you created for the server at your provider stay too: delete them, unless other servers use them.

A DNS name that still points to a released address can send your visitors' browsers to someone else's server.

### Your registration

Uninstalling doesn't delete your registration at Tartini AI. To have it deleted, write to admin@tartini.ai, as
[Registration](../PRIVACY.md#registration-once-when-you-first-open-the-dashboard) says.
