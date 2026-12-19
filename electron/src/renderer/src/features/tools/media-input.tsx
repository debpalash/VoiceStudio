import { UploadIcon, FileCheckIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { useState } from 'react';

const AUDIO = 'audio/*,.wav,.mp3,.m4a,.flac,.ogg,.opus,.aac,.aiff,.webm';
const VIDEO = ',video/*,.mp4,.mov,.m4v,.mkv,.avi,.mpeg,.webm';

export function MediaInput({
  file,
  onFile,
  label,
  hint = label,
  disabled,
  video = false,
}: {
  file: File | null;
  onFile: (file: File) => void;
  label: string;
  hint?: string;
  disabled: boolean;
  video?: boolean | 'conversion';
}) {
  const { t } = useTranslation();
  const [invalid, setInvalid] = useState(false);
  const accept = AUDIO + (video === 'conversion' ? ',.mp4,.mov,.m4v,.mkv' : video ? VIDEO : '');
  function choose(next?: File) {
    if (!next || disabled) return;
    const supported =
      next.size > 0 &&
      accept
        .split(',')
        .some((type) =>
          type.startsWith('.')
            ? next.name.toLowerCase().endsWith(type)
            : next.type.startsWith(type.slice(0, -1)),
        );
    setInvalid(!supported);
    if (supported) onFile(next);
  }

  return (
    <div className="space-y-2">
      <label
        className="flex cursor-pointer flex-col items-center gap-2 rounded-xl border border-dashed border-primary/35 bg-primary/5 px-4 py-6 hover:bg-primary/10 text-center text-sm hover:border-primary focus-within:ring-2 focus-within:ring-ring has-disabled:cursor-default has-disabled:opacity-60"
        onDragOver={(event) => event.preventDefault()}
        onDrop={(event) => {
          event.preventDefault();
          choose(event.dataTransfer.files[0]);
        }}
      >
        <span
          className="grid size-10 place-items-center rounded-xl bg-primary/10 text-primary"
          aria-hidden="true"
        >
          {file ? <FileCheckIcon className="size-5" /> : <UploadIcon className="size-5" />}
        </span>
        <span>{hint}</span>
        <input
          type="file"
          className="sr-only"
          aria-label={label}
          accept={accept}
          disabled={disabled}
          onChange={(event) => {
            choose(event.target.files?.[0]);
            event.target.value = '';
          }}
        />
        <span
          role="status"
          className="max-w-full truncate font-medium text-primary empty:hidden"
          title={file?.name}
        >
          {file?.name}
        </span>
      </label>
      {invalid && (
        <p role="alert" className="text-sm text-destructive">
          {t(video ? 'dub.input_issue_unsupported' : 'clone.unsupported_audio')}
        </p>
      )}
    </div>
  );
}
