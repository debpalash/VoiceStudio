import { SetupPrivacyRow } from './setup-privacy-row';
import { getBridge } from './bridge';
import { useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { BarChart3Icon, ChevronDownIcon, XIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { apiJson } from '@/lib/api/client';
import { getBackendStatusSnapshot, useBackendStatus } from '@/hooks/use-backend-status';
import { isBackendReachable } from '@shared/utils/backendStage';
import { setupWasCompleted, setupWasStarted } from '@/lib/setup-progress';
import {
  analyticsAvailable,
  capture,
  capturePageview,
  disableAnalytics,
  enableAnalytics,
  setAnalyticsSender,
} from '@shared/utils/analytics';
import { routeBreadcrumb } from '@/lib/report-breadcrumb';
import {
  readSetupAnalytics,
  rememberSetupAnalytics,
  setupAnalyticsAllowed,
  SetupFunnel,
} from '@/lib/setup-analytics';

// Events reach the destination through the local backend, which re-checks consent.
type AnalyticsBody = Parameters<Parameters<typeof setAnalyticsSender>[0] & object>[0];
const postAnalytics = (body: AnalyticsBody) =>
  apiJson('/api/settings/analytics/event', { method: 'POST', body: JSON.stringify(body) });
// First-run events (setup_started, setup_failed) happen while there is no
// backend to receive them; hold a bounded few and send them once it answers.
const PENDING_LIMIT = 20;
const pendingAnalytics: AnalyticsBody[] = [];
export function flushPendingAnalytics(): void {
  if (!isBackendReachable(getBackendStatusSnapshot().stage)) return;
  for (const body of pendingAnalytics.splice(0)) void postAnalytics(body).catch(() => {});
}
export async function sendAnalytics(body: AnalyticsBody): Promise<unknown> {
  if (!isBackendReachable(getBackendStatusSnapshot().stage)) {
    if (pendingAnalytics.length < PENDING_LIMIT) pendingAnalytics.push(body);
    return;
  }
  flushPendingAnalytics();
  return postAnalytics(body);
}
setAnalyticsSender(sendAnalytics);

interface AnalyticsState {
  available: boolean;
  opted_in: boolean;
  prompted: boolean;
}
const analyticsKey = ['privacy', 'analytics'] as const;

/** Keep the hardened frontend analytics client aligned with backend consent. */
export function AnalyticsRuntime() {
  const backend = useBackendStatus();
  const reachable = isBackendReachable(backend.stage);
  useEffect(() => {
    if (reachable) flushPendingAnalytics();
  }, [reachable]);
  const client = useQueryClient();
  const funnel = useRef(new SetupFunnel());
  const handedOver = useRef(false);
  const analytics = useQuery({
    queryKey: analyticsKey,
    queryFn: ({ signal }) => apiJson<AnalyticsState>('/api/settings/analytics', { signal }),
    enabled: isBackendReachable(backend.stage),
    retry: false,
  });
  // The backend's first answer ends the setup copy's say. A choice it has not
  // heard yet is handed over once; one it already holds always wins.
  useEffect(() => {
    if (!analytics.data) return;
    const early = readSetupAnalytics();
    if (!early || early.settled) return;
    if (analytics.data.prompted || analytics.data.opted_in) {
      rememberSetupAnalytics({ enabled: analytics.data.opted_in, settled: true });
      return;
    }
    if (handedOver.current) return;
    handedOver.current = true;
    rememberSetupAnalytics({ ...early, settled: true });
    // Answered in the cache first: the wizard must not ask, and race, while this saves.
    client.setQueryData(analyticsKey, (state: AnalyticsState | undefined) => ({
      ...(state as AnalyticsState),
      opted_in: early.enabled,
      prompted: true,
    }));
    void apiJson('/api/settings/analytics', {
      method: 'PUT',
      body: JSON.stringify({ enabled: early.enabled }),
    }).catch(() => {
      // Off until the wizard asks again. The early answer stays for the next launch.
      rememberSetupAnalytics(early);
      client.setQueryData(analyticsKey, (state: AnalyticsState | undefined) => ({
        ...(state as AnalyticsState),
        opted_in: false,
        prompted: false,
      }));
    });
  }, [analytics.data, client]);
  useEffect(() => {
    if (!analytics.data) return;
    if (analytics.data.available && analytics.data.opted_in && !backend.analyticsDisabled) {
      void enableAnalytics().then(() => {
        const screen = routeBreadcrumb(window.location.hash);
        capture('screen_viewed', { stage: screen });
        capturePageview(screen);
      });
    } else {
      disableAnalytics();
    }
  }, [analytics.data, backend.analyticsDisabled]);
  // Setup and startup failures happen with no backend, so the funnel is sent
  // from here, on the early answer until the backend can give its own.
  const allowed = analytics.data
    ? analytics.data.available && analytics.data.opted_in && !backend.analyticsDisabled
    : analyticsAvailable() &&
      setupAnalyticsAllowed(readSetupAnalytics(), backend.analyticsDisabled);
  useEffect(() => {
    const events = funnel.current.observe(backend, setupWasCompleted(), allowed);
    if (!allowed || !events.length) return;
    const common = {
      app_version: __APP_VERSION__,
      platform: getBridge()?.app.platform,
      install_channel: backend.runtimePath ? 'installer' : 'source',
    };
    void enableAnalytics().then(() => {
      for (const { event, props } of events) capture(event, { ...common, ...props });
    });
  }, [allowed, backend]);
  return null;
}

function offersSetupAnalytics(analyticsDisabled?: boolean) {
  return !analyticsDisabled && analyticsAvailable() && !setupWasCompleted();
}

export function confirmSetupAnalytics(analyticsDisabled?: boolean) {
  if (offersSetupAnalytics(analyticsDisabled) && !readSetupAnalytics()) {
    rememberSetupAnalytics({ enabled: false, settled: false });
  }
}

export function SetupAnalyticsConsent({
  analyticsDisabled,
  preselectUnanswered = false,
}: {
  analyticsDisabled?: boolean;
  preselectUnanswered?: boolean;
}) {
  const { t } = useTranslation();
  const [choice, setChoice] = useState(readSetupAnalytics);
  if (choice?.settled || !offersSetupAnalytics(analyticsDisabled)) return null;
  const choose = (enabled: boolean) => {
    const next = { enabled, settled: false };
    rememberSetupAnalytics(next);
    setChoice(next);
    if (enabled) void enableAnalytics();
    else {
      pendingAnalytics.length = 0;
      disableAnalytics();
    }
  };
  return (
    <SetupPrivacyRow
      testId="setup-analytics-consent"
      icon={BarChart3Icon}
      title={t('setup.usage_stats')}
      summary={t('setup.analytics_summary')}
      details={t('consent.body') + ' ' + t('consent.setup_note')}
      checked={choice?.enabled ?? preselectUnanswered}
      declineLabel={t('consent.no')}
      confirmLabel={preselectUnanswered && !choice ? t('consent.yes') : undefined}
      onChange={choose}
    />
  );
}

export function AnalyticsConsent({
  onRequirementChange,
  onDone,
  compact = false,
}: {
  onRequirementChange?: (required: boolean) => void;
  onDone?: (enabled: boolean) => void;
  compact?: boolean;
} = {}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const pending = useRef(false);
  const query = useQuery({
    queryKey: analyticsKey,
    queryFn: ({ signal }) => apiJson<AnalyticsState>('/api/settings/analytics', { signal }),
    retry: false,
  });
  const consentRequired = Boolean(
    query.data?.available && !query.data.prompted && !query.data.opted_in,
  );
  useEffect(() => {
    if (query.isPending) return;
    onRequirementChange?.(consentRequired);
  }, [consentRequired, onRequirementChange, query.isPending]);
  const choose = async (enabled: boolean) => {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setFailed(false);
    try {
      await apiJson('/api/settings/analytics', {
        method: 'PUT',
        body: JSON.stringify({ enabled }),
      });
      client.setQueryData(analyticsKey, (state: AnalyticsState | undefined) => ({
        ...state,
        opted_in: enabled,
        prompted: true,
      }));
      onDone?.(enabled);
    } catch {
      setFailed(true);
    } finally {
      pending.current = false;
      setBusy(false);
    }
  };
  if (query.isError)
    return (
      <Button variant="ghost" onClick={() => void query.refetch()}>
        {t('backend.retry')}
      </Button>
    );
  if (!query.data?.available || query.data.prompted || query.data.opted_in) return null;
  return (
    <section className={compact ? 'space-y-2' : 'space-y-3'}>
      {!compact && <h2 className="text-base font-medium">{t('consent.title')}</h2>}
      <p className="text-sm leading-6 text-muted-foreground">{t('consent.body')}</p>
      <Button
        type="button"
        variant="link"
        className="h-auto p-0"
        onClick={() => {
          const url = 'https://github.com/VoiceStudio-Labs/VoiceStudio#-faq';
          const bridge = getBridge();
          if (bridge) void bridge.files.openExternal(url).catch(() => setFailed(true));
          else window.open(url, '_blank', 'noopener,noreferrer');
        }}
      >
        {t('consent.learn_more')}
      </Button>
      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          variant="outline"
          data-consent-choice
          disabled={busy}
          onClick={() => void choose(true)}
        >
          {t('consent.yes')}
        </Button>
        <Button type="button" variant="outline" disabled={busy} onClick={() => void choose(false)}>
          {t('consent.no')}
        </Button>
      </div>
      {failed && (
        <p role="alert" className="text-sm text-destructive">
          {t('common.error')}
        </p>
      )}
    </section>
  );
}

/** One-time, non-modal consent prompt for configured installs predating onboarding. */
export function AnalyticsConsentBanner() {
  const { t } = useTranslation();
  const client = useQueryClient();
  const backend = useBackendStatus();
  const [hidden, setHidden] = useState(false);
  const [busy, setBusy] = useState(false);
  const analytics = useQuery({
    queryKey: analyticsKey,
    queryFn: ({ signal }) => apiJson<AnalyticsState>('/api/settings/analytics', { signal }),
    enabled: isBackendReachable(backend.stage),
    retry: false,
  });
  const setup = useQuery({
    queryKey: ['setup-status'],
    queryFn: ({ signal }) => apiJson<{ models_ready: boolean }>('/setup/status', { signal }),
    enabled: isBackendReachable(backend.stage),
    retry: false,
  });
  const state = analytics.data;
  if (
    hidden ||
    setupWasStarted() ||
    setup.data?.models_ready !== true ||
    !state?.available ||
    state.prompted ||
    state.opted_in
  )
    return null;

  const dismiss = async () => {
    if (busy) return;
    setBusy(true);
    setHidden(true);
    try {
      await apiJson('/api/settings/analytics', {
        method: 'PUT',
        body: JSON.stringify({ enabled: false }),
      });
      client.setQueryData(analyticsKey, {
        ...state,
        opted_in: false,
        prompted: true,
      });
    } catch {
      // Analytics remains off; a failed choice can be offered again next launch.
    } finally {
      setBusy(false);
    }
  };

  return (
    <aside
      aria-label={t('consent.title')}
      className="shrink-0 border-t border-border/60 bg-background"
    >
      <div className="mx-auto flex w-full max-w-3xl items-start gap-2 px-3 py-1">
        <details className="group min-w-0 flex-1">
          <summary className="flex min-h-8 cursor-pointer list-none items-center gap-2 rounded-md px-2 text-sm font-medium text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring [&::-webkit-details-marker]:hidden">
            <BarChart3Icon className="size-4 shrink-0" aria-hidden="true" />
            {t('consent.title')}
            <ChevronDownIcon
              className="size-3.5 shrink-0 group-open:rotate-180"
              aria-hidden="true"
            />
          </summary>
          <div className="max-h-[min(38dvh,16rem)] overflow-y-auto px-2 pb-3 pt-1">
            <AnalyticsConsent compact onDone={() => setHidden(true)} />
          </div>
        </details>
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          disabled={busy}
          aria-label={t('consent.dismiss')}
          title={t('consent.dismiss')}
          onClick={() => void dismiss()}
        >
          <XIcon />
        </Button>
      </div>
    </aside>
  );
}
