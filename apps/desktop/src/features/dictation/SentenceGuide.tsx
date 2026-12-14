/** 提交后的整句英语指导：按需调用，结果可折叠；后端按句子和参考文本缓存。 */

import { ChevronDown, ChevronUp, GraduationCap } from "lucide-react";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { fetchSentenceAnalysis, type SentenceAnalysis } from "@/lib/api/dictation";
import { toast } from "@/stores/toast";

const SECTIONS = [
  ["structure", "结构拆解"],
  ["difficulties", "听写难点"],
  ["highlights", "表达亮点"],
] as const;

export function SentenceGuide({
  segmentId,
  referenceTrack,
}: {
  segmentId: number;
  referenceTrack: string;
}) {
  const [analysis, setAnalysis] = useState<SentenceAnalysis | null>(null);
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    setAnalysis(null);
    setOpen(false);
    setLoading(false);
  }, [segmentId, referenceTrack]);

  const toggle = async () => {
    if (open) {
      setOpen(false);
      return;
    }
    setOpen(true);
    if (analysis || loading) return;
    setLoading(true);
    try {
      const res = await fetchSentenceAnalysis(segmentId, referenceTrack);
      setAnalysis(res.analysis);
    } catch (err) {
      setOpen(false);
      toast.error((err as Error).message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="rounded-md border">
      <Button variant="ghost" size="sm" className="w-full justify-between" onClick={toggle}>
        <span className="flex items-center gap-2">
          <GraduationCap className="h-4 w-4" />
          整句解析{loading ? "（生成中…）" : analysis ? "" : "（按需生成）"}
        </span>
        {open ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
      </Button>
      {open && analysis && (
        <div className="space-y-3 border-t px-3 py-3 text-sm">
          <p><span className="font-semibold">句型：</span>{analysis.pattern}</p>
          {SECTIONS.map(([key, label]) => analysis[key].length > 0 && (
            <div key={key}>
              <p className="mb-1 font-semibold">{label}</p>
              <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
                {analysis[key].map((item, index) => <li key={index}>{item}</li>)}
              </ul>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
