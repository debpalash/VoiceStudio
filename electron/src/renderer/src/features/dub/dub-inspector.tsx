import {
  createContext,
  useContext,
  useEffect,
  useId,
  useRef,
  useState,
  type ComponentType,
  type KeyboardEvent,
  type ReactNode,
} from 'react';
import { Store } from '@tanstack/store';
import { useStore } from '@tanstack/react-store';
import { cn } from '@/lib/utils';
import { useMediaQuery } from '@/hooks/use-media-query';
import type { DubGuideStep } from './dub-project-guide';

export type DubInspectorTab = 'source' | 'text' | 'cast' | 'timing' | 'controls' | 'export';

/** The open inspector pane, shared so the project guide can open a step's pane. */
export const dubInspectorTab = new Store<DubInspectorTab>('text');
export const openDubInspector = (tab: DubInspectorTab) => dubInspectorTab.setState(() => tab);

/** Tall windows show every pane at once beside an icon rail; shorter ones use tabs. */
export const DUB_INSPECTOR_STACKED_QUERY = '(min-height: 60rem)';

/**
 * The pane each guide step works in; audio is planned above the panes, and
 * export opens from the preview's Export button (a sidebar pane only without one).
 */
export const GUIDE_PANES: Partial<Record<DubGuideStep, DubInspectorTab>> = {
  source: 'source',
  text: 'text',
  voice: 'cast',
};

/**
 * The inspector follows the guide: when the next step settles on a new one,
 * its pane opens. A running job only borrows a step (an import counts as
 * "source" while it runs), so it moves nothing and its result stays in view.
 */
export function useInspectorFollowsGuide(step: DubGuideStep, running = false) {
  const followed = useRef<DubGuideStep | null>(null);
  useEffect(() => {
    if (running || step === followed.current) return;
    followed.current = step;
    const pane = GUIDE_PANES[step];
    if (pane) openDubInspector(pane);
  }, [step, running]);
}

export interface DubInspectorPane {
  id: DubInspectorTab;
  icon: ComponentType<{ className?: string }>;
  /** One word under the icon. */
  label: string;
  /** The full name: the tooltip and the pane's accessible name. */
  title: string;
  badge?: number;
  content: ReactNode;
}

function PaneIcon({ pane }: { pane: DubInspectorPane }) {
  const Icon = pane.icon;
  return (
    <span className="relative">
      <Icon aria-hidden="true" className="size-4" />
      {Boolean(pane.badge) && (
        <span
          aria-hidden="true"
          className="absolute -right-2.5 -top-1.5 min-w-3.5 rounded-full bg-muted px-1 text-[9px] leading-3.5 tabular-nums text-muted-foreground"
        >
          {pane.badge}
        </span>
      )}
    </span>
  );
}

/**
 * A Final Cut Pro style inspector, never a column of accordions. A short
 * window shows an icon tab bar and one pane at a time; a tall one shows every
 * pane stacked beside an icon rail that jumps to a section and marks the one
 * in view. Every pane stays mounted, so its state and the guide's scroll
 * targets survive switching.
 */
export function DubInspector({ label, panes }: { label: string; panes: DubInspectorPane[] }) {
  const stacked = useMediaQuery(DUB_INSPECTOR_STACKED_QUERY);
  return stacked ? (
    <StackedInspector label={label} panes={panes} />
  ) : (
    <TabbedInspector label={label} panes={panes} />
  );
}

function TabbedInspector({ label, panes }: { label: string; panes: DubInspectorPane[] }) {
  const chosen = useStore(dubInspectorTab);
  const active = panes.some((pane) => pane.id === chosen) ? chosen : panes[0]?.id;
  const base = useId();
  const tabs = useRef<(HTMLButtonElement | null)[]>([]);
  const move = (event: KeyboardEvent<HTMLElement>, index: number) => {
    // Right-to-left layouts show the tabs reversed, so the arrows swap too.
    const forward = getComputedStyle(event.currentTarget).direction === 'rtl' ? -1 : 1;
    const step = {
      ArrowRight: forward,
      ArrowLeft: -forward,
      Home: -index,
      End: panes.length - 1 - index,
    }[event.key];
    if (step === undefined) return;
    event.preventDefault();
    const next = (index + step + panes.length) % panes.length;
    openDubInspector(panes[next].id);
    tabs.current[next]?.focus();
  };
  // Sized by its own width (container queries), so it fits any sidebar width.
  return (
    <div data-slot="dub-inspector" className="@container/inspector flex min-w-0 flex-col">
      <div
        role="tablist"
        aria-label={label}
        className="sticky top-0 z-10 -mx-3.5 grid auto-cols-fr grid-flow-col border-b border-border/60 bg-card/95 px-2 backdrop-blur"
      >
        {panes.map((pane, index) => {
          const selected = pane.id === active;
          return (
            <button
              key={pane.id}
              ref={(node) => {
                tabs.current[index] = node;
              }}
              type="button"
              role="tab"
              id={`${base}-${pane.id}-tab`}
              aria-controls={`${base}-${pane.id}`}
              aria-selected={selected}
              aria-label={pane.title}
              title={pane.title}
              tabIndex={selected ? 0 : -1}
              onClick={() => openDubInspector(pane.id)}
              onKeyDown={(event) => move(event, index)}
              className={cn(
                'relative flex min-w-0 flex-col items-center gap-0.5 px-0.5 pb-1.5 pt-2 text-[10px] @2xl/inspector:flex-row @2xl/inspector:justify-center @2xl/inspector:gap-1.5 @2xl/inspector:text-xs outline-none transition-colors focus-visible:bg-muted/60',
                selected ? 'text-primary' : 'text-muted-foreground hover:text-foreground',
              )}
            >
              <PaneIcon pane={pane} />
              {/* Narrow: icons only (the tab keeps its name); wide: icon beside the word. */}
              <span
                aria-hidden="true"
                className="w-full truncate text-center leading-tight @max-[17rem]/inspector:hidden"
              >
                {pane.label}
              </span>
              {selected && (
                <span
                  aria-hidden="true"
                  className="absolute inset-x-2 bottom-0 h-0.5 rounded-full bg-primary"
                />
              )}
            </button>
          );
        })}
      </div>
      {panes.map((pane) => (
        <div
          key={pane.id}
          role="tabpanel"
          id={`${base}-${pane.id}`}
          aria-labelledby={`${base}-${pane.id}-tab`}
          hidden={pane.id !== active}
          data-pane={pane.id}
          className="space-y-4 pt-3"
        >
          {pane.content}
        </div>
      ))}
    </div>
  );
}

