"""Bounded subprocess capture; this is not a security sandbox."""

import os
import signal
import subprocess
import threading
import time
import json
import sys

if __package__:
    from .sanitize import sanitize
else:
    from sanitize import sanitize


class WindowsJob:
    """Keep the gated worker and all of its descendants in a kill-on-close job."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        class BasicLimits(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                        ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
                        ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t),
                        ("ActiveProcessLimit", wintypes.DWORD), ("Affinity", ctypes.c_size_t),
                        ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

        class IoCounters(ctypes.Structure):
            _fields_ = [(name, ctypes.c_uint64) for name in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", BasicLimits), ("IoInfo", IoCounters),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        self.api.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        self.api.CreateJobObjectW.restype = wintypes.HANDLE
        self.api.SetInformationJobObject.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        self.api.SetInformationJobObject.restype = wintypes.BOOL
        self.api.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        self.api.AssignProcessToJobObject.restype = wintypes.BOOL
        self.api.CloseHandle.argtypes = [wintypes.HANDLE]
        self.api.CloseHandle.restype = wintypes.BOOL
        self.handle = self.api.CreateJobObjectW(None, None)
        if not self.handle:
            raise OSError(ctypes.get_last_error(), "Cannot create cleanup job")
        limits = ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.api.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            self.close()
            raise OSError(ctypes.get_last_error(), "Cannot enforce cleanup job")

    def assign(self, proc):
        import ctypes
        if not self.api.AssignProcessToJobObject(self.handle, int(proc._handle)):
            raise OSError(ctypes.get_last_error(), "Cannot assign gated worker to cleanup job")

    def close(self):
        if self.handle:
            handle, self.handle = self.handle, None
            return bool(self.api.CloseHandle(handle))
        return True


def child_environment(state_root):
    # Do not forward PATH, HOME, Azure/provider credentials, proxies, or runtime hooks.
    allowed = ("SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "LANG", "LC_ALL")
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    env.update({"AZCLIPS_HOME": str(state_root), "NO_COLOR": "1", "TERM": "dumb",
                "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1"})
    return env


def _terminate_tree(proc):
    if os.name == "nt":
        if proc.poll() is not None:
            return "unverified-windows-descendants"
        system_root = os.environ.get("SystemRoot", r"C:\Windows")
        try:
            result = subprocess.run(
                [os.path.join(system_root, "System32", "taskkill.exe"), "/PID", str(proc.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=5, check=False)
            return "terminated" if result.returncode == 0 else "failed"
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
            return "failed"
    try:
        os.killpg(proc.pid, signal.SIGKILL)
        return "terminated"
    except ProcessLookupError:
        return "no-remaining-process-group"
    except OSError:
        proc.kill()
        return "failed"


def _cleanup_process(proc, job, threads=()):
    cleanup = "not-started"
    if job:
        cleanup = "job-closed" if job.close() else "failed"
    if proc is None:
        return cleanup
    if not job or cleanup == "failed":
        try:
            cleanup = _terminate_tree(proc)
        except OSError:
            cleanup = "failed"
    try:
        proc.wait(timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        cleanup = "failed"
    for thread in threads:
        if thread.ident is not None:
            thread.join(timeout=0.5)
    if any(t.is_alive() for t in threads):
        cleanup = "failed"
    for name in ("stdin", "stdout", "stderr"):
        stream = getattr(proc, name)
        reader = next((t for t, channel in zip(threads, ("stdout", "stderr")) if channel == name), None)
        if stream and (reader is None or not reader.is_alive()):
            stream.close()
    return cleanup


def _start_gated_worker(*, cwd, env, options):
    import msvcrt

    read_fd, write_fd = os.pipe()
    try:
        handle = msvcrt.get_osfhandle(write_fd)
        os.set_handle_inheritable(handle, True)
        startup = subprocess.STARTUPINFO()
        startup.lpAttributeList = {"handle_list": [handle]}
        proc = subprocess.Popen(
            [sys.executable, os.path.abspath(__file__), "--gated-worker", str(handle)],
            cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, shell=False, startupinfo=startup, **options)
    except BaseException:
        os.close(read_fd)
        raise
    finally:
        os.close(write_fd)
    return proc, os.fdopen(read_fd, "rb", buffering=0)


def run_process(argv, *, cwd, env, timeout_seconds=20, byte_limit=131072, redact_paths=(), oracle=None):
    if timeout_seconds <= 0 or byte_limit <= 0:
        raise ValueError("timeout and byte limit must be positive")
    started = time.monotonic()
    options = {"start_new_session": True} if os.name != "nt" else {
        "creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    job = None
    proc = None
    launch_stream = None
    try:
        if os.name == "nt":
            job = WindowsJob()
            proc, launch_stream = _start_gated_worker(cwd=cwd, env=env, options=options)
        else:
            proc = subprocess.Popen(
                argv, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, shell=False, **options)
        if job:
            # The worker cannot launch the executable until assignment succeeds.
            job.assign(proc)
            payload = (json.dumps({"argv": list(argv)}) + "\n").encode("utf-8")
            if len(payload) > 32768:
                raise OSError("Worker payload exceeds bound")
            proc.stdin.write(payload)
        proc.stdin.close()
    except OSError as exc:
        cleanup = _cleanup_process(proc, job)
        if launch_stream:
            launch_stream.close()
        return {"argv": [sanitize(x, redact_paths) for x in argv], "stdout": "", "stderr": "",
                "exit_code": None, "wrapper_exit_code": proc.returncode if job and proc else None,
                "target_started": False, "duration_seconds": time.monotonic() - started,
                "stdout_bytes": 0, "stderr_bytes": 0, "retained_bytes": 0,
                "timed_out": False, "output_limited": False, "cleanup_status": cleanup,
                "prompt_classification": "unknown", "infrastructure_error": sanitize(exc, redact_paths)}
    except BaseException:
        _cleanup_process(proc, job)
        if launch_stream:
            launch_stream.close()
        raise
    buffers = {"stdout": bytearray(), "stderr": bytearray()}
    counts = {"stdout": 0, "stderr": 0}
    lock = threading.Lock()
    exceeded = threading.Event()
    retained = 0

    def consume(name, stream):
        nonlocal retained
        try:
            while True:
                data = os.read(stream.fileno(), min(4096, byte_limit + 1))
                if not data:
                    return
                with lock:
                    counts[name] += len(data)
                    take = min(len(data), max(0, byte_limit - retained))
                    buffers[name].extend(data[:take])
                    retained += take
                    if sum(counts.values()) > byte_limit:
                        exceeded.set()
        except (OSError, ValueError):
            return

    threads = [threading.Thread(target=consume, args=(name, stream), daemon=True)
               for name, stream in (("stdout", proc.stdout), ("stderr", proc.stderr))]
    launch_status = bytearray()

    def consume_launch_status():
        try:
            launch_status.extend(launch_stream.read(1))
        except (OSError, ValueError):
            pass

    if launch_stream:
        threads.append(threading.Thread(target=consume_launch_status, daemon=True))
    timed_out = False
    deadline = started + timeout_seconds
    try:
        for thread in threads:
            thread.start()
        while True:
            if exceeded.is_set():
                break
            if proc.poll() is not None and not any(t.is_alive() for t in threads):
                break
            if time.monotonic() >= deadline:
                timed_out = True
                break
            time.sleep(0.01)
    finally:
        cleanup = _cleanup_process(proc, job, threads)
        if launch_stream and not threads[-1].is_alive():
            launch_stream.close()
    with lock:
        stdout = bytes(buffers["stdout"]).decode("utf-8", errors="replace")
        stderr = bytes(buffers["stderr"]).decode("utf-8", errors="replace")
        result_counts = dict(counts)
    import re
    prompt = bool(re.search(
        r"(?i)(?:enter (?:the )?(?:code|password)|device.?code|open (?:a |the )?browser|"
        r"\[y/n\]|\(y/n\)|press (?:enter|any key)|microsoft\.com/devicelogin)", stdout + "\n" + stderr))
    launch_error = None
    if job and launch_status != b"S":
        launch_error = ("Gated worker could not launch executable" if launch_status == b"F"
                        else "Gated worker did not confirm target launch")
    result = {"argv": [sanitize(x, redact_paths) for x in argv],
            "stdout": stdout, "stderr": stderr,
            "exit_code": None if launch_error else proc.returncode,
            "wrapper_exit_code": proc.returncode if job else None,
            "target_started": (True if not launch_error else False if launch_status == b"F" else None),
            "duration_seconds": time.monotonic() - started,
            "stdout_bytes": result_counts["stdout"], "stderr_bytes": result_counts["stderr"],
            "retained_bytes": retained, "timed_out": timed_out, "output_limited": exceeded.is_set(),
            "cleanup_status": cleanup, "prompt_classification": "detected-text" if prompt else "unknown",
            "infrastructure_error": launch_error}
    if oracle is not None:
        result["validation"] = oracle(result)
    result["stdout"] = sanitize(stdout, redact_paths)
    result["stderr"] = sanitize(stderr, redact_paths)
    return result


def _gated_worker(status_fd):
    # Only the trusted worker owns this channel; the target must not inherit it.
    os.set_inheritable(status_fd, False)
    try:
        payload = sys.stdin.buffer.readline(32769)
        if len(payload) > 32768 or not payload.endswith(b"\n"):
            return 2
        arguments = json.loads(payload)["argv"]
        if not isinstance(arguments, list) or not arguments or not all(isinstance(x, str) for x in arguments):
            return 2
        try:
            child = subprocess.Popen(arguments, stdin=subprocess.PIPE, stdout=sys.stdout, stderr=sys.stderr, shell=False)
        except OSError:
            os.write(status_fd, b"F")
            return 125
        child.stdin.close()
        os.write(status_fd, b"S")
    finally:
        os.close(status_fd)
    return child.wait()


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "--gated-worker":
        raise SystemExit(2)
    if os.name == "nt":
        import msvcrt
        status_fd = msvcrt.open_osfhandle(int(sys.argv[2]), os.O_WRONLY | os.O_BINARY)
    else:
        status_fd = int(sys.argv[2])
    raise SystemExit(_gated_worker(status_fd))
