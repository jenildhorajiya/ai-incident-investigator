import type { NextRequest } from "next/server";

const noStore = { "Cache-Control": "no-store, no-transform" };
const runPath = /^runs\/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}(?:\/events)?$/;

type Context = { params: Promise<{ path: string[] }> };

async function proxy(request: NextRequest, { params }: Context) {
  const path = (await params).path.join("/");
  const post = request.method === "POST";
  const allowed = post
    ? ["session", "logout", "runs"].includes(path)
    : path === "session" || runPath.test(path);
  if (!allowed) return Response.json({ detail: "Not found." }, { status: 404, headers: noStore });
  const host = request.headers.get("host");
  const expectedOrigin = host && `${request.nextUrl.protocol}//${host}`;
  if (request.headers.get("sec-fetch-site") === "cross-site"
    || (post && (!expectedOrigin || request.headers.get("origin") !== expectedOrigin))) {
    return Response.json({ detail: "Cross-site requests are blocked." }, { status: 403, headers: noStore });
  }
  const streaming = path.endsWith("/events");
  try {
    const target = new URL(`/api/live/${path}`, process.env.API_BASE_URL ?? "http://127.0.0.1:8000");
    const headers = new Headers();
    for (const key of ["cookie", "last-event-id", "content-type"]) {
      const value = request.headers.get(key);
      if (value) headers.set(key, value);
    }
    const after = request.nextUrl.searchParams.get("after");
    if (streaming && after !== null) target.searchParams.set("after", after);
    const upstream = await fetch(target, {
      method: request.method,
      headers,
      body: post ? request.body : null,
      ...(post ? { duplex: "half" } : {}),
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(streaming ? 30_000 : 8_000)]),
    });
    const outgoing = new Headers(noStore);
    for (const key of ["content-type", "x-accel-buffering"]) {
      const value = upstream.headers.get(key);
      if (value) outgoing.set(key, value);
    }
    for (const cookie of upstream.headers.getSetCookie()) outgoing.append("set-cookie", cookie);
    return new Response(upstream.body, { status: upstream.status, headers: outgoing });
  } catch {
    return Response.json({ detail: "Live API is unavailable." }, { status: 503, headers: noStore });
  }
}

export const GET = proxy;
export const POST = proxy;
