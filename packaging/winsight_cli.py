"""Entry point of winsight.exe: console tool next to the background agent.

    winsight connect                         connect this PC to a dashboard (asks for the code)
    winsight enroll --server URL --code C    the same, non-interactive (used by the installer)
    winsight status                          is the background agent running?
    winsight                                 run the agent in this window (troubleshooting)
"""
from agent.main import main

raise SystemExit(main())
