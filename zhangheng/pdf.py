"""Extract text pages in an isolated, resource-limited helper. No OCR or file uploads."""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

MAX_INPUT = 32 * 1024**2
MAX_PAGES = 2_000
MAX_PAGE_BYTES = 4 * 1024**2
MAX_CONTENT_BYTES = 64 * 1024**2
MAX_CHARACTERS = 8 * 1024**2
MEMORY_LIMIT = 768 * 1024**2
TIMEOUT = 75


class _InvalidPDF(ValueError):
    """Only literal, application-controlled messages may cross the process boundary."""


def _bound_memory():
    """Bound the parser before it loads untrusted compressed content."""
    if sys.platform == "win32":
        # Put the helper alone in a process-memory-limited Windows job. Keep its
        # handle open for the lifetime of this short-lived worker.
        import ctypes as ct
        from ctypes import wintypes as wt

        class BasicLimits(ct.Structure):
            _fields_ = [
                ("process_time", ct.c_longlong),
                ("job_time", ct.c_longlong),
                ("flags", wt.DWORD),
                ("min_ws", ct.c_size_t),
                ("max_ws", ct.c_size_t),
                ("active", wt.DWORD),
                ("affinity", ct.c_size_t),
                ("priority", wt.DWORD),
                ("schedule", wt.DWORD),
            ]

        class ExtendedLimits(ct.Structure):
            _fields_ = [
                ("basic", BasicLimits),
                ("io", ct.c_ulonglong * 6),
                ("process_memory", ct.c_size_t),
                ("job_memory", ct.c_size_t),
                ("peak_process", ct.c_size_t),
                ("peak_job", ct.c_size_t),
            ]

        api = ct.WinDLL("kernel32", use_last_error=True)
        api.CreateJobObjectW.restype = wt.HANDLE
        api.GetCurrentProcess.restype = wt.HANDLE
        api.SetInformationJobObject.argtypes = [wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD]
        api.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
        job = api.CreateJobObjectW(None, None)
        limits = ExtendedLimits()
        limits.basic.flags = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
        limits.process_memory = MEMORY_LIMIT
        if (
            not job
            or not api.SetInformationJobObject(job, 9, ct.byref(limits), ct.sizeof(limits))
            or not api.AssignProcessToJobObject(job, api.GetCurrentProcess())
        ):
            raise _InvalidPDF("无法为 PDF 解析进程设置内存限制，请改用纯文本")
    else:
        import resource

        _, hard = resource.getrlimit(resource.RLIMIT_AS)
        cap = min(MEMORY_LIMIT, hard) if hard != resource.RLIM_INFINITY else MEMORY_LIMIT
        resource.setrlimit(resource.RLIMIT_AS, (cap, hard))


def _extract(raw: bytes) -> list[str]:
    from pypdf import PdfReader
    from pypdf.generic import ArrayObject, StreamObject

    reader = PdfReader(io.BytesIO(raw), strict=True)
    if reader.is_encrypted:
        raise _InvalidPDF("不支持加密 PDF，请提供有权读取的未加密副本")
    count = int(reader.root_object["/Pages"]["/Count"])
    if not 0 < count <= MAX_PAGES:
        raise _InvalidPDF("PDF 为空或超过 2000 页")
    pages = []
    content_size = char_count = 0
    for number, page in enumerate(reader.pages, 1):
        if number > count:
            raise _InvalidPDF("PDF 页数与目录不匹配")
        content = page.get("/Contents")
        if content is None:
            # A page without any painting operations is blank. Preserve its ordinal.
            pages.append("")
            continue
        content = content.get_object()
        streams = content if isinstance(content, ArrayObject) else (content,)
        if len(streams) > 1024:
            raise _InvalidPDF("PDF 单页内容流数量超限")
        page_size = 0
        for ref in streams:
            obj = ref.get_object()
            if not isinstance(obj, StreamObject):
                raise _InvalidPDF("PDF 包含无效内容流")
            page_size += len(obj.get_data())
            if page_size > MAX_PAGE_BYTES or page_size + content_size > MAX_CONTENT_BYTES:
                raise _InvalidPDF("PDF 解压后的内容流超限，请拆分文件")
        content_size += page_size
        text = page.extract_text()
        char_count += len(text)
        if char_count > MAX_CHARACTERS:
            raise _InvalidPDF("PDF 提取文字超过上限，请拆分文件")
        if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffd\ufffe\uffff\ud800-\udfff]", text):
            raise _InvalidPDF(f"PDF 第 {number} 页存在无法可靠解码的字符，请转为可读文本")
        body = re.sub(r"(?m)^\s*第\s*\d+\s*页(?:\s*共\s*\d+\s*页)?\s*$", "", text)
        if not any(ch.isalpha() for ch in body):
            raise _InvalidPDF(f"PDF 第 {number} 页无可读正文，扫描件请先做 OCR")
        pages.append(text)
    if len(pages) != count or not any(pages):
        raise _InvalidPDF("PDF 无可读正文或页数异常，扫描件请先做 OCR")
    return pages


def _worker():
    try:
        _bound_memory()
        result = {"pages": _extract(sys.stdin.buffer.read(MAX_INPUT + 1))}
    except _InvalidPDF as error:
        result = {"error": str(error)}
    except ImportError:
        result = {"error": "解析 PDF 需要可选依赖，请安装 requirements-pdf.txt"}
    except MemoryError:
        result = {"error": "PDF 解析内存超限，请拆分文件"}
    except Exception:
        # Do not propagate internal paths, warnings or untrusted strings from the parser.
        result = {"error": "PDF 格式异常、加密或无法可靠提取，请重新导出文字版"}
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))


def extract_pages(raw: bytes) -> list[str]:
    """Return each physical page separately, including any blank page placeholders."""
    if not raw.startswith(b"%PDF-") or len(raw) > MAX_INPUT or b"%%EOF" not in raw[-2048:]:
        raise ValueError("PDF 文件头、结尾或大小异常")
    # No provider credentials, tracing variables or user PYTHONPATH in the helper.
    allowed = {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL"}
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(Path(__file__).resolve())],
            env=env,
            input=raw,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=TIMEOUT,
            check=True,
        )
        result = json.loads(proc.stdout)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("PDF 解析超时，请拆分文件") from exc
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        raise ValueError("PDF 解析进程异常或超出资源上限") from exc
    if "error" in result:
        raise ValueError(result["error"])
    return result["pages"]


if __name__ == "__main__":
    _worker()
