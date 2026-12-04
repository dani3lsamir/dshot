"""Display backend choice, made before GTK is imported (GTK picks its backend on import)."""

import os


def gdk_backend_override(env=os.environ) -> str | None:
    """GDK_BACKEND to set before GTK loads, or None to keep GTK's choice.

    Cinnamon's Wayland session is still experimental and does not reliably give full-screen,
    stay-on-top windows the keyboard, so there dshot draws its windows through XWayland ("x11",
    falling back to Wayland if X11 is unavailable). The screen itself is still read through the
    screenshot portal. A GDK_BACKEND set by the user always wins.
    """
    if env.get("GDK_BACKEND"):
        return None
    wayland = bool(env.get("WAYLAND_DISPLAY")) or env.get("XDG_SESSION_TYPE") == "wayland"
    desktops = env.get("XDG_CURRENT_DESKTOP", "").lower().split(":")
    if wayland and "x-cinnamon" in desktops and env.get("DISPLAY"):
        return "x11,wayland"
    return None


def apply() -> None:
    backend = gdk_backend_override()
    if backend:
        os.environ["GDK_BACKEND"] = backend
