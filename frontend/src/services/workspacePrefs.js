/**
 * Fixed studio layout dimensions and real timestamp formatters.
 */

export const SIDEBAR_MIN_WIDTH = 220;
export const SIDEBAR_MAX_WIDTH = 440;
export const SIDEBAR_DEFAULT_WIDTH = 288;

export function clampSidebarWidth(rawWidth, viewportWidth = 1440) {
  const num = Number(rawWidth);
  const base = Number.isFinite(num) ? Math.round(num) : SIDEBAR_DEFAULT_WIDTH;
  const maxForViewport =
    viewportWidth > 0 && viewportWidth <= 1023
      ? Math.max(SIDEBAR_MIN_WIDTH, Math.min(360, Math.floor(viewportWidth * 0.44)))
      : SIDEBAR_MAX_WIDTH;
  return Math.max(SIDEBAR_MIN_WIDTH, Math.min(maxForViewport, base));
}

export const DEFAULT_WORKSPACE_PREFS = {
  sidebarWidth: SIDEBAR_DEFAULT_WIDTH,
  sidebarCollapsed: false,
  workspaceMaxWidth: 960,
  chatInputHeight: 56,
  textScale: 100,
  spacingScale: 'comfortable',
  showAgentIndicator: true,
  showDashboardSubtext: true,
  showVoiceCta: true,
};

export function formatRelativeTime(isoDate, nowMs = Date.now()) {
  if (!isoDate) return '';
  const ts = new Date(isoDate).getTime();
  if (!Number.isFinite(ts)) return '';
  const diffSec = Math.max(0, Math.floor((nowMs - ts) / 1000));
  if (diffSec < 60) return 'Just now';
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  const diffDay = Math.floor(diffHr / 24);
  if (diffDay < 30) return `${diffDay}d ago`;
  return new Date(ts).toLocaleDateString();
}