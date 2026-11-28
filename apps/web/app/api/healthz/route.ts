const headers = { "Cache-Control": "no-store" };

export async function GET() {
  const baseUrl = process.env.API_BASE_URL ?? "http://127.0.0.1:8000";
  try {
    const upstream = await fetch(new URL("/healthz", baseUrl), {
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(3_000),
    });

    if (upstream.ok && (await upstream.json())?.status === "ok") {
      return Response.json({ status: "ok" }, { headers });
    }
  } catch {
    // Configuration, transport, timeout, and malformed responses map to 503.
  }

  return Response.json({ status: "unavailable" }, { status: 503, headers });
}
