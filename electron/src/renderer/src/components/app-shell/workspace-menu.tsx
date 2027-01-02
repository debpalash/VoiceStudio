import { revealScrollbar } from '@/lib/scroll-reveal';
import { cards, type ToolId } from '@/features/tools/tool-catalogue';
import { useEffect, useId, useRef, useState } from 'react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/popover';
import { Link, useRouterState } from '@tanstack/react-router';
import {
  AudioLinesIcon,
  FingerprintIcon,
  BookOpenIcon,
  FolderIcon,
  WrenchIcon,
  LayoutGridIcon,
  MusicIcon,
  Disc3Icon,
  HouseIcon,
  LayersIcon,
  LibraryIcon,
  FilmIcon,
  WandSparklesIcon,
  MicIcon,
  SpeechIcon,
  UsersRoundIcon,
  ChevronRightIcon,
  BlocksIcon,
  WorkflowIcon,
  ActivityIcon,
} from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { setWorkspace } from '@/lib/store/workspace';
import { cn } from '@/lib/utils';
import './workspace-menu.css';

type Destination = readonly [
  to:
    | '/'
    | '/clone'
    | '/speech'
    | '/stories'
    | '/audiobook'
    | '/projects'
    | '/music/create'
    | '/music/gallery'
    | '/tools'
    | '/batch'
    | '/gallery'
    | '/dub'
    | '/design'
    | '/transcriptions'
    | '/personas'
    | '/workflows'
    | '/integrations'
    | '/api-activity',
  label: string,
  icon: typeof AudioLinesIcon,
  activate?: () => void,
  tool?: ToolId,
];

const openSaved = () => setWorkspace({ libraryOpen: true, libraryTab: 'voices' });

const voiceDestinations: Destination[] = [
  ['/clone', 'nav.clone_short', FingerprintIcon, openSaved],
  ['/speech', 'sidebarTools.tts', SpeechIcon],
  ['/design', 'designWorkspace.title', WandSparklesIcon],
  ['/personas', 'nav.saved', UsersRoundIcon, openSaved],
  ['/gallery', 'nav.gallery', LibraryIcon],
];
const storyDestinations: Destination[] = [
  ['/stories', 'nav.stories', AudioLinesIcon],
  ['/audiobook', 'audiobook.title', BookOpenIcon],
];
const musicDestinations: Destination[] = [
  ['/music/create', 'music.make', MusicIcon],
  ['/music/gallery', 'nav.gallery', Disc3Icon],
];
const dubDestinations: Destination[] = [
  ['/dub', 'dubWorkspace.title', FilmIcon],
  ['/batch', 'nav.batch_dub', LayersIcon],
];
const transcribeDestination: Destination = ['/transcriptions', 'nav.transcribe', MicIcon];
const projectsDestination: Destination = ['/projects', 'projects.title', FolderIcon];
const toolsDestinations: Destination[] = [
  ['/tools', 'homeUi.all', LayoutGridIcon],
  ...cards.map(({ id, label, icon }): Destination => ['/tools', label, icon, undefined, id]),
];
/** Power features: connecting VoiceStudio to other apps and watching what they ask of it. */
const automateDestinations: Destination[] = [
  ['/workflows', 'workflows.title', WorkflowIcon],
  ['/integrations', 'integrationCatalog.title', BlocksIcon],
  ['/api-activity', 'nav.api_activity', ActivityIcon],
];

const itemClass =
  'workspace-nav-item group relative flex h-9 min-w-0 items-center overflow-hidden rounded-lg text-sm text-sidebar-foreground/80 outline-none transition-colors hover:bg-sidebar-accent/50 hover:text-sidebar-foreground focus-visible:ring-2 focus-visible:ring-ring';
const flyoutClass =
  'workspace-flyout studio-scrollbar overscroll-contain max-h-[var(--available-height)] max-w-[var(--available-width)] overflow-y-auto rounded-xl bg-popover p-1 text-popover-foreground shadow-lg ring-1 ring-border/70 data-open:zoom-in-100 data-closed:zoom-out-100';
const flyoutHeading = 'px-2.5 pb-1 pt-1.5 text-xs font-medium text-muted-foreground';
type FlyoutChange = (group: string, open: boolean) => void;

const iconClass =
  'workspace-nav-icon size-4 shrink-0 text-muted-foreground transition-[color,filter] duration-150';

const iconMotion: Record<Destination[0], string> = {
  '/': 'lift',
  '/clone': 'pulse',
  '/speech': 'wave',
  '/design': 'tilt',
  '/personas': 'nudge',
  '/gallery': 'lift',
  '/stories': 'wave',
  '/audiobook': 'tilt',
  '/dub': 'tilt',
  '/batch': 'lift',
  '/transcriptions': 'nudge',
  '/workflows': 'pulse',
  '/projects': 'lift',
  '/music/create': 'pulse',
  '/music/gallery': 'turn',
  '/tools': 'tilt',
  '/integrations': 'turn',
  '/api-activity': 'pulse',
};