function StackedInspector({ label, panes }: { label: string; panes: DubInspectorPane[] }) {
  const requested = useStore(dubInspectorTab);
  const base = useId();
  const sections = useRef(new Map<DubInspectorTab, HTMLElement>());
  const [inView, setInView] = useState<DubInspectorTab | undefined>(panes[0]?.id);
  const reveal = (id: DubInspectorTab) =>
    sections.current.get(id)?.scrollIntoView({ block: 'start', behavior: 'smooth' });

  // The guide (or a rail click) asks for a pane: scroll its section into view.
  const shown = useRef(requested);
  useEffect(() => {
    if (requested === shown.current) return;
    shown.current = requested;
    reveal(requested);
  }, [requested]);

  // The rail marks the section nearest the top of the scrolling sidebar.
  const ids = panes.map((pane) => pane.id).join(' ');
  useEffect(() => {
    if (typeof IntersectionObserver === 'undefined') return;
    const visible = new Set<DubInspectorTab>();
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          const id = (entry.target as HTMLElement).dataset.pane as DubInspectorTab;
          if (entry.isIntersecting) visible.add(id);
          else visible.delete(id);
        }
        const first = panes.find((pane) => visible.has(pane.id));
        if (first) setInView(first.id);
      },
      { rootMargin: '0px 0px -55% 0px' },
    );
    for (const element of sections.current.values()) observer.observe(element);
    return () => observer.disconnect();
    // `ids` names the panes; their elements are registered by ref before this runs.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ids]);

  return (
    <div
      data-slot="dub-inspector"
      data-stacked=""
      className="@container/inspector flex min-w-0 gap-2.5"
    >
      <nav
        aria-label={label}
        className="sticky top-0 z-10 -ms-1.5 flex h-fit shrink-0 flex-col gap-0.5 self-start border-e border-border/50 pe-1"
      >
        {panes.map((pane) => {
          const current = pane.id === inView;
          return (
            <button
              key={pane.id}
              type="button"
              aria-label={pane.title}
              aria-current={current ? 'true' : undefined}
              title={pane.title}
              // A new request scrolls through the effect above; a repeat scrolls here.
              onClick={() => (pane.id === requested ? reveal(pane.id) : openDubInspector(pane.id))}
              className={cn(
                'relative grid size-8 place-items-center rounded-md outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring',
                current
                  ? 'bg-primary/10 text-primary'
                  : 'text-muted-foreground hover:bg-muted/60 hover:text-foreground',
              )}
            >
              <PaneIcon pane={pane} />
            </button>
          );
        })}
      </nav>
      <div className="min-w-0 flex-1 space-y-5">
        {panes.map((pane) => {
          const Icon = pane.icon;
          return (
            <section
              key={pane.id}
              ref={(node) => {
                if (node) sections.current.set(pane.id, node);
                else sections.current.delete(pane.id);
              }}
              id={`${base}-${pane.id}`}
              aria-labelledby={`${base}-${pane.id}-title`}
              data-pane={pane.id}
              className="scroll-mt-2 space-y-4 border-t border-border/50 pt-3 first:border-t-0 first:pt-0"
            >
              <h2
                id={`${base}-${pane.id}-title`}
                className="flex items-center gap-2 text-[13px] font-semibold text-foreground"
              >
                <Icon aria-hidden="true" className="size-4 text-muted-foreground" />
                {pane.title}
              </h2>
              <PaneTitle.Provider value={pane.title}>{pane.content}</PaneTitle.Provider>
            </section>
          );
        })}
      </div>
    </div>
  );
}

/** The title a stacked pane already shows, so a section never repeats it. */
const PaneTitle = createContext<string | undefined>(undefined);

/** The stacked pane's own title, if any: a heading equal to it is a repeat. */
export const usePaneTitle = () => useContext(PaneTitle);

/** A pane section: a quiet small-caps header over dense property rows. */
export function DubInspectorSection({
  title,
  end,
  children,
}: {
  title: ReactNode;
  end?: ReactNode;
  children: ReactNode;
}) {
  const paneTitle = usePaneTitle();
  const repeated = title === paneTitle;
  return (
    <section className="space-y-2.5 border-t border-border/40 pt-3 first:border-t-0 first:pt-0">
      {!(repeated && !end) && (
        <h3 className="flex min-h-5 items-center gap-1.5 text-[10.5px] font-semibold uppercase tracking-wider text-muted-foreground">
          <span className={cn('min-w-0 truncate', repeated && 'sr-only')}>{title}</span>
          {end && <span className="ml-auto flex items-center gap-1 normal-case">{end}</span>}
        </h3>
      )}
      {children}
    </section>
  );
}
