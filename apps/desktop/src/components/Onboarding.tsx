/** 新手引导：首次启动显示 4 步介绍弹层，localStorage 标记不再显示。 */

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";

const STORAGE_KEY = "echolearn-onboarding-done";

const STEPS = [
  {
    title: "欢迎使用 EchoLearn",
    body: "一个视频英语「精听 + 听写」工具：把视频切成一句句，逐句循环、可慢速复读地精听，听懂再默写比对。左侧「素材库」添加 B 站链接或本地视频，系统自动摘录字幕。第一次没素材？可拿 UP 主「TED精选演讲」练手（添加素材 → 批量下载，粘贴 space.bilibili.com/405054588）。数据都存你本地电脑，不上传云端。",
  },
  {
    title: "生成 AI 字幕",
    body: "在视频详情页点「生成 AI 听写字幕」（Whisper 本地转写）和「生成 AI 翻译字幕」，播放器可显示多行字幕对照。",
  },
  {
    title: "配置 DeepSeek（AI 能力）",
    body: "翻译、语义断句、释义、场景都由 DeepSeek 完成。到 platform.deepseek.com 注册并申请 API Key，再打开「设置 → AI 大模型 → DeepSeek API Key」填入即可。",
  },
  {
    title: "精听 + 默写",
    body: "详情页或播放器点「开始听写」，逐句循环播放、可慢速、长句可再拆分反复听——先精听，听懂再默写，系统标错打分。空格/Tab/Ctrl+Enter 等快捷键让练习更流畅。",
  },
  {
    title: "复习与统计",
    body: "低分句和错词自动进入复习系统（SM-2 遗忘曲线）。生词本点「导入图片」可把单词表截图 OCR 识别成词条导入。「统计」页查看每日进度、打卡日历和易错词排行。设置页可配每日目标与数据备份。",
  },
];

export function Onboarding() {
  const [step, setStep] = useState(0);
  const [open, setOpen] = useState(() => !localStorage.getItem(STORAGE_KEY));

  if (!open) return null;

  const close = () => {
    localStorage.setItem(STORAGE_KEY, "1");
    setOpen(false);
  };

  const last = step === STEPS.length - 1;

  return (
    <Dialog open={open} onClose={close} title={STEPS[step].title}>
      <p className="text-sm leading-relaxed text-muted-foreground">{STEPS[step].body}</p>
      <div className="mt-4 flex items-center justify-between">
        <div className="flex gap-1">
          {STEPS.map((_, i) => (
            <span
              key={i}
              className={`h-1.5 w-6 rounded-full ${i === step ? "bg-primary" : "bg-muted"}`}
            />
          ))}
        </div>
        <div className="flex gap-2">
          {!last && (
            <Button variant="ghost" size="sm" onClick={close}>
              跳过
            </Button>
          )}
          <Button size="sm" onClick={() => (last ? close() : setStep(step + 1))}>
            {last ? "开始使用" : "下一步"}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
