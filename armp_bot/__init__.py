"""AnyRoadMP 驾驶助手的核心逻辑，与 AstrBot 适配层保持解耦。

公开下面的稳定入口，方便测试、脚本以及第三方适配器复用；传输与业务逻辑
都留在本包内，AstrBot 的 ``main.py`` 只负责事件接入。
"""

__version__ = "1.6.14"
PLUGIN_NAME = "astrbot_plugin_anyroadmp"

# 常量必须先于子模块导入定义：client 会读取 __version__。
from .client import AnyRoadMPClient
from .config import Settings
from .errors import (
    AnyRoadMPError,
    BindingError,
    ConfigurationError,
    InputError,
    NotFoundError,
    OpenApiNotConfigured,
    UpstreamError,
)
from .formatters import format_help, format_version
from .service import AnyRoadMPService, CommandReply

__all__ = [
    "PLUGIN_NAME",
    "AnyRoadMPClient",
    "AnyRoadMPError",
    "AnyRoadMPService",
    "BindingError",
    "CommandReply",
    "ConfigurationError",
    "InputError",
    "NotFoundError",
    "OpenApiNotConfigured",
    "Settings",
    "UpstreamError",
    "__version__",
    "format_help",
    "format_version",
]
