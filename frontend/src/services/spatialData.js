/**
 * Pure workspace helpers for agent card metadata and SQLite activity derivations.
 */

export const SPATIAL_AGENT_SUMMARIES = {
  conversational: {
    title: 'AURA Core',
    summary: 'General assistant for anything.',
    actionLabel: 'Activate Core',
  },
  research: {
    title: 'Research Agent',
    summary: 'Search and analyze the latest information.',
    actionLabel: 'Open Research',
  },
  coding: {
    title: 'Coding Agent',
    summary: 'Write, debug and explain code.',
    actionLabel: 'Code Together',
  },
  document: {
    title: 'Document Analyst',
    summary: 'Summarize and analyze your documents.',
    actionLabel: 'Analyze Docs',
  },
  productivity: {
    title: 'Productivity Agent',
    summary: 'Plan, organize and get things done.',
    actionLabel: 'Plan Tasks',
  },
};

export function getSpatialAgentCopy(agent) {
  const override = SPATIAL_AGENT_SUMMARIES[agent?.id];
  if (override) return override;
  return {
    title: agent?.name || 'AI Agent',
    summary: agent?.tagline || agent?.description || 'Ready to assist.',
    actionLabel: 'Activate Agent',
  };
}

export function extractRecentResearchSessions(conversations = []) {
  if (!Array.isArray(conversations)) return [];
  return conversations.filter(
    (c) =>
      c?.default_agent === 'research' ||
      (Array.isArray(c?.messages) && c.messages.some((m) => m?.agent_id === 'research')) ||
      /\bresearch|compare|vs\.?|trade-?off|analy[sz]e\b/i.test(c?.title || '')
  );
}