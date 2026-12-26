"""Runs one NameNode or DataNode that ends together with the interface.

``python -m tui.child namenode`` or ``python -m tui.child datanode --id dn1 ...``.
The node itself is the normal one; this wrapper only watches the pipe it was
started with, so no process is left behind if the interface is closed or crashes.
"""
from __future__ import annotations

import os
import sys
import threading


def _exit_with_parent() -> None:
    while sys.stdin.buffer.read(1):
        pass
    os._exit(0)


def main() -> None:
    role = sys.argv.pop(1)
    threading.Thread(target=_exit_with_parent, daemon=True).start()
    if role == "namenode":
        import uvicorn  # noqa: F401  (loaded before the lease is taken, or it could expire)

        import server.nodes.namenode.api  # noqa: F401
        from server.nodes.namenode.__main__ import main as run
    else:
        from server.nodes.datanode.__main__ import main as run
    run()


if __name__ == "__main__":
    main()
