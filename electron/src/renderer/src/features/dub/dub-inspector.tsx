import {
  createContext,
  useContext,
  useEffect,
  useId,
  useRef,
  type ComponentType,
  type KeyboardEvent,
  type ReactNode,
} from 'react';
import { Store } from '@tanstack/store';
import { useStore } from '@tanstack/react-store';
import { cn } from '@/lib/utils';
import { useMediaQuery } from '@/hooks/use-media-query';
import type { DubGuideStep } from './dub-project-guide';
import { useStickyBelow } from './use-sticky-below';

export type DubInspectorTab = 'source' | 'text' | 'cast' | 'timing' | 'controls' | 'export';

/** The open inspector pane, shared so the project guide can open a step's pane. */
export const dubInspectorTab = new Store<DubInspectorTab>('text');
export const openDubInspector = (tab: DubInspectorTab) => dubInspectorTab.setState(() => tab);

/** Tall windows show every pane at once; shorter ones use tabs. */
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
 * The pane a guide step opens. With voices ready but no script yet, the Voice
 * step points at the narration switch, which lives in the Text pane.
 */
export const guidePane = (
  step: DubGuideStep,
  guide: { voiceReady?: boolean; scriptReady?: boolean } = {},
): DubInspectorTab | undefined =>
  step === 'voice' && guide.voiceReady && !guide.scriptReady ? 'text' : GUIDE_PANES[step];

/**
 * The inspector follows the guide: when the next step settles on a new one,
 * its pane opens. A running job only borrows a step (an import counts as
 * "source" while it runs), so it moves nothing and its result stays in view.
 */
export function useInspectorFollowsGuide(
  step: DubGuideStep,
  running = false,
  guide: { voiceReady?: boolean; scriptReady?: boolean } = {},
) {
  const followed = useRef<DubGuideStep | null>(null);
  useEffect(() => {
    if (running || step === followed.current) return;
    followed.current = step;
    const pane = guidePane(step, guide);
    if (pane) openDubInspector(pane);
    // The step settling is what moves the pane; readiness only picks which one.
    // eslint-disable-next-line react-hooks/exhaustive-deps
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
 * pane stacked under its own heading, and the guide's steps are the one way to
 * jump between them. Every pane stays mounted, so its state and the guide's scroll
 * targets survive switching.
 */
export function DubInspector({ label, panes }: { label: string; panes: DubInspectorPane[] }) {
  const stacked = useMediaQuery(DUB_INSPECTOR_STACKED_QUERY);
  const chosen = useStore(dubInspectorTab);
  const active = panes.some((pane) => pane.id === chosen) ? chosen : panes[0]?.id;
  const base = useId();
  const tabs = useRef<(HTMLButtonElement | null)[]>([]);
  const sections = useRef(new Map<DubInspectorTab, HTMLElement>());
  // The step guide sticks above the tabs; they stick under it, never over it.
  const tabBar = useRef<HTMLDivElement>(null);
  useStickyBelow(tabBar, '[data-slot="dub-guide"]', !stacked);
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
  // Stacked, the guide asks for a pane by scrolling its section into view.
  const shown = useRef(chosen);
  useEffect(() => {
    if (chosen === shown.current) return;
    shown.current = chosen;
    if (stacked)
      sections.current.get(chosen)?.scrollIntoView({ block: 'start', behavior: 'smooth' });
  }, [chosen, stacked]);

  // One tree for both layouts: crossing the height breakpoint changes how the
  // panes are shown, never remounts them, so a half-typed link or a running
  // export survives a resize. Sized by its own width (container queries).
  return (
    <div
      data-slot="dub-inspector"
      data-stacked={stacked ? '' : undefined}
      role={stacked ? 'group' : undefined}
      aria-label={stacked ? label : undefined}
      className={cn('@container/inspector flex min-w-0 flex-col', stacked && 'gap-5')}
    >
      {!stacked && (
        <div
          ref={tabBar}
          role="tablist"
          aria-label={label}
          className="sticky top-0 z-10 -mx-3.5 grid auto-cols-fr grid-flow-col border-b border-border bg-card/95 px-2 backdrop-blur"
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
      )}
      {panes.map((pane) => {
        const Icon = pane.icon;
        const hidden = !stacked && pane.id !== active;
        return (
          <section
            key={pane.id}
            ref={(node) => {
              if (node) sections.current.set(pane.id, node);
              else sections.current.delete(pane.id);
            }}
            id={`${base}-${pane.id}`}
            role={stacked ? undefined : 'tabpanel'}
            aria-labelledby={`${base}-${pane.id}-${stacked ? 'title' : 'tab'}`}
            hidden={hidden}
            data-pane={pane.id}
            className={
              stacked
                ? 'scroll-mt-2 space-y-4 border-t border-border pt-3 first:border-t-0 first:pt-0'
                : 'space-y-4 pt-3'
            }
          >
            {stacked && (
              <h2
                id={`${base}-${pane.id}-title`}
                className="flex items-center gap-2 text-[13px] font-semibold text-foreground"
              >
                <Icon aria-hidden="true" className="size-4 text-muted-foreground" />
                {pane.title}
              </h2>
            )}
            <PaneTitle.Provider value={stacked ? pane.title : undefined}>
              {pane.content}
            </PaneTitle.Provider>
          </section>
        );
      })}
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
    // Lines separate the panel's sections only; groups inside one are set apart by space.
    <section className="space-y-2.5 pt-2 first:pt-0">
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
