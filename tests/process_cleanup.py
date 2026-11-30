"""Bounded child-process cleanup shared by concurrency regressions."""

def join_processes(processes, timeout=20):
    """Join children, then terminate/kill survivors so locks cannot leak."""
    for process in processes:
        process.join(timeout=timeout)
    survivors = [process for process in processes if process.is_alive()]
    for process in survivors:
        process.terminate()
    for process in survivors:
        process.join(timeout=5)
    for process in survivors:
        if process.is_alive():
            process.kill()
            process.join(timeout=5)
    return [process.exitcode for process in processes]
