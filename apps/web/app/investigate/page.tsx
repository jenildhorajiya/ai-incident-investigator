import { LiveInvestigation } from "./live-investigation";

export const metadata = { title: "Live investigation" };

export default function Investigate() {
  const hosted = Boolean(process.env.DASHBOARD_PUBLIC_ORIGIN || process.env.VERCEL === "1");
  return (
    <>
      <header className="page-heading">
        <h1>Live investigation</h1>
        <p>Sign in to investigate recent checkout activity.</p>
      </header>
      <LiveInvestigation hosted={hosted} />
    </>
  );
}
