import { useCallback, useEffect, useState } from 'react';

const NAV_EVENT = 'aura:navigate';

export function getCurrentLocationState() {
  if (typeof window === 'undefined') {
    return { pathname: '/', search: '' };
  }
  const raw = window.location.pathname || '/';
  const normalized = raw.length > 1 && raw.endsWith('/') ? raw.slice(0, -1) : raw;
  return {
    pathname: normalized || '/',
    search: window.location.search || '',
  };
}

export function navigateTo(to, { replace = false } = {}) {
  if (typeof window === 'undefined') return;
  const targetUrl = new URL(to, window.location.origin);
  const nextPath =
    targetUrl.pathname.length > 1 && targetUrl.pathname.endsWith('/')
      ? targetUrl.pathname.slice(0, -1)
      : targetUrl.pathname || '/';
  const fullTarget = `${nextPath}${targetUrl.search}`;
  const currentFull = `${getCurrentLocationState().pathname}${window.location.search || ''}`;
  if (fullTarget === currentFull) return;

  if (replace) {
    window.history.replaceState({}, '', fullTarget);
  } else {
    window.history.pushState({}, '', fullTarget);
  }
  window.dispatchEvent(new Event(NAV_EVENT));
}

export function useAppRouter() {
  const [loc, setLoc] = useState(() => getCurrentLocationState());

  useEffect(() => {
    const sync = () => setLoc(getCurrentLocationState());
    window.addEventListener('popstate', sync);
    window.addEventListener(NAV_EVENT, sync);
    return () => {
      window.removeEventListener('popstate', sync);
      window.removeEventListener(NAV_EVENT, sync);
    };
  }, []);

  const navigate = useCallback((to, options) => {
    navigateTo(to, options);
  }, []);

  return {
    pathname: loc.pathname,
    search: loc.search,
    navigate,
  };
}
