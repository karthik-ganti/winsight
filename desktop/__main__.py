import sys

from agent.lowfootprint import limit_math_threads

limit_math_threads()

from desktop.app import main  # noqa: E402

sys.exit(main())