function NavigationLink({
  destination: [to, label, Icon, activate, tool],
  compact = false,
  nested = false,
  flyout = false,
  onCurrentRoute,
}: {
  destination: Destination;
  compact?: boolean;
  nested?: boolean;
  flyout?: boolean;
  onCurrentRoute?: () => void;
}) {
  const { t } = useTranslation();
  const link = (
    <Link
      to={to}
      search={tool ? { tool } : undefined}
      aria-label={compact ? t(label) : undefined}
      onClick={() => {
        activate?.();
        onCurrentRoute?.();
      }}
      className={cn(
        itemClass,
        compact
          ? 'h-10 justify-center px-0'
          : flyout
            ? 'min-h-8 h-auto gap-2.5 rounded-md px-2.5 py-1.5 leading-5 text-popover-foreground/85 hover:bg-accent hover:text-accent-foreground focus-visible:bg-accent focus-visible:ring-inset'
            : nested
              ? 'gap-2 px-2'
              : 'gap-2.5 px-2.5',
        tool && 'h-auto min-h-9 py-1.5 leading-5',
      )}
      activeOptions={{ exact: to === '/' || to === '/tools' }}
      activeProps={{
        className: 'bg-[var(--sidebar-row-active)] font-semibold text-sidebar-foreground',
        'aria-current': 'page',
      }}
    >
      <Icon
        className={iconClass}
        data-tone={to.slice(1)}
        data-motion={iconMotion[to]}
        aria-hidden="true"
      />
      {!compact && (
        <span className={tool ? 'min-w-0 break-words text-start' : 'truncate'}>{t(label)}</span>
      )}
    </Link>
  );
  if (!compact) return link;
  return (
    <Tooltip>
      <TooltipTrigger render={link} />
      <TooltipContent side="right" sideOffset={6} surface="theme" showArrow={false}>
        {t(label)}
      </TooltipContent>
    </Tooltip>
  );
}

