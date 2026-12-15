import React, { useEffect, useMemo, useRef, useState } from 'react';
import { X } from 'lucide-react';

const STAGE_RULES = [
  { match: /initializ/i, index: 1, label: 'Initializing Aura Image Engine...' },
  { match: /understand/i, index: 2, label: 'Understanding your prompt...' },
  { match: /prepar|compos/i, index: 3, label: 'Preparing visual composition...' },
  { match: /creat|generat/i, index: 4, label: 'Generating image details...' },
  { match: /refin|enhanc|artistic/i, index: 5, label: 'Applying artistic enhancements...' },
  { match: /finaliz/i, index: 6, label: 'Finalizing your image...' },
];

export function resolveImageStage(rawStatus = '', progress = 8) {
  const clean = String(rawStatus || '').trim();
  for (const rule of STAGE_RULES) {
    if (rule.match.test(clean)) {
      return { index: rule.index, total: 6, label: rule.label };
    }
  }
  if (clean) {
    const normalized = clean.endsWith('...')
      ? clean
      : `${clean.replace(/[.]+$/, '')}...`;
    const fallbackIdx =
      progress >= 94 ? 6 : progress >= 72 ? 5 : progress >= 38 ? 4 : progress >= 20 ? 3 : progress >= 8 ? 2 : 1;
    return { index: fallbackIdx, total: 6, label: normalized };
  }
  if (progress >= 94) return { index: 6, total: 6, label: 'Finalizing your image...' };
  if (progress >= 72) return { index: 5, total: 6, label: 'Applying artistic enhancements...' };
  if (progress >= 38) return { index: 4, total: 6, label: 'Generating image details...' };
  if (progress >= 20) return { index: 3, total: 6, label: 'Preparing visual composition...' };
  if (progress >= 8) return { index: 2, total: 6, label: 'Understanding your prompt...' };
  return { index: 1, total: 6, label: 'Initializing Aura Image Engine...' };
}

function usePrefersReducedMotion() {
  const [reduced, setReduced] = useState(false);

  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return undefined;
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
    const sync = () => {
      const domReduced =
        typeof document !== 'undefined' &&
        document.documentElement?.getAttribute('data-reduced-motion') === 'true';
      setReduced(Boolean(mq.matches || domReduced));
    };
    sync();
    if (mq.addEventListener) {
      mq.addEventListener('change', sync);
      return () => mq.removeEventListener('change', sync);
    }
    mq.addListener(sync);
    return () => mq.removeListener(sync);
  }, []);

  return reduced;
}

function createParticle(width, height, initial = true) {
  let x = Math.random();
  let y = Math.random();
  const dxCenter = x - 0.5;
  const dyCenter = y - 0.5;
  const distCenter = Math.hypot(dxCenter, dyCenter);

  // Keep central logo halo relatively clear on spawn
  if (initial && distCenter < 0.17) {
    const angle = Math.random() * Math.PI * 2;
    const push = 0.2 + Math.random() * 0.28;
    x = Math.min(0.98, Math.max(0.02, 0.5 + Math.cos(angle) * push));
    y = Math.min(0.96, Math.max(0.04, 0.5 + Math.sin(angle) * push * 0.92));
  } else if (!initial) {
    // Respawn attracted particles near outer perimeter
    const edge = Math.floor(Math.random() * 4);
    if (edge === 0) {
      x = Math.random();
      y = Math.random() * 0.08;
    } else if (edge === 1) {
      x = 0.92 + Math.random() * 0.08;
      y = Math.random();
    } else if (edge === 2) {
      x = Math.random();
      y = 0.92 + Math.random() * 0.08;
    } else {
      x = Math.random() * 0.08;
      y = Math.random();
    }
  }

  const attracted = Math.random() < 0.3;
  const isBright = Math.random() < 0.12;
  const colorPick = Math.random();
  let rgb = '96, 165, 250'; // electric blue bridge
  if (x < 0.43) {
    rgb = colorPick < 0.65 ? '34, 211, 238' : colorPick < 0.9 ? '56, 189, 248' : '125, 211, 252';
  } else if (x > 0.57) {
    rgb = colorPick < 0.6 ? '139, 92, 246' : colorPick < 0.88 ? '167, 139, 250' : '192, 132, 252';
  } else if (colorPick < 0.36) {
    rgb = '56, 189, 248';
  } else if (colorPick > 0.68) {
    rgb = '167, 139, 250';
  }

  return {
    x: x * width,
    y: y * height,
    nx: x,
    ny: y,
    size: isBright ? 1.55 + Math.random() * 0.95 : 0.65 + Math.random() * 1.15,
    baseAlpha: isBright ? 0.58 + Math.random() * 0.32 : 0.22 + Math.random() * 0.36,
    phase: Math.random() * Math.PI * 2,
    twinkleSpeed: isBright ? 1.4 + Math.random() * 1.5 : 0.45 + Math.random() * 0.95,
    driftX: (Math.random() - 0.5) * 0.14,
    driftY: (Math.random() - 0.5) * 0.12,
    pullSpeed: 0.14 + Math.random() * 0.22,
    attracted,
    isBright,
    rgb,
  };
}

