import { Loader2Icon } from "lucide-react";
import type React from "react";
import { cn } from "@/lib/utils";

export function Spinner({
  className,
  ...props
}: React.ComponentProps<typeof Loader2Icon>): React.ReactElement {
  return (
    <Loader2Icon
      aria-label="Loading"
      className={cn("animate-spin", className)}
      role="status"
      {...props}
    />
  );
}

export function LoadingStatus({ children }: { children: React.ReactNode }) {
  return <span className="inline-flex items-center gap-2 align-middle" role="status">
    <Spinner size={16} aria-hidden="true" className="shrink-0 motion-reduce:animate-none" />
    {children}
  </span>;
}
