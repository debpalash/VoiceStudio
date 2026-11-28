import type { HTMLAttributes, ReactNode } from 'react';
import { cn } from '@/lib/utils';

type SynthesisDockProps = HTMLAttributes<HTMLDivElement> & {
  output: ReactNode;
};

export function SynthesisDock({ output, children, className, ...props }: SynthesisDockProps) {
  return (
    <div
      data-slot="synthesis-dock"
      className={cn(
        'composer-surface relative z-10 mx-auto mt-auto mb-3 w-[calc(100%-1.5rem)] max-w-4xl shrink-0',
        className,
      )}
      {...props}
    >
      {output}
      {children}
    </div>
  );
}