export function AuraImageParticles({ mode = 'active', reducedMotion = false }) {
  const canvasRef = useRef(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || typeof window === 'undefined') return undefined;
    const ctx = canvas.getContext('2d');
    if (!ctx) return undefined;

    let rafId = 0;
    let disposed = false;
    let width = 480;
    let height = 280;
    let particles = [];
    let fadeAlpha = 1;
    let lastTs = performance.now();

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      width = Math.max(120, Math.round(rect.width || 480));
      height = Math.max(120, Math.round(rect.height || 280));
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

      const targetCount = Math.max(85, Math.min(185, Math.round((width * height) / 980)));
      if (particles.length !== targetCount) {
        particles = Array.from({ length: targetCount }, () => createParticle(width, height, true));
      }
    };

    resize();

    const drawFrame = (now, dtSec) => {
      ctx.clearRect(0, 0, width, height);
      const cx = width * 0.5;
      const cy = height * 0.48;
      const clearRadius = Math.min(width, height) * 0.18;
      const timeSec = now * 0.001;

      if (mode === 'completing') {
        fadeAlpha = Math.max(0, fadeAlpha - dtSec * 1.45);
      }

      for (let i = 0; i < particles.length; i += 1) {
        const p = particles[i];
        if (!reducedMotion) {
          if (p.attracted) {
            const dx = cx - p.x;
            const dy = cy - p.y;
            const dist = Math.hypot(dx, dy) || 1;
            const speed = mode === 'completing' ? p.pullSpeed * 42 : p.pullSpeed * 32;
            if (mode === 'completing') {
              p.x -= (dx / dist) * speed * dtSec * 1.3;
              p.y -= (dy / dist) * speed * dtSec * 1.3;
            } else {
              // Gentle inward pull with slight tangential swirl
              p.x += ((dx / dist) * speed - (dy / dist) * speed * 0.22) * dtSec;
              p.y += ((dy / dist) * speed + (dx / dist) * speed * 0.22) * dtSec;
              if (dist < clearRadius) {
                const next = createParticle(width, height, false);
                particles[i] = next;
              }
            }
          } else {
            p.x += (p.driftX * 36 + Math.sin(timeSec * 0.55 + p.phase) * 5.5) * dtSec;
            p.y += (p.driftY * 36 + Math.cos(timeSec * 0.48 + p.phase) * 4.5) * dtSec;
            if (p.x < -8) p.x = width + 6;
            if (p.x > width + 8) p.x = -6;
            if (p.y < -8) p.y = height + 6;
            if (p.y > height + 8) p.y = -6;
          }
        }

        const dx = p.x - cx;
        const dy = p.y - cy;
        const dist = Math.hypot(dx, dy);
        // Gently dim particles very close to logo center so the emblem stays crisp
        const centerFade = Math.min(1, Math.max(0.18, (dist - clearRadius * 0.45) / (clearRadius * 0.9)));
        const twinkle = reducedMotion
          ? 0.85
          : 0.62 + 0.38 * Math.sin(timeSec * p.twinkleSpeed + p.phase);
        const alpha = p.baseAlpha * twinkle * centerFade * fadeAlpha;
        if (alpha <= 0.015) continue;

        if (p.isBright) {
          ctx.beginPath();
          ctx.arc(p.x, p.y, p.size * 2.55, 0, Math.PI * 2);
          ctx.fillStyle = `rgba(${p.rgb}, ${(alpha * 0.22).toFixed(3)})`;
          ctx.fill();
        }

        ctx.beginPath();
        ctx.arc(p.x, p.y, p.size, 0, Math.PI * 2);
        ctx.fillStyle = `rgba(${p.rgb}, ${alpha.toFixed(3)})`;
        ctx.fill();
      }
    };

    if (reducedMotion) {
      drawFrame(lastTs, 0);
      return undefined;
    }

    const observer = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(resize) : null;
    observer?.observe(canvas);

    const tick = (now) => {
      if (disposed) return;
      const dtSec = Math.min(0.05, Math.max(0.008, (now - lastTs) * 0.001));
      lastTs = now;
      drawFrame(now, dtSec);
      if (mode === 'completing' && fadeAlpha <= 0.01) {
        ctx.clearRect(0, 0, width, height);
        return;
      }
      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);

    return () => {
      disposed = true;
      if (rafId) window.cancelAnimationFrame(rafId);
      observer?.disconnect();
    };
  }, [mode, reducedMotion]);

  return <canvas ref={canvasRef} className="aura-ie-particles" aria-hidden="true" />;
}

