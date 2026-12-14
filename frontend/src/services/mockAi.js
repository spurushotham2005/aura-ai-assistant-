/**
 * Standalone Mock AI service for AURA AI frontend preview.
 * Simulates Groq streaming latency, multi-agent routing, document citations,
 * and productivity task capture cleanly without requiring a live backend.
 */

export const MOCK_AGENTS = [
  {
    id: 'conversational',
    name: 'AURA Core',
    short_name: 'AURA',
    tagline: 'Primary personal AI companion & coordinator',
    description: 'Handles everyday conversations, synthesis, writing, and multi-agent routing.',
    accent_color: '#a855f7',
    icon: 'core',
    starter_prompts: [
      'Show me what AURA AI can orchestrate across its 5 specialist agents.',
      'Help me craft a launch pitch for a spatial AI workspace.',
    ],
  },
  {
    id: 'research',
    name: 'Research Agent',
    short_name: 'Research',
    tagline: 'Structured synthesis & trade-off matrices',
    description: 'Breaks down complex engineering and strategy questions into crisp research briefs.',
    accent_color: '#22d3ee',
    icon: 'compass',
    starter_prompts: [
      'Compare local SQLite vs cloud Postgres for an AI assistant memory layer.',
      'Evaluate streaming SSE vs WebSockets for LLM token delivery.',
    ],
  },
  {
    id: 'document',
    name: 'Document Analyst',
    short_name: 'Documents',
    tagline: 'Grounded insights & Q&A from uploaded files',
    description: 'Reads attached PDFs, Markdown, CSVs, and code files to extract key findings.',
    accent_color: '#34d399',
    icon: 'file-text',
    starter_prompts: [
      'Summarize my attached document into executive bullets and risks.',
      'Extract key metrics and deliverables from the uploaded file.',
    ],
  },
  {
    id: 'coding',
    name: 'Coding Assistant',
    short_name: 'Coding',
    tagline: 'Clean architecture, debugging & code',
    description: 'Generates production-ready React, Python, and SQL with edge-case reviews.',
    accent_color: '#818cf8',
    icon: 'code-2',
    starter_prompts: [
      'Write a clean React hook for abortable SSE token streaming.',
      'Optimize a FastAPI async SQLite repository pattern.',
    ],
  },
  {
    id: 'productivity',
    name: 'Productivity Planner',
    short_name: 'Productivity',
    tagline: 'Priorities, daily briefings & tasks',
    description: 'Turns ideas and notes into prioritized tasks, reminders, and schedules.',
    accent_color: '#f472b6',
    icon: 'check-circle-2',
    starter_prompts: [
      'Create 3 high-priority launch tasks for AURA AI today.',
      'Build me a focused deep-work schedule for the afternoon.',
    ],
  },
];

export const MOCK_MODELS = [
  {
    id: 'openai/gpt-oss-120b',
    label: 'GPT-OSS 120B',
    owned_by: 'OpenAI',
    provider: 'groq',
    tier: 'reasoning',
    available: true,
    context_window: 131072,
    capabilities: ['reasoning', 'coding', 'research'],
  },
  {
    id: 'openai/gpt-oss-20b',
    label: 'GPT-OSS 20B',
    owned_by: 'OpenAI',
    provider: 'groq',
    tier: 'fast',
    available: true,
    context_window: 131072,
    capabilities: ['fast', 'general', 'voice'],
  },
  {
    id: 'qwen/qwen3.8-27b',
    label: 'Qwen 3.8 27B',
    owned_by: 'Alibaba Cloud',
    provider: 'groq',
    tier: 'reasoning',
    available: true,
    context_window: 131072,
    capabilities: ['reasoning', 'coding', 'multilingual'],
  },
  {
    id: 'sarvam-105b',
    label: 'Sarvam 105B',
    owned_by: 'Sarvam AI',
    provider: 'sarvam',
    tier: 'reasoning',
    available: true,
    capabilities: ['reasoning', 'indic', 'multilingual'],
  },
  {
    id: 'sarvam-105b-conversations',
    label: 'Sarvam 105B Conversations',
    owned_by: 'Sarvam AI',
    provider: 'sarvam',
    tier: 'fast',
    available: true,
    capabilities: ['indic', 'fast', 'voice'],
  },
];

