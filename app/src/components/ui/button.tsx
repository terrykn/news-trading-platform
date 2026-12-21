import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const buttonVariants = cva(
  "inline-flex items-center justify-center whitespace-nowrap rounded-control text-[13px] font-medium leading-5 transition-[color,background-color,border-color,transform] duration-150 ease-desk active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal-accent/70 focus-visible:ring-offset-2 focus-visible:ring-offset-surface-page disabled:pointer-events-none disabled:opacity-45",
  {
    variants: {
      variant: {
        default:
          "bg-ink-primary text-surface-page hover:bg-white",
        destructive:
          "border border-signal-negative/30 bg-signal-negative/15 text-signal-negative hover:bg-signal-negative/20",
        outline:
          "border border-white/[0.1] bg-surface-card text-ink-primary shadow-[inset_0_1px_0_rgba(255,255,255,0.06)] hover:border-white/[0.16] hover:bg-surface-raised",
        secondary:
          "border border-white/[0.08] bg-surface-raised text-ink-primary shadow-[inset_0_1px_0_rgba(255,255,255,0.08)] hover:bg-[#2a2a2d]",
        ghost:
          "text-ink-secondary hover:bg-surface-raised hover:text-ink-primary",
      },
      size: {
        default: "h-9 px-4",
        sm: "h-8 px-3 text-xs",
        icon: "h-8 w-8 p-0",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  }
);

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {}

const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, ...props }, ref) => (
    <button
      className={cn(buttonVariants({ variant, size, className }))}
      ref={ref}
      {...props}
    />
  )
);
Button.displayName = "Button";

export { Button, buttonVariants };
