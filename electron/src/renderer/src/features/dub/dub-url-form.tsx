import { Store } from '@tanstack/store';
import { useLayoutEffect } from 'react';
import { useStore } from '@tanstack/react-store';
import { useTranslation } from 'react-i18next';
import { MAX_COOKIE_EXPORT_BYTES } from '@shared/utils/cookieExport';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { isDubUrl } from './dub-session';

interface LinkDraft {
  key: string | null;
  url: string;
  cookieFile?: File;
  cookieError: boolean;
  fetchSubs: boolean;
}
const EMPTY: LinkDraft = { key: null, url: '', cookieError: false, fetchSubs: false };

/**
 * The link being typed (URL, cookie export, captions switch) and the project
 * whose replacement form is open. They live outside the form: a window
 * resize can swap the whole Dubbing layout, remounting it, and must not lose
 * a half-typed link or its chosen cookie file.
 */
export const dubLinkDraft = new Store<LinkDraft>(EMPTY);
export const dubLinkMode = new Store<string | null>(null);

// The project the stored link belongs to. Module-level, like the stores, so a
// layout remount is not a project change but leaving the project is, even if
// it happened while no source panel was mounted.
let linkProject: string | undefined;

/**
 * Ends the stored link with its project: opening, importing or removing a
 * project drops the earlier link, its cookie file and any open replacement
 * form, so a later blank project never restores an abandoned attempt.
 */
export function useDubLinkProject(project: string) {
  useLayoutEffect(() => {
    if (linkProject === project) return;
    if (linkProject !== undefined) {
      dubLinkDraft.setState(() => EMPTY);
      dubLinkMode.setState(() => null);
    }
    linkProject = project;
  }, [project]);
}

/**
 * The link form. Its draft belongs to `draftKey` (the project and source it
 * is for), so a new or removed source always starts from empty.
 */
export function DubUrlForm({
  draftKey,
  disabled,
  autoFocus,
  onSubmit,
  onCancel,
}: {
  draftKey: string;
  disabled: boolean;
  autoFocus?: boolean;
  onSubmit: (url: string, cookieFile: File | undefined, fetchSubs: boolean) => void;
  /** Shown when the form replaces an existing source. */
  onCancel?: () => void;
}) {
  const { t } = useTranslation();
  const stored = useStore(dubLinkDraft);
  const draft = stored.key === draftKey ? stored : EMPTY;
  const { url, cookieFile, cookieError, fetchSubs } = draft;
  const update = (patch: Partial<LinkDraft>) =>
    dubLinkDraft.setState((state) => ({
      ...(state.key === draftKey ? state : EMPTY),
      ...patch,
      key: draftKey,
    }));
  const setUrl = (value: string) => update({ url: value });
  const setCookieFile = (file: File | undefined) => update({ cookieFile: file });
  const setCookieError = (value: boolean) => update({ cookieError: value });
  const setFetchSubs = (value: boolean) => update({ fetchSubs: value });
  const clear = () => update({ url: '', cookieFile: undefined, cookieError: false });
  return (
    <form
      className="space-y-2"
      onSubmit={(event) => {
        event.preventDefault();
        if (disabled || !isDubUrl(url)) return;
        onSubmit(url, cookieFile, fetchSubs);
        setCookieFile(undefined);
      }}
    >
      <div className="flex items-center gap-1.5">
        <div className="min-w-0 flex-1">
          <Input
            type="url"
            value={url}
            onChange={(event) => setUrl(event.target.value)}
            aria-label={t('dub.paste_url')}
            placeholder={t('dub.paste_url')}
            autoFocus={autoFocus}
            disabled={disabled}
          />
        </div>
        {url && (
          <Button type="button" size="xs" variant="ghost" disabled={disabled} onClick={clear}>
            {t('common.clear')}
          </Button>
        )}
        {onCancel && (
          <Button type="button" size="xs" variant="ghost" onClick={onCancel}>
            {t('common.cancel')}
          </Button>
        )}
      </div>
      {url && (
        <details className="space-y-2">
          <summary className="cursor-pointer text-xs text-muted-foreground">
            {t('dub.advanced')}
          </summary>
          <div className="flex items-center justify-between gap-2 text-xs">
            <span>{t('dub.pull_captions')}</span>
            <Switch
              aria-label={t('dub.pull_captions')}
              checked={fetchSubs}
              onCheckedChange={setFetchSubs}
              disabled={disabled}
            />
          </div>
          <p className="text-xs text-muted-foreground">{t('dub.youtube_auth')}</p>
          <Input
            type="file"
            accept=".txt,text/plain"
            aria-label={t('dub.youtube_cookie_file')}
            disabled={disabled}
            onChange={(event) => {
              const file = event.target.files?.[0];
              event.target.value = '';
              setCookieError(Boolean(file && file.size > MAX_COOKIE_EXPORT_BYTES));
              setCookieFile(file && file.size <= MAX_COOKIE_EXPORT_BYTES ? file : undefined);
            }}
          />
          {cookieFile && (
            <div className="flex items-center gap-2">
              <span className="truncate text-xs">{cookieFile.name}</span>
              <Button
                type="button"
                size="xs"
                variant="ghost"
                aria-label={t('dub.remove_cookie_file')}
                onClick={() => setCookieFile(undefined)}
              >
                {t('common.cancel')}
              </Button>
            </div>
          )}
          {cookieError && (
            <p role="alert" className="text-xs text-destructive">
              {t('dub.cookie_size_error')}
            </p>
          )}
        </details>
      )}
      {url && (
        <Button
          type="submit"
          variant="outline"
          className="w-full"
          disabled={disabled || !isDubUrl(url)}
        >
          {t('dub.ingest')}
        </Button>
      )}
    </form>
  );
}
