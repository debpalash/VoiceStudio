import { ApiReferenceReact } from '@scalar/api-reference-react';
import '@scalar/api-reference-react/style.css';
import { useEffect, useLayoutEffect, useMemo, useRef } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { useTranslation } from 'react-i18next';
import { useTheme } from '@/hooks/use-theme';

type Configuration = Parameters<typeof ApiReferenceReact>[0]['configuration'];

/**
 * The built reference, kept between visits. Scalar validates, clones and
 * bundles the whole spec each time it mounts (~0.5 s for ours, ~2 s on a slow
 * laptop) while the window freezes; a later visit moves this element back in.
 * A different spec builds a new one; a theme change only updates it. It holds
 * ~35 MB, so it is let go once the page has been closed for RELEASE_AFTER_MS.
 */
let held: { host: HTMLDivElement; root: Root; spec: Record<string, unknown> } | null = null;
let releaseTimer = 0;
export const RELEASE_AFTER_MS = 5 * 60_000;

export function heldReference(spec: Record<string, unknown>, configuration: Configuration) {
  window.clearTimeout(releaseTimer);
  if (held?.spec !== spec) {
    held?.root.unmount();
    const host = document.createElement('div');
    host.className = 'contents';
    held = { host, root: createRoot(host), spec };
  }
  held.root.render(<ApiReferenceReact configuration={configuration} />);
  return held.host;
}

export function releaseHeldReference() {
  window.clearTimeout(releaseTimer);
  held?.root.unmount();
  held = null;
}

export default function ScalarApiReference({ spec }: { spec: Record<string, unknown> }) {
  const { t } = useTranslation();
  const { theme } = useTheme();
  const rootRef = useRef<HTMLDivElement>(null);
  const configuration = useMemo(
    () => ({
      content: spec,
      withDefaultFonts: false,
      proxyUrl: '',
      darkMode: theme === 'dark',
      // The app theme drives the reference; Scalar's own unlabelled colour toggle would only
      // fall out of step with it (and screen readers announce it as an unnamed button).
      hideDarkModeToggle: true,
      agent: { disabled: true },
      showDeveloperTools: 'never' as const,
      // Scalar uses the bare URL hash for section navigation by default,
      // which collides with the app's hash router. Keep its document anchors
      // in the pathname so the VoiceStudio route remains mounted.
      pathRouting: { basePath: '/api-reference' },
    }),
    [spec, theme],
  );
  // A theme change re-renders the held reference in place. Only a new spec (or
  // leaving) detaches it, so focus inside the reference survives a theme switch.
  const latest = useRef(configuration);
  useLayoutEffect(() => {
    latest.current = configuration;
    if (held?.spec === spec && held.host.isConnected) heldReference(spec, configuration);
  }, [configuration, spec]);
  useLayoutEffect(() => {
    const root = rootRef.current;
    if (!root) return;
    const host = heldReference(spec, latest.current);
    root.appendChild(host);
    return () => {
      host.remove();
      releaseTimer = window.setTimeout(releaseHeldReference, RELEASE_AFTER_MS);
    };
  }, [spec]);
  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;
    // Scalar marks its collapsed mobile header as a scroll header. The expanded
    // menu has a Close button but no Escape handler of its own.
    const closeMenu = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented || !(event.target instanceof Element)) return;
      if (event.target.closest('input, textarea, [role=dialog], [role=menu]')) return;
      const menu = event.target.closest('.t-doc__header:not([data-scalar-scroll-header])');
      const toggle = menu?.querySelector<HTMLButtonElement>(':scope > header button');
      if (!toggle) return;
      event.preventDefault();
      event.stopPropagation();
      toggle.click();
      toggle.focus();
    };
    root.addEventListener('keydown', closeMenu);
    const labelEmbeddedContent = () => {
      // The settings shell yields its main landmark to the reference once it mounts.
      if (root.querySelector('main')) root.removeAttribute('role');
      else root.setAttribute('role', 'main');
      for (const notifications of root.querySelectorAll('section[aria-relevant][aria-label]')) {
        const label = notifications.getAttribute('aria-label');
        const prefix = t('openapi.title');
        if (label && !label.startsWith(prefix)) {
          notifications.setAttribute('aria-label', `${prefix} · ${label}`);
        }
      }
      for (const more of root.querySelectorAll('button.show-more[aria-label]')) {
        // Keep Scalar's endpoint group as context for the visible action.
        more.setAttribute('aria-description', more.getAttribute('aria-label')!);
        more.removeAttribute('aria-label');
      }
      // Scalar hides the code sample's Copy text until hover or keyboard focus.
      for (const button of root.querySelectorAll('button.scalar-code-copy')) {
        button.setAttribute('aria-label', t('transcriptions.copy'));
      }
    };
    labelEmbeddedContent();
    const observer = new MutationObserver(labelEmbeddedContent);
    observer.observe(root, { childList: true, subtree: true });
    return () => {
      observer.disconnect();
      root.removeEventListener('keydown', closeMenu);
    };
  }, [t]);
  return <div ref={rootRef} data-slot="scalar-reference" className="contents" />;
}
