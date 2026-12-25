import { AudioUploadDestination } from '@/components/audio-upload-destination';
import { MicIcon, SquareIcon } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { Switch } from '@/components/ui/switch';
import { describeError } from '@/lib/api/client';
import { monitorVoice, supportsOutputRouting } from './mic-preview';
// @ts-expect-error Shared JSX component has no declaration file.
import SearchableSelect from '@shared/components/SearchableSelect';
import { describeMicError, pickableInputs } from '@/lib/audio/recorder';

export function MicPreviewButton({
  profile,
  onActive,
}: {
  profile: string;
  onActive: (value: boolean) => void;
}) {
  const { t } = useTranslation();
  const [error, setError] = useState('');
  const [active, setActive] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([]);
  const [input, setInput] = useState('');
  const [output, setOutput] = useState('');
  const [keepWhenHidden, setKeepWhenHidden] = useState(false);
  const supportsRouting = supportsOutputRouting();
  const mediaDevices = navigator.mediaDevices;
  useEffect(() => {
    if (!mediaDevices?.enumerateDevices) return;
    let mounted = true;
    const refresh = () => {
      void mediaDevices.enumerateDevices().then(
        (items) => {
          if (mounted) setDevices(items);
        },
        () => {},
      );
    };
    refresh();
    mediaDevices.addEventListener('devicechange', refresh);
    return () => {
      mounted = false;
      mediaDevices.removeEventListener('devicechange', refresh);
    };
  }, [mediaDevices]);
  const refreshController = useRef<AbortController | null>(null);
  useEffect(() => {
    const stop = () => refreshController.current?.abort();
    const hide = () => {
      if (document.hidden) stop();
    };
    document.addEventListener('visibilitychange', hide);
    window.addEventListener('pagehide', stop);
    return () => {
      document.removeEventListener('visibilitychange', hide);
      window.removeEventListener('pagehide', stop);
      const pending = refreshController.current;
      refreshController.current = null;
      pending?.abort();
    };
  }, []);
  const refresh = async () => {
    if (refreshController.current) return;
    const controller = new AbortController();
    refreshController.current = controller;
    let stream: MediaStream | undefined;
    const finish = () => {
      stream?.getTracks().forEach((track) => track.stop());
      stream = undefined;
      if (refreshController.current === controller) {
        refreshController.current = null;
        setRefreshing(false);
      }
    };
    controller.signal.addEventListener('abort', finish, { once: true });
    setRefreshing(true);
    setError('');
    try {
      // Chromium exposes device labels and non-default outputs after microphone access.
      stream = await mediaDevices.getUserMedia({ audio: true });
      if (controller.signal.aborted) return;
      const items = await mediaDevices.enumerateDevices();
      if (!controller.signal.aborted) setDevices(items);
    } catch (error) {
      if (!controller.signal.aborted) {
        const reason = describeMicError(error);
        setError(t(reason.key, reason.params));
      }
    } finally {
      controller.signal.removeEventListener('abort', finish);
      finish();
    }
  };
  const current = useRef<AbortController | null>(null);
  useEffect(() => {
    const stop = () => current.current?.abort();
    const hide = () => {
      if (document.hidden && (!output || !keepWhenHidden)) stop();
    };
    document.addEventListener('visibilitychange', hide);
    window.addEventListener('pagehide', stop);
    return () => {
      document.removeEventListener('visibilitychange', hide);
      window.removeEventListener('pagehide', stop);
      stop();
    };
  }, [profile, output, keepWhenHidden]);
  const toggle = async () => {
    if (current.current) {
      current.current.abort();
      return;
    }
    const controller = new AbortController();
    current.current = controller;
    setError('');
    setActive(true);
    onActive(true);
    const finish = () => {
      if (current.current !== controller) return;
      current.current = null;
      setActive(false);
      onActive(false);
    };
    controller.signal.addEventListener('abort', finish, { once: true });
    try {
      await monitorVoice(profile, controller.signal, { inputId: input, outputId: output });
    } catch (err) {
      if (!controller.signal.aborted) setError(describeError(err));
    } finally {
      finish();
    }
  };
  const deviceOptions = (kind: MediaDeviceKind, selected: string) => {
    const available = pickableInputs(
      devices.filter((d) => d.kind === kind),
      selected,
    );
    const options = [
      { value: '', label: t('recording.default_input') },
      ...available.map((d, index) => ({
        value: d.deviceId,
        label:
          d.label ||
          `${t(kind === 'audioinput' ? 'recording.input_device' : 'convert.output_device')} ${index + 1}`,
      })),
    ];
    return options;
  };
  const inputs = deviceOptions('audioinput', input);
  const outputs = deviceOptions('audiooutput', output);
  const missingDevice =
    !inputs.some((d) => d.value === input) || !outputs.some((d) => d.value === output);
  return (
    <div className="space-y-2 pt-2">
      <div className="grid gap-2 @min-[36rem]:grid-cols-2">
        <div className="space-y-1">
          <p className="text-xs text-muted-foreground">{t('recording.input_device')}</p>
          <SearchableSelect
            ariaLabel={t('recording.input_device')}
            value={input}
            onChange={setInput}
            options={inputs}
            disabled={active || refreshing}
            menuPortal
          />
        </div>
        {supportsRouting && (
          <div className="space-y-1">
            <p className="text-xs text-muted-foreground">{t('convert.output_device')}</p>
            <SearchableSelect
              ariaLabel={t('convert.output_device')}
              value={output}
              onChange={(value: string) => {
                setOutput(value);
                setKeepWhenHidden(false);
              }}
              options={outputs}
              disabled={active || refreshing}
              menuPortal
            />
          </div>
        )}
      </div>
      {supportsRouting && (
        <p className="text-xs text-muted-foreground">{t('convert.virtual_mic_hint')}</p>
      )}
      {supportsRouting && output && (
        <label className="flex items-center gap-2 text-sm">
          <Switch
            checked={keepWhenHidden}
            onCheckedChange={setKeepWhenHidden}
            disabled={active || refreshing}
          />
          {t('convert.keep_mic_when_hidden')}
        </label>
      )}
      {missingDevice && (
        <p role="alert" className="text-xs text-destructive">
          {t('convert.output_routing_unavailable')}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button
          variant="ghost"
          type="button"
          disabled={active || refreshing || !mediaDevices}
          onClick={() => void refresh()}
        >
          {t('common.refresh')}
        </Button>
        <Button
          variant={active ? 'destructive' : 'secondary'}
          type="button"
          disabled={!active && (refreshing || missingDevice)}
          onClick={toggle}
        >
          {active ? <SquareIcon /> : <MicIcon />}
          {t(active ? 'clone.stop_recording' : 'segment.preview_title')}
        </Button>
        <span className="text-xs text-muted-foreground">{t('convert.mic_preview_hint')}</span>
        <AudioUploadDestination />
      </div>
      {error && (
        <span className="text-sm text-destructive" role="alert">
          {error}
        </span>
      )}
    </div>
  );
}
