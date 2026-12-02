import { targetOptions } from './dub-workspace-helpers';
import { Menu } from '@base-ui/react/menu';
import {
  CheckCheckIcon,
  ChevronDownIcon,
  PlusIcon,
  RotateCcwIcon,
  Trash2Icon,
  XIcon,
} from 'lucide-react';
import { Button, buttonVariants } from '@/components/ui/button';
import { EngineLanguagePicker } from '@/features/clone/engine-language-picker';
import { translationTargetCode } from '@/lib/translation-targets';
import {
  deleteDubSegments,
  editDubSegments,
  nextDubSpeakerId,
  setDubSegmentsSpeaker,
} from './dub-session';
import { useTranslation } from 'react-i18next';
import type { DubTranscriptProps } from './dub-transcript-props';

export function DubBulkEditBar({
  busy,
  profiles,
  selectedSegmentIds,
  session,
  setSelectedSegmentIds,
  speakers,
}: Pick<
  DubTranscriptProps,
  'busy' | 'profiles' | 'selectedSegmentIds' | 'session' | 'setSelectedSegmentIds' | 'speakers'
>) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-wrap items-center gap-2 rounded-xl border border-primary/20 bg-primary/5 p-2.5">
      <span className="mr-auto flex items-center gap-2 px-1 text-sm font-medium text-primary">
        <CheckCheckIcon className="size-4" />
        {t('dub.selected_count', {
          count: selectedSegmentIds.size,
        })}
      </span>
      <Menu.Root>
        <Menu.Trigger
          disabled={busy || Boolean(session.recovery)}
          className={buttonVariants({
            variant: 'outline',
            size: 'sm',
          })}
        >
          {t('dub.set_voice')}
          <ChevronDownIcon />
        </Menu.Trigger>
        <Menu.Portal>
          <Menu.Positioner sideOffset={6} align="end" className="z-50">
            <Menu.Popup className="max-h-72 min-w-52 overflow-y-auto rounded-lg border border-border bg-popover p-1 text-popover-foreground shadow-lg outline-none">
              <Menu.Item
                onClick={() =>
                  editDubSegments(selectedSegmentIds, {
                    profile_id: undefined,
                  })
                }
                className="flex cursor-default items-center gap-2 rounded-md px-3 py-2 text-sm outline-none data-highlighted:bg-accent"
              >
                <RotateCcwIcon className="size-4" />
                {t('dub.clear_voice')}
              </Menu.Item>
              {profiles.isError && !profiles.data && (
                <div
                  role="alert"
                  className="flex items-center justify-between gap-2 px-3 py-2 text-xs text-destructive"
                >
                  <span>{t('pronunciation.voices_error')}</span>
                  <Menu.Item
                    closeOnClick={false}
                    onClick={() => void profiles.refetch()}
                    className="flex cursor-default items-center gap-1 rounded-md px-2 py-1 text-foreground outline-none data-highlighted:bg-accent"
                  >
                    <RotateCcwIcon className="size-3" />
                    {t('backend.retry')}
                  </Menu.Item>
                </div>
              )}
              {profiles.data?.map((profile) => (
                <Menu.Item
                  key={profile.id}
                  onClick={() =>
                    editDubSegments(selectedSegmentIds, {
                      profile_id: profile.id,
                    })
                  }
                  className="cursor-default rounded-md px-3 py-2 text-sm outline-none data-highlighted:bg-accent"
                >
                  {profile.name}
                </Menu.Item>
              ))}
            </Menu.Popup>
          </Menu.Positioner>
        </Menu.Portal>
      </Menu.Root>
      <Menu.Root>
        <Menu.Trigger
          disabled={busy || Boolean(session.recovery)}
          className={buttonVariants({
            variant: 'outline',
            size: 'sm',
          })}
        >
          {t('dub.set_speaker')}
          <ChevronDownIcon />
        </Menu.Trigger>
        <Menu.Portal>
          <Menu.Positioner sideOffset={6} align="end" className="z-50">
            <Menu.Popup className="max-h-72 min-w-52 overflow-y-auto rounded-lg border border-border bg-popover p-1 text-popover-foreground shadow-lg outline-none">
              {speakers.map((speaker) => (
                <Menu.Item
                  key={speaker}
                  onClick={() => setDubSegmentsSpeaker(selectedSegmentIds, speaker)}
                  className="cursor-default rounded-md px-3 py-2 text-sm outline-none data-highlighted:bg-accent"
                >
                  {speaker}
                </Menu.Item>
              ))}
              <Menu.Item
                onClick={() =>
                  setDubSegmentsSpeaker(selectedSegmentIds, nextDubSpeakerId(session.segments))
                }
                className="flex cursor-default items-center gap-2 rounded-md px-3 py-2 text-sm outline-none data-highlighted:bg-accent"
              >
                <PlusIcon className="size-4" />
                {t('dub.new_speaker')}
              </Menu.Item>
            </Menu.Popup>
          </Menu.Positioner>
        </Menu.Portal>
      </Menu.Root>
      <EngineLanguagePicker
        operation="dub"
        value={t('dub.set_lang')}
        options={targetOptions}
        disabled={busy || Boolean(session.recovery)}
        onValueChange={(language) => {
          const langCode = translationTargetCode(language);
          if (langCode)
            editDubSegments(selectedSegmentIds, {
              target_lang: langCode,
            });
        }}
      />
      <Button
        size="sm"
        variant="ghost"
        disabled={busy || Boolean(session.recovery)}
        onClick={() =>
          editDubSegments(selectedSegmentIds, {
            target_lang: undefined,
          })
        }
      >
        <RotateCcwIcon />
        {t('dub.default_lang')}
      </Button>
      <Button
        size="sm"
        variant="ghost"
        disabled={busy || Boolean(session.recovery)}
        onClick={() => {
          deleteDubSegments(selectedSegmentIds);
          setSelectedSegmentIds(new Set());
        }}
      >
        <Trash2Icon />
        {t('dub.delete_selected')}
      </Button>
      <Button size="sm" variant="ghost" onClick={() => setSelectedSegmentIds(new Set())}>
        <XIcon />
        {t('dub.clear_selection')}
      </Button>
    </div>
  );
}
