import { CleanupSwitch, RemoveHumSwitch } from '@/components/cleanup-switch';
import { revokeObjectUrl } from '@/lib/audio/object-url';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { DisabledReason } from '@/components/disabled-reason';
import { MediaInput } from './media-input';
import { WaveformPlayer } from '@/components/waveform-player';
import { ApiError, describeError } from '@/lib/api/client';
import { processAudioFile } from '@/lib/api/audio-tools';
import { saveLocalFile } from '@/lib/local-export';
import { createGenerationSession } from './generation-session';

function fileSession() {
  return createGenerationSession({
    file: null as File | null,
    format: 'wav',
    fourStems: false,
    removeHum: false,
    result: null as Blob | null,
  });
}

export const audioSessions = {
  cleanup: fileSession(),
  converter: fileSession(),
  separate: fileSession(),
};

function Preview({ audio, title }: { audio: Blob; title: string }) {
  const [url, setUrl] = useState('');
  useEffect(() => {
    const src = URL.createObjectURL(audio);
    setUrl(src);
    return () => revokeObjectUrl(src);
  }, [audio]);
  return url ? (
    <WaveformPlayer src={url} source="tools" continueAs={{ title }} height={44} />
  ) : null;
}

export function AudioFileTool({ tool }: { tool: keyof typeof audioSessions }) {
  const { t } = useTranslation();
  const session = audioSessions[tool];
  const [cleaned, setCleaned] = useState(true);
  const { file, format, fourStems, removeHum, result, error, request } = session.useSession();
  const [saving, setSaving] = useState(false);
  const four = tool === 'separate' && fourStems;
  const action = tool === 'converter' ? format : four ? 'separate4' : tool;
  const extension = tool === 'separate' ? 'zip' : tool === 'cleanup' ? 'wav' : format;
  const name =
    file?.name.replace(/\.[^.]+$/, '') + '-' + (four ? 'separate4' : tool) + '.' + extension;
  const run = async () => {
    if (!file || session.request) return;
    const controller = new AbortController();
    setCleaned(true);
    session.start(controller);
    session.patch({ result: null });
    try {
      const blob = await processAudioFile(action, file, controller.signal, removeHum);
      if (!controller.signal.aborted) session.patch({ result: blob });
    } catch (err) {
      if (controller.signal.aborted) return;
      const message =
        tool === 'separate' && err instanceof ApiError && err.status === 409
          ? err.detail === 'Demucs'
            ? 'Demucs · ' + t('repairAgent.notInstalled')
            : t('tools.separate_setup', { option: t('dub.flow_background_yes') })
          : err instanceof ApiError && ['FFmpeg', 'Demucs'].includes(err.detail)
            ? t('tts_errors.audio_io_failed') + ' (' + err.detail + ')'
            : describeError(err);
      session.patch({ error: message });
    } finally {
      session.finish(controller);
    }
  };

  const save = async () => {
    if (!result || saving) return;
    setSaving(true);
    try {
      await saveLocalFile(result, name);
    } catch (err) {
      session.patch({ error: describeError(err) });
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="mx-auto max-w-2xl studio-panel p-4 @min-[36rem]:p-6 space-y-5">
      <p className="text-sm text-muted-foreground">
        {t(four ? 'tools.separate_four_desc' : 'tools.' + tool + '_desc')}
      </p>
      <MediaInput
        label={t('clone.upload_audio')}
        file={file}
        disabled={!!request || saving}
        onFile={(next) => session.patch({ file: next, result: null, error: '' })}
      />
      {tool === 'cleanup' && (
        <RemoveHumSwitch
          checked={removeHum}
          disabled={!!request || saving}
          onChange={(value) => {
            if (value !== removeHum) session.patch({ removeHum: value, result: null, error: '' });
          }}
        />
      )}
      {tool === 'separate' && (
        <fieldset disabled={!!request || saving} className="flex gap-2">
          <legend className="mb-2 text-sm">{t('stories.format')}</legend>
          {[false, true].map((value) => (
            <Button
              key={String(value)}
              type="button"
              aria-pressed={four === value}
              variant={four === value ? 'secondary' : 'outline'}
              onClick={() => {
                if (four !== value) session.patch({ fourStems: value, result: null, error: '' });
              }}
            >
              {t('tools.stem_format', { tracks: value ? 4 : 2 })}
            </Button>
          ))}
        </fieldset>
      )}
      {tool === 'converter' && (
        <fieldset disabled={!!request || saving} className="flex gap-2">
          <legend className="mb-2 text-sm">{t('stories.format')}</legend>
          {['wav', 'mp3', 'flac'].map((value) => (
            <Button
              key={value}
              aria-pressed={format === value}
              variant={format === value ? 'secondary' : 'outline'}
              onClick={() => session.patch({ format: value, result: null, error: '' })}
            >
              {value.toUpperCase()}
            </Button>
          ))}
        </fieldset>
      )}
      <div className="flex items-center gap-3">
        <DisabledReason reason={!file ? t('clone.upload_audio') : null}>
          {(description) => (
            <Button
              disabled={!file || !!request || saving}
              onClick={run}
              aria-describedby={description}
            >
              {t(
                request
                  ? 'common.loading'
                  : tool === 'converter'
                    ? 'convert.convert'
                    : tool === 'cleanup'
                      ? 'clone.denoise'
                      : 'tools.split',
              )}
            </Button>
          )}
        </DisabledReason>
        {request && (
          <Button variant="ghost" onClick={() => request.abort()}>
            {t('common.cancel')}
          </Button>
        )}
      </div>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      {result && (
        <div className="studio-panel space-y-3 p-4">
          <p role="status" className="break-all text-sm">
            {name}
          </p>
          {tool === 'cleanup' && <CleanupSwitch cleaned={cleaned} onChange={setCleaned} />}
          {tool !== 'separate' && (
            <Preview
              audio={tool === 'cleanup' && !cleaned && file ? file : result}
              title={tool === 'cleanup' && cleaned ? name : (file?.name ?? name)}
            />
          )}
          <Button disabled={saving} onClick={save}>
            {t('clone.download')}
          </Button>
        </div>
      )}
    </div>
  );
}
