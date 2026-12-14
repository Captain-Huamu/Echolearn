"""防回归哨兵：全量测试跑完后，真实 data/ 目录必须分毫未动。

背景（2026-10-18 事故）：test_translate 的清理代码曾 rmtree 生产目录 data/videos/1，
删掉用户真实下载的视频。conftest.py 现在把整个数据目录隔离到临时目录，
本用例（文件名 zz_ 排在最后执行）断言哨兵文件仍在且内容不变。

哨兵在模块导入时（pytest 收集阶段、任何测试运行之前）不存在则创建，
所以本文件可安全提交（新机器克隆后自动建立哨兵）；真正被删是在测试运行中途发生，
断言时才会失败。
"""

from datetime import datetime
from pathlib import Path

# 真实数据目录（不经 app.core.paths——直接按项目结构定位，读的是真实路径）
PROJECT_ROOT = Path(__file__).resolve().parents[3]
SENTINEL = PROJECT_ROOT / "data" / "videos" / ".sentinel"

# 收集阶段建立哨兵（在任何测试运行前）
if not SENTINEL.exists():
    SENTINEL.parent.mkdir(parents=True, exist_ok=True)
    SENTINEL.write_text(datetime.now().isoformat(), encoding="utf-8")
_SENTINEL_CONTENT = SENTINEL.read_text(encoding="utf-8")


def test_real_data_dir_untouched():
    """哨兵文件必须存在且内容与测试启动时一致。"""
    assert SENTINEL.exists(), (
        f"哨兵文件被删除：{SENTINEL}（测试隔离失效，真实数据目录被改动！）"
    )
    assert SENTINEL.read_text(encoding="utf-8") == _SENTINEL_CONTENT, (
        "哨兵文件内容被修改（真实数据目录被改动！）"
    )


def test_data_dir_is_isolated():
    """二次确认：app 解析出的 DATA_DIR 指向临时目录而非项目 data/。"""
    from app.core.paths import DATA_DIR

    assert "echolearn_test_" in str(DATA_DIR), (
        f"测试数据目录未隔离！DATA_DIR={DATA_DIR}"
    )
