"""pc-remote: operate a computer from a phone through purpose-built controls
instead of a streamed desktop.

This package is deliberately independent of a2a-fleet. It needs only a `Host`
(who is calling, may they do this, where to record it) and a `RemoteConfig`,
so it can be embedded in the fleet daemon or run on its own
(`pc-remote serve`), and later be split into its own repository or wrapped by
a native app that talks to the same API.
"""
from .api import Host, build_router, mount_page
from .config import RemoteConfig

__all__ = ["Host", "RemoteConfig", "build_router", "mount_page"]
