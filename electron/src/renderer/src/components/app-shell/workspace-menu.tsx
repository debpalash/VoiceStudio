import { useEffect, useId, useRef, useState } from 'react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/popover';
import { Link, useRouterState } from '@tanstack/react-router';
import {
  AudioLinesIcon,
  FingerprintIcon,
  BookOpenIcon,
  FolderIcon,
  WrenchIcon,
  EllipsisIcon,
  PinIcon,
  HouseIcon,
  LayersIcon,
  LibraryIcon,
  FilmIcon,
  WandSparklesIcon,
  MicIcon,
  UsersRoundIcon,
  ChevronRightIcon,
  BlocksIcon,
  WorkflowIcon,
  ActivityIcon,
} from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { setWorkspace, useWorkspace } from '@/lib/store/workspace';
import { cn } from '@/lib/utils';
import './workspace-menu.css';

type Destination = readonly [
  to:
    | '/'
    | '/clone'
    | '/stories'
    | '/audiobook'
    | '/projects'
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
];

const openSaved = () => setWorkspace({ libraryOpen: true, libraryTab: 'voices' });

const voiceDestinations: Destination[] = [
  ['/clone', 'nav.clone_short', FingerprintIcon, openSaved],
  ['/design', 'designWorkspace.title', WandSparklesIcon],
  ['/personas', 'nav.saved', UsersRoundIcon, openSaved],
  ['/gallery', 'nav.gallery', LibraryIcon],
];
const storyDestinations: Destination[] = [
  ['/stories', 'nav.stories', AudioLinesIcon],
  ['/audiobook', 'audiobook.title', BookOpenIcon],
];
const dubDestinations: Destination[] = [
  ['/dub', 'dubWorkspace.title', FilmIcon],
  ['/batch', 'nav.batch_dub', LayersIcon],
];
const laterDestinations: Destination[] = [
  ['/transcriptions', 'nav.transcribe', MicIcon],
  ['/workflows', 'workflows.title', WorkflowIcon],
  ['/projects', 'projects.title', FolderIcon],
  ['/tools', 'tools.title', WrenchIcon],
  ['/integrations', 'integrationCatalog.title', BlocksIcon],
  ['/api-activity', 'nav.api_activity', ActivityIcon],
];

const itemClass =
  'workspace-nav-item group relative flex h-9 min-w-0 items-center overflow-hidden rounded-lg text-sm text-sidebar-foreground/80 outline-none transition-colors hover:bg-sidebar-accent/50 hover:text-sidebar-foreground focus-visible:ring-2 focus-visible:ring-ring';
const flyoutClass =
  'workspace-flyout max-h-[var(--available-height)] max-w-[var(--available-width)] overflow-y-auto rounded-xl bg-popover p-1 text-popover-foreground shadow-lg ring-1 ring-border/70 data-open:zoom-in-100 data-closed:zoom-out-100';
const flyoutHeading = 'px-2.5 pb-1 pt-1.5 text-xs font-medium text-muted-foreground';
type FlyoutChange = (group: string, open: boolean) => void;

const iconClass =
  'workspace-nav-icon size-4 shrink-0 text-muted-foreground transition-[color,filter] duration-150';

const iconMotion: Record<Destination[0], string> = {
  '/': 'lift',
  '/clone': 'pulse',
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
  '/tools': 'tilt',
  '/integrations': 'turn',
  '/api-activity': 'pulse',
};

function NavigationLink({
  destination: [to, label, Icon, activate],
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
      )}
      activeOptions={{ exact: to === '/' }}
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
      {!compact && <span className="truncate">{t(label)}</span>}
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
        : label.slice(4);
  const [expanded, setExpanded] = useState(active);
  const popupOpen = openGroup === label;
  const setPopupOpen = (open: boolean) => onFlyoutChange(label, open);
  const triggerRef = useRef<HTMLButtonElement>(null);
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
          className={cn(flyoutClass, 'w-44')}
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
                key={destination[0]}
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
    <div>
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
              <NavigationLink key={destination[0]} destination={destination} nested />
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

function WorkspaceShortcuts({
  pathname,
  open,
  onFlyoutChange,
}: {
  pathname: string;
  open: boolean;
  onFlyoutChange: FlyoutChange;
}) {
  const { t } = useTranslation();
  const { pinnedWorkspaces } = useWorkspace();
  const setOpen = (next: boolean) => onFlyoutChange('nav.more_workspaces', next);
  const pinned = laterDestinations.filter(([to]) => pinnedWorkspaces.includes(to));
  const currentInMenu = laterDestinations.some(
    ([to]) => !pinnedWorkspaces.includes(to) && (pathname === to || pathname.startsWith(to + '/')),
  );

  return (
    <>
      {pinned.map((destination) => (
        <NavigationLink key={destination[0]} destination={destination} compact />
      ))}
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger
          aria-label={t('nav.more_workspaces')}
          title={t('nav.more_workspaces')}
          aria-current={currentInMenu ? 'location' : undefined}
          data-active={currentInMenu}
          className={cn(itemClass, 'justify-center')}
        >
          <EllipsisIcon aria-hidden="true" className={iconClass} />
        </PopoverTrigger>
        <PopoverContent
          side="right"
          sideOffset={8}
          aria-label={t('nav.more_workspaces')}
          className={cn(flyoutClass, 'w-56')}
        >
          <div className={flyoutHeading}>{t('nav.workspaces')}</div>
          {laterDestinations.map((destination) => {
            const [to, label] = destination;
            const selected = pinnedWorkspaces.includes(to);
            const pinLabel = t('nav.pin_workspace', { name: t(label) });
            return (
              <div key={to} className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-1">
                <NavigationLink
                  destination={destination}
                  flyout
                  onCurrentRoute={() => setOpen(false)}
                />
                <button
                  type="button"
                  aria-label={pinLabel}
                  title={pinLabel}
                  aria-pressed={selected}
                  className="grid size-8 place-items-center rounded-lg text-muted-foreground hover:bg-accent focus-visible:outline-2 focus-visible:outline-ring aria-pressed:bg-muted aria-pressed:text-primary"
                  onClick={() =>
                    setWorkspace({
                      pinnedWorkspaces: selected
                        ? pinnedWorkspaces.filter((route) => route !== to)
                        : [...pinnedWorkspaces, to],
                    })
                  }
                >
                  <PinIcon
                    aria-hidden="true"
                    className={cn('size-3.5', selected && 'fill-current')}
                  />
                </button>
              </div>
            );
          })}
        </PopoverContent>
      </Popover>
    </>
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
      aria-label={t('nav.workspaces')}
      className={cn(
        'min-h-0 overflow-y-auto overscroll-contain py-2 [scrollbar-width:none]',
        compact ? 'flex flex-col items-center gap-1 px-1' : 'shrink-0 space-y-0.5 px-3',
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
        label="nav.dub"
        icon={FilmIcon}
        children={dubDestinations}
        compact={compact}
        pathname={pathname}
        openGroup={openGroup}
        onFlyoutChange={changeFlyout}
      />
      {compact && <div aria-hidden="true" className="my-1 h-px w-5 shrink-0 bg-sidebar-border" />}
      {compact ? (
        <WorkspaceShortcuts
          pathname={pathname}
          open={openGroup === 'nav.more_workspaces'}
          onFlyoutChange={changeFlyout}
        />
      ) : (
        laterDestinations.map((destination) => (
          <NavigationLink key={destination[0]} destination={destination} />
        ))
      )}
    </nav>
  );
}
