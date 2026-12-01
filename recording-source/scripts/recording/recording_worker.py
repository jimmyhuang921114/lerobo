"""Ordered, bounded dataset writes independent of the motor-control loop."""
from concurrent.futures import Future
import queue
import threading


class RecordingWorker:
    def __init__(self, capacity=32):
        self.queue = queue.Queue()
        self.slots = threading.BoundedSemaphore(capacity)
        self.failure = None
        self.closed = False
        self.thread = threading.Thread(target=self._run, name='dataset-writer', daemon=True)
        self.thread.start()

    def check(self):
        if self.failure is not None:
            raise RuntimeError(f'錄製寫入失敗：{self.failure}') from self.failure

    def frame(self, callback, *args):
        self.check()
        if not self.slots.acquire(blocking=False):
            raise RuntimeError('錄製寫入速度不足，已停止本次錄製以避免漏幀。請降低負載後重試。')
        try:
            return self.submit(callback, *args, frame=True)
        except BaseException:
            self.slots.release()
            raise

    def submit(self, callback, *args, frame=False, cleanup=False, **kwargs):
        if self.closed:
            raise RuntimeError('Recording worker is closed')
        future = Future()
        self.queue.put((future, callback, args, kwargs, frame, cleanup))
        return future

    def _run(self):
        while True:
            job = self.queue.get()
            if job is None:
                return
            future, callback, args, kwargs, frame, cleanup = job
            try:
                if not cleanup:
                    self.check()
                future.set_result(callback(*args, **kwargs))
            except BaseException as exc:
                if self.failure is None:
                    self.failure = exc
                future.set_exception(exc)
            finally:
                if frame:
                    self.slots.release()

    def close(self):
        if not self.closed:
            self.closed = True
            self.queue.put(None)
            self.thread.join()
