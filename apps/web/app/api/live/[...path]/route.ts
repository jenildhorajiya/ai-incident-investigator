import type { NextRequest } from "next/server";

export const runtime = "nodejs";
export const maxDuration = 60;

const noStore = { "Cache-Control": "no-store, no-transform", "Referrer-Policy": "no-referrer" };
const runPath = /^runs\/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}(?:\/events)?$/;
const limitBytes = 8_192;

type Context = { params: Promise<{ path: string[] }> };

function error(status: number, detail: string) {
  return Response.json({ detail }, { status, headers: noStore });
}

async function boundedBody(request: NextRequest) {
  const reader = request.body?.getReader();
  if (!reader) return null;
  const decoder = new TextDecoder();
  let body = "";
  let total = 0;
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) return body + decoder.decode();
      total += value.byteLength;
      if (total > limitBytes) {
        await reader.cancel();
        return null;
      }
      body += decoder.decode(value, { stream: true });
    }
  } finally {
    reader.releaseLock();
  }
}

async function proxy(request: NextRequest, { params }: Context) {
  const path = (await params).path.join("/");
  const post = request.method === "POST";
  const oauth = path === "oauth/start" || path === "oauth/callback";
  const callback = path === "oauth/callback";
  const allowed = post
    ? ["session", "logout", "runs"].includes(path)
    : path === "session" || oauth || runPath.test(path);
  if (!allowed) return error(404, "Not found.");
  const publicOrigin = process.env.DASHBOARD_PUBLIC_ORIGIN;
  const hosted = Boolean(publicOrigin || process.env.VERCEL === "1");
  const host = request.headers.get("host");
  const expectedOrigin = publicOrigin ?? (host && `${request.nextUrl.protocol}//${host}`);
  if ((request.headers.get("sec-fetch-site") === "cross-site" && !callback)
    || (post && (!expectedOrigin || request.headers.get("origin") !== expectedOrigin))) {
    return error(403, "Cross-site requests are blocked.");
  }
  if (publicOrigin && host !== new URL(publicOrigin).host) {
    return error(404, "Live mode is only available on the configured site.");
  }
  const backend = process.env.API_BASE_URL;
  const secret = process.env.DASHBOARD_PROXY_SECRET;
  if (hosted && (!backend || !publicOrigin || !secret || !backend.startsWith("https://"))) {
    return error(503, "Live investigation is not configured for this site.");
  }
  const streaming = path.endsWith("/events");
  try {
    const target = new URL(`/api/live/${path}`, backend ?? "http://127.0.0.1:8000");
    const headers = new Headers();
    for (const key of ["last-event-id", "content-type", "sec-fetch-site"]) {
      const value = request.headers.get(key);
      if (value) headers.set(key, value);
    }
    const cookieNames = hosted
      ? ["__Host-incident_session", "__Host-incident_oauth"]
      : ["incident_dev_session"];
    const cookies = cookieNames.flatMap((name) => {
      const value = request.cookies.get(name)?.value;
      return value && /^[A-Za-z0-9_.-]{1,350}$/.test(value) ? [`${name}=${value}`] : [];
    });
    if (cookies.length) headers.set("cookie", cookies.join("; "));
    if (secret && hosted) headers.set("x-incident-proxy-secret", secret);
    const after = request.nextUrl.searchParams.get("after");
    if (streaming && after !== null) target.searchParams.set("after", after);
    if (callback) {
      for (const key of ["state", "code"]) {
        const value = request.nextUrl.searchParams.get(key);
        if (value && value.length <= 256) target.searchParams.set(key, value);
      }
    }
    const body = post ? await boundedBody(request) : null;
    if (post && body === null) return error(413, "Invalid or oversized request body.");
    const upstream = await fetch(target, {
      method: request.method,
      headers,
      body,
      cache: "no-store",
      redirect: "manual",
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(hosted ? 52_000 : streaming ? 30_000 : 8_000)]),
    });
    const outgoing = new Headers(noStore);
    const location = upstream.headers.get("location");
    if (location && upstream.status === 303 && oauth) {
      const redirect = new URL(location);
      const valid = path === "oauth/start"
        ? redirect.origin === "https://github.com" && redirect.pathname === "/login/oauth/authorize"
        : redirect.origin === publicOrigin && redirect.pathname === "/investigate";
      if (!valid) return error(502, "Unexpected authentication redirect.");
      outgoing.set("location", redirect.toString());
    } else {
      const type = upstream.headers.get("content-type") ?? "";
      if (upstream.status !== 204 && !type.startsWith("application/json")
        && !(streaming && type.startsWith("text/event-stream"))) {
        return error(503, "The live API may be starting. Try again shortly.");
      }
    }
    for (const key of ["content-type", "x-accel-buffering"]) {
      const value = upstream.headers.get(key);
      if (value) outgoing.set(key, value);
    }
    for (const cookie of upstream.headers.getSetCookie()) outgoing.append("set-cookie", cookie);
    return new Response(upstream.body, { status: upstream.status, headers: outgoing });
  } catch {
    return error(503, "Live API unavailable. Try again shortly.");
  }
}

export const GET = proxy;
export const POST = proxy;
