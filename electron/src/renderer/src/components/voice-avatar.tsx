import { ProfileAvatar } from './profile-avatar';

const tones = [
  'bg-teal-500/15 text-teal-800 dark:text-teal-200',
  'bg-violet-500/15 text-violet-800 dark:text-violet-200',
  'bg-orange-500/15 text-orange-800 dark:text-orange-200',
  'bg-sky-500/15 text-sky-800 dark:text-sky-200',
  'bg-rose-500/15 text-rose-800 dark:text-rose-200',
  'bg-indigo-500/15 text-indigo-800 dark:text-indigo-200',
];

// Use the stable ID so same-name voices can be distinguished across searches.
export function VoiceAvatar({
  id,
  name,
  imageUrl,
}: {
  id: string;
  name: string;
  imageUrl?: string | null;
}) {
  let hash = 0;
  for (const char of id) hash = (Math.imul(hash, 31) + char.charCodeAt(0)) >>> 0;
  return (
    <ProfileAvatar
      name={name}
      imageUrl={imageUrl}
      className={`pointer-events-none size-10 rounded-xl ring-0 ${tones[hash % tones.length]}`}
    />
  );
}
