"use client";

import { useState } from "react";

type HealthState = "idle" | "checking" | "ok" | "unavailable";

const messages: Record<HealthState, string> = {
  idle: "Health check has not run.",
  checking: "Checking backend health…",
  ok: "Backend is healthy.",
  unavailable: "Backend health check failed. Try again.",
};

export function HealthCheck() {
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
    <div className="health-check">
      <button type="button" className="button secondary" onClick={checkHealth}
        disabled={health === "checking"}>
        Check backend health
      </button>
      <p role="status">{messages[health]}</p>
    </div>
  );
}
