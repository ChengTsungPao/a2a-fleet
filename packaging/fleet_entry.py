"""Entry point of the standalone executable.

One file serves as both programs, so a single download gives both:
    fleet ...            the fleet node and its commands
    fleet pc-remote ...  the stand-alone computer remote (same as `pc-remote`)
fleet-tray(.exe) is the same program without a console; it shows the notification-area icon.
If the executable itself is named pc-remote(.exe), it behaves as pc-remote.
"""
import sys
from pathlib import PureWindowsPath


def main() -> None:
    # PureWindowsPath splits on both "/" and "\", so the name is found on every OS.
    name = PureWindowsPath(sys.argv[0]).stem.lower()
    if name.startswith("pc-remote") or (len(sys.argv) > 1 and sys.argv[1] == "pc-remote"):
        from pc_remote.standalone import main as remote_main

        remote_main(sys.argv[2:] if name.startswith("fleet") or sys.argv[1:2] == ["pc-remote"] else sys.argv[1:])
        return
    from a2a_fleet.cli.main import main as fleet_main

    fleet_main(["tray", *sys.argv[1:]] if name == "fleet-tray" else None)


if __name__ == "__main__":
    main()
