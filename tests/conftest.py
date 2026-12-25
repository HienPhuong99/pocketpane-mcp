"""Never talk to an iPhone that happens to be connected to the PC that runs the tests."""
import os

for name in ("PYMOBILEDEVICE3_USBMUX", "USBMUXD_SOCKET_ADDRESS"):
    os.environ[name] = "127.0.0.1:1"  # nothing listens there
