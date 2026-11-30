import type { ReactNode } from 'react';
import type { LucideIcon } from 'lucide-react';

export function LibraryEmptyState({
  icon: Icon,
  title,
  children,
}: {
  icon: LucideIcon;
  title: string;
  children: ReactNode;
}) {
  return (
    <div className="flex min-h-52 flex-col items-center justify-center gap-3 px-4 py-8 text-center">
      <span className="grid size-11 place-items-center rounded-xl bg-muted/55 text-muted-foreground">
        <Icon className="size-5" aria-hidden="true" />
      </span>
      <h2 className="max-w-full text-balance break-words text-base font-medium">{title}</h2>
      <div className="flex flex-wrap justify-center gap-2">{children}</div>
    </div>
  );
}
