import { LiveInvestigation } from "./live-investigation";

export const metadata = { title: "Live investigation" };

export default function Investigate() {
  const hosted = Boolean(process.env.DASHBOARD_PUBLIC_ORIGIN || process.env.VERCEL === "1");
  return (
    <>
      <header className="page-heading">
        <h1>Live investigation</h1>
        <p>Investigate recent checkout activity using live metrics, logs, and traces. Model-powered runs require sign-in and use a daily allowance.</p>
      </header>
      <LiveInvestigation hosted={hosted} />
    </>
  );
}
