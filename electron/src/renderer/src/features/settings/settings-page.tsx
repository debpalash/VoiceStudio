import { SupportSettings } from './support-settings';
import { UpdateSettings } from './update-settings';
import { PrivacySettings } from './privacy-settings';
import { AccountSettings } from './account-settings';
import { useAccount } from '@/features/account/use-account';
import { PerformanceSettings } from './performance-settings';
import { VideoExportSettings } from './video-export-settings';
import { CredentialSettings } from './credential-settings';
import { NetworkSettings } from './network-settings';
import { SharingSettings } from './sharing-settings';
import { StorageSettings } from './storage-settings';
import { MediaTools } from './media-tools';
import { LogSettings } from './log-settings';
import { PronunciationSettings } from './pronunciation-settings';
import { PauseFillSettings } from './pause-fill-settings';
import { PermissionsSettings } from './permissions-settings';
import { UsageSettings } from './usage-settings';
import { OpenApiSettings } from './openapi-settings';
import { AboutSettings } from './about-settings';
import { DiagnosticsSettings } from './diagnostics-settings';
import { ModelSettings } from './model-settings';
import { modelFamilies } from './model-family';
import { Link, Navigate, useRouterState } from '@tanstack/react-router';
import {
  ArrowLeftIcon,
  BarChart3Icon,
  BracesIcon,
  ChevronRightIcon,
  CpuIcon,
  ExternalLinkIcon,
  HardDriveIcon,
  InfoIcon,
  KeyRoundIcon,
  LockKeyholeIcon,
  RefreshCwIcon,
  Share2Icon,
  ShieldCheckIcon,
  SpellCheckIcon,
  StethoscopeIcon,
  UserRoundIcon,
  WifiIcon,
} from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { isMac } from '@/components/bridge';
import { cn } from '@/lib/utils';
import { SettingsContent, SettingsPageTitleContext } from './settings-layout';
import { SettingsNav, type SettingsLocation } from './settings-nav';
import { AppearanceSettings, GeneralSettings } from './settings-preferences';
import { ExistingPythonSettings } from './existing-python-settings';
import { rememberSettingsRoute } from '@/lib/settings-route';

function PerformanceAndPythonSettings() {
  return (
    <>
      <PerformanceSettings />
      <ExistingPythonSettings />
      <VideoExportSettings />
    </>
  );
}

// the generated speech sounds.
function SpeechOutputSettings() {
  return (
    <>
      <PauseFillSettings />
      <PronunciationSettings />
    </>
  );
}

