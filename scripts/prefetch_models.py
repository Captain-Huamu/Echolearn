"""一键安装时预下载 AI 模型（Whisper + PaddleOCR），避免首次使用时才下载。

用法：python prefetch_models.py <项目根目录>
- Whisper 走 modelscope 快线（实测 ~16MB/s），落盘为 huggingface_hub 缓存结构
- PaddleOCR 走官方缓存目录 data/models/paddle
"""
import os
import sys
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data"
WHISPER_DIR = DATA_DIR / "models" / "whisper"
PADDLE_DIR = DATA_DIR / "models" / "paddle"

WHISPER_FILES = ["config.json", "model.bin", "tokenizer.json", "vocabulary.txt"]
WHISPER_SNAPSHOT = "modelscope-master"


def download(url: str, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    print(f"  下载 {dst.name} ...", flush=True)
    req = urllib.request.Request(url, headers={"User-Agent": "EchoLearn"})
    with urllib.request.urlopen(req, timeout=600) as resp, open(dst, "wb") as out:
        total = int(resp.headers.get("Content-Length", 0) or 0)
        done = 0
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            if total:
                pct = done * 100 // total
                print(f"    {done / 1048576:.0f}/{total / 1048576:.0f} MB ({pct}%)", end="\r", flush=True)
    if total:
        print()
    return None


def prefetch_whisper(size: str = "small") -> None:
    target = WHISPER_DIR / f"models--Systran--faster-whisper-{size}"
    snap = target / "snapshots" / WHISPER_SNAPSHOT
    if (snap / "model.bin").exists():
        print(f"[whisper] {size} 已缓存，跳过")
        return
    print(f"[whisper] 从 modelscope 快线下载 {size} 模型 ...")
    repo = f"Systran/faster-whisper-{size}"
    for name in WHISPER_FILES:
        download(f"https://modelscope.cn/models/{repo}/resolve/master/{name}", snap / name)
    refs = target / "refs"
    refs.mkdir(parents=True, exist_ok=True)
    (refs / "main").write_text(WHISPER_SNAPSHOT)
    print(f"[whisper] {size} 模型已就绪")


def prefetch_paddle() -> None:
    # PaddleOCR 模型：初始化一次即下载 det/rec 到 data/models/paddle
    os.environ.setdefault("PADDLE_PDX_CACHE_HOME", str(PADDLE_DIR))
    os.environ.setdefault("PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT", "False")
    # 已有 det/rec 则跳过
    det = PADDLE_DIR / "official_models" / "PP-OCRv5_mobile_det" / "inference.pdiparams"
    rec = PADDLE_DIR / "official_models" / "PP-OCRv5_mobile_rec" / "inference.pdiparams"
    if det.exists() and rec.exists():
        print("[paddle] 模型已缓存，跳过")
        return
    print("[paddle] 初始化并下载 PaddleOCR 模型 ...")
    from paddleocr import PaddleOCR
    PaddleOCR(
        lang="ch",
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        text_detection_model_name="PP-OCRv5_mobile_det",
        text_recognition_model_name="PP-OCRv5_mobile_rec",
    )
    print("[paddle] 模型已就绪")


if __name__ == "__main__":
    prefetch_whisper("small")
    prefetch_paddle()
