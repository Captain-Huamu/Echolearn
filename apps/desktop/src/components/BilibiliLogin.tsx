/** B 站扫码登录（可复用）：按钮 + 二维码弹窗，登录成功自动写 data/cookies.txt。 */

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { request } from "@/lib/api/client";
import { toast } from "@/stores/toast";

type Status = "idle" | "waiting" | "scanned" | "success" | "expired" | "failed";

export function BilibiliLoginButton({
  onSuccess,
  label = "扫码登录",
}: {
  onSuccess?: () => void;
  label?: string;
}) {
  const [open, setOpen] = useState(false);
  const [qr, setQr] = useState<{ url: string; qrcode_key: string; qr_png_base64: string } | null>(null);
  const [status, setStatus] = useState<Status>("idle");

  const start = async () => {
    try {
      const res = await request<{ url: string; qrcode_key: string; qr_png_base64: string }>(
        "/auth/bilibili/qrcode",
        { method: "POST" }
      );
      setQr(res);
      setStatus("waiting");
      const timer = setInterval(async () => {
        try {
          const p = await request<{ status: string; configured: boolean }>(
            `/auth/bilibili/poll?qrcode_key=${encodeURIComponent(res.qrcode_key)}`
          );
          setStatus(p.status as Status);
          if (p.status === "success" || p.status === "expired" || p.status === "failed") {
            clearInterval(timer);
            if (p.status === "success") {
              toast.info("扫码登录成功！cookies 已自动保存");
              setQr(null);
              setOpen(false);
              onSuccess?.();
            }
          }
        } catch {
          clearInterval(timer);
          setStatus("failed");
        }
      }, 2000);
    } catch (err) {
      toast.error((err as Error).message);
    }
  };

  const handleOpen = () => {
    setOpen(true);
    setQr(null);
    setStatus("idle");
    start();
  };

  return (
    <>
      <Button variant="outline" size="sm" onClick={handleOpen}>
        {label}
      </Button>
      <Dialog open={open} onClose={() => setOpen(false)} title="B 站扫码登录">
        {qr ? (
          <div className="space-y-2">
            <img
              src={`data:image/png;base64,${qr.qr_png_base64}`}
              alt="B 站登录二维码"
              className="h-40 w-40 rounded border"
            />
            <p className="text-xs">
              状态：
              {status === "waiting" && "等待扫码…"}
              {status === "scanned" && "已扫码，请在手机上确认登录…"}
              {status === "success" && "登录成功！"}
              {status === "expired" && "二维码已过期"}
              {status === "failed" && "登录失败，请重试"}
            </p>
            {(status === "expired" || status === "failed") && (
              <Button variant="outline" size="sm" onClick={start}>
                重新生成二维码
              </Button>
            )}
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">二维码生成中…</p>
        )}
      </Dialog>
    </>
  );
}