const extraSettings = [
  {
    to: '/settings/pronunciation',
    label: 'pronunciation.title',
    Icon: SpellCheckIcon,
    Component: SpeechOutputSettings,
    fields: [
      'pronunciation.title',
      'pronunciation.help',
      'pronunciation.test_label',
      'pronunciation.backup_title',
      'pauseFill.title',
      'pauseFill.room_tone',
    ],
  },
  {
    to: '/settings/updates',
    label: 'updates.tab',
    Icon: RefreshCwIcon,
    Component: UpdateSettings,
    fields: ['updates.tab', 'updates.check_now'],
  },
  {
    to: '/settings/support',
    label: 'donate.title',
    Icon: ExternalLinkIcon,
    Component: SupportSettings,
    fields: ['donate.title', 'contact.channels_label'],
  },
  {
    to: '/settings/network',
    label: 'settings.network',
    Icon: WifiIcon,
    Component: NetworkSettings,
    fields: ['settings.network', 'settings.proxy'],
  },
  {
    to: '/settings/sharing',
    label: 'sharing.title',
    Icon: Share2Icon,
    Component: SharingSettings,
    fields: [
      'sharing.title',
      'sharing.local_network',
      'sharing.tailscale_title',
      'settings.remote_backend_title',
    ],
  },
  {
    to: '/settings/credentials',
    label: 'settings.credentials',
    Icon: KeyRoundIcon,
    Component: CredentialSettings,
    fields: [
      'settings.credentials',
      'settings.hf_token_input',
      'settings.translation_providers',
      'credentials.deepl_key',
      'credentials.microsoft_key',
    ],
  },
  {
    to: '/settings/account',
    label: 'account.title',
    Icon: UserRoundIcon,
    Component: AccountSettings,
    fields: ['account.title', 'account.features', 'account.sync', 'account.sign_in'],
    cloudAccountsOnly: true,
  },
  {
    to: '/settings/performance',
    label: 'settings.perf_title',
    Icon: CpuIcon,
    Component: PerformanceAndPythonSettings,
    fields: [
      'settings.perf_title',
      'settings.compute_device_title',
      'setup.system_preflight',
      'settings.perf_torch_compile',
      'settings.generate_budget_title',
      'videoExport.title',
      'videoExport.max_resolution',
    ],
  },
  {
    to: '/settings/usage',
    label: 'settings.usage',
    Icon: BarChart3Icon,
    Component: UsageSettings,
    fields: [
      'settings.usage',
      'settings.usage_takes',
      'settings.usage_audio',
      'settings.usage_by_language',
    ],
  },
  {
    to: '/settings/privacy',
    label: 'settings.privacy',
    Icon: ShieldCheckIcon,
    Component: PrivacySettings,
    fields: [
      'settings.privacy',
      'privacy.analytics_title',
      'privacy.watermark_title',
      'settings.history_retention',
    ],
  },
  {
    to: '/settings/permissions',
    label: 'permissions.title',
    Icon: LockKeyholeIcon,
    Component: PermissionsSettings,
    fields: ['permissions.title', 'permissions.microphone', 'permissions.accessibility'],
  },
  {
    to: '/settings/storage',
    label: 'settings.storage',
    Icon: HardDriveIcon,
    Component: StorageSettings,
    fields: [
      'settings.storage',
      'settings.storage_usage',
      'settings.history_retention',
      'updates.backup_line',
    ],
  },
  {
    to: '/settings/diagnostics',
    label: 'about.diagnostics',
    Icon: StethoscopeIcon,
    Component: DiagnosticsSettings,
    fields: ['about.diagnostics', 'about.self_check', 'about.save_bundle'],
  },
  {
    to: '/settings/about',
    label: 'about.title',
    Icon: InfoIcon,
    Component: AboutSettings,
    fields: ['about.title', 'about.version', 'about.model_credits', 'about.model_terms'],
  },
  {
    to: '/settings/openapi',
    label: 'openapi.title',
    Icon: BracesIcon,
    Component: OpenApiSettings,
    fields: ['openapi.title', 'openapi.copy_url', 'openapi.open_raw'],
  },
] as const;

/** Settings → Account is listed only when this build offers VoiceStudio Cloud accounts. */
export function extraSettingsFor(cloudAccountsAvailable: boolean) {
  return extraSettings.filter((item) => cloudAccountsAvailable || !('cloudAccountsOnly' in item));
}

