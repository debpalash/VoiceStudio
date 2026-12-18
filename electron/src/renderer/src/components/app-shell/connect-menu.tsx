import { Menu } from '@base-ui/react/menu';
import { useNavigate } from '@tanstack/react-router';
import { ChevronDownIcon, LayoutGridIcon } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { directoryEntries, directoryEntry } from '@/features/integrations/directory';
import {
  CONNECT_MENU_DEFAULT,
  CONNECT_MENU_ITEMS,
} from '@/features/integrations/connectors/priority';
import { runRendererTask } from '@/lib/global-error-recovery';
import { cn } from '@/lib/utils';
import './support-shortcut.css';

export const CONNECT_MENU_STORAGE_KEY = 'voicestudio.connectMenu.default';

const ITEM =
  'flex cursor-default items-center gap-2 rounded-md px-3 py-1.5 text-sm outline-none data-highlighted:bg-accent';

function readChoice(): string | null {
  try {
    return localStorage.getItem(CONNECT_MENU_STORAGE_KEY);
  } catch {
    return null;
  }
}

function writeChoice(slug: string) {
  try {
    localStorage.setItem(CONNECT_MENU_STORAGE_KEY, slug);
  } catch {
    // Storage can be blocked; the pick then lasts for this session only.
  }
}

/**
 * Title-bar split button. The main part opens the default integration's page
 * (Claude until the user picks another); the chevron lists the top ten and
 * "More integrations". Entries missing from the directory are skipped.
 */
export function ConnectMenu({ labelClassName, overflow }: { labelClassName?: string; overflow?: boolean }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [saved, setSaved] = useState(readChoice);
  const items = CONNECT_MENU_ITEMS.flatMap((slug) => {
    const entry = directoryEntry(slug);
    return entry ? [entry] : [];
  });
  const open = (to: '/integrations' | '/integrations/$slug', slug?: string) =>
    runRendererTask('Open integration', () =>
      to === '/integrations'
        ? navigate({ to })
        : navigate({ to, params: { slug: slug ?? CONNECT_MENU_DEFAULT } }),
    );
  // A stored pick that no longer resolves falls back to the shipped default,
  // then to the first listed item, so the button never links nowhere.
  const current =
    (saved && directoryEntry(saved)) ||
    directoryEntry(CONNECT_MENU_DEFAULT) ||
    items[0] ||
    directoryEntries()[0];
  if (!current) return null;
  const label = t('connectMenu.connect', { name: current.name });
  return (
    // A shortcut only (Integrations stays in the sidebar and the command palette),
    // so narrow windows give its room back to the page's own title-bar actions.
    <div
      className={cn('connect-menu app-no-drag flex shrink-0 items-center', !overflow && 'max-md:hidden')}
      data-slot="connect-menu"
    >
      <button
        type="button"
        aria-label={label}
        title={label}
        className="connect-menu-main flex items-center gap-1.5 px-1.5 focus-visible:outline-2 focus-visible:outline-ring"
        onClick={() => open('/integrations/$slug', current.slug)}
      >
        <img src={current.logoUrl} alt="" draggable={false} className="size-4 shrink-0 object-contain" />
        <span className={cn('hidden text-xs font-medium lg:inline', labelClassName)}>{label}</span>
      </button>
      <Menu.Root>
        <Menu.Trigger
          aria-label={t('connectMenu.choose')}
          title={t('connectMenu.choose')}
          className="connect-menu-chevron flex min-w-6 items-center justify-center px-0.5 focus-visible:outline-2 focus-visible:outline-ring"
        >
          <ChevronDownIcon aria-hidden="true" className="size-3.5" />
        </Menu.Trigger>
        <Menu.Portal>
          <Menu.Positioner sideOffset={6} align="end" className="z-50">
            <Menu.Popup className="app-no-drag max-h-[70vh] w-56 overflow-y-auto rounded-xl border border-border bg-popover p-1 text-popover-foreground shadow-lg outline-none">
              {items.map((entry) => (
                <Menu.Item
                  key={entry.slug}
                  className={ITEM}
                  onClick={() => {
                    writeChoice(entry.slug);
                    setSaved(entry.slug);
                    open('/integrations/$slug', entry.slug);
                  }}
                >
                  <img
                    src={entry.logoUrl}
                    alt=""
                    draggable={false}
                    className="size-4 shrink-0 object-contain"
                  />
                  <span className="truncate">{entry.name}</span>
                </Menu.Item>
              ))}
              {items.length > 0 && <div role="separator" className="my-1 h-px bg-border/70" />}
              <Menu.Item className={ITEM} onClick={() => open('/integrations')}>
                <LayoutGridIcon aria-hidden="true" className="size-4 shrink-0" />
                <span className="truncate">{t('connectMenu.more')}</span>
              </Menu.Item>
            </Menu.Popup>
          </Menu.Positioner>
        </Menu.Portal>
      </Menu.Root>
    </div>
  );
}
