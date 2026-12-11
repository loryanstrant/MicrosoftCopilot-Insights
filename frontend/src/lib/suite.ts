/** The family of Copilot reporting solutions, rendered by the About page suite block.
 *  When a sibling ships or retires, update this list and `public/suite/<id>.png` in
 *  every repo. Usage Reporter and Prompt Analyser are the two this product replaces:
 *  they stay listed, and stay published, until Microsoft Copilot Insights reaches 1.0
 *  and they are archived (docs/roadmap.md, issue #21). */
export interface SuiteSolution {
  id: string;
  name: string;
  eyebrow: string;
  description: string;
  repo: string;
  /** Set on the solutions Microsoft Copilot Insights replaces. The suite block
   *  says so on the tile, so nobody starts work on one that is on its way out. */
  replacedByInsights?: boolean;
}

/** Identifies which entry is the solution you're currently looking at. */
export const CURRENT_SOLUTION_ID = "insights";

export const SUITE: SuiteSolution[] = [
  {
    id: "insights",
    name: "Insights",
    eyebrow: "Microsoft Copilot",
    description:
      "Who uses Copilot, how well, and what it returns for the money, across every Copilot app and Cowork, with coaching for each person.",
    repo: "https://github.com/loryanstrant/MicrosoftCopilot-Insights",
  },
  {
    id: "usage-reporter",
    name: "Usage Reporter",
    eyebrow: "Microsoft Copilot",
    description:
      "Adoption and usage reporting across Microsoft Copilot: leaderboards, laggards, licences and coaching pairs.",
    repo: "https://github.com/loryanstrant/M365Copilot-Usage-Reporter",
    replacedByInsights: true,
  },
  {
    id: "prompt-analyser",
    name: "Prompt Analyser",
    eyebrow: "Microsoft Copilot",
    description:
      "Scores how well people prompt, using Azure OpenAI to rate quality, GCSE levers, sentiment and sensitivity.",
    repo: "https://github.com/loryanstrant/M365Copilot-Prompt-Analyser",
    replacedByInsights: true,
  },
  {
    id: "agent-quality-reporter",
    name: "Agent Quality Reporter",
    eyebrow: "Copilot Studio",
    description:
      "Scores your Copilot Studio agents against a weighted catalogue of patterns and practices, with an optional LLM judge.",
    repo: "https://github.com/loryanstrant/AgentQualityReporter",
  },
];
