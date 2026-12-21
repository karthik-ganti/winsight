"""Entry point of WinSightBrowserHost.exe: the native messaging host the browser starts for the
WinSight Tab Monitor extension (registered by `winsight browser setup`, which the installer runs)."""
from agent.browser_host import main

raise SystemExit(main())