export const INITIAL_CONVERSATIONS = [
  {
    id: 'conv-welcome-architecture',
    title: 'Spatial Glassmorphism Architecture',
    default_agent: 'coding',
    model: 'openai/gpt-oss-120b',
    is_pinned: true,
    created_at: '2026-12-01T16:10:00Z',
    updated_at: '2026-12-01T16:15:00Z',
    messages: [
      {
        id: 'm-1',
        role: 'user',
        content: 'How should we structure liquid glass layers for high contrast in dark mode?',
        created_at: '2026-12-01T16:10:00Z',
      },
      {
        id: 'm-2',
        role: 'assistant',
        agent_id: 'coding',
        model: 'openai/gpt-oss-120b',
        metadata: {
          routing_reason: 'Detected UI architecture & CSS question',
          latency_ms: 410,
        },
        content: `To keep dark Liquid Glassmorphism crisp and readable, layer **three distinct planes**:

1. **Deep Midnight Canvas (\`#03050a\`)** with restrained electric-purple and cyan ambient blooms behind content.
2. **Translucent Dark Glass (\`rgba(10, 14, 26, 0.56)\`)** paired with \`backdrop-filter: blur(28px) saturate(175%)\` and a 1px top specular highlight (\`inset 0 1px 0 rgba(255,255,255,0.22)\`).
3. **High-Contrast Text (\`rgba(248, 250, 252, 0.96)\`)** so foreground typography stays effortless to read.

\`\`\`css
.glass-panel {
  background: rgba(10, 14, 26, 0.56);
  backdrop-filter: blur(28px) saturate(175%);
  border: 1px solid rgba(255, 255, 255, 0.11);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.18), 0 24px 64px rgba(0, 0, 0, 0.65);
}
\`\`\``,
        created_at: '2026-12-01T16:15:00Z',
      },
    ],
  },
  {
    id: 'conv-sse-research',
    title: 'SSE vs WebSockets for Groq Streaming',
    default_agent: 'research',
    model: 'openai/gpt-oss-120b',
    is_pinned: false,
    created_at: '2026-12-01T14:20:00Z',
    updated_at: '2026-12-01T14:25:00Z',
    messages: [
      {
        id: 'm-3',
        role: 'user',
        content: 'Compare SSE vs WebSockets for streaming LLM tokens from FastAPI.',
        created_at: '2026-12-01T14:20:00Z',
      },
      {
        id: 'm-4',
        role: 'assistant',
        agent_id: 'research',
        model: 'openai/gpt-oss-120b',
        metadata: {
          routing_reason: 'Comparative architecture analysis',
          latency_ms: 520,
        },
        content: `### Executive Summary

For request-response LLM token streaming, **Server-Sent Events (SSE)** over \`POST\` + \`ReadableStream\` offers cleaner HTTP semantics and simpler cancellation than WebSockets.

| Dimension | Server-Sent Events (SSE) | WebSockets |
| :--- | :--- | :--- |
| **Direction** | Unidirectional server stream per turn | Full-duplex persistent socket |
| **Cancellation** | Native \`AbortController\` on \`fetch\` | Custom control frame protocol |
| **Proxy Support** | Standard HTTP/1.1 & HTTP/2 | Requires upgrade handshake |
| **Best Fit** | Streaming LLM text & status events | Real-time bidirectional voice/audio |`,
        created_at: '2026-12-01T14:25:00Z',
      },
    ],
  },
  {
    id: 'conv-launch-tasks',
    title: 'AURA Launch Sprint Checklist',
    default_agent: 'productivity',
    model: 'openai/gpt-oss-20b',
    is_pinned: false,
    created_at: '2026-12-01T11:00:00Z',
    updated_at: '2026-12-01T11:05:00Z',
    messages: [
      {
        id: 'm-5',
        role: 'user',
        content: 'Outline our top launch priorities for AURA AI.',
        created_at: '2026-12-01T11:00:00Z',
      },
      {
        id: 'm-6',
        role: 'assistant',
        agent_id: 'productivity',
        model: 'openai/gpt-oss-20b',
        metadata: {
          routing_reason: 'Task & milestone planning intent',
          latency_ms: 340,
        },
        content: `Here is your focused **Launch Priority Stack**:

- **High Priority**: Finalize Liquid Glassmorphism spatial interface and verify responsive breakpoints across desktop, tablet, and mobile.
- **High Priority**: Connect live FastAPI Groq SSE endpoint once frontend preview is signed off.
- **Medium Priority**: Run end-to-end tests across Document Analysis and Productivity capture flows.`,
        created_at: '2026-12-01T11:05:00Z',
      },
    ],
  },
];

export const INITIAL_DOCUMENTS = [
  {
    id: 'doc-sample-brief',
    filename: 'AURA_Product_Brief.md',
    mime_type: 'text/markdown',
    size_bytes: 2840,
    char_count: 1420,
    created_at: '2026-12-01T10:00:00Z',
  },
];

