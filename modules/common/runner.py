# This module runs an external command, streams its output line by line, and stops it when cancelled.

import subprocess
import threading


def run_command(command, output, cancel_event):
    # merge errors into normal output so they show in the output pane too
    process = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    )

    # watch for a cancel in the background, so a quiet command can still be stopped quickly
    def watch_cancel():
        while process.poll() is None:
            if cancel_event.wait(0.2):
                process.terminate()
                return

    threading.Thread(target=watch_cancel, daemon=True).start()

    # send each line to the output pane as it arrives
    for line in process.stdout:
        output(line.rstrip())

    return process.wait()
