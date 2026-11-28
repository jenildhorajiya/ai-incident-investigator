"use client";

import { useState } from "react";

type HealthState = "idle" | "checking" | "ok" | "unavailable";

const messages: Record<HealthState, string> = {
  idle: "Health check has not run.",
  checking: "Checking backend health…",
  ok: "Backend is healthy.",
  unavailable: "Backend health check failed. Try again.",
};

export default function Home() {
  const [health, setHealth] = useState<HealthState>("idle");

  async function checkHealth() {
    setHealth("checking");
    try {
      const response = await fetch("/api/healthz", {
        cache: "no-store",
        signal: AbortSignal.timeout(8_000),
      });
      const healthy = response.ok && (await response.json())?.status === "ok";
      setHealth(healthy ? "ok" : "unavailable");
    } catch {
      setHealth("unavailable");
    }
  }

  return (
    <main className="mx-auto flex min-h-screen max-w-3xl items-center px-6 py-16">
      <section className="w-full rounded-2xl border border-slate-700 bg-slate-900 p-7 sm:p-10">
        <h1 className="text-3xl font-semibold tracking-tight sm:text-4xl">
          AI Incident Investigator
        </h1>
        <p className="mt-4 text-slate-300">
          Check whether the investigation API is reachable.
        </p>
        <button
          type="button"
          onClick={checkHealth}
          disabled={health === "checking"}
          className="mt-8 rounded-lg bg-cyan-300 px-4 py-2 font-semibold text-slate-950 hover:bg-cyan-200 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-cyan-300 disabled:opacity-60"
        >
          Check backend health
        </button>
        <p role="status" className="mt-4 text-sm text-slate-300">
          {messages[health]}
        </p>
      </section>
    </main>
  );
}
