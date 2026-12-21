from .lowfootprint import limit_math_threads

limit_math_threads()  # before numpy is imported

from .main import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
