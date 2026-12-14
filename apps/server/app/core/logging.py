"""日志配置：控制台 + 滚动文件（data/logs/echolearn.log）。"""

import logging
from logging.handlers import RotatingFileHandler

from app.core.paths import LOGS_DIR, ensure_data_dirs

_LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"


def setup_logging(level: str = "INFO") -> None:
    """初始化全局日志：同时输出到控制台和 data/logs 下的滚动文件。"""
    ensure_data_dirs()

    root_logger = logging.getLogger()
    root_logger.setLevel(level.upper())

    formatter = logging.Formatter(_LOG_FORMAT)

    # 控制台输出
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    root_logger.addHandler(console_handler)

    # 滚动文件输出（单文件最大 5MB，保留 3 个备份）
    file_handler = RotatingFileHandler(
        LOGS_DIR / "echolearn.log",
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    root_logger.addHandler(file_handler)
