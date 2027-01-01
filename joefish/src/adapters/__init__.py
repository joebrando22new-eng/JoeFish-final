import importlib

_MODES = {
    "browser": (".browser", "BrowserAdapter"),
    "window": (".window", "WindowAdapter"),
    "adb": (".adb", "AdbAdapter"),
    "cdp": (".cdp", "CdpAdapter"),
}


def make(kind):
    try:
        module, cls = _MODES[kind]
    except KeyError:
        raise ValueError(f"unknown adapter {kind!r}; expected one of {sorted(_MODES)}") from None
    return getattr(importlib.import_module(module, __name__), cls)()
