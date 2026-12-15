# Contributing to AgentCake

Thank you for helping. Bugs, wrong classifications and ideas go to
[GitHub Issues](https://github.com/tartini-ai/agent-traffic-analytics/issues); security vulnerabilities go to
[`SECURITY.md`](SECURITY.md), not to an issue.

## Before you start

- **Open an issue first** for anything larger than a small fix, so that we agree on it before you write it.
- **AgentCake stays small.** One Python process, one SQLite database, the standard library only at run time, and no
  telemetry. A change that needs a dependency, or a network call while AgentCake runs other than the monthly download
  of its public lists (`agentcake/updates.py`), won't be merged.
- **A wrong classification is worth a report on its own.** Say which agent or browser it was and what the session
  page's reasons said; that helps more than a guess at the rule to change.

## Run it from source

You need Python 3.11 or newer and Node 24 (`web/.nvmrc`). Build the local pages once, then start this checkout:

```sh
cd web
npm ci --ignore-scripts
npm run build
cd ..
bin/agentcake start
```

Then open http://127.0.0.1:7878/. [`AGENTS.md`](AGENTS.md) says the same for a coding agent.

## Where things are

- [`agentcake/`](agentcake/): the program: command line, server, the four detection layers (`detect/`), the page script.
- [`web/`](web/): the local pages (React, shadcn/ui, the Frosting theme), built into files that `agentcake` serves.
- [`edge/`](edge/): the optional middleware for your website's server: Node, PHP, Python and WordPress.
- [`bin/`](bin/): the `agentcake` command.
- [`docs/`](docs/): the FAQ, the upload format, the privacy notice template, web server examples, README's pictures
  and its translations.
- [`deploy/`](deploy/): the systemd service for a Linux server ([`SERVER.md`](SERVER.md)).
- [`eval/`](eval/): how README's accuracy figures are measured.
- [`tests/`](tests/): the tests, one `test_<module>.py` per module, with their fixtures and the browser tests.
- [`tools/`](tools/): the checks below, the release build and the scripts that build the bundled lists.
- [`.github/`](.github/): the issue forms, the pull request template, the release and PyPI workflows, and the tests
  workflow, which runs the tests and checks below on Linux, macOS and Windows when the maintainers push a test branch.

## Tests and checks

A pull request passes the same tests and checks as a release. From the repository's root:

```sh
CAKE_HOME="$(mktemp -d)" python3 -I -X warn_default_encoding -W default -W error::EncodingWarning -m unittest discover -s tests -v
python3 tools/check_hardcode.py
python3 tools/check_imports.py
python3 tools/check_imports.py tools
python3 tools/check_size.py
```

Each check reports 0. With `-X warn_default_encoding -W error::EncodingWarning`, a test fails when code reads or writes
text without naming its encoding. On Windows such text uses the system's code page, not UTF-8. `-W default` keeps the
other warnings shown, as unittest shows them without a `-W` option. `CAKE_HOME` points the tests at an empty scratch
folder. The tests fail when it is not set or points at `~/.cake`, so they never read or change your own AgentCake
data. The browser tests run when `web/node_modules/playwright-core` is there (or `CAKE_PLAYWRIGHT` names another
copy), and say why they are skipped otherwise. For a change to the local pages, also run, in `web/`:

```sh
npm ci --ignore-scripts
npm run check:ui
npm run build
npm run visual
npm test
```

## Rules the checks keep

- **Standard library only** at run time (`tools/check_imports.py`).
- **Nothing hard-coded.** Ports, paths, limits, lists, header names and words come from `agentcake/defaults.json`,
  `agentcake/data/` or the design tokens (`tools/check_hardcode.py`).
- **Small files, one job each.** A source file over 400 lines is split (`tools/check_size.py`, `tools/limits.json`),
  and each module has its test, `tests/test_<module>.py`.
- **The interface follows [`DESIGN.md`](DESIGN.md).** shadcn/ui components and the tokens of
  `web/src/styles/tokens.css` only; a new look is a new variant, added to DESIGN.md and to the component overview
  (`#/components`). An intended change to a page updates the visual baseline (`npm run visual:update`) in the same pull
  request. The maintainers render the baselines on macOS, because fonts render differently on other systems. On another
  system, leave the baselines out of the pull request and say so in its description: a maintainer renders them.
- **No real personal data** in tests, fixtures, screenshots or examples: documentation address ranges only
  (192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24), and no real e-mail addresses, names or replays.
- **Other people's code** names its source and licence in the file's header and gets a row in
  [`THIRD_PARTY.md`](THIRD_PARTY.md). Code whose licence is unclear isn't used.

## Pull requests

- **One change per pull request**, with a test that fails without it.
- **Commit messages in English**, saying what changed and why.
- **Name what it touches** in the description: the detection, the page script, the local pages, the server middleware
  or the documents.
- **For rule or model changes**, include `agentcake eval` results from before and after the change. Your change must not
  misclassify more humans as agents.
- **Remember a result only while nothing later can change it.** A cache or a value stored once keeps a success only
  when no later evidence can outrank it, as Envoy's jwt_authn caches only the tokens that verified. A failure of the
  data waits until that data changes; a failure of the computer (too many open files, no memory, a busy database) is
  tried again after a wait that grows and never passes 5 minutes, as RFC 9520 section 3.2 says for DNS
  (`agentcake/failure_wait.py`).