function NavigationGroup({
  label,
  icon: Icon,
  children,
  compact,
  pathname,
  openGroup,
  onFlyoutChange,
}: {
  label: string;
  icon: typeof AudioLinesIcon;
  children: Destination[];
  compact: boolean;
  pathname: string;
  openGroup: string | null;
  onFlyoutChange: FlyoutChange;
}) {
  const { t } = useTranslation();
  const active = children.some(([to]) => pathname === to || pathname.startsWith(to + '/'));
  const groupTone =
    label === 'nav.stories'
      ? 'stories-group'
      : label === 'nav.dub'
        ? 'dubbing-group'
        : label === 'tools.title'
          ? 'tools'
          : label.slice(4);
  const [expanded, setExpanded] = useState(active);
  const popupOpen = openGroup === label;
  const setPopupOpen = (open: boolean) => onFlyoutChange(label, open);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const groupRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const group = groupRef.current;
    if (!expanded || !group) return;
    // Wait for the grid to open before measuring, including when motion is disabled.
    const panel = group.lastElementChild;
    const reveal = () => {
      const nav = group.closest('nav');
      if (!nav) return;
      const bounds = group.getBoundingClientRect();
      const viewport = nav.getBoundingClientRect();
      const delta = Math.min(bounds.top - viewport.top - 8, bounds.bottom - viewport.bottom + 8);
      if (delta > 0) nav.scrollBy({ top: delta });
    };
    const transitions = panel?.getAnimations?.() ?? [];
    if (!transitions.length) return reveal();
    let cancelled = false;
    void Promise.allSettled(transitions.map((transition) => transition.finished)).then(() => {
      if (!cancelled) reveal();
    });
    return () => {
      cancelled = true;
    };
  }, [expanded, compact]);
  const popupRef = useRef<HTMLDivElement>(null);
  const id = useId();
  useEffect(() => setExpanded(active), [pathname, active]);
  const triggerClass = cn(
    itemClass,
    'w-full',
    compact ? 'h-10 justify-center' : 'gap-2.5 px-2.5 font-medium',
    active && 'text-sidebar-foreground',
    active && compact && 'bg-sidebar-accent/80',
  );
  if (compact)
    return (
      <Popover open={popupOpen} onOpenChange={setPopupOpen}>
        <PopoverTrigger
          ref={triggerRef}
          aria-label={t(label)}
          data-active={active}
          className={triggerClass}
          data-rail-group=""
          openOnHover
          delay={140}
          closeDelay={140}
          onKeyDown={(event) => {
            if (event.key !== 'ArrowRight' && event.key !== 'ArrowDown') return;
            event.preventDefault();
            setPopupOpen(true);
            requestAnimationFrame(() => {
              const popup = popupRef.current;
              (
                popup?.querySelector<HTMLAnchorElement>('a[aria-current="page"]') ??
                popup?.querySelector('a')
              )?.focus();
            });
          }}
        >
          <Icon
            className={iconClass}
            data-tone={groupTone}
            data-motion={label === 'nav.stories' ? 'wave' : 'pulse'}
            aria-hidden="true"
          />
        </PopoverTrigger>
        <PopoverContent
          ref={popupRef}
          side="right"
          aria-label={t(label)}
          sideOffset={8}
          className={cn(flyoutClass, label === 'tools.title' ? 'w-60' : 'w-44')}
          onKeyDown={(event) => {
            if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
              const links = Array.from(event.currentTarget.querySelectorAll('a'));
              if (!links.length) return;
              const current = links.indexOf(document.activeElement as HTMLAnchorElement);
              const next =
                event.key === 'ArrowDown'
                  ? current + 1
                  : current < 0
                    ? links.length - 1
                    : current - 1;
              links[(next + links.length) % links.length].focus();
              event.preventDefault();
              return;
            }
            if (event.key !== 'ArrowLeft') return;
            event.preventDefault();
            setPopupOpen(false);
            triggerRef.current?.focus();
          }}
        >
          <div className={flyoutHeading}>{t(label)}</div>
          <div>
            {children.map((destination) => (
              <NavigationLink
                key={destination[4] ?? destination[0]}
                destination={destination}
                flyout
                onCurrentRoute={pathname === destination[0] ? () => setPopupOpen(false) : undefined}
              />
            ))}
          </div>
        </PopoverContent>
      </Popover>
    );
  return (
    <div ref={groupRef}>
      <button
        type="button"
        aria-expanded={expanded}
        aria-controls={id}
        data-active={active}
        onClick={() => setExpanded((value) => !value)}
        className={triggerClass}
      >
        <Icon
          className={iconClass}
          data-tone={groupTone}
          data-motion={label === 'nav.stories' ? 'wave' : 'pulse'}
          aria-hidden="true"
        />
        <span className="truncate">{t(label)}</span>
        <ChevronRightIcon
          aria-hidden="true"
          className={cn(
            'ml-auto size-3.5 shrink-0 text-muted-foreground/60 transition-[transform,color] duration-200 group-hover:text-muted-foreground motion-reduce:transition-none',
            expanded && 'rotate-90',
          )}
        />
      </button>
      <div
        id={id}
        aria-hidden={!expanded}
        inert={!expanded}
        className={cn(
          'grid transition-[grid-template-rows,opacity] duration-200 motion-reduce:transition-none',
          expanded ? 'grid-rows-[1fr] opacity-100' : 'grid-rows-[0fr] opacity-0',
        )}
      >
        <div className="overflow-hidden">
          <div className="ml-[1.08rem] mt-0.5 space-y-0.5 border-l border-sidebar-border/60 pl-2">
            {children.map((destination) => (
              <NavigationLink
                key={destination[4] ?? destination[0]}
                destination={destination}
                nested
              />
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

export function WorkspaceNavigation({ compact = false }: { compact?: boolean }) {
  const { t } = useTranslation();
  const pathname = useRouterState({
    select: (state) => state.location.pathname,
  });
  const [openGroup, setOpenGroup] = useState<string | null>(null);
  const changeFlyout: FlyoutChange = (group, open) => {
    setOpenGroup((current) => (open ? group : current === group ? null : current));
  };
  useEffect(() => setOpenGroup(null), [pathname, compact]);
  return (
    <nav
      data-slot="workspace-navigation"
      onScroll={revealScrollbar}
      aria-label={t('nav.workspaces')}
      className={cn(
        'scroll-reveal min-h-0 min-w-0 overflow-x-hidden overflow-y-auto overscroll-contain scroll-py-2 py-2 motion-safe:scroll-smooth',
        compact
          ? 'flex flex-col items-center gap-1 px-1 [&>*]:shrink-0'
          : 'shrink-0 space-y-0.5 px-3',
      )}
    >
      {compact && <NavigationLink compact destination={['/', 'nav.home', HouseIcon]} />}
      <NavigationGroup
        label="nav.voice"
        icon={FingerprintIcon}
        children={voiceDestinations}
        compact={compact}
        pathname={pathname}
        openGroup={openGroup}
        onFlyoutChange={changeFlyout}
      />
      <NavigationGroup
        label="nav.stories"
        icon={AudioLinesIcon}
        children={storyDestinations}
        compact={compact}
        pathname={pathname}
        openGroup={openGroup}
        onFlyoutChange={changeFlyout}
      />
      <NavigationGroup
        label="nav.music"
        icon={MusicIcon}
        children={musicDestinations}
        compact={compact}
        pathname={pathname}
        openGroup={openGroup}
        onFlyoutChange={changeFlyout}
      />
      <NavigationGroup
        label="nav.dub"
        icon={FilmIcon}
        children={dubDestinations}
        compact={compact}
        pathname={pathname}
        openGroup={openGroup}
        onFlyoutChange={changeFlyout}
      />
      <NavigationLink compact={compact} destination={transcribeDestination} />
      <NavigationLink compact={compact} destination={projectsDestination} />
      <NavigationGroup
        label="tools.title"
        icon={WrenchIcon}
        children={toolsDestinations}
        compact={compact}
        pathname={pathname}
        openGroup={openGroup}
        onFlyoutChange={changeFlyout}
      />
      <NavigationGroup
        label="nav.automate"
        icon={WorkflowIcon}
        children={automateDestinations}
        compact={compact}
        pathname={pathname}
        openGroup={openGroup}
        onFlyoutChange={changeFlyout}
      />
    </nav>
  );
}
