"""`agentcake serve` with a watch on its threads, for tests/cake_server.py (WATCHED): a thread of its own takes the
stacks of serve's threads every so many seconds, and another writes them to a file.

    python3 -I tests/serve_watch.py <file> <every so many seconds> <agentcake/__main__.py> serve [...]

After it starts the two threads, __main__.py runs as a script with the command line after it (runpy), as
bin/agentcake runs it.

The taking thread takes them with sys._current_frames(), which runs under the GIL, so it never reads the state of a
thread that is ending. The frames it returns stay whole while they are walked, also those of a thread that ends
meanwhile; the walk lets other threads run, so the stacks of the threads are not all of one instant. faulthandler's
own watchdog (dump_traceback_later) read the threads' states without the GIL: a request's thread that ended meanwhile
crashed serve on Windows and left the watchdog spinning on macOS (12/13).

The writing thread writes a line MARK, with when (time.time()), for every time the stacks were taken, and after them
the stacks taken last. Python lets go of the GIL while the file system writes. On GitHub's Windows machines the file
system stalls now and then, for half a minute to a few minutes (12/7): a write held up there holds up the writing
thread alone, not serve and not the taking. The next write has a line for every time the stacks were taken
meanwhile, then the last stacks; only those and the times are kept until then. The file is made before serve runs
(CakeServer.start); this adds to it.
"""
import runpy
import sys
import threading
import time

MARK = "Timeout ({:.3f})!\n"  # the line before stacks, with when they were taken: the form faulthandler wrote


def stacks():
    """The stacks of this process's threads, most recent call first, as faulthandler writes them."""
    names, lines = {thread.ident: thread.name for thread in threading.enumerate()}, []
    for ident, frame in sys._current_frames().items():
        lines.append(f"Thread {ident:#x} {names.get(ident)!r} (most recent call first):")
        while frame is not None:
            code, line, frame = frame.f_code, frame.f_lineno, frame.f_back
            lines.append(f"  File {code.co_filename!r}, line {line} in {code.co_name}")
    return "\n".join(lines + [""])


class Watch:
    """Takes the stacks every `every` seconds (take()) and writes them to the file `path` (write()), each in a daemon
    thread of its own (start())."""

    def __init__(self, path, every):
        self.path, self.every = path, every
        self.taken, self.last = [], ""  # when the stacks were taken since the last write, and the last of them
        self.changed = threading.Condition()

    def take_once(self):
        when, text = time.time(), stacks()
        with self.changed:
            self.taken.append(when)
            self.last = text
            self.changed.notify()

    def write_once(self, f):
        """Writes to f, an open file, what was taken since the last write, once something was."""
        with self.changed:  # held only to take what is new: never while f is written
            self.changed.wait_for(lambda: self.taken)
            taken, last, self.taken = self.taken, self.last, []
        f.write("".join(MARK.format(when) for when in taken) + last)
        f.flush()

    def take(self):
        while True:
            time.sleep(self.every)
            self.take_once()

    def write(self):
        with open(self.path, "a", encoding="utf-8") as f:
            while True:
                self.write_once(f)

    def start(self):
        for target, name in ((self.take, "cake-test-watch"), (self.write, "cake-test-watch-write")):
            threading.Thread(target=target, name=name, daemon=True).start()


def main(argv):
    path, every, script = argv[1], float(argv[2]), argv[3]
    Watch(path, every).start()
    sys.argv[:] = argv[3:]
    runpy.run_path(script, run_name="__main__")


if __name__ == "__main__":
    main(sys.argv)
