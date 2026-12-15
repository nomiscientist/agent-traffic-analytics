// The pages' only way to cake's data: typed GET / POST of the JSON in ./types.ts, and useApi() for what every
// page shows before its data is there (loading) or when it can't get it (failed). Same idea as PostHog 1.0.0's
// frontend/src/Api.js (MIT): one small fetch wrapper that turns the server's error body into an error. No code copied.
import { useEffect, useRef, useState, type DependencyList } from "react"
import { PRODUCT_NAME } from "@/lib/product"
import type { SessionDeletion } from "./session-types"
import type { DateRange, FunnelReport, LoginPayload, LoginState, Overview, OverviewQuery, PasswordPayload, Registration, ReplayChunk, SessionDetail, SessionsPage, SessionsQuery, Settings, SettingsUpdate, Setup, SignupPayload, Timezones, WebAnalytics, WebQuery } from "./types"

/** Relative to the page, like the built assets (vite base "./"), so the pages work under any path. */
const BASE = "api/"

/** What a page says when cake doesn't answer at all. */
export const UNREACHABLE = `Can't reach ${PRODUCT_NAME}. Make sure it's running, and then try again.`

/** A request that failed. status 0 = cake could not be reached; message = what to show. */
export class ApiError extends Error {
  readonly status: number
  constructor(message: string, status: number) {
    super(message)
    this.name = "ApiError"
    this.status = status
  }
}

/** The answer to a request that needs a login it doesn't have, on the dashboard at a web address (web/README.md). */
const NEEDS_LOGIN = 401
/** The login's own address, whose 401 is an incorrect password. */
const LOGIN = "login"
let loginLost: ((said: string) => void) | null = null
/** The logins this page has made: a request sent before the latest one has nothing to say about it. */
let logins = 0

/** Who is told, with what the server said, when any other request sent since the latest login is answered 401 (the
 *  login ended, or there was none): the login gate (pages/login.tsx), which then shows the login page. null: nobody. */
export function onLoginLost(listener: ((said: string) => void) | null) {
  loginLost = listener
}

/** For the login gate, once a login succeeded: a 401 to a request sent before it is about the login before. */
export function loggedIn() {
  logins += 1
}

/** "?a=1&b=2" from the parameters that are set; one set to "" goes as "key=" (a table row's empty key: no referrer). */
function query(params: Record<string, string | undefined>) {
  const q = new URLSearchParams(Object.entries(params).filter((p): p is [string, string] => p[1] !== undefined))
  const s = q.toString()
  return s ? `?${s}` : ""
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const sentIn = logins
  let response: Response
  try {
    response = await fetch(BASE + path, { ...init, headers: { Accept: "application/json", ...init.headers } })
  } catch (error) {
    if (init.signal?.aborted) throw error
    throw new ApiError(UNREACHABLE, 0)
  }
  // the login gate hears of it before the request's own caller, so a page never shows this error in the login's place
  const ended = response.status === NEEDS_LOGIN && path !== LOGIN && sentIn === logins
  const text = await response.text()
  let body: unknown
  try {
    body = JSON.parse(text)
  } catch {
    throw told(ended, new ApiError(`${PRODUCT_NAME} returned an unexpected response (HTTP status ${response.status}). Try again.`, response.status))
  }
  if (!response.ok) {
    const said = typeof body === "object" && body !== null && "error" in body && typeof body.error === "string" ? body.error : null
    throw told(ended, new ApiError(said ?? `${PRODUCT_NAME} returned HTTP status ${response.status}. Try again.`, response.status))
  }
  return body as T
}

/** The error a request ends with, the login gate told of it first when it says the login ended. */
function told(ended: boolean, error: ApiError) {
  if (ended) loginLost?.(error.message)
  return error
}

/** A POST of JSON: body is the text sent. */
const post = <T>(path: string, body: string) =>
  request<T>(path, { method: "POST", headers: { "Content-Type": "application/json" }, body })

