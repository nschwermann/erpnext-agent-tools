"""Run a command in a pty and record (seconds, text) chunks to a JSON cast."""
import json, os, pty, sys, time, select
cmd, out = sys.argv[2:], sys.argv[1]
pid, fd = pty.fork()
if pid == 0:
    os.environ["COLUMNS"], os.environ["LINES"] = "110", "34"
    os.execvp(cmd[0], cmd)
start, events = time.time(), []
while True:
    try:
        r, _, _ = select.select([fd], [], [], 0.1)
        if r:
            data = os.read(fd, 4096)
            if not data: break
            events.append([round(time.time() - start, 3), data.decode("utf-8", "replace")])
    except OSError:
        break
os.waitpid(pid, 0)
json.dump(events, open(out, "w"))
print(f"{len(events)} chunks, {events[-1][0] if events else 0}s")
