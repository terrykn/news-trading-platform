import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const badgeVariants = cva(
  "inline-flex items-center rounded-tag border px-2 py-0.5 font-mono text-xs font-normal leading-4 transition-colors duration-150 ease-desk",
  {
    variants: {
      variant: {
        default: "border-white/[0.08] bg-surface-raised text-ink-secondary",
        approved: "border-signal-positive/25 bg-signal-positive/10 text-signal-positive",
        rejected: "border-signal-negative/25 bg-signal-negative/10 text-signal-negative",
        neutral: "border-white/[0.08] bg-surface-raised text-ink-secondary",
        outline: "border-white/[0.1] bg-transparent text-ink-secondary",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  }
);

export interface BadgeProps
  extends React.HTMLAttributes<HTMLDivElement>,
    VariantProps<typeof badgeVariants> {}

function Badge({ className, variant, ...props }: BadgeProps) {
  return <div className={cn(badgeVariants({ variant }), className)} {...props} />;
}

export { Badge, badgeVariants };
