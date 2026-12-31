from .browser import BrowserAdapter
from .window import WindowAdapter
from .adb import AdbAdapter
from .cdp import CdpAdapter


def make(kind):
    return {
        "browser": BrowserAdapter,
        "window": WindowAdapter,
        "adb": AdbAdapter,
        "cdp": CdpAdapter,
    }[kind]()
