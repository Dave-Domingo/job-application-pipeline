# main.py
# Smoke test for the Job Application Pipeline.
# This file confirms the project environment is working correctly.

import sys
from pathlib import Path

def smoke_test():
    print("==============================================")
    print("  Job Application Pipeline - Environment OK  ")
    print("==============================================")
    print(f"Python version : {sys.version}")
    print(f"Project folder : {Path('.').resolve()}")
    print("")
    print("Checking core imports...")

    try:
        import pydantic
        print(f"  pydantic       OK ({pydantic.__version__})")
    except ImportError:
        print("  pydantic       MISSING - run: uv pip install pydantic")

    try:
        import dotenv
        print(f"  python-dotenv  OK")
    except ImportError:
        print("  python-dotenv  MISSING - run: uv pip install python-dotenv")

    try:
        import docx
        print(f"  python-docx    OK")
    except ImportError:
        print("  python-docx    MISSING - run: uv pip install python-docx")

    try:
        import docxtpl
        print(f"  docxtpl        OK")
    except ImportError:
        print("  docxtpl        MISSING - run: uv pip install docxtpl")

    try:
        import pandas
        print(f"  pandas         OK ({pandas.__version__})")
    except ImportError:
        print("  pandas         MISSING - run: uv pip install pandas")

    try:
        import rich
        print(f"  rich           OK")
    except ImportError:
        print("  rich           MISSING - run: uv pip install rich")

    print("")
    print("Smoke test complete. If all lines above say OK, Milestone 1 is done.")
    print("==============================================")

if __name__ == "__main__":
    smoke_test()
