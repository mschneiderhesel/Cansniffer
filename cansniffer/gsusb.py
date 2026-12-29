"""gs_usb/candleLight: echtes Listen-only und PC-Zeitstempel, beides fehlt im python-can-Backend.

python-can startet den Adapter immer im Normalmodus (er bestätigt dann Frames auf dem Bus) und
liefert die Laufzeit des Geräts als Zeitstempel. Marker tragen aber die Uhrzeit des Rechners.
"""
from __future__ import annotations


def _load_backend() -> None:
    """libusb aus dem Paket libusb-package vorladen, damit am Mac kein Homebrew nötig ist."""
    import libusb_package
    import usb.backend.libusb1
    usb.backend.libusb1.get_backend(find_library=libusb_package.find_library)


def count_devices() -> int:
    """Anzahl angeschlossener candleLight-Adapter (0, wenn USB nicht abfragbar ist)."""
    try:
        _load_backend()
        from can.interfaces.gs_usb import _find_gs_usb_devices
        return len(_find_gs_usb_devices())
    except Exception:
        return 0


def open_bus(channel: str, bitrate: int, listen_only: bool):
    _load_backend()
    import can
    import can.interfaces.gs_usb as backend
    from gs_usb.constants import GS_CAN_MODE_LISTEN_ONLY, GS_CAN_MODE_NORMAL
    from gs_usb.gs_usb import GsUsb

    class Device(GsUsb):
        def start(self, flags=None):
            if listen_only and not self.device_capability.feature & GS_CAN_MODE_LISTEN_ONLY:
                raise can.CanInitializationError("Adapter unterstützt kein Listen-only")
            # Ohne HW_TIMESTAMP bleibt der Zeitstempel 0, Capture nimmt dann die Rechnerzeit.
            super().start(GS_CAN_MODE_LISTEN_ONLY if listen_only else GS_CAN_MODE_NORMAL)

    # GsUsbBus nutzt den Modulnamen auch beim Schließen – daher ersetzen statt nur einmal starten.
    backend.GsUsb = Device
    return backend.GsUsbBus(channel=channel or "0", bitrate=bitrate)
