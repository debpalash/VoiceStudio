import {
  Fragment,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { cn } from '@/lib/utils';
import { prefersReducedMotion } from '@/lib/motion';
import {
  dropPanel,
  nodeKey,
  prune,
  resizeSplit,
  type DockDrop,
  type DockEdge,
  type DockNode,
} from './dock-tree';

export interface DockPanelSpec {
  id: string;
  /** Names the panel while it is dragged and in announcements. */
  title: string;
  content: ReactNode;
  visible: boolean;
  /** The smallest width or height a resize leaves it, in pixels. */
  min?: number;
}

const GUTTER = 3;
const GLIDE = { duration: 260, easing: 'cubic-bezier(0.22, 1, 0.36, 1)' } as const;

/** The arrangement without its sizes: it changes on a move, not on a resize. */
const shapeOf = (node: DockNode): string =>
  node.kind === 'panel' ? node.id : `${node.dir}(${node.children.map(shapeOf).join(',')})`;

/**
 * Where a panel is drawn: its slot's place `rect`, offset by a move still in
 * flight (which runs from top left), so an interrupted move starts from there
 * and never jumps back to the destination it had not reached.
 */
export function drawnAt(node: HTMLElement, rect: DOMRect | undefined): DOMRect | undefined {
  const running = typeof node.getAnimations === 'function' ? node.getAnimations() : [];
  if (!rect || !running.length) return rect;
  const transform = getComputedStyle(node).transform;
  for (const animation of running) animation.cancel();
  if (!transform || transform === 'none' || typeof DOMMatrix === 'undefined') return rect;
  const { a, d, e, f } = new DOMMatrix(transform);
  return new DOMRect(rect.left + e, rect.top + f, rect.width * a, rect.height * d);
}

/** Moves a panel from where it sat to where it now is; one that just joined fades in. */
function glide(slot: HTMLElement, node: HTMLElement, from: DOMRect | undefined, now: DOMRect) {
  if (typeof node.animate !== 'function' || prefersReducedMotion()) return;
  if (!now.width || !now.height) return;
  const was = drawnAt(node, from);
  if (!was?.width || !was.height) {
    node.animate(
      [
        { opacity: 0, transform: 'scale(0.985)' },
        { opacity: 1, transform: 'none' },
      ],
      GLIDE,
    );
    return;
  }
  const dx = was.left - now.left;
  const dy = was.top - now.top;
  const sx = was.width / now.width;
  const sy = was.height / now.height;
  if (Math.abs(dx) < 1 && Math.abs(dy) < 1 && Math.abs(sx - 1) < 0.01 && Math.abs(sy - 1) < 0.01)
    return;
  // The slot clips its panel; for the length of the move it may travel in from outside.
  slot.style.overflow = 'visible';
  slot.style.zIndex = '1';
  const settle = () => {
    slot.style.overflow = '';
    slot.style.zIndex = '';
  };
  const run = node.animate(
    [
      { transformOrigin: 'top left', transform: `translate(${dx}px, ${dy}px) scale(${sx}, ${sy})` },
      { transformOrigin: 'top left', transform: 'none' },
    ],
    GLIDE,
  );
  run.addEventListener('finish', settle);
  run.addEventListener('cancel', settle);
}
const EDGE_ZONE = 0.28;
const ROOT_ZONE = 18;
const INTERACTIVE =
  'button, a, input, textarea, select, label, [role="slider"], [role="tab"], [role="menuitem"], [contenteditable="true"]';

interface Drag {
  id: string;
  x: number;
  y: number;
  target: string | null;
  drop: DockDrop | null;
  zone: { left: number; top: number; width: number; height: number } | null;
}

/**
 * Panels in a split layout the user arranges: drag a panel by its header
 * (any `[data-dock-handle]` area that is not a control) onto another panel's
 * edge to split beside it, onto its centre to trade places, or onto the
 * window's edge to span that side. Gutters resize with the pointer or arrow
 * keys; Alt+Shift+Arrow moves the focused panel to that side of the window.
 * Each panel's content is mounted once and moved, never remounted, so playing
 * media, scroll and edits survive a new layout.
 */
export function DockLayout({
  panels,
  layout,
  onLayout,
  className,
}: {
  panels: DockPanelSpec[];
  layout: DockNode;
  onLayout: (next: DockNode) => void;
  className?: string;
}) {
  const { t } = useTranslation();
  const root = useRef<HTMLDivElement>(null);
  const hosts = useRef(new Map<string, HTMLDivElement>());
  const slots = useRef(new Map<string, HTMLDivElement>());
  // Where each panel sat at the last paint, and in which arrangement.
  const rects = useRef(new Map<string, DOMRect>());
  const shape = useRef('');
  const [drag, setDrag] = useState<Drag | null>(null);
  const [announcement, setAnnouncement] = useState('');
  const visible = new Set(panels.filter((item) => item.visible).map((item) => item.id));
  const drawn = prune(layout, visible);
  const byId = new Map(panels.map((item) => [item.id, item]));

  const host = (id: string) => {
    let node = hosts.current.get(id);
    if (!node) {
      node = document.createElement('div');
      node.className = 'flex h-full min-h-0 w-full min-w-0 flex-col';
      node.dataset.dockPanel = id;
      hosts.current.set(id, node);
    }
    return node;
  };

  const place = (id: string) => (slot: HTMLDivElement | null) => {
    if (!slot) {
      slots.current.delete(id);
      return;
    }
    slots.current.set(id, slot);
    const node = host(id);
    if (node.parentElement !== slot) slot.appendChild(node);
  };

  const moved = (id: string) =>
    setAnnouncement(t('dock.moved', { panel: byId.get(id)?.title ?? id }));

  // Where a pointer would drop: a panel's edge band or centre, or the window's rim.
  const locate = (x: number, y: number, dragged: string): Omit<Drag, 'id' | 'x' | 'y'> => {
    const box = root.current?.getBoundingClientRect();
    const none = { target: null, drop: null, zone: null };
    if (!box || x < box.left || x > box.right || y < box.top || y > box.bottom) return none;
    const local = (rect: { left: number; top: number; width: number; height: number }) => ({
      left: rect.left - box.left,
      top: rect.top - box.top,
      width: rect.width,
      height: rect.height,
    });
    const rim: [DockEdge, number][] = [
      ['left', x - box.left],
      ['right', box.right - x],
      ['top', y - box.top],
      ['bottom', box.bottom - y],
    ];
    const [rimEdge, rimDistance] = rim.sort((a, b) => a[1] - b[1])[0];
    if (rimDistance < ROOT_ZONE) {
      const band = { left: box.left, top: box.top, width: box.width, height: box.height };
      if (rimEdge === 'left' || rimEdge === 'right') band.width = box.width / 4;
      else band.height = box.height / 4;
      if (rimEdge === 'right') band.left = box.right - band.width;
      if (rimEdge === 'bottom') band.top = box.bottom - band.height;
      return { target: null, drop: rimEdge, zone: local(band) };
    }
    for (const [id, slot] of slots.current) {
      const rect = slot.getBoundingClientRect();
      if (x < rect.left || x > rect.right || y < rect.top || y > rect.bottom) continue;
      if (id === dragged) return none;
      const rx = (x - rect.left) / rect.width;
      const ry = (y - rect.top) / rect.height;
      const edges: [DockEdge, number][] = [
        ['left', rx],
        ['right', 1 - rx],
        ['top', ry],
        ['bottom', 1 - ry],
      ];
      const [edge, distance] = edges.sort((a, b) => a[1] - b[1])[0];
      const zone = { left: rect.left, top: rect.top, width: rect.width, height: rect.height };
      if (distance >= EDGE_ZONE) return { target: id, drop: 'center', zone: local(zone) };
      if (edge === 'left' || edge === 'right') zone.width = rect.width / 2;
      else zone.height = rect.height / 2;
      if (edge === 'right') zone.left = rect.right - zone.width;
      if (edge === 'bottom') zone.top = rect.bottom - zone.height;
      return { target: id, drop: edge, zone: local(zone) };
    }
    return none;
  };

  const startPanelDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0 || event.pointerType === 'touch') return;
    const element = event.target as HTMLElement;
    const handle = element.closest('[data-dock-handle]');
    if (!handle || element.closest(INTERACTIVE)) return;
    const slot = element.closest<HTMLElement>('[data-dock-slot]');
    const id = slot?.dataset.dockSlot;
    if (!id || !root.current?.contains(slot)) return;
    const startX = event.clientX;
    const startY = event.clientY;
    let started = false;
    let current: Drag | null = null;
    const move = (moveEvent: PointerEvent) => {
      if (!started) {
        if (Math.hypot(moveEvent.clientX - startX, moveEvent.clientY - startY) < 6) return;
        started = true;
        document.body.style.userSelect = 'none';
      }
      moveEvent.preventDefault();
      current = {
        id,
        x: moveEvent.clientX,
        y: moveEvent.clientY,
        ...locate(moveEvent.clientX, moveEvent.clientY, id),
      };
      setDrag(current);
    };
    const finish = (commit: boolean) => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
      window.removeEventListener('keydown', key, true);
      document.body.style.userSelect = '';
      setDrag(null);
      if (commit && current?.drop) {
        onLayout(dropPanel(layout, id, current.target, current.drop));
        moved(id);
      }
    };
    const up = () => finish(true);
    const key = (keyEvent: KeyboardEvent) => {
      if (keyEvent.key !== 'Escape') return;
      keyEvent.preventDefault();
      keyEvent.stopPropagation();
      finish(false);
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
    window.addEventListener('keydown', key, true);
  };

  // Alt+Shift+Arrow anywhere in a panel moves it to that side of the window.
  const moveByKey = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (!event.altKey || !event.shiftKey) return;
    const edge = (
      { ArrowLeft: 'left', ArrowRight: 'right', ArrowUp: 'top', ArrowDown: 'bottom' } as const
    )[event.key as 'ArrowLeft'];
    const id = (event.target as HTMLElement).closest<HTMLElement>('[data-dock-slot]')?.dataset
      .dockSlot;
    if (!edge || !id) return;
    event.preventDefault();
    onLayout(dropPanel(layout, id, null, edge));
    moved(id);
    requestAnimationFrame(() => (event.target as HTMLElement).focus?.());
  };

  const textDirection =
    typeof document === 'undefined' ? undefined : document.documentElement.dir || undefined;
  const render = (node: DockNode): ReactNode => {
    if (node.kind === 'panel')
      return (
        <div
          key={nodeKey(node)}
          ref={place(node.id)}
          data-dock-slot={node.id}
          // Each panel reads in the language's own direction inside the left-to-right dock.
          dir={textDirection}
          data-dock-dragging={drag?.id === node.id ? '' : undefined}
          className="relative flex h-full min-h-0 w-full min-w-0 overflow-hidden transition-opacity duration-150 data-[dock-dragging]:opacity-50"
        />
      );
    const keys = node.children.map(nodeKey);
    return (
      <div
        key={node.id}
        data-dock-split={node.dir}
        className={cn(
          'flex h-full min-h-0 w-full min-w-0',
          node.dir === 'row' ? 'flex-row' : 'flex-col',
        )}
      >
        {node.children.map((child, index) => (
          <Fragment key={keys[index]}>
            {index > 0 && (
              <Gutter
                dir={node.dir}
                index={index}
                sizes={node.sizes}
                mins={node.children.map((item) => minimum(item, byId, node.dir))}
                label={t('dock.resize')}
                onResize={(sizes) => onLayout(resizeSplit(layout, visible, node.id, keys, sizes))}
              />
            )}
            <div
              className="flex min-h-0 min-w-0"
              style={{ flex: `${node.sizes[index]} 1 0px` } as CSSProperties}
            >
              {render(child)}
            </div>
          </Fragment>
        ))}
      </div>
    );
  };

  // Panels leaving the layout take their content with them; it stays mounted.
  useEffect(() => {
    for (const [id, node] of hosts.current) if (!visible.has(id)) node.remove();
  });

  // A new arrangement glides into place: each panel travels from where it sat,
  // and one that joins fades in. Resizing a split moves nothing by itself.
  useLayoutEffect(() => {
    const next = drawn ? shapeOf(drawn) : '';
    const rearranged = shape.current !== '' && next !== shape.current;
    shape.current = next;
    const before = rects.current;
    const after = new Map<string, DOMRect>();
    for (const [id, slot] of slots.current) {
      const now = slot.getBoundingClientRect();
      after.set(id, now);
      if (rearranged) glide(slot, host(id), before.get(id), now);
    }
    rects.current = after;
  });
  // The window can resize without a render; keep the remembered places current.
  useEffect(() => {
    const node = root.current;
    if (!node || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(() => {
      for (const [id, slot] of slots.current) rects.current.set(id, slot.getBoundingClientRect());
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  return (
    <div
      ref={root}
      // The dock's geometry (drop edges, dividers, pointer maths) is left to right
      // in every language, so a drag always goes where the pointer goes.
      dir="ltr"
      data-slot="dock-layout"
      className={cn(
        'relative flex min-h-0 min-w-0 flex-1',
        // A header that moves its panel says so: a grab cursor and a light tint on hover.
        '[&_[data-dock-handle]]:cursor-grab [&_[data-dock-handle]]:transition-colors [&_[data-dock-handle]:hover]:bg-accent/45',
        drag && 'cursor-grabbing [&_[data-dock-handle]]:cursor-grabbing',
        className,
      )}
      onPointerDown={startPanelDrag}
      onKeyDown={moveByKey}
    >
      {drawn && render(drawn)}
      {panels.map((item) => createPortal(item.content, host(item.id), item.id))}
      {drag?.zone && (
        <div
          aria-hidden="true"
          data-slot="dock-drop-zone"
          data-drop={drag.drop ?? undefined}
          className={cn(
            'pointer-events-none absolute z-40 animate-in rounded-lg border-2 border-primary/70 bg-primary/15 shadow-[0_0_0_4px_color-mix(in_oklab,var(--primary)_12%,transparent)] transition-[left,top,width,height] duration-200 ease-out fade-in zoom-in-95',
            drag.drop === 'center' && 'border-dashed bg-primary/10',
          )}
          style={drag.zone}
        />
      )}
      {drag && (
        <div
          aria-hidden="true"
          className="pointer-events-none fixed z-50 animate-in rounded-md bg-popover px-2 py-1 text-xs font-medium text-popover-foreground shadow-lg ring-1 ring-primary/40 duration-150 fade-in zoom-in-90"
          style={{ left: drag.x + 12, top: drag.y + 12 }}
        >
          {byId.get(drag.id)?.title}
        </div>
      )}
      <span role="status" aria-live="polite" className="sr-only">
        {announcement}
      </span>
    </div>
  );
}

/**
 * The least room a node needs along `dir`: children side by side on that axis
 * add up, with the dividers between them; stacked across it, the largest decides.
 */
export function minimum(
  node: DockNode,
  panels: Map<string, DockPanelSpec>,
  dir: 'row' | 'column',
): number {
  if (node.kind === 'panel') return panels.get(node.id)?.min ?? 120;
  const mins = node.children.map((child) => minimum(child, panels, dir));
  return node.dir === dir
    ? mins.reduce((sum, min) => sum + min, 0) + GUTTER * (mins.length - 1)
    : Math.max(...mins);
}

function Gutter({
  dir,
  index,
  sizes,
  mins,
  label,
  onResize,
}: {
  dir: 'row' | 'column';
  index: number;
  sizes: number[];
  mins: number[];
  label: string;
  onResize: (sizes: number[]) => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const resize = (deltaPx: number, start: number[]) => {
    const parent = ref.current?.parentElement;
    if (!parent) return;
    const total =
      (dir === 'row' ? parent.clientWidth : parent.clientHeight) - GUTTER * (start.length - 1);
    if (total <= 0) return;
    const a = index - 1;
    const pair = start[a] + start[index];
    const minA = mins[a] / total;
    const minB = mins[index] / total;
    const next = Math.min(Math.max(start[a] + deltaPx / total, minA), pair - minB);
    if (!(next > 0 && next < pair)) return;
    const sizesNext = [...start];
    sizesNext[a] = next;
    sizesNext[index] = pair - next;
    onResize(sizesNext);
  };
  const before = sizes.slice(0, index).reduce((sum, size) => sum + size, 0);
  return (
    <div
      ref={ref}
      role="separator"
      tabIndex={0}
      aria-label={label}
      aria-orientation={dir === 'row' ? 'vertical' : 'horizontal'}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(before * 100)}
      data-slot="dock-gutter"
      className={cn(
        // A band, not a hairline: section dividers inside a panel are hairlines,
        // so the edge between two panels has to read as something heavier.
        'group relative z-10 flex shrink-0 touch-none items-center justify-center bg-border/70 outline-none',
        // The band is 3px; the pointer still gets a 9px strip to grab.
        'before:absolute',
        dir === 'row'
          ? 'w-[3px] cursor-col-resize before:inset-y-0 before:-inset-x-[3px]'
          : 'h-[3px] cursor-row-resize before:inset-x-0 before:-inset-y-[3px]',
      )}
      onPointerDown={(event) => {
        if (event.button !== 0) return;
        event.preventDefault();
        event.stopPropagation();
        const start = [...sizes];
        const origin = dir === 'row' ? event.clientX : event.clientY;
        const target = event.currentTarget;
        target.setPointerCapture(event.pointerId);
        const move = (moveEvent: PointerEvent) =>
          resize((dir === 'row' ? moveEvent.clientX : moveEvent.clientY) - origin, start);
        const up = () => {
          target.removeEventListener('pointermove', move);
          target.removeEventListener('pointerup', up);
        };
        target.addEventListener('pointermove', move);
        target.addEventListener('pointerup', up);
      }}
      onKeyDown={(event) => {
        const step = event.shiftKey ? 64 : 16;
        const keys = dir === 'row' ? ['ArrowLeft', 'ArrowRight'] : ['ArrowUp', 'ArrowDown'];
        const sign = event.key === keys[0] ? -1 : event.key === keys[1] ? 1 : 0;
        if (!sign || event.altKey) return;
        event.preventDefault();
        event.stopPropagation();
        resize(sign * step, [...sizes]);
      }}
    >
      <span
        aria-hidden="true"
        className={cn(
          'rounded-full transition-colors duration-150 group-hover:bg-primary/60 group-focus-visible:bg-primary group-active:bg-primary',
          'size-full',
        )}
      />
    </div>
  );
}
