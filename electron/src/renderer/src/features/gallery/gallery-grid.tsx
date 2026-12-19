import { useEffect, useMemo, useRef, useState, type RefObject } from 'react';
import { useTranslation } from 'react-i18next';
import { AudioLinesIcon, LoaderCircleIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';

export function UseVoiceButton({
  saving = false,
  disabled,
  onClick,
}: {
  saving?: boolean;
  disabled: boolean;
  onClick: () => void;
}) {
  const { t } = useTranslation();
  return (
    <Button
      size="sm"
      variant="secondary"
      className="me-auto"
      aria-label={t(saving ? 'gallery.saving' : 'gallery.use_voice')}
      aria-busy={saving}
      disabled={disabled}
      onClick={onClick}
    >
      {saving ? <LoaderCircleIcon className="animate-spin" /> : <AudioLinesIcon />}
      {t(saving ? 'gallery.saving' : 'gallery.use')}
    </Button>
  );
}

// Keep only the current clip and the next pending preview mounted outside the window.
export function useGalleryPreviews() {
  const [pending, setPending] = useState<string | null>(null);
  const [playing, setPlaying] = useState<string | null>(null);
  const pinnedKeys = useMemo(
    () => [pending, playing].filter((id): id is string => id !== null),
    [pending, playing],
  );
  return { pinnedKeys, setPending, setPlaying };
}

export function GalleryPageEnd({
  scrollRef,
  query,
}: {
  scrollRef: RefObject<HTMLElement | null>;
  query: {
    hasNextPage: boolean;
    isFetching: boolean;
    isFetchingNextPage: boolean;
    isError: boolean;
    fetchNextPage: (options: { cancelRefetch: boolean }) => Promise<unknown>;
  };
}) {
  const { t } = useTranslation();
  const end = useRef<HTMLDivElement>(null);
  const { hasNextPage, isFetching, isFetchingNextPage, isError, fetchNextPage } = query;
  useEffect(() => {
    const root = scrollRef.current;
    if (!root || !end.current || !hasNextPage || isFetching || isError) return;
    let live = true;
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (!live || !entry?.isIntersecting) return;
        live = false;
        observer.disconnect();
        void fetchNextPage({ cancelRefetch: false });
      },
      { root, rootMargin: '0px 0px 420px' },
    );
    observer.observe(end.current);
    return () => {
      live = false;
      observer.disconnect();
    };
  }, [scrollRef, hasNextPage, isFetching, isError, fetchNextPage]);
  if (!hasNextPage || isError) return null;
  return (
    <div ref={end} className="flex h-8 items-center justify-center">
      {isFetchingNextPage && (
        <span role="status" className="text-xs text-muted-foreground">
          {t('common.loading')}
        </span>
      )}
    </div>
  );
}
