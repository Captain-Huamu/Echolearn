"""pytest 配置：测试环境全量隔离（必须在任何 app.* 导入前完成设置）。

- 数据库：ECHOLEARN_DATABASE_URL → 临时文件；
- 整个数据目录：ECHOLEARN_DATA_DIR → 临时目录（videos/exports/backups/logs/subs 全部隔离），
  防止测试触碰真实 data/（2026-10-18 事故：test_translate 曾误删 data/videos/1 真实视频）。
"""

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_TEST_ROOT = tempfile.mkdtemp(prefix="echolearn_test_")
# 数据目录整体隔离（paths.py 在导入时解析该环境变量）
os.environ["ECHOLEARN_DATA_DIR"] = _TEST_ROOT
# 数据库指向隔离目录内（与数据目录同根，行为一致）
os.environ["ECHOLEARN_DATABASE_URL"] = f"sqlite:///{_TEST_ROOT}/test.db"
