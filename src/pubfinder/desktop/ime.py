"""한글 입력기가 조합하고 있는 글자.

Tk 8.6의 입력 칸은 조합 중인 글자를 모른다. 그대로 칸을 떠나면 그 글자가 빠지거나 다음 칸에 들어간다. 그래서 떠나기 전에 꺼내 넣는다.
"""

from __future__ import annotations

import os

GCS_COMPSTR, NI_COMPOSITIONSTR, CPS_CANCEL = 0x0008, 0x0015, 0x0004


def composing() -> str:
    """지금 조합하고 있는 글자. 없으면 빈 글."""
    return _held(take=False)


def take_composing() -> str:
    """조합하던 글자를 꺼낸다. 입력기에서는 지워 다음 칸에 또 들어가지 않게 한다."""
    return _held(take=True)


def _held(*, take: bool) -> str:
    if os.name != "nt":
        return ""
    import ctypes
    from ctypes import wintypes

    user32, imm32 = ctypes.WinDLL("user32"), ctypes.WinDLL("imm32")
    user32.GetFocus.restype = wintypes.HWND
    imm32.ImmGetContext.restype = ctypes.c_void_p
    imm32.ImmGetContext.argtypes = [wintypes.HWND]
    imm32.ImmGetCompositionStringW.restype = ctypes.c_long
    imm32.ImmGetCompositionStringW.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    imm32.ImmNotifyIME.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
    imm32.ImmReleaseContext.argtypes = [wintypes.HWND, ctypes.c_void_p]
    window = user32.GetFocus()
    context = imm32.ImmGetContext(window) if window else None
    if not context:
        return ""
    try:
        size = imm32.ImmGetCompositionStringW(context, GCS_COMPSTR, None, 0)  # 바이트 수. 읽지 못하면 음수다.
        if size <= 0:
            return ""
        held = ctypes.create_unicode_buffer(size // 2 + 1)
        imm32.ImmGetCompositionStringW(context, GCS_COMPSTR, held, size)
        if take:
            imm32.ImmNotifyIME(context, NI_COMPOSITIONSTR, CPS_CANCEL, 0)
        return held.value
    finally:
        imm32.ImmReleaseContext(window, context)