export const INITIAL_TASKS = [
  {
    id: 'task-1',
    kind: 'task',
    title: 'Review AURA Liquid Glass UI in browser',
    details: 'Verify desktop, tablet, and mobile glass responsiveness',
    status: 'in_progress',
    priority: 'high',
  },
  {
    id: 'task-2',
    kind: 'task',
    title: 'Enable FastAPI Groq live streaming mode',
    details: 'Switch Settings response engine from Mock Preview to Backend API',
    status: 'pending',
    priority: 'medium',
  },
  {
    id: 'task-3',
    kind: 'note',
    title: 'Tagline: Intelligence Beyond Imagination.',
    details: 'Keep electric purple & cyan glow subtle for accessible readability',
    status: 'done',
    priority: 'low',
  },
];

export function detectMockAgent(message, selectedAgent, attachedDocs = []) {
  const trimmed = message.trim();
  const mention = /^@([a-z0-9_-]+)\s+/i.exec(trimmed);
  if (mention) {
    const tag = mention[1].toLowerCase();
    const alias = {
      aura: 'conversational',
      core: 'conversational',
      research: 'research',
      docs: 'document',
      doc: 'document',
      document: 'document',
      code: 'coding',
      coding: 'coding',
      task: 'productivity',
      tasks: 'productivity',
      plan: 'productivity',
      productivity: 'productivity',
    }[tag];
    if (alias) {
      return { agentId: alias, reason: `Direct @${tag} invocation`, cleaned: trimmed.slice(mention[0].length) };
    }
  }

  if (selectedAgent && selectedAgent !== 'auto') {
    const found = MOCK_AGENTS.find((a) => a.id === selectedAgent);
    return {
      agentId: selectedAgent,
      reason: `Selected ${found?.name || selectedAgent}`,
      cleaned: trimmed,
    };
  }

  if (attachedDocs.length > 0) {
    return {
      agentId: 'document',
      reason: `Analyzing ${attachedDocs.length} attached file${attachedDocs.length > 1 ? 's' : ''}`,
      cleaned: trimmed,
    };
  }

  if (/\b(code|react|python|css|fastapi|sql|bug|function|component|hook|api|typescript)\b/i.test(trimmed)) {
    return { agentId: 'coding', reason: 'Detected software engineering intent', cleaned: trimmed };
  }
  if (/\b(compare|research|analyze|analysis|trade-?off|benchmark|vs|strategy|evaluate)\b/i.test(trimmed)) {
    return { agentId: 'research', reason: 'Detected deep research & comparison intent', cleaned: trimmed };
  }
  if (/\b(task|todo|to-do|schedule|plan|remind|checklist|briefing|prioritize|productivity)\b/i.test(trimmed)) {
    return { agentId: 'productivity', reason: 'Detected personal productivity intent', cleaned: trimmed };
  }
  return { agentId: 'conversational', reason: 'AURA Core conversational synthesis', cleaned: trimmed };
}

