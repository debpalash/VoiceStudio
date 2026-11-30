import { type LibraryRow } from './project-actions';
import { TrashIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from '@/components/ui/dialog';
import type { Dispatch } from 'react';
import type { SetStateAction } from 'react';
import type { RefObject } from 'react';
import type { TFunction } from 'i18next';

interface ProjectsDeleteDialogProps {
  deleting: LibraryRow[] | null;
  busy: boolean;
  setDeleting: Dispatch<SetStateAction<LibraryRow[] | null>>;
  cancelDelete: RefObject<HTMLButtonElement | null>;
  t: TFunction<'translation', undefined>;
  deleteError: string | null;
  locked: boolean;
  deleteRows: () => Promise<void>;
}

export function ProjectsDeleteDialog({
  deleting,
  busy,
  setDeleting,
  cancelDelete,
  t,
  deleteError,
  locked,
  deleteRows,
}: ProjectsDeleteDialogProps) {
  return (
    <Dialog
      open={!!deleting}
      onOpenChange={(open) => {
        if (!open && !busy) setDeleting(null);
      }}
    >
      <DialogContent
        showCloseButton={false}
        initialFocus={cancelDelete}
        className="sm:max-w-lg"
        style={{ background: 'var(--popover)' }}
      >
        <DialogHeader>
          <DialogTitle>
            {t('projects.delete_selected', { count: deleting?.length ?? 0 })}
          </DialogTitle>
          <DialogDescription>{t('projects.delete_warning')}</DialogDescription>
        </DialogHeader>
        <ul className="max-h-48 space-y-1 overflow-y-auto text-sm">
          {deleting?.map((row) => (
            <li key={row.key} className="break-words">
              {row.name}
            </li>
          ))}
        </ul>
        {deleteError && (
          <p
            role="alert"
            className="max-h-32 overflow-y-auto whitespace-pre-wrap text-sm text-destructive"
          >
            {deleteError}
          </p>
        )}
        <DialogFooter>
          <Button
            ref={cancelDelete}
            variant="ghost"
            disabled={busy}
            onClick={() => setDeleting(null)}
          >
            {t('common.cancel')}
          </Button>
          <Button variant="destructive" disabled={locked} onClick={() => void deleteRows()}>
            <TrashIcon />
            {busy ? t('common.loading') : t(deleteError ? 'common.retry' : 'common.delete')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
