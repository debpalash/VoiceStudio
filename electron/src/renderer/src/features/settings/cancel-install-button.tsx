import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { XIcon } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { apiJson, describeError } from '@/lib/api/client';

/** Stops a running engine install; *path* is the install's API address. */
export function CancelInstallButton({
  path,
  cancelling,
  onRequested,
}: {
  path: string;
  cancelling?: boolean;
  onRequested: () => Promise<unknown>;
}) {
  const { t } = useTranslation();
  // Stays set once accepted: the button goes away when the install has stopped.
  const [requested, setRequested] = useState(false);
  const stopping = requested || Boolean(cancelling);
  const cancel = async () => {
    setRequested(true);
    try {
      const answer = await apiJson<{ status: string }>(`${path}/cancel`, { method: 'POST' });
      if (answer.status === 'not_running') setRequested(false);
      await onRequested();
    } catch (error) {
      setRequested(false);
      toast.error(describeError(error));
    }
  };
  return (
    <Button size="sm" variant="ghost" disabled={stopping} onClick={cancel}>
      <XIcon />
      {t(stopping ? 'modelInstall.cancelling' : 'common.cancel')}
    </Button>
  );
}
