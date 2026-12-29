import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { useTranslation } from 'react-i18next';
import { CopyIcon, MicIcon, PauseIcon, PlayIcon, SquareIcon, XIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { AppLanguageSelect } from '@/components/app-language-select';
import { useBackendStatus } from '@/hooks/use-backend-status';
import { isBackendReachable } from '@shared/utils/backendStage';
import { dictationSeparator } from '@shared/utils/captureProtocol';
import { CompactOverlay } from './compact-overlay';
import { LiveDictation } from './live-dictation';
import { addTranscription } from '@shared/utils/transcriptionsStore';

/** Native recorder stays separate from page navigation and the script editor. */
export function CaptureWidget() {
  const { t } = useTranslation();
  const live = useMemo(() => new LiveDictation(), []);
  const state = useSyncExternalStore(live.subscribe, live.getSnapshot);
  const backend = useBackendStatus();
  const [delivery, setDelivery] = useState<'copied' | 'failed' | null>(null);
  const [compact, setCompact] = useState(false);
  const session = useRef<number | null>(null);
  const stopRequested = useRef(false);
  const output = useRef<Promise<unknown>>(Promise.resolve());
  const finishTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const api = window.voicestudio?.capture;
  // The capture subscription is a long-lived session, so it is driven by
  // whether the backend can serve at all and never by the stage LABEL.
  // Depending on `backend.stage` tore the session down whenever a health probe
  // moved the backend from `unresponsive` back to `ready`: the effect cleanup
  // cancels the active recording, so a dictation started during a busy window
  // was killed the moment the backend recovered, before transcription could
  // finish (#2430). `isBackendReachable` folds `ready` and `unresponsive` into
  // one value, so a busy <-> ready flip no longer re-runs the effect, while a
  // genuine loss of the backend still tears the session down.
  const backendReachable = isBackendReachable(backend.stage);

  useEffect(() => {
    if (!api || !backendReachable || !backend.baseUrl) return;
    const unsubscribe = api.onEvent((event) => {
      if (event.action === 'cancel') {
        if (session.current !== event.session) return;
        session.current = null;
        live.cancel();
        return;
      }
      if (event.action === 'stop') {
        if (session.current !== event.session) return;
        stopRequested.current = true;
        void live.stop().catch(() => setDelivery('failed'));
        return;
      }
      if (session.current !== null) return;
      session.current = event.session;
      stopRequested.current = false;
      setCompact(event.compact === true);
      setDelivery(null);
      output.current = Promise.resolve();
      let sequence = 0;
      let typed = '';
      void api
        .accept(event.session)
        .then(() => {
          if (session.current !== event.session) return;
          return live.start(
            (entry) => {
              addTranscription(entry);
              const text = entry.refined_text || entry.text || '';
              const index = sequence++;
              // Same separator as the summary join: none between CJK pieces.
              const piece = dictationSeparator(typed, text) + text;
              typed += piece;
              output.current = output.current
                .then(async () => {
                  if (session.current !== event.session) return;
                  const outcome = await api.deliver(event.session, index, piece);
                  if (session.current === event.session && outcome === 'copied')
                    setDelivery('copied');
                })
                .catch(() => {
                  if (session.current === event.session) setDelivery('failed');
                  throw new Error('Output failed');
                });
              // A later result or finish observes the error; suppress unhandled rejection now.
              void output.current.catch(() => {});
            },
            undefined,
            // Saved, not typed: these words were never finished.
            (text) => addTranscription({ text }),
          );
        })
        .then(() => {
          if (stopRequested.current && session.current === event.session)
            void live.stop().catch(() => setDelivery('failed'));
        })
        .catch(() => {
          if (session.current === event.session) setDelivery('failed');
        });
    });
    void api.ready().catch(() => setDelivery('failed'));
    return () => {
      unsubscribe();
      live.disconnected();
      // Words that could not be saved stay open to copy until the user closes them.
      if (live.getSnapshot().issue === 'storage') return;
      const id = session.current;
      session.current = null;
      live.cancel();
      if (id !== null) void api.cancel(id).catch(() => {});
      if (finishTimer.current) clearTimeout(finishTimer.current);
    };
  }, [api, backendReachable, backend.baseUrl, live]);

  useEffect(() => {
    const id = session.current;
    const phase = delivery === 'failed' ? 'error' : state.stage;
    if (id !== null && phase !== 'idle') void api?.phase(id, phase).catch(() => {});
  }, [api, state.stage, delivery]);

  useEffect(() => {
    const id = session.current;
    if (!api || id === null || state.stage !== 'done' || !state.text) return;
    let active = true;
    void output.current
      .then(() => {
        if (!active || session.current !== id) return;
        // Leave clipboard-only completion visible instead of claiming insertion.
        finishTimer.current = setTimeout(
          () => {
            if (session.current !== id) return;
            void api
              .finish(id)
              .then(() => {
                if (session.current === id) {
                  session.current = null;
                  live.cancel();
                }
              })
              .catch(() => {
                if (session.current === id) setDelivery('failed');
              });
          },
          delivery === 'copied' ? 4000 : 700,
        );
      })
      .catch(() => {
        if (active && session.current === id) setDelivery('failed');
      });
    return () => {
      active = false;
      if (finishTimer.current) clearTimeout(finishTimer.current);
    };
  }, [api, state.stage, state.text, delivery, live]);

  const cancel = () => {
    const id = session.current;
    session.current = null;
    live.cancel();
    void api?.cancel(id).catch(() => {});
  };
  // Compact hides the transcript, so anything the user must read (a failure or
  // clipboard-only delivery) restores the full recorder at its normal size.
  // An empty final (no speech) never finishes the session, so it needs the full view too.
  const showCompact =
    compact &&
    delivery === null &&
    state.stage !== 'error' &&
    !(state.stage === 'done' && !state.text);
  useEffect(() => {
    if (compact && !showCompact) void api?.expand().catch(() => {});
  }, [api, compact, showCompact]);
  const label =
    delivery === 'failed'
      ? t('common.error')
      : delivery === 'copied'
        ? t('transcriptions.copied')
        : state.issue === 'model' || state.issue === 'off'
          ? t(state.issue === 'off' ? 'asr_missing.off' : 'transcriptions.missing_model')
          : state.stage === 'error'
            ? t('transcriptions.capture_failed')
            : state.modelStage === 'loading'
              ? t('capture.model_loading')
              : state.stage === 'transcribing'
                ? t('capture.transcribing_label')
                : state.stage === 'done'
                  ? t(state.text ? 'engineSidebar.dictation' : 'capture.no_speech')
                  : state.stage === 'starting' || state.stage === 'idle'
                    ? t('common.loading')
                    : state.paused
                      ? t('common.paused')
                      : t('capture.listening_label');
  if (showCompact) {
    return (
      <main
        className="h-screen overflow-hidden rounded-xl border border-border bg-background"
        onKeyDown={(event) => {
          if (event.key === 'Escape') cancel();
        }}
      >
        <CompactOverlay
          onLevel={live.onLevel}
          startedAt={state.startedAt}
          live={state.stage === 'recording' && !state.paused}
        />
      </main>
    );
  }
  return (
    <main
      className="flex h-screen flex-col gap-3 rounded-2xl border border-border/70 bg-background p-4 text-foreground"
      onKeyDown={(event) => {
        if (event.key === 'Escape' && !event.defaultPrevented) cancel();
      }}
    >
      <div className="app-drag flex items-center gap-2">
        <MicIcon className="size-4 shrink-0 text-primary" />
        <span role="status" className="min-w-0 flex-1 text-sm font-medium">
          {label}
        </span>
        <AppLanguageSelect compact />
        <Button
          className="app-no-drag"
          variant="ghost"
          size="icon-sm"
          aria-label={t('common.cancel')}
          onClick={cancel}
        >
          <XIcon />
        </Button>
      </div>
      <p
        dir="auto"
        className="studio-scrollbar min-h-0 flex-1 select-text overflow-auto text-base leading-7 whitespace-pre-wrap [overflow-wrap:anywhere]"
      >
        {state.text}
      </p>
      <div className="flex items-center justify-end gap-2 border-t border-border/40 pt-2">
        {state.text && (
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label={t('transcriptions.copy')}
            onClick={() =>
              void navigator.clipboard
                .writeText(state.text)
                .then(() => setDelivery('copied'))
                .catch(() => setDelivery('failed'))
            }
          >
            <CopyIcon />
          </Button>
        )}
        {state.stage === 'recording' && (
          <>
            <Button
              size="icon-sm"
              variant="ghost"
              aria-label={t(state.paused ? 'common.resume' : 'common.pause')}
              onClick={() => live.pause()}
            >
              {state.paused ? <PlayIcon /> : <PauseIcon />}
            </Button>
            <Button size="sm" onClick={() => void live.stop().catch(() => setDelivery('failed'))}>
              <SquareIcon />
              {t('common.stop')}
            </Button>
          </>
        )}
      </div>
    </main>
  );
}
