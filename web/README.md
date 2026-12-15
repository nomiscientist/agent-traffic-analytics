# web/ · cake's local pages (shadcn/ui + Frosting theme)

Rules: [`../DESIGN.md`](../DESIGN.md). Users never need Node: a release runs `npm ci --ignore-scripts && npm run build`
and ships `dist/` (static files); cake (Python) serves them and a JSON API under `/api`. Build with Node 24.22.1, the
release's (`.nvmrc`, so `nvm use` picks it; `package.json` asks for 22.22.0 or newer, as react-router does).

    npm ci --ignore-scripts # exact versions from package-lock.json
    npm run dev             # http://127.0.0.1:5179/ (answers /api from the fixtures)
    npm run build           # type-check + dist/ (the app) + check:dist
    npm run check:ui        # UI rules + DESIGN.md token table + check:schemas
    npm test                # node --test on scripts/*.test.mjs and tests/*.test.mjs: the schema checker, the fixture /api, check:dist,
                            # and the pages in Chromium (tests/: home, dashboard, the session list, the session and replay pages,
                            # the registration card, light under a dark system)
    npm run visual          # pixel diff of the component overview + 11 pages against visual/baseline/
    npm run visual:update   # accept the current look as the baseline (commit it with the change)
    npm run shots -- <dir>  # 1280px and 485px screenshots of every page, fails on horizontal scroll
    node scripts/replay-fixtures.mjs  # re-records the sample replays in the test site's shop (tests/site; a scratch AgentCake, ~3 min)
    node scripts/favicon.mjs          # redraws public/favicon.ico (Crumb's head) from the built pages; after npm run build

Routes: `#/` (no data yet), `#/dashboard`, `#/sessions`, `#/sessions/<id>`, `#/settings`, `#/components`, each behind the
registration card until AgentCake has registered (DESIGN.md §6.6) and, on the dashboard at a web address, behind the
login page until this browser has logged in (DESIGN.md §6.7); until the first session, `#/` and `#/dashboard` show how
to connect the website (DESIGN.md §6.3). The top bar shows the website (DESIGN.md §6.2).
Screenshots and the visual test use Playwright's Chromium; set `CAKE_CHROME` to its executable if it is not found. It
runs with rendering switches that give the same pixels on every run however busy the machine is (CPU raster, every
compositing stage done before a frame: `STABLE_RENDERING` in `scripts/shots.mjs`); the visual test's threshold stays.

## Data: `/api`

The pages hold no data. Each page asks cake for JSON through `src/data/api.ts` (one function per endpoint, relative URLs
`api/…` so the pages work under any path) and shows `PageLoading` until the answer arrives, `PageError` with "Try again"
if it doesn't (`src/components/cake/page-state.tsx`). The contract has three parts that `npm run check:ui` keeps equal:

- `src/data/types.ts`: one TypeScript type per endpoint, with the conventions (snake_case keys, times inside a session in
  milliseconds, wall-clock times formatted by the server, errors as `{"error": "…"}`);
- `src/data/schema/<endpoint>.schema.json`: the same shapes as JSON Schema, for the Python tests. They use only the
  keywords `scripts/json-schema.mjs` knows (type, enum, const, properties, required, additionalProperties, items,
  minItems, maxItems, minimum, maximum, minLength, pattern, `$ref`, `$defs`), so the Python side can check answers with
  the same few rules and the standard library; every object is closed (`additionalProperties: false`);
- `src/data/fixtures/<endpoint>.json`, and more under `fixtures/<endpoint>/`: sample answers (the design's made-up data;
  the replays are recorded, see below).

