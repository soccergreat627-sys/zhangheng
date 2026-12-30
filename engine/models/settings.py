"""Common contracts. No provider defaults inherited from the OS."""

import re
from dataclasses import dataclass

MODEL = "glm-4-flashx-250414"
DENSE = ""


class GLMError(RuntimeError):
    """A message safe to show to the local user."""


@dataclass(frozen=True)
class Target:
    """Runtime model identity. The caller can select a local port, never an arbitrary host."""

    model: str = MODEL
    port: int | None = None

    def __post_init__(self):
        if self.port is None:
            if self.model != MODEL:
                raise ValueError("在线模型固定为智谱 FlashX")
            return
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError("本地推理端口超出范围")
        if not isinstance(self.model, str) or not re.fullmatch(r"[\w][\w./:+-]{0,159}", self.model):
            raise ValueError("请通过 --local-model 填写本地服务实际返回的模型名")

    @classmethod
    def loopback(cls, url, model):
        # Require a literal address. No DNS resolution, userinfo, arbitrary path or query string.
        if not isinstance(url, str):
            raise ValueError("请通过 --local-url 指定本地推理服务")
        match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/v1/?", url)
        if not match:
            raise ValueError("--local-url 仅支持 http://127.0.0.1:端口/v1")
        return cls(model, int(match[1]))

    @property
    def local(self):
        return self.port is not None

    @property
    def label(self):
        return "本地模型" if self.local else "智谱"


def require(condition, message):
    if not condition:
        raise ValueError(message)
