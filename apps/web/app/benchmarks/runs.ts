import original from "../../../../evals/incidents/heldout-73-paid-v1/results.json";
import paid from "../../../../evals/incidents/heldout-73-paid-v2/results.json";
import rules from "../../../../evals/incidents/heldout-73-v1/results.json";
import pairedOriginal from "../../../../evals/incidents/heldout-73-agent-paired-v2/results.json";
import pairedFresh from "../../../../evals/incidents/heldout-107-agent-paired-v2/results.json";
import higherOutput from "../../../../evals/incidents/heldout-107-agent-output-5200-v1/results.json";

export const repository = "https://github.com/jenildhorajiya/ai-incident-investigator";
export const methodology = `${repository}/blob/b814069c6f098a754b397118ff1fd56439beb348/docs/phase-6.md`;
export const strategies = {
  rules: "Rules baseline",
  "single-pass": "Single pass",
  agent: "LangGraph agent",
} as const;
export const strategyKeys = Object.keys(strategies) as (keyof typeof strategies)[];

export const latest = {
  data: paid,
  title: "Model comparison",
  source: "heldout-73-paid-v2",
  revision: "bc400ddadcd08b6233a22dfec91f69ddb3047f1c",
  note: "The updated run used the same six captures, higher output allowance, and revised evidence instructions.",
} as const;

export const runs = [
  latest,
  {
    data: original, title: "Original model comparison", source: "heldout-73-paid-v1",
    revision: "5787b2a6d0509ea1da7a93c7943b132d2ed3c0d9",
    note: "Three Single Pass responses used the full 900-token allowance. The original run did not record why three LangGraph responses stopped. Of the six other drafts, four had no conclusion and two cited only one telemetry signal for their conclusion.",
  },
  {
    data: rules, title: "Repeated rules baseline", source: "heldout-73-v1",
    revision: "5787b2a6d0509ea1da7a93c7943b132d2ed3c0d9",
    note: "This run measured the rules baseline twice on each scenario.",
  },
] as const;

const followUpRevision = "1279d6fcb1ccc7c4f355e964494c45e7a01ab2bb";
const outputProbeRevision = "03e1ecf6fc691d2cd867ab8ba36d8ccd6be491aa";

export const agentFollowUps = [
  {
    data: pairedOriginal, title: "Original captures",
    source: "heldout-73-agent-paired-v2", revision: followUpRevision,
  },
  {
    data: pairedFresh, title: "Fresh workload captures",
    source: "heldout-107-agent-paired-v2", revision: followUpRevision,
  },
  {
    data: higherOutput, title: "Fresh workload rerun with a higher output limit",
    source: "heldout-107-agent-output-5200-v1", revision: outputProbeRevision,
  },
] as const;
export const agentMethodology = `${repository}/blob/${outputProbeRevision}/docs/agent-quality.md`;
export type BenchmarkRun = typeof runs[number] | typeof agentFollowUps[number];

export function percent(value: number | null) {
  return value === null ? "—" : `${(value * 100).toFixed(value * 100 % 1 ? 1 : 0)}%`;
}
