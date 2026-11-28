import { ApiReferenceReact } from '@scalar/api-reference-react';
import '@scalar/api-reference-react/style.css';
import { useEffect, useMemo, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { useTheme } from '@/hooks/use-theme';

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
  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;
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
    return () => observer.disconnect();
  }, [t]);
  return (
    <div ref={rootRef} data-slot="scalar-reference" className="contents">
      <ApiReferenceReact configuration={configuration} />
    </div>
  );
}
