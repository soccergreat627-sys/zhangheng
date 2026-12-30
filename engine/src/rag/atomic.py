"""Mask common phone numbers and email addresses before extraction."""

from __future__ import annotations

import re


def mask(value):
    return re.sub(
        r"(?<!\d)(?:1[3-9]\d{9}|0\d{2,3}[-— ]?\d{7,8})(?!\d)|[\w.+-]+@[\w.-]+\.[A-Za-z]+",
        "[联系方式已隐藏]",
        value,
    )
