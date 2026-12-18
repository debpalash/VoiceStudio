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
    <div className="flex min-h-52 flex-col items-center justify-center gap-4 rounded-2xl border border-dashed border-border/70 bg-card/30 px-4 py-8 text-center">
      <span className="grid size-12 place-items-center rounded-2xl bg-primary/10 text-primary">
        <Icon className="size-5" aria-hidden="true" />
      </span>
      <h2 className="max-w-sm text-base font-medium text-balance [overflow-wrap:anywhere]">{title}</h2>
      <div className="flex max-w-full flex-wrap justify-center gap-2 empty:hidden">{children}</div>
    </div>
  );
}
