import { Menu } from '@base-ui/react/menu';
import { useStore } from '@tanstack/react-store';
import { useTranslation } from 'react-i18next';
import { CheckIcon, ChevronDownIcon, LayoutDashboardIcon, WandSparklesIcon } from 'lucide-react';
import { buttonVariants } from '@/components/ui/button';
import { removePanel, type DockNode } from '@/components/dock/dock-tree';
import { cn } from '@/lib/utils';
import { DUB_LAYOUT_CHOICES, type DubLayoutChoice } from './dub-dock-preset';
import {
  dubReviewVisible,
  showDubReview,
  chooseDubLayout,
  dubDock,
  dubLayoutChoice,
  dubLayoutFor,
} from './dub-dock';

/** Each panel's colour in the thumbnails: the picture stands out, the script reads as text. */
const PANEL_TONE: Record<string, string> = {
  setup: 'bg-muted-foreground/30',
  cast: 'bg-muted-foreground/18',
  preview: 'bg-primary/65',
  transcript: 'bg-foreground/22',
  review: 'bg-warning/45',
};

/** A small drawing of an arrangement: its splits as boxes, sized by their fractions. */
function LayoutThumb({ node }: { node: DockNode }) {
  if (node.kind === 'panel')
    return <span className={cn('min-h-0 min-w-0 flex-1 rounded-[2px]', PANEL_TONE[node.id])} />;
  return (
    <span
      className={cn('flex min-h-0 min-w-0 flex-1 gap-[2px]', node.dir === 'column' && 'flex-col')}
    >
      {node.children.map((child, index) => (
        <span
          key={child.kind === 'panel' ? child.id : child.id}
          className="flex min-h-0 min-w-0"
          style={{ flex: `${node.sizes[index]} 1 0` }}
        >
          <LayoutThumb node={child} />
        </span>
      ))}
    </span>
  );
}

/**
 * The docked workspace's arrangements behind one title-bar button: match the
 * video's shape, or always use a wide picture, a tall picture, the script
 * first or the picture first. Each choice shows a thumbnail of its panels;
 * picking one replaces an arrangement made by dragging, and is remembered.
 */
export function DubLayoutMenu() {
  const { t } = useTranslation();
  const review = useStore(dubReviewVisible);
  const choice = useStore(dubLayoutChoice);
  const { custom } = useStore(dubDock.store);
  const label = t('dock.layout');
  return (
    <Menu.Root>
      <Menu.Trigger
        data-slot="button"
        aria-label={label}
        title={label}
        className={cn(
          buttonVariants({ size: 'sm', variant: 'ghost' }),
          'shrink-0 gap-1 px-2 data-popup-open:bg-(--toolbar-control-hover)',
        )}
      >
        <LayoutDashboardIcon />
        <ChevronDownIcon className="text-muted-foreground transition-transform in-data-popup-open:rotate-180" />
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Positioner side="bottom" align="end" sideOffset={6} className="z-50">
          <Menu.Popup
            data-slot="dub-layout-menu"
            className="cn-menu-target cn-menu-translucent w-[min(19rem,calc(100vw-1.5rem))] rounded-xl p-1.5 surface-glass text-popover-foreground shadow-lg ring-1 ring-border outline-none"
          >
            <Menu.RadioGroup
              aria-label={label}
              // An arrangement made by dragging matches none of the choices.
              value={custom ? '' : choice}
              onValueChange={(value) => chooseDubLayout(value as DubLayoutChoice)}
              className="grid grid-cols-2 gap-1.5"
            >
              {DUB_LAYOUT_CHOICES.map((item) => (
                <Menu.RadioItem
                  key={item}
                  value={item}
                  closeOnClick
                  className={cn(
                    'flex cursor-default flex-col gap-1.5 rounded-lg p-1.5 outline-none ring-1 ring-border/60 transition-colors data-checked:bg-primary/12 data-checked:ring-primary/60 data-highlighted:bg-accent',
                    item === 'auto' && 'col-span-2',
                  )}
                >
                  <span
                    aria-hidden="true"
                    className={cn(
                      'flex rounded-md bg-background/70 p-[3px] ring-1 ring-border/50',
                      item === 'auto' ? 'h-12' : 'h-14',
                    )}
                  >
                    <LayoutThumb
                      node={
                        review ? dubLayoutFor(item) : removePanel(dubLayoutFor(item), 'review')!
                      }
                    />
                  </span>
                  <span className="flex items-center gap-1 px-0.5 text-[11px] font-medium leading-tight">
                    {item === 'auto' && (
                      <WandSparklesIcon aria-hidden="true" className="size-3 text-primary" />
                    )}
                    {t(`dock.layout_${item}`)}
                  </span>
                </Menu.RadioItem>
              ))}
            </Menu.RadioGroup>
            <Menu.Separator className="my-1.5 h-px bg-border" />
            <Menu.CheckboxItem
              checked={review}
              onCheckedChange={showDubReview}
              closeOnClick={false}
              className="flex cursor-default items-center gap-2 rounded-md px-2 py-2 text-sm data-highlighted:bg-accent"
            >
              <span className="grid size-4 place-items-center rounded border border-input">
                <Menu.CheckboxItemIndicator>
                  <CheckIcon className="size-3" />
                </Menu.CheckboxItemIndicator>
              </span>
              {t('dub.review_panel')}
            </Menu.CheckboxItem>
          </Menu.Popup>
        </Menu.Positioner>
      </Menu.Portal>
    </Menu.Root>
  );
}
