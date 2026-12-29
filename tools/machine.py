"""What differs between Windows and Linux. Standard library only."""
import os, subprocess


def quiet():
    """For subprocess: without a window."""
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def together(p=None):
    """p (of subprocess), or this process and those that it starts, end when the answer is let go, or this process ends, however it does. Windows only; else None."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = k.GetCurrentProcess.restype = w.HANDLE
    k.CreateJobObjectW.argtypes = w.LPVOID, w.LPCWSTR
    k.SetInformationJobObject.argtypes = w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD
    k.AssignProcessToJobObject.argtypes = w.HANDLE, w.HANDLE

    class Basic(ctypes.Structure):
        _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("flags", w.DWORD), ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("e", w.DWORD), ("f", ctypes.c_size_t), ("g", w.DWORD), ("h", w.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("basic", Basic), ("io", ctypes.c_uint64 * 6), ("m", ctypes.c_size_t * 4)]
    x, job = Extended(), k.CreateJobObjectW(None, None)
    x.basic.flags = 0x2000                              # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not (job and k.SetInformationJobObject(job, 9, ctypes.byref(x), ctypes.sizeof(x)) and k.AssignProcessToJobObject(job, int(p._handle) if p else k.GetCurrentProcess())):
        raise OSError(ctypes.get_last_error(), "job object")
    return job                                          # closed by Windows when this process ends