export function SettingsPage() {
  const { t } = useTranslation();
  const pathname = useRouterState({
    select: (state) => state.location.pathname,
  });
  const account = useAccount();
  const extras = extraSettingsFor(account.state?.available === true);
  const [listOpen, setListOpen] = useState(false);
  const back = useRef<HTMLButtonElement>(null);
  const nav = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (listOpen) nav.current?.querySelector<HTMLInputElement>('input[type=search]')?.focus({ preventScroll: true });
  }, [listOpen]);
  useEffect(() => setListOpen(false), [pathname]);
  const extra = extras.find((item) => pathname === item.to);
  const isOpenApi = pathname === '/settings/openapi';
  const DetailPane = isOpenApi ? 'div' : 'main';
  const isModels = pathname.includes('/models');
  const isMedia = pathname.endsWith('/media');
  const isLogs = pathname.endsWith('/logs');
  const modelFamily = modelFamilies.find((family) => pathname.endsWith('/models/' + family));
  // /settings opens General, the first entry in the list.
  const section = pathname.endsWith('/appearance') ? 'appearance' : 'general';
  const [target, setTarget] = useState<string | null>(null);
  useEffect(() => rememberSettingsRoute(pathname), [pathname]);
  useEffect(() => {
    if (!target) return;
    const field = document.getElementById(target);
    if (field) {
      for (let parent = field.parentElement; parent; parent = parent.parentElement) {
        if (parent instanceof HTMLDetailsElement) parent.open = true;
      }
      field.scrollIntoView({ block: 'center' });
      field.focus({ preventScroll: true });
      setTarget(null);
    }
  }, [pathname, target]);
  const location: SettingsLocation = extra
    ? { kind: 'extra', to: extra.to }
    : isMedia
      ? { kind: 'media' }
      : isLogs
        ? { kind: 'logs' }
        : isModels
          ? { kind: 'models', family: modelFamily }
          : { kind: 'section', section };
  const title = extra
    ? t(extra.label)
    : isMedia
      ? t('settings.audio_tools')
      : isLogs
        ? t('settings.logs')
        : isModels
          ? t(modelFamily ? 'engineSidebar.' + modelFamily : 'modelSettings.models')
          : t(`preferences.${section}`);

  // A saved or shared Account URL must never show General under the wrong URL.
  if (pathname === '/settings/account' && !extra) {
    if (account.loading) return <p role="status" className="p-5">{t('common.loading')}</p>;
    if (account.readFailed) return (
      <div role="alert" className="space-y-2 p-5">
        <p>{t('common.error')}</p>
        <Button onClick={account.retryRead}>{t('common.retry')}</Button>
      </div>
    );
    return <Navigate to="/settings/general" replace />;
  }
  return (
    <div className="@container/settings flex h-full min-h-0 rtl:flex-row-reverse">
      <div
        ref={nav}
        className={cn(
          'flex shrink-0 @max-[40rem]/settings:w-full',
          !listOpen && '@max-[40rem]/settings:hidden',
        )}
        onClick={(event) => {
          if (!listOpen || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
          if (!(event.target instanceof Element) || !event.target.closest('a, nav button')) return;
          setListOpen(false);
          if (event.target.closest('a')) requestAnimationFrame(() => back.current?.focus());
        }}
        onKeyDown={(event) => {
          if (listOpen && event.key === 'Escape' && !(event.target instanceof HTMLInputElement && event.target.value)) {
            setListOpen(false);
            requestAnimationFrame(() => back.current?.focus());
          }
        }}
      >
        <SettingsNav extras={extras} location={location} onTarget={setTarget} />
      </div>
      <DetailPane className={cn(
        '@container/detail flex min-w-0 flex-1 flex-col bg-background',
        listOpen && '@max-[40rem]/settings:hidden',
      )}>
        <header
          className={cn(
            'workspace-titlebar flex shrink-0 items-center gap-2 px-5 text-sm',
            isMac() ? 'account-corner-safe' : 'native-controls-right',
          )}
        >
          <Button
            ref={back}
            type="button"
            variant="ghost"
            size="icon-sm"
            className="@[40rem]/settings:hidden"
            aria-expanded={listOpen}
            aria-label={t('preferences.back')}
            title={t('nav.settings')}
            onClick={() => setListOpen(true)}
          >
            <ArrowLeftIcon className="rtl:rotate-180" />
          </Button>
          <span className="hidden items-center gap-2 text-muted-foreground @[36rem]/detail:flex">
            {t('nav.settings')}
            <ChevronRightIcon aria-hidden="true" className="size-3.5 rtl:rotate-180" />
          </span>
          {modelFamily && (
            <span className="hidden items-center gap-2 @[28rem]/detail:flex">
              <Link
                to="/settings/models"
                className="text-muted-foreground hover:text-foreground hover:underline"
              >
                {t('modelSettings.models')}
              </Link>
              <ChevronRightIcon aria-hidden="true" className="size-3.5 text-muted-foreground/60 rtl:rotate-180" />
            </span>
          )}
          <h1 className="min-w-0 truncate font-medium" title={title}>{title}</h1>
        </header>
        <SettingsPageTitleContext.Provider value={title}>
          <SettingsContent
            fullBleed={isOpenApi || isLogs}
            key={
              extra?.to ||
              (isMedia ? 'media' : isLogs ? 'logs' : isModels ? (modelFamily ?? 'models') : section)
            }
          >
            {extra ? (
              <extra.Component />
            ) : isMedia ? (
              <MediaTools />
            ) : isLogs ? (
              <LogSettings />
            ) : isModels ? (
              <>
                <ModelSettings key={modelFamily ?? 'all'} family={modelFamily} />
              </>
            ) : section === 'appearance' ? (
              <AppearanceSettings />
            ) : (
              <GeneralSettings />
            )}
          </SettingsContent>
        </SettingsPageTitleContext.Provider>
      </DetailPane>
    </div>
  );
}
