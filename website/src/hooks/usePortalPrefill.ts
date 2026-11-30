import { useEffect, useState } from 'react';
import { api, getToken, type PortalProfile } from '@/lib/api';

type PrefillState = {
  isAuthenticated: boolean;
  loading: boolean;
  profile: PortalProfile | null;
};

/**
 * Fetches /portal/metals/me once when a portal access token is present.
 * Forms should track user-edited ("dirty") fields so async prefill never
 * overwrites values the customer has already typed.
 */
export function usePortalPrefill(): PrefillState {
  const hasToken = Boolean(getToken());
  const [state, setState] = useState<PrefillState>({
    isAuthenticated: hasToken,
    loading: hasToken,
    profile: null,
  });

  useEffect(() => {
    if (!getToken()) {
      setState({ isAuthenticated: false, loading: false, profile: null });
      return;
    }
    let cancelled = false;
    api<PortalProfile>('GET', '/portal/metals/me')
      .then((profile) => {
        if (cancelled) return;
        setState({ isAuthenticated: true, loading: false, profile });
      })
      .catch(() => {
        if (cancelled) return;
        setState({ isAuthenticated: false, loading: false, profile: null });
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return state;
}