function buildMockReply(agentId, prompt, attachedDocs) {
  const topic = prompt.length > 90 ? `${prompt.slice(0, 87)}...` : prompt;

  if (agentId === 'coding') {
    return `Here is a clean, extensible pattern tailored to **${topic}**:

\`\`\`jsx
import { useCallback, useRef, useState } from 'react';

export function useAuraStream() {
  const abortRef = useRef(null);
  const [streaming, setStreaming] = useState(false);

  const stop = useCallback(() => {
    abortRef.current?.abort();
    setStreaming(false);
  }, []);

  return { streaming, setStreaming, abortRef, stop };
}
\`\`\`

**Key Engineering Notes:**
- Always track an \`AbortController\` per active turn so switching chats or pressing **Stop** cleanly cancels in-flight streams.
- Keep tokens and state updates batched to avoid unnecessary layout thrashing inside frosted glass containers.`;
  }

  if (agentId === 'research') {
    return `### Research Brief: ${topic}

#### Key Findings
- **Latency vs Depth**: Lightweight routing models classify intent in under 150ms, reserving larger 70B reasoning models for synthesis.
- **Spatial Clarity**: Translucent dark glass works best when paired with restrained glow radius and high text contrast.

| Aspect | Recommendation | Rationale |
| :--- | :--- | :--- |
| **Orchestration** | Hybrid Router + Specialists | Predictable latency with clean extensibility |
| **State Layer** | Local SQLite + Reactive UI | Zero-latency history search & offline resilience |
| **Visual System** | Dark Glass + Specular Rims | Prevents eye strain while highlighting focal depth |`;
  }

  if (agentId === 'document') {
    const fileList = attachedDocs.length
      ? attachedDocs.map((d) => `\`${d.filename}\``).join(', ')
      : '`AURA_Product_Brief.md`';
    return `### Document Analysis (${fileList})

Based on the attached context for **${topic}**:

1. **Core Theme**: Unifies specialized AI workflows (research, coding, documents, productivity) inside a single spatial assistant.
2. **Actionable Insights**:
   - Context windows stay concise by injecting structured document excerpts directly into the Document Analyst prompt.
   - Cross-agent handoffs let extracted findings flow straight into your Productivity task list.

*Tip: Attach any PDF, Markdown, CSV, or code file with the paperclip button to inspect it in mock preview or live backend mode.*`;
  }

  if (agentId === 'productivity') {
    return `### Productivity Plan

I organized your request (**${topic}**) into an actionable focus sequence:

1. **High Priority — Core Execution**: Lock down your primary deliverable first while cognitive energy is highest.
2. **Medium Priority — Verification**: Validate edge cases, responsive breakpoints, and documentation.
3. **Follow-up**: Review open tasks in the **Tasks** drawer and check off milestones as you progress.

I've also captured a new task item in your **Productivity Drawer** so nothing slips through the cracks.`;
  }

  return `Hello! I'm **AURA** — *Intelligence Beyond Imagination.*

I processed your request (**"${topic}"**) in **Frontend Mock Preview Mode**. Right now, all 5 specialist agents are active in the sidebar:

- **AURA Core** for everyday dialogue, ideation, and synthesis
- **Research Agent** for structured briefs and trade-off tables
- **Document Analyst** for grounded file summaries and Q&A
- **Coding Assistant** for architecture, debugging, and highlighted code
- **Productivity Planner** for tasks, notes, and daily briefings

Try selecting any specialist in the sidebar, attaching a file, or switching to **Backend API Mode** in **Settings** whenever you're ready to connect live Groq responses.`;
}

function sleep(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('Aborted', 'AbortError'));
      return;
    }
    const timer = setTimeout(resolve, ms);
    signal?.addEventListener(
      'abort',
      () => {
        clearTimeout(timer);
        reject(new DOMException('Aborted', 'AbortError'));
      },
      { once: true }
    );
  });
}

export async function streamMockAuraChat(
  { message, selectedAgent, model, attachedDocs = [] },
  { signal, onRouting, onToken, onDone }
) {
  const started = performance.now();
  const { agentId, reason, cleaned } = detectMockAgent(message, selectedAgent, attachedDocs);
  const agentMeta = MOCK_AGENTS.find((a) => a.id === agentId) || MOCK_AGENTS[0];
  const hasIndic = /[\u0900-\u0d7f]|\b(hindi|gujarati|marathi|tamil|telugu)\b/i.test(message);
  const resolvedModel =
    !model || model === 'aura-auto' || model === 'auto'
      ? hasIndic
        ? 'sarvam-105b'
        : agentId === 'coding' || agentId === 'research'
        ? 'openai/gpt-oss-120b'
        : 'openai/gpt-oss-20b'
      : model;
  const resolvedProvider = String(resolvedModel).startsWith('sarvam-') ? 'sarvam' : 'groq';

  onRouting({
    agent_id: agentId,
    agent_name: agentMeta.name,
    reason,
    provider: resolvedProvider,
    model: resolvedModel,
  });

  // Pause briefly so the typing indicator is smoothly visible
  await sleep(520, signal);

  const fullText = buildMockReply(agentId, cleaned || message, attachedDocs);
  const words = fullText.split(/(\s+)/);

  let accumulated = '';
  for (let i = 0; i < words.length; i += 2) {
    const chunk = (words[i] || '') + (words[i + 1] || '');
    accumulated += chunk;
    onToken(chunk);
    await sleep(22, signal);
  }

  const latencyMs = Math.round(performance.now() - started);
  let capturedTask = null;
  if (agentId === 'productivity' && /\b(create|add|save|task|plan|launch|schedule)\b/i.test(message)) {
    capturedTask = {
      id: `task-${Date.now()}`,
      kind: 'task',
      title: cleaned.length > 56 ? `${cleaned.slice(0, 53)}...` : cleaned,
      details: 'Captured by AURA Productivity Planner',
      status: 'pending',
      priority: 'high',
    };
  }

  onDone({
    content: accumulated,
    agent_id: agentId,
    model: resolvedModel,
    metadata: {
      provider: resolvedProvider,
      routing_reason: reason,
      latency_ms: latencyMs,
    },
    capturedTask,
  });
}
