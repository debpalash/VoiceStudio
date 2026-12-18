import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { UploadIcon } from 'lucide-react';
import { WaveformPlayer } from '@/components/waveform-player';
import { ApiError, apiFetch, describeError } from '@/lib/api/client';
import { saveLocalFile } from '@/lib/local-export';
import { createGenerationSession } from './generation-session';

function fileSession() {
  return createGenerationSession({
    file: null as File | null,
    format: 'wav',
    result: null as Blob | null,
  });
}

export const audioSessions = {
  cleanup: fileSession(),
  converter: fileSession(),
  separate: fileSession(),
};

function Preview({ audio }: { audio: Blob }) {
  const [url, setUrl] = useState('');
  useEffect(() => {
    const src = URL.createObjectURL(audio);
    setUrl(src);
    return () => URL.revokeObjectURL(src);
  }, [audio]);
  return url ? <WaveformPlayer src={url} source="tools" height={44} /> : null;
}

export function AudioFileTool({ tool }: { tool: keyof typeof audioSessions }) {
  const { t } = useTranslation();
  const session = audioSessions[tool];
  const { file, format, result, error, request } = session.useSession();
  const [saving, setSaving] = useState(false);
  const action = tool === 'converter' ? format : tool;
  const extension = tool === 'separate' ? 'zip' : tool === 'cleanup' ? 'wav' : format;
  const name = file?.name.replace(/\.[^.]+$/, '') + '-' + tool + '.' + extension;
  const run = async () => {
    if (!file || session.request) return;
    const controller = new AbortController();
    session.start(controller);
    session.patch({ result: null });
    try {
      const body = new FormData();
      body.append('audio', file);
      const response = await apiFetch('/tools/audio/' + action, {
        method: 'POST',
        body,
        signal: controller.signal,
      });
      const blob = await response.blob();
      if (!controller.signal.aborted) session.patch({ result: blob });
    } catch (err) {
      if (controller.signal.aborted) return;
      const message = tool === 'separate' && err instanceof ApiError && err.status === 409
        ? t('tools.separate_setup', { option: t('dub.flow_background_yes') })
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
    <div className="mx-auto max-w-2xl space-y-5">
      <div>
        <h2 className="text-lg font-semibold">{t('tools.' + tool)}</h2>
        <p className="mt-1 text-sm text-muted-foreground">{t('tools.' + tool + '_desc')}</p>
      </div>
      <label className="flex cursor-pointer flex-col items-center gap-2 rounded-xl border border-dashed bg-card p-8 text-sm hover:border-primary focus-within:ring-2 focus-within:ring-ring">
        <UploadIcon aria-hidden="true" className="size-5 text-primary" />
        <span>{t('clone.upload_audio')}</span>
        <input
          className="sr-only"
          type="file"
          accept="audio/*"
          disabled={!!request || saving}
          onChange={(event) => {
            const next = event.target.files?.[0];
            if (next) session.patch({ file: next, result: null, error: '' });
            event.target.value = '';
          }} />
        {file && <span aria-hidden="true" className="break-all text-muted-foreground">{file.name}</span>}
      </label>
      {tool === 'converter' && (
        <fieldset disabled={!!request || saving} className="flex gap-2">
          <legend className="mb-2 text-sm">{t('stories.format')}</legend>
          {['wav', 'mp3', 'flac'].map((value) => (
            <Button key={value} aria-pressed={format === value}
              variant={format === value ? 'secondary' : 'outline'}
              onClick={() => session.patch({ format: value, result: null, error: '' })}>
              {value.toUpperCase()}
            </Button>
          ))}
        </fieldset>
      )}
      <div className="flex items-center gap-3">
        <Button disabled={!file || !!request || saving} onClick={run}>
          {t(request ? 'common.loading' : tool === 'converter' ? 'convert.convert' :
            tool === 'cleanup' ? 'clone.denoise' : 'tools.split')}
        </Button>
        {request && (
          <Button variant="ghost" onClick={() => request.abort()}>{t('common.cancel')}</Button>
        )}
      </div>
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      {result && (
        <div className="studio-panel space-y-3 p-4">
          <p role="status" className="break-all text-sm">{name}</p>
          {tool !== 'separate' && <Preview audio={result} />}
          <Button disabled={saving} onClick={save}>{t('clone.download')}</Button>
        </div>
      )}
    </div>
  );
}
