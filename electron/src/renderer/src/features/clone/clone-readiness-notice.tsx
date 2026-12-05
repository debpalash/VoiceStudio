import { Link } from '@tanstack/react-router';
import { useTranslation } from 'react-i18next';
import { Button, buttonVariants } from '@/components/ui/button';
import { useEngines } from '@/hooks/use-engines';
import { SetUpLink } from '@/components/engine-notice';
import type { CloneBlocker } from '@/lib/clone-readiness';
import { openTake } from '@/lib/store/takes';
import { setWorkspace } from '@/lib/store/workspace';

/**
 * Why Generate is unavailable on the Clone page, with the next step. A model
 * that cannot clone but designs voices from a description (e.g. Qwen3-TTS
 * VoiceDesign) points to Voice Design instead of a dead end.
 */
export function CloneReadinessNotice({
  id,
  blocker,
  demo,
  emptyEditor = false,
}: {
  id: string;
  blocker: NonNullable<CloneBlocker>;
  demo: boolean;
  /** Nothing typed at all, so the editor placeholder is showing. */
  emptyEditor?: boolean;
}) {
  const { t } = useTranslation();
  const { activeTts } = useEngines();
  const designInstead = activeTts?.supports_voice_design !== false;
  // The empty editor's placeholder already asks for text. A visible line here reads as a
  // second text box above Synthesize (#4608), so keep it for screen readers.
  // Spaces or line breaks hide that placeholder, so then the reason stays visible.
  if (blocker === 'text' && emptyEditor)
    return (
      <span id={id} role="status" className="sr-only">
        {t('tts_errors.enter_text')}
      </span>
    );
  return (
    <div
      id={id}
      className="mb-3 flex flex-wrap items-center justify-between gap-2 px-1 text-sm text-muted-foreground"
    >
      <span role="status">
        {t(
          blocker === 'cloning'
            ? designInstead
              ? 'clone.cannotCloneUseDesign'
              : 'convert.cloning_required'
            : blocker === 'engine'
              ? demo
                ? 'demo.prerendered_chip'
                : 'engines.none_ready_title'
              : blocker === 'reference'
                ? 'tts_errors.upload_or_select'
                : blocker === 'text'
                  ? 'tts_errors.enter_text'
                  : 'preferences.loading',
        )}
      </span>
      {blocker === 'reference' && (
        <div className="flex gap-1">
          <Button
            variant="ghost"
            size="xs"
            onClick={() => {
              openTake(null);
              setWorkspace({ panel: 'voice' });
            }}
          >
            {t('clone.reference_audio')}
          </Button>
          <Button
            variant="ghost"
            size="xs"
            onClick={() => setWorkspace({ libraryOpen: true, libraryTab: 'voices' })}
          >
            {t('clone.saved_profiles')}
          </Button>
        </div>
      )}
      {/* One next step: Voice Design when this model designs voices, otherwise set up a cloning model. */}
      {blocker === 'cloning' &&
        !demo &&
        (designInstead ? (
          <Link to="/design" className={buttonVariants({ variant: 'outline', size: 'sm' })}>
            {t('nav.design')}
          </Link>
        ) : (
          <SetUpLink family="tts" />
        ))}
    </div>
  );
}