export function AuraImageGenerationCard({
  progress = 8,
  estimated = true,
  statusText = '',
  dimensions = '',
  onCancel,
}) {
  const reducedMotion = usePrefersReducedMotion();
  const [cancelling, setCancelling] = useState(false);
  const stageRef = useRef(null);

  const clampedProgress = Math.max(2, Math.min(99, Math.round(Number(progress) || 8)));
  const stage = useMemo(
    () => resolveImageStage(statusText, clampedProgress),
    [statusText, clampedProgress]
  );

  const handlePointerMove = (e) => {
    if (reducedMotion || !stageRef.current || e.pointerType === 'touch') return;
    const rect = stageRef.current.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const px = ((e.clientX - rect.left) / rect.width - 0.5) * 2;
    const py = ((e.clientY - rect.top) / rect.height - 0.5) * 2;
    stageRef.current.style.setProperty('--ie-px', px.toFixed(3));
    stageRef.current.style.setProperty('--ie-py', py.toFixed(3));
  };

  const handlePointerLeave = () => {
    if (!stageRef.current) return;
    stageRef.current.style.setProperty('--ie-px', '0');
    stageRef.current.style.setProperty('--ie-py', '0');
  };

  const handleCancel = () => {
    if (cancelling || !onCancel) return;
    setCancelling(true);
    onCancel();
  };

  return (
    <div
      className={`aura-ie-card ${reducedMotion ? 'aura-ie-card--reduced' : ''}`}
      role="status"
      aria-live="polite"
      aria-label="Generating image"
    >
      <div
        ref={stageRef}
        className="aura-ie-stage"
        onPointerMove={handlePointerMove}
        onPointerLeave={handlePointerLeave}
      >
        {/* Subtle galaxy light waves */}
        <div className="aura-ie-nebula" aria-hidden="true" />

        {/* Dynamic floating & inward-drifting particle field */}
        <AuraImageParticles mode="active" reducedMotion={reducedMotion} />

        {/* Glass top HUD */}
        <div className="aura-ie-hud-top">
          <div className="aura-ie-title-group">
            <span className="aura-ie-heading">Creating your image...</span>
            {dimensions && <span className="aura-ie-dims-chip">{dimensions}</span>}
          </div>

          {onCancel && (
            <button
              type="button"
              className="aura-ie-cancel-btn"
              onClick={handleCancel}
              disabled={cancelling}
              aria-label="Cancel image generation"
              title="Cancel image generation"
            >
              <X size={13} />
              <span>{cancelling ? 'Cancelling...' : 'Cancel'}</span>
            </button>
          )}
        </div>

        {/* Central Aura Logo Reactor */}
        <div className="aura-ie-center">
          <div className="aura-ie-core">
            <div className="aura-ie-wave" aria-hidden="true" />
            <div className="aura-ie-wave aura-ie-wave--delay" aria-hidden="true" />
            <div className="aura-ie-core-glow" aria-hidden="true" />
            <div className="aura-ie-ring-energy" aria-hidden="true" />
            <div className="aura-ie-orbit aura-ie-orbit--a" aria-hidden="true">
              <span className="aura-ie-orbit-node aura-ie-orbit-node--cyan" />
            </div>
            <div className="aura-ie-orbit aura-ie-orbit--b" aria-hidden="true">
              <span className="aura-ie-orbit-node aura-ie-orbit-node--violet" />
            </div>

            <div className="aura-ie-logo-float">
              <img
                src="/assets/images/aura-logo.webp"
                alt="AURA AI"
                width={76}
                height={76}
                className="aura-ie-logo-img"
                loading="eager"
                decoding="async"
                draggable={false}
              />
            </div>
          </div>
        </div>

        {/* Glass bottom progress dock */}
        <div className="aura-ie-hud-bottom">
          <div className="aura-ie-meta-row">
            <span key={stage.label} className="aura-ie-status-text">
              {stage.label}
            </span>
            <div className="aura-ie-metrics">
              <span className="aura-ie-stage-pill">
                Stage {stage.index}/{stage.total}
              </span>
              <span
                className="aura-ie-pct-badge"
                title={
                  estimated
                    ? 'Estimated stage progress while the image provider renders'
                    : 'Reported backend progress'
                }
              >
                {estimated ? `Est. ${clampedProgress}%` : `${clampedProgress}%`}
              </span>
            </div>
          </div>

          <div
            className="aura-ie-progress-track"
            role="progressbar"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={clampedProgress}
            aria-label="Image generation progress"
          >
            <div
              className="aura-ie-progress-fill"
              style={{ width: `${clampedProgress}%` }}
            />
          </div>
        </div>
      </div>
    </div>
  );
}

export function AuraImageCompletionBurst({ active = false }) {
  const reducedMotion = usePrefersReducedMotion();
  const [visible, setVisible] = useState(Boolean(active));

  useEffect(() => {
    if (!active || reducedMotion) {
      setVisible(false);
      return undefined;
    }
    setVisible(true);
    const timer = window.setTimeout(() => setVisible(false), 920);
    return () => window.clearTimeout(timer);
  }, [active, reducedMotion]);

  if (!visible || reducedMotion) return null;

  return (
    <div className="aura-ie-complete-overlay" aria-hidden="true">
      <AuraImageParticles mode="completing" reducedMotion={false} />
      <div className="aura-ie-complete-ring" />
      <img
        src="/assets/images/aura-logo.webp"
        alt=""
        width={52}
        height={52}
        className="aura-ie-complete-logo"
        draggable={false}
      />
    </div>
  );
}
