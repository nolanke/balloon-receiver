"""What differs between Windows and Linux. Standard library only."""
import os, subprocess


def quiet():
    """For subprocess: without a window."""
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
