/** API 加载失败错误条：明确错误 + 重试按钮（问题 3：任何加载失败绝不渲染空白页面）。 */

import { AlertTriangle, RotateCw } from "lucide-react";
import { Button } from "@/components/ui/button";

export function ErrorBanner({
  message,
  onRetry,
}: {
  message: string;
  onRetry: () => void;
}) {
  if (!message) return null;
  return (
    <div className="flex items-center gap-3 rounded-md border border-red-500/50 bg-red-500/10 px-4 py-3 text-sm">
      <AlertTriangle className="h-4 w-4 shrink-0 text-red-400" />
      <span className="flex-1 text-red-300">加载失败：{message}</span>
      <Button size="sm" variant="outline" onClick={onRetry}>
        <RotateCw className="h-3.5 w-3.5" /> 重试
      </Button>
    </div>
  );
}
