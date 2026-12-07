"""Execution policy for small, per-operation neural scheduling networks.

CPU thread count is process-wide: configure once, never toggle it per request.
The device is solver-local and can be explicitly overridden for larger studies.
"""
from __future__ import annotations

import os
import threading

import torch

_lock = threading.Lock()
_configured_pid: int | None = None


def configure_torch_runtime() -> int:
    global _configured_pid
    with _lock:
        if _configured_pid != os.getpid():
            try:
                threads = int(os.getenv('METAFORGE_TORCH_THREADS', '1'))
            except ValueError:
                raise ValueError('METAFORGE_TORCH_THREADS须为正整数') from None
            if threads < 1:
                raise ValueError('METAFORGE_TORCH_THREADS须为正整数')
            torch.set_num_threads(threads)
            _configured_pid = os.getpid()
    return torch.get_num_threads()


def scheduling_device(requested: str | None = None) -> torch.device:
    configure_torch_runtime()
    choice = (requested or os.getenv('METAFORGE_RL_DEVICE', 'cpu')).strip().lower()
    if choice == 'auto':
        choice = 'cuda' if torch.cuda.is_available() else 'cpu'
    if choice == 'cpu':
        return torch.device('cpu')
    if choice == 'cuda' or (choice.startswith('cuda:') and choice[5:].isdigit()):
        if not torch.cuda.is_available():
            raise ValueError('已指定CUDA，但当前进程没有可用显卡；请使用cpu或auto')
        device = torch.device(choice)
        if device.index is not None and device.index >= torch.cuda.device_count():
            raise ValueError('指定的CUDA设备编号不存在')
        return device
    raise ValueError('强化学习计算设备仅支持cpu、cuda、cuda:N或auto')
