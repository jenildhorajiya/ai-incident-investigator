import { LiveInvestigation } from "./live-investigation";

export const metadata = { title: "Live investigation" };

export default function Investigate() {
  return (
    <>
      <header className="page-heading">
        <h1>Live investigation</h1>
        <p>Sign in with a development account to investigate recent checkout activity.</p>
      </header>
      <LiveInvestigation />
    </>
  );
}
