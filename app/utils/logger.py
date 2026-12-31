# -*- coding: utf-8 -*-

import logging
from logging.handlers import RotatingFileHandler
import os


class Logger:
    def __init__(self, level=logging.INFO, debug_model=False):
        """
        日志类构造函数
        :param level: 日志级别
        """
        self.logger = logging.getLogger()
        self.logger.setLevel(level)
        fmt = logging.Formatter('[%(asctime)s] [%(levelname)s] %(message)s', '%Y-%m-%d %H:%M:%S')

        # 设置控制台输出
        ch = logging.StreamHandler()
        ch.setFormatter(fmt)
        ch.setLevel(level)
        self.logger.addHandler(ch)
        
        if not debug_model:
            import init
            # 日志文件输出（单文件 10MB，最多保留 5 个归档，避免日志无限膨胀）
            fs = RotatingFileHandler(
                os.path.join(init.CONFIG, "115bot.log"),
                maxBytes=10 * 1024 * 1024,
                backupCount=5,
                encoding="utf-8",
            )
            fs.setLevel(level)
            fs.setFormatter(fmt)
            self.logger.addHandler(fs)

    def debug(self, message, *args, **kwargs):
        """
        调试消息
        :param message: 调试日志消息
        :return:
        """
        self.logger.debug(message, *args, **kwargs)

    def info(self, message, *args, **kwargs):
        """
        日志消息
        :param message: 日志消息
        :return:
        """
        self.logger.info(message, *args, **kwargs)

    def warn(self, message, *args, **kwargs):
        """
        告警消息
        :param message: 告警消息
        :return:
        """
        self.logger.warning(message, *args, **kwargs)
        
    def warning(self, message, *args, **kwargs):
        """
        告警消息
        :param message: 告警消息
        :return:
        """
        self.logger.warning(message, *args, **kwargs)

    def error(self, message, *args, **kwargs):
        """
        错误消息
        :param message: 错误消息
        :return:
        """
        self.logger.error(message, *args, **kwargs)

    def cri(self, message, *args, **kwargs):
        """
        关键消息
        :param message: 关键消息
        :return:
        """
        self.logger.critical(message, *args, **kwargs)

