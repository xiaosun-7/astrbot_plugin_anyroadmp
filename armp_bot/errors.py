"""领域异常。消息面向最终用户，技术细节只写入日志。"""

from __future__ import annotations


class AnyRoadMPError(Exception):
    """所有可预期错误的基类。"""

    user_message = "服务暂时开了个小差，请稍后再试。"


class ConfigurationError(AnyRoadMPError):
    """配置缺失或无效。"""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.user_message = message


class OpenApiNotConfigured(ConfigurationError):
    """调用了需要官方开放接口凭证的功能。"""

    def __init__(self) -> None:
        super().__init__(
            "「位置」查询，以及「找司机」「找车队」「车队 <标签>」目前还没开启。\n"
            "请管理员在 AstrBot 插件设置里启用「官方开放接口」，并填好 Key ID 与 Ed25519 私钥路径。"
        )


class UpstreamError(AnyRoadMPError):
    """AnyRoadMP 返回了非预期的 HTTP 状态或响应体。"""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.user_message = message


class NotFoundError(AnyRoadMPError):
    """查询对象不存在。"""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.user_message = message


class InputError(AnyRoadMPError):
    """用户输入不合法。"""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.user_message = message


class BindingError(AnyRoadMPError):
    """绑定存储读写失败。"""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.user_message = message
