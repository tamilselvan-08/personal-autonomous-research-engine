import { cva, type VariantProps } from "class-variance-authority";
import * as React from "react";

import { cn } from "@/lib/utils";

export const badgeVariants = cva(
  "inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2 py-0.5 text-xs font-medium",
  {
    variants: {
      tone: {
        neutral: "border-border bg-muted text-muted-foreground",
        // Monochrome: states differ by fill and border style, not by colour.
        info: "border-foreground/40 bg-transparent text-foreground",
        warning: "border-dashed border-foreground/50 bg-transparent text-foreground",
        success: "border-foreground bg-foreground text-background",
        danger: "border-destructive/30 bg-destructive/10 text-destructive",
        accent: "border-foreground/20 bg-accent text-accent-foreground",
      },
    },
    defaultVariants: { tone: "neutral" },
  },
);

export interface BadgeProps
  extends React.HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof badgeVariants> {}

export function Badge({ className, tone, ...props }: BadgeProps) {
  return <span className={cn(badgeVariants({ tone }), className)} {...props} />;
}
