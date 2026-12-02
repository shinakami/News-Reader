"""Share slow-changing public reports between concurrent dashboard consumers."""
from concurrent.futures import Future
from functools import wraps
from threading import Lock
from time import monotonic


def shared_report(seconds):
    def decorate(fetch):
        lock, active, cache = Lock(), {}, {}

        @wraps(fetch)
        def read(*args, **kwargs):
            key = (args, tuple(sorted(kwargs.items())))
            with lock:
                cached = cache.get(key)
                if cached and cached[0] > monotonic():
                    return cached[1]
                pending = active.get(key)
                owner = pending is None
                if owner:
                    active[key] = pending = Future()
            if not owner:
                return pending.result()
            try:
                result = fetch(*args, **kwargs)
                if result:
                    with lock:
                        cache[key] = (monotonic() + seconds, result)
                pending.set_result(result)
                return result
            except BaseException as exc:
                pending.set_exception(exc)
                raise
            finally:
                with lock:
                    active.pop(key, None)
        return read
    return decorate
