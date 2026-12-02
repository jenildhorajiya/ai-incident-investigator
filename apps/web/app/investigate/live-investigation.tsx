"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import type { Progress, Run } from "../components/contracts";
import { EvidenceList, Execution, Report } from "../components/report";

const api = "/api/live";
const remembered = "incident-dashboard-run";
const services = ["api-gateway", "order-service", "inventory-service", "payment-service"];

class ApiError extends Error {
  constructor(readonly status: number, message: string) { super(message); }
}

async function call<T>(path: string, body?: object): Promise<T> {
  const response = await fetch(api + path, body === undefined ? { cache: "no-store" } : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (response.status === 204) return undefined as T;
  const value = await response.json();
  if (!response.ok) {
    const detail = typeof value.detail === "string" ? value.detail : "Live request failed.";
    const resetAt = response.status === 429 && typeof value.reset_at === "string"
      ? Date.parse(value.reset_at) : NaN;
    const reset = Number.isFinite(resetAt) ? new Intl.DateTimeFormat(undefined, {
      month: "short", day: "numeric", year: "numeric",
      hour: "numeric", minute: "2-digit", timeZoneName: "short",
    }).format(resetAt) : null;
    throw new ApiError(response.status, reset ? `${detail} Resets ${reset}.` : detail);
  }
  return value as T;
}

export function LiveInvestigation({ hosted }: { hosted: boolean }) {
  const [owner, setOwner] = useState<string | null>(null);
  const [ready, setReady] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [canStart, setCanStart] = useState(!hosted);
  const [signInAvailable, setSignInAvailable] = useState(true);
  const [runId, setRunId] = useState<string | null>(null);
  const [run, setRun] = useState<Run | null>(null);
  const [events, setEvents] = useState<Progress[]>([]);
  const [connection, setConnection] = useState("Connecting to progress…");
  const [restarts, setRestarts] = useState(0);
  const checkpoint = useRef(-1);

  useEffect(() => {
    let active = true;
    const errors: Record<string, string> = {
      access_denied: "This GitHub account is not approved for live investigations.",
      invalid_state: "The sign-in link expired. Start sign-in again.",
      provider_unavailable: "GitHub sign-in is temporarily unavailable.",
      session_unavailable: "The API could not save your session.",
    };
    const authError = new URLSearchParams(window.location.search).get("auth_error");
    call<{ owner: string; can_start: boolean }>("/session").then(({ owner, can_start }) => {
      if (!active) return;
      setOwner(owner);
      setCanStart(can_start);
      if (can_start) setRunId(sessionStorage.getItem(remembered));
    }).catch((error: unknown) => {
      if (!active) return;
      if (error instanceof ApiError && error.status === 401) {
        if (authError && Object.hasOwn(errors, authError)) setMessage(errors[authError]);
        return;
      }
      if (hosted) setSignInAvailable(false);
      setMessage(error instanceof Error ? error.message : "Could not check the session.");
    }).finally(() => { if (active) setReady(true); });
    return () => { active = false; };
  }, [hosted]);

  useEffect(() => {
    if (!runId || !owner) return;
    const path = `/runs/${runId}`;
    const after = checkpoint.current === -1 ? "" : `?after=${checkpoint.current}`;
    const stream = new EventSource(api + path + "/events" + after);
    let active = true;

    function expire() {
      if (!active) return;
      stream.close();
      sessionStorage.removeItem(remembered);
      setOwner(null);
      setRunId(null);
      setRun(null);
      setEvents([]);
      setMessage("Your session expired. Sign in again.");
    }

    function loadResult() {
      return call<Run>(path).then((current) => {
        if (active) setRun(current);
        return current;
      });
    }

    function failed(error: unknown) {
      if (!active) return;
      if (error instanceof ApiError && error.status === 401) expire();
      else if (error instanceof ApiError && error.status === 404) {
        stream.close();
        sessionStorage.removeItem(remembered);
        setRunId(null);
        setMessage(error.message);
      } else setConnection("Progress connection unavailable. Reconnect to retry.");
    }

    stream.onopen = () => setConnection("Receiving progress");
    stream.addEventListener("progress", (event: MessageEvent<string>) => {
      const item = JSON.parse(event.data) as Progress;
      if (!active || item.sequence <= checkpoint.current) return;
      checkpoint.current = item.sequence;
      setEvents((previous) => [...previous, item]);
    });
    stream.addEventListener("terminal", () => {
      stream.close();
      loadResult().then(() => {
        if (active) setConnection("Investigation ended");
      }).catch(failed);
    });
    stream.addEventListener("session-expired", expire);
    stream.addEventListener("stream-unavailable", () => {
      stream.close();
      setConnection("Progress connection unavailable. Reconnect to retry.");
    });
    stream.onerror = () => {
      setConnection("Progress interrupted. Reconnecting…");
      if (stream.readyState === EventSource.CLOSED) {
        loadResult().then((current) => {
          if (active) setConnection(current.report
            ? "Investigation ended"
            : "Progress unavailable. Reconnect to retry.");
        }).catch(failed);
      }
    };
    return () => { active = false; stream.close(); };
  }, [owner, runId, restarts]);

  function failure(error: unknown) {
    setMessage(error instanceof Error ? error.message : "Live request failed.");
    if (error instanceof ApiError && error.status === 401 && owner) {
      setOwner(null);
      setRunId(null);
      setRun(null);
      setEvents([]);
    }
  }

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const body = { owner: data.get("owner"), token: data.get("token") };
    form.reset();
    setMessage("");
    setBusy(true);
    try {
      const result = await call<{ owner: string }>("/session", body);
      checkpoint.current = -1;
      setOwner(result.owner);
      setRunId(sessionStorage.getItem(remembered));
    } catch (error) { failure(error); }
    finally { setBusy(false); }
  }

  async function signOut() {
    try {
      await call("/logout", {});
      sessionStorage.removeItem(remembered);
      setOwner(null);
      setRunId(null);
      setRun(null);
      setEvents([]);
      setMessage("");
    } catch (error) { failure(error); }
  }

  async function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setMessage("");
    setBusy(true);
    try {
      const { id } = await call<{ id: string }>("/runs", {
        question: data.get("question"),
        service: data.get("service") || null,
        minutes: Number(data.get("minutes")),
      });
      checkpoint.current = -1;
      setRun(null);
      setEvents([]);
      setConnection("Connecting to progress…");
      sessionStorage.setItem(remembered, id);
      setRunId(id);
    } catch (error) { failure(error); }
    finally { setBusy(false); }
  }

  if (!ready) return <p role="status">Checking development session…</p>;

  return (
    <div className="stack">
      <section className="panel">
        {owner === null ? hosted ? (
          <>
            <h2>Sign in</h2>
            {signInAvailable
              ? <form action="/api/live/oauth/start" method="get">
                  <button className="button primary" type="submit">Sign in with GitHub</button>
                </form>
              : <button className="button secondary" type="button" onClick={() => window.location.reload()}>Retry connection</button>}
          </>
        ) : (
          <>
            <h2>Development sign-in</h2>
            <p className="muted">Use a development account configured on the API server.</p>
            <form onSubmit={signIn} className="form">
              <label>Account <input name="owner" required autoComplete="username" maxLength={40} /></label>
              <label>Access token <input name="token" type="password" required autoComplete="current-password" maxLength={256} /></label>
              <button className="button primary" disabled={busy}>Sign in</button>
            </form>
          </>
        ) : (
          <>
            <div className="panel-heading">
              <h2>{canStart ? "Start an investigation" : "Signed in"}</h2>
              <button className="button secondary" onClick={signOut} type="button">Sign out</button>
            </div>
            <p className="muted">
              Signed in as {owner}. {canStart ? "Starts count toward your daily quota." : "Live investigations are disabled."}
            </p>
            {canStart && <form onSubmit={start} className="form">
              <label>Question <textarea name="question" rows={3} required maxLength={1000}
                placeholder="Which service is contributing most to checkout latency?" /></label>
              <div className="form-grid">
                <label>Service <select name="service">
                  <option value="">All checkout services</option>
                  {services.map((service) => <option key={service}>{service}</option>)}
                </select></label>
                <label>
                  Lookback window (minutes)
                  <input name="minutes" type="number" required min={1} max={480} defaultValue={5} aria-describedby="lookback-limit" />
                </label>
              </div>
              <p className="muted" id="lookback-limit">Up to 480 minutes (8 hours). Shorter windows show finer metric detail.</p>
              <button className="button primary" disabled={busy || Boolean(runId && !run?.report)}>Start investigation</button>
            </form>}
          </>
        )}
        {message && <p role="alert" className="alert">{message}</p>}
      </section>
      {owner && runId && (
        <>
          <section className="panel">
            <div className="panel-heading">
              <h2>Live progress</h2>
              {!run?.report && <button type="button" className="button secondary" onClick={() => setRestarts((n) => n + 1)}>Reconnect progress</button>}
            </div>
            <p role="status">{connection}</p>
            <p className="metadata">Run <code>{runId}</code></p>
            {run && <p className="metadata">Live trace identifiers and raw telemetry are restricted.</p>}
          </section>
          {run && <Report run={run} />}
          {run && <EvidenceList rows={run.evidence} />}
          <Execution events={events} />
        </>
      )}
    </div>
  );
}
