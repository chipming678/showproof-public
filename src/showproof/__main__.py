"""`python -m showproof`: same main() as the console script.

Guarded: importing this module must not run the CLI against the
host process's argv (it used to, raising SystemExit on import).
"""
from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
