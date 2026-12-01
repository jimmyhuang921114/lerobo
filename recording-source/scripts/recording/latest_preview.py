"""Process only the newest preview; never make robot control wait for a viewer."""
import queue
import threading


class LatestPreview:
    def __init__(self, callback):
        self.callback = callback
        self.pending = queue.Queue(maxsize=1)
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._run, name='camera-preview-focus', daemon=True)
        self.thread.start()

    def submit(self, *args, **kwargs):
        if self.stopped.is_set():
            return
        if kwargs.get('observation') is not None:
            kwargs['observation'] = kwargs['observation'].copy()
        try:
            self.pending.put_nowait((args, kwargs))
        except queue.Full:
            try:
                self.pending.get_nowait()
            except queue.Empty:
                pass
            try:
                self.pending.put_nowait((args, kwargs))
            except queue.Full:
                pass

    def _run(self):
        while not self.stopped.is_set():
            try:
                args, kwargs = self.pending.get(timeout=.1)
            except queue.Empty:
                continue
            try:
                self.callback(*args, **kwargs)
            except Exception as exc:
                print(f'Preview/focus failed: {exc}', flush=True)
                self.stopped.set()

    def close(self):
        self.stopped.set()
        self.thread.join(timeout=2)