/** One function per endpoint; web/README.md and ./types.ts describe them. */
export const api = {
  overview: (q: OverviewQuery, signal?: AbortSignal) => request<Overview>("overview" + query(q), { signal }),
  web: (q: WebQuery, signal?: AbortSignal) => request<WebAnalytics>("web" + query(q), { signal }),
  funnel: (range: DateRange, steps: string[], signal?: AbortSignal) => {
    const params = new URLSearchParams({ range })
    for (const path of steps) params.append("step", path)
    return request<FunnelReport>("funnel?" + params.toString(), { signal })
  },
  sessions: (q: SessionsQuery, signal?: AbortSignal) => request<SessionsPage>("sessions" + query(q), { signal }),
  session: (id: string, signal?: AbortSignal) => request<SessionDetail>(`session/${encodeURIComponent(id)}`, { signal }),
  /** tab: one of the session's tabs (SessionTab.id) in a session of more than one; left out for a session of one. */
  replayChunk: (id: string, chunk: number, signal?: AbortSignal, tab?: string) =>
    request<ReplayChunk>(`session/${encodeURIComponent(id)}/replay${query({ chunk: String(chunk), tab })}`, { signal }),
  settings: (signal?: AbortSignal) => request<Settings>("settings", { signal }),
  saveSettings: (update: SettingsUpdate) => post<Settings>("settings", JSON.stringify(update)),
  setup: (signal?: AbortSignal) => request<Setup>("setup", { signal }),
  timezones: (signal?: AbortSignal) => request<Timezones>("timezones", { signal }),
  /** "Delete all data" on the settings page, after its Dialog: every session and its replay (POST /api/delete). */
  deleteEverything: () => post<SessionDeletion>("delete", JSON.stringify({ all: true })),
  /** Deletes exactly the visit named by the displayed session ID, every tab and its replay, and no later visit of a tab. */
  deleteSession: (id: string) => post<SessionDeletion>("delete", JSON.stringify({ visit: id })),
  registration: (signal?: AbortSignal) => request<Registration>("register", { signal }),
  /** The press of "Register and continue": body is the very text "View registration data" showed (src/lib/registration.ts). */
  register: (body: string) => post<Registration>("register", body),
  /** Whether this browser has a login to the dashboard at a web address; 404 on the local page, which has none. */
  loginState: (signal?: AbortSignal) => request<LoginState>(LOGIN, { signal }),
  /** The login page's button: the email address and the password as typed. */
  logIn: (email: string, password: string) => post<LoginState>(LOGIN, JSON.stringify({ email, password } satisfies LoginPayload)),
  /** The top bar's "Log out": this browser's login ends. */
  logOut: () => post<LoginState>("logout", JSON.stringify({})),
  /** The account, while none is set up: the email address and the password as typed; a login once it is set up. */
  signUp: (email: string, password: string) => post<LoginState>("signup", JSON.stringify({ email, password } satisfies SignupPayload)),
  /** Settings' "Change password": this browser stays logged in, every other one is logged out. */
  changePassword: (current: string, password: string) => post<LoginState>("password", JSON.stringify({ current, password } satisfies PasswordPayload)),
}

type LoadState<T> = { status: "loading" } | { status: "failed"; error: ApiError } | { status: "ready"; data: T }
export type ApiState<T> = LoadState<T> & { retry: () => void }

/** Calls `load` on mount and whenever `deps` change (list what `load` reads, as for useEffect). While new data loads
 *  the old data stays on screen, so a filter change doesn't blank the page; an answer that arrives after a newer
 *  request, or after the page is gone, is dropped. */
export function useApi<T>(load: (signal: AbortSignal) => Promise<T>, deps: DependencyList): ApiState<T> {
  const [state, setState] = useState<LoadState<T>>({ status: "loading" })
  const [attempt, setAttempt] = useState(0)
  // `load` is a new function on every render; `deps` says when it actually asks for something else.
  useEffect(() => {
    const controller = new AbortController()
    load(controller.signal).then(
      (data) => { if (!controller.signal.aborted) setState({ status: "ready", data }) },
      (error: unknown) => { if (!controller.signal.aborted) setState({ status: "failed", error: asApiError(error) }) },
    )
    return () => controller.abort()
  }, [...deps, attempt])
  const retry = () => { setState({ status: "loading" }); setAttempt((n) => n + 1) }
  return { ...state, retry }
}

/** A request a filter starts as it is picked: the page's useApi `load` takes it (`take`) instead of asking again, so it
 *  is on its way while React draws the page with the new filter (startTransition: the whole page again, still with the
 *  old data) and before the effect that would only then ask. Anything else asks as before (a link, Back, Try again).
 *  `drawn` is the filter the page is drawn for: a pick of it starts nothing. A request no render will take is aborted
 *  and forgotten: by the next pick, once a page is drawn for another filter (a pick back to the one drawn, or Back,
 *  before the page for it was drawn), or when the page goes; so a later Back or link never takes an old answer. */
export function useEarlyRequest<K, T>(ask: (key: K, signal: AbortSignal) => Promise<T>, drawn: K) {
  const early = useRef<{ key: K; answer: Promise<T>; controller: AbortController } | null>(null)
  const drop = () => { early.current?.controller.abort(); early.current = null }
  useEffect(() => drop, [])
  useEffect(() => { if (early.current && early.current.key !== drawn) drop() })  // after each commit
  const start = (key: K) => {
    drop()
    if (key === drawn) return
    const controller = new AbortController()
    const answer = ask(key, controller.signal)
    answer.catch(() => undefined)  // what failed is said by the useApi that takes it, as for its own request
    early.current = { key, answer, controller }
  }
  const take = (key: K, signal: AbortSignal) => {
    const started = early.current
    early.current = null
    if (!started || started.key !== key) {
      started?.controller.abort()
      return ask(key, signal)
    }
    signal.addEventListener("abort", () => started.controller.abort())
    return started.answer
  }
  return { start, take }
}

export const asApiError = (error: unknown) =>
  error instanceof ApiError ? error : new ApiError(error instanceof Error ? error.message : String(error), 0)
