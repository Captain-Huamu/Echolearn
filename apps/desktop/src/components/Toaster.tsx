/** Toast 渲染容器：固定在右上角。 */

import { useToastStore } from "@/stores/toast";
import { cn } from "@/lib/utils";

export function Toaster() {
  const toasts = useToastStore((s) => s.toasts);
  return (
    <div className="fixed right-4 top-12 z-[60] space-y-2">
      {toasts.map((t) => (
        <div
          key={t.id}
          className={cn(
            "rounded-md border px-4 py-2 text-sm shadow-lg",
            t.kind === "error"
              ? "border-red-500 bg-red-950 text-red-100"
              : t.kind === "warning"
                ? "border-amber-500 bg-amber-950 text-amber-100"
                : "bg-card text-card-foreground"
          )}
        >
          {t.message}
        </div>
      ))}
    </div>
  );
}
