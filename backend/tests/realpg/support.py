"""Helper shared by the real-PostgreSQL test modules (identical on both branches)."""
import threading
from concurrent.futures import ThreadPoolExecutor


def simultaneously(calls, timeout=30):
    """Run every zero-argument callable in its own thread, released together by a barrier so they start as nearly at once as Python allows. Each call
    should build its own TestClient, which gives it its own database connection. Returns the results in the order of `calls`."""
    gate = threading.Barrier(len(calls))

    def run(call):
        gate.wait(timeout=timeout)
        return call()
    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return list(pool.map(run, calls))
