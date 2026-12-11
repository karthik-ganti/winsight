from .runner import main

# Guard is required: multiprocessing on Windows re-imports the main module in children.
if __name__ == "__main__":
    main()
