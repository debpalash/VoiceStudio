import { BookOpenIcon, BugIcon, CloudIcon, CpuIcon, GemIcon, WrenchIcon } from 'lucide-react';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { UpdatePill } from './app-shell/update-pill';
import { DISCORD_URL, ISSUES_URL } from '@shared/utils/contactLinks';
import type { BackendStatus } from '../../../preload/index.d';
import { appVersion, platformFamily } from './bridge';
import { ExternalLink } from './external-link';
import { ReleaseNotesDialog } from './release-notes-dialog';

const REPO = 'https://github.com/debpalash/VoiceStudio';
const INSTALL_GUIDES = {
  mac: `${REPO}/blob/main/docs/install/macos.md`,
  windows: `${REPO}/blob/main/docs/install/windows.md`,
  linux: `${REPO}/blob/main/docs/install/linux.md`,
} as const;
const TROUBLESHOOTING = `${REPO}/blob/main/docs/install/troubleshooting.md`;

/** Installed version, release channel and release notes. */
export function SetupVersion({ showUpdate = false }: { showUpdate?: boolean }) {
  const { t } = useTranslation();
  const version = appVersion();
  if (!version) return null;
  const beta = /-beta\.\d+$/.test(version);
  return (
    <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
      <span className="tabular-nums" data-testid="setup-version">
        {t('app.version', { version })}
      </span>
      {beta && (
        <span className="rounded-full border border-primary/30 bg-primary/10 px-1.5 py-px text-[10px] font-medium text-primary">
          {t('update.channel_beta')}
        </span>
      )}
      <ReleaseNotesDialog
        version={version}
        className="app-no-drag h-auto px-0 text-xs text-muted-foreground hover:text-foreground"
      >
        {t('update.whats_new')}
      </ReleaseNotesDialog>
      {showUpdate && <UpdatePill setup />}
    </span>
  );
}

/**
 * Setup help is available before anything goes wrong. A
 * failure swaps the plain issue link for its prefilled report (`report`), so
 * no destination is offered twice.
 */
export function SetupHelpLinks({ leading, report }: { leading?: ReactNode; report?: ReactNode }) {
  const { t } = useTranslation();
  return (
    <nav
      aria-label={t('setup.help_label')}
      data-testid="setup-help-links"
      className="setup-help-links flex flex-wrap items-center justify-center gap-1"
    >
      {leading}
      <ExternalLink href={INSTALL_GUIDES[platformFamily()]} variant="ghost" showIcon={false}>
        <BookOpenIcon className="size-3.5" aria-hidden="true" />
        {t('setup.help_install')}
      </ExternalLink>
      <ExternalLink href={TROUBLESHOOTING} variant="ghost" showIcon={false}>
        <WrenchIcon className="size-3.5" aria-hidden="true" />
        {t('setup.help_troubleshooting')}
      </ExternalLink>
      {report ?? (
        <ExternalLink href={ISSUES_URL} variant="ghost" showIcon={false}>
          <BugIcon className="size-3.5" aria-hidden="true" />
          {t('setup.help_report')}
        </ExternalLink>
      )}
    </nav>
  );
}

function DiscordMark() {
  return (
    <img
      src="./social/discord.svg"
      alt=""
      className="size-4 shrink-0 opacity-80 brightness-0 dark:invert"
    />
  );
}

export function SetupHeaderLinks() {
  const { t } = useTranslation();
  const links = [
    { label: t('setupHelp.discord_short'), href: DISCORD_URL, icon: <DiscordMark /> },
    {
      label: t('supportPlans.pro'),
      href: 'https://voicestudio.sh/pro',
      icon: <GemIcon aria-hidden="true" />,
    },
    {
      label: t('setupHelp.cloud'),
      href: 'https://app.voicestudio.sh',
      icon: <CloudIcon aria-hidden="true" />,
    },
  ];
  return (
    <div className="ms-auto flex shrink-0 items-center gap-0.5">
      {links.map(({ label, href, icon }) => (
        <ExternalLink
          key={href}
          href={href}
          variant="ghost"
          showIcon={false}
          title={label}
          className="min-h-8 min-w-8 gap-1.5 px-2 text-xs text-muted-foreground hover:text-foreground"
        >
          {icon}
          <span className="@max-[28rem]:sr-only">{label}</span>
        </ExternalLink>
      ))}
    </div>
  );
}

/** Always in view below the setup screen: the welcome's Install button (as children) and Discord. */
export function SetupCommunityFooter({ children }: { children?: ReactNode }) {
  const { t } = useTranslation();
  return (
    <footer className="setup-community-footer flex shrink-0 flex-wrap items-center justify-center gap-x-4 gap-y-2 border-t border-border/50 bg-background">
      {children}
      <ExternalLink
        href={DISCORD_URL}
        showIcon={false}
        className="h-auto min-h-8 max-w-full gap-2 rounded-lg px-3 py-1.5 text-sm font-medium whitespace-normal"
      >
        <DiscordMark />
        {t('setupHelp.discord')}
      </ExternalLink>
    </footer>
  );
}

/** Below the free-space line: voice models need room beyond the runtime. */
export const MODEL_HEADROOM_GIB = 8;

/** Which PyTorch build the install will download, shown before the multi-GB download starts. */
export function SetupHardware({ hardware }: { hardware: BackendStatus['setupHardware'] }) {
  const { t } = useTranslation();
  if (!hardware) return null;
  const { build, gpu, reason } = hardware;
  const text =
    build === 'metal'
      ? gpu
        ? t('setup.hardware_metal', { gpu })
        : t('setup.hardware_metal_unnamed')
      : build === 'cuda'
        ? gpu
          ? t('setup.hardware_cuda', { gpu })
          : t('setup.hardware_cuda_unnamed')
        : build === 'rocm'
          ? t('setup.hardware_rocm')
          : reason === 'windows_arm'
            ? t('setup.hardware_cpu_windows_arm')
            : reason === 'explicit'
              ? t('setup.hardware_cpu_explicit')
              : t('setup.hardware_cpu_no_nvidia');
  return (
    <p
      data-testid="setup-hardware"
      className="mt-1 flex items-center gap-1.5 text-xs text-muted-foreground"
    >
      <CpuIcon className="size-3.5 shrink-0" aria-hidden="true" />
      <span className="min-w-0 break-words" title={text}>
        {text}
      </span>
    </p>
  );
}