| Endpoint | Answer | Schema |
|---|---|---|
| `GET /api/overview?range=24h\|7d\|30d\|all` | `Overview`: counts, the human + agent top block, the agents seen, page views and pages per session, the latest Agent sessions, disk use, the coverage table's wording | `overview` |
| `GET /api/web?range=24h\|7d\|30d\|all&intent=` | `WebAnalytics`: visitors and page views (all and by verdict), active time spent (all and by verdict), the Trends chart's five metrics for Human and Agent by hour or day, and the time zone they're in, the same five for each agent (Top agents; with `intent`, only the sessions of that likely intent), the Paths table, and the Sources, Devices and Geography tables (a row per value of each breakdown) | `web` |
| `GET /api/funnel?range=&step=&step=` | `FunnelReport`: Agent and Human session counts for each step once the session reaches the preceding steps in order. Each `step` is an exact path without the query string or fragment. | `funnel` |
| `GET /api/sessions?verdict=&agent=&intent=&range=&path=&cursor=` | `SessionsPage` with group counts, agent names, newest sessions, how many sessions have each likely intent under the other filters, and a `next` cursor. An exact stored pathname in `path` keeps Agent and Human sessions with a matching view in any counted tab; `intent` keeps the sessions of one likely intent. | `sessions` |
| `GET /api/session/<id>` | `SessionDetail`: the session, title, summary, timeline, the pages in the order they opened, four reason layers, the likely intent and its reasons (null until it is worked out; with `guessed`, the last reason is the note on pages recognized by a common address), actions, replay (chunks, the session's clock `epoch_ms`, `handoff_lead_ms`, why it is `missing`), server half; for a session of more than one tab also each tab (`tabs`), the tab to follow at each moment (`follow`), the tab the verdict rests on, and the tab an older address named; `<id>` may be a tab's own id; 404 if unknown | `session` |
| `GET /api/session/<id>/replay?chunk=<n>&tab=<id>` | `ReplayChunk`: the rrweb events of chunk n (one per 10 s, as listed in the session, or in its tab `tab` of a session of more than one tab), on the session's clock; the replay page asks for a chunk only when it needs it | `replay` |
| `GET /api/settings` | `Settings` | `settings` |
| `POST /api/settings` (JSON, only the fields to change) | the whole `Settings`; 400 with an error body for a bad value | `settings-update` (body) |
| `GET /api/timezones` | `Timezones`: the time zones Settings lists, UTC first, each with its offset from UTC now | `timezones` |
| `POST /api/delete` (JSON: `{"visit": "<id>"}`, `{"sessions": ["<id>"]}` or `{"all": true}`) | the replay dialog deletes exactly the visit its session ID names, every tab of it. `agentcake delete` names sessions, each with the sessions cut from its tab. Settings deletes every session. The response reports sessions found, the database's rewrite, each backup (one that couldn't be cleaned has its `error`) and cake.log (`log_error`); running the same deletion again finishes what is left. | — |
| `GET /api/setup` | `Setup`: the sentence for a coding agent (EN / 中文), commands, example preview, how many sessions are recorded (the home page is the dashboard from the first one on) | `setup` |
| `GET /api/register` | `Registration`: whether this data folder has registered (until it has, every page shows the registration card), what it sent and when, the checks the card makes, where to ask for deletion | `register` |
| `POST /api/register` (JSON: the text "View registration data" shows) | the new `Registration` once Tartini AI took it; 400 for a body the page doesn't write, 409 when registered already, 502 / 503 saying why it wasn't sent | `register-payload` (body) |
| `GET /api/health` | `Health`: for `agentcake doctor` (the fields of cake 0.3.4); the pages don't use it | `health` |
| `GET /api/login` | `LoginState`: whether this browser has a login to the dashboard at a web address, and whether its one account (an email address and a password) is set up. {"logged_in": true, "password_set": true, "email": "…", "reset": "…"} with a login, even while logging in is closed (email: the account's, which Settings shows); {"logged_in": false, "password_set": true, "reset": "…"} without one, reset saying how to set the password again on the server (the login page shows it under its card once "Forgot password?" is pressed); {"logged_in": false, "password_set": false, "registered": …, "email_pattern": …, "email_max_chars": …, "company_max_chars": …} while no account is set up, when the page asks for one: until this data folder has registered, in the registration card's form, with the registration's rules; 403 while logging in is closed and this browser has no login; 404 on the local page (127.0.0.1), which has no login. | `login` |
| `POST /api/login` (JSON: `{"email": "…", "password": "…"}`) | `LoginState`: {"logged_in": true} and the login's cookie; 400 no email address or no password sent; 401 incorrect email address or password (one sentence for both); 429 this address waits (Retry-After, in seconds); 403 logging in is closed; 503 no account is set up. | `login-payload` (body) |
| `POST /api/signup` (JSON: `{"email": "…", "password": "…"}`) | `LoginState`. While no account is set up, whoever opens the dashboard first sets it up: {"logged_in": true} and the login's cookie, once; 400 an email address or a password the rules refuse, or a body without both; 409 an account is set up already (log in instead); 429 this address waits (Retry-After, in seconds). Only on the dashboard at a web address. Until this data folder has registered, the page then posts the registration to `/api/register`, the same press. | `signup-payload` (body) |
| `POST /api/password` (JSON: `{"current": "…", "password": "…"}`) | `LoginState`. Settings' Change password, with a login: {"logged_in": true}, this browser stays logged in and every other one is logged out; 400 an incorrect current password (counted as a failed login attempt), a new password the rules refuse, or a body without both; 429 and 403 as for a login; 401 the login has ended. Only on the dashboard at a web address. | `password-payload` (body) |
| `POST /api/logout` (JSON: `{}`) | `LoginState`. POST /api/logout (body {}): {"logged_in": false}, and this browser's login ends and its cookie is emptied, whether it had a live login, an ended one or none. | `login` |
| any other `/api` request, on the dashboard at a web address | Any other /api request: 503 while no account is set up, else 401 without a login. Every request: 421 for another host name; 403 for a POST that the dashboard's own page did not send, or an /api GET that another site or the website's pages sent; 415 for a POST that is not JSON. Each non-2xx answer is an ApiErrorBody: show its sentence. | `error` |
| any error | `ApiErrorBody` `{"error": "…"}` | `error` |

The dashboard and the session list are shot on real data: `fixtures/library/` holds cake's own answers
(`overview.json`, `sessions.json`, `setup.json`) on a fixed test library of recorded visits that the maintainers keep
with their recordings (two cake.js visits and the lab's 26 sessions), all made at one fixed moment in one time zone, so
the wall-clock words ("Today 09:28") never move; `fixtures/setup.json` is a fresh AgentCake's answer (nothing recorded:
the onboarding), `fixtures/register/first-run.json` its registration card, and `fixtures/register.json` the same
AgentCake once it has registered (a made-up registration written in, as a test tool does), which every other page is
shown behind. The maintainers write all six again after a change to the API or to how cake judges (then
`npm run visual:update`). `scripts/fixture-api.mjs` answers from `library/` first when asked to
(`serve(dist, { fixtures: "library" })`, the dashboard's and the session list's shots); every other sample is the design's.
`fixtures/login.json` is a browser with no login on the dashboard at a web address, the login page's shot, made at a
name of its own (`scripts/shots.mjs` `DASHBOARD_NAME`): at 127.0.0.1 the pages are the local page's and ask nothing
about a login. The samples' server answers GET `/api/login` with 404, as the local page does, so no other page shows it.

The fixtures exist only for screenshots and development: `scripts/fixture-api.mjs` answers `/api` from them in `npm run
visual`, `npm run shots`, `npm run dev`, `npm run preview` and `npm test` (same routes, filters and errors as cake). A
schema's samples are `fixtures/<endpoint>.json` and every file under `fixtures/<endpoint>/`: more sessions in
`session/<id>.json`, and each recorded replay in `replay/<id>/<n>.json`, one file per chunk. The replays are real:
cake.js recorded them in the shop (the demo shop until 0.4.0, now the test site in tests/site), read back with cake's own
`streams.read_events` (`node scripts/replay-fixtures.mjs` re-records them; what is typed is masked by cake.js and
checked absent). The build never includes the fixtures, and `scripts/check-dist.mjs` (the last step of `npm run build`)
fails if any sample session shows up in `dist/`. A change to the contract changes all three parts, and the Python side
with them.

The replay page plays rrweb-player 2.0.0-alpha.18, which cake ships in `agentcake/static/` and serves under `/static/`;
the pages load it at run time (no npm copy). The dev, preview, screenshot and test servers serve the same two files
(`scripts/cake-static.mjs`). DESIGN.md §6.4 describes how the page reads chunks, labels the cursor and says why a
replay is missing.
