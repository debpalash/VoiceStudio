import { getBridge } from '@/components/bridge';
import { saveNativeData } from '@/lib/native-save';
import { revokeObjectUrl } from '@/lib/audio/object-url';

export async function saveLocalFile(blob: Blob, suggestedName: string) {
  if (getBridge()) {
    const saved = await saveNativeData({
      data: new Uint8Array(await blob.arrayBuffer()),
      suggestedName,
    });
    if (saved) return saved;
  }
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = suggestedName;
  link.click();
  setTimeout(() => revokeObjectUrl(url), 10_000);
  return { canceled: false };
}
