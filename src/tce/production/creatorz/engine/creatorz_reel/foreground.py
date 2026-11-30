"""Stream reduced RGB frames to the same segmentation interpreter used by full exports."""

import os
from pathlib import Path
import subprocess
import sys
from threading import Timer

from PIL import Image


class ForegroundMasks:
    def __init__(self):
        self.process = None
        self.failed = False
        self.size = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        process = self.process
        if process is None:
            return
        self.process = None
        try:
            process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        process.stdout.close()

    def read(self, frame):
        from tce.settings import settings

        if self.failed:
            return None
        if self.size is None:
            # The model normalizes to a smaller square internally. Preserve aspect and reduce pipe traffic.
            scale = min(1.0, 480 / max(frame.size))
            self.size = tuple(max(1, round(side * scale)) for side in frame.size)
        image = frame.convert("RGB").resize(self.size, Image.Resampling.BILINEAR)
        try:
            if self.process is None:
                self.process = subprocess.Popen(
                    [
                        settings.production_creatorz_python or sys.executable,
                        "-u",
                        str(Path(__file__).resolve()),
                        str(self.size[0]),
                        str(self.size[1]),
                    ],
                    # Only the ONNX silhouette is used here. Compiling rembg's
                    # unused alpha-matting routines delays the first frame.
                    env={**os.environ, "OMP_NUM_THREADS": "2", "NUMBA_DISABLE_JIT": "1"},
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                )
            proc = self.process
            deadline = Timer(65, proc.kill)
            deadline.daemon = True
            deadline.start()
            try:
                proc.stdin.write(image.tobytes())
                proc.stdin.flush()
                raw = proc.stdout.read(image.width * image.height)
            finally:
                deadline.cancel()
            if len(raw) == image.width * image.height:
                return Image.frombytes("L", self.size, raw)
        except (OSError, ValueError):
            pass
        self.failed = True
        self.close()
        return None


def run():
    from rembg import new_session, remove

    size = tuple(int(v) for v in sys.argv[1:3])
    n = size[0] * size[1] * 3
    session = new_session("u2net_human_seg")
    while data := sys.stdin.buffer.read(n):
        if len(data) != n:
            break
        mask = remove(
            Image.frombytes("RGB", size, data),
            session=session,
            only_mask=True,
            post_process_mask=True,
        )
        sys.stdout.buffer.write(mask.convert("L").tobytes())
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    run()
