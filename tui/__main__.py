"""Opens the interface: ``python -m tui``.

With no options it starts a demo cluster on this computer. With ``--namenodes``
it connects to a cluster that is already running, for example the Compose one.
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys

from tui.cluster import LocalCluster, ensure_stubs


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m tui", description="See a DFSha cluster at work")
    parser.add_argument("--namenodes", help="comma-separated URLs of a running cluster")
    parser.add_argument("--username", help="administrator account of that cluster")
    parser.add_argument("--light", action="store_true", help="black on white instead of white on black")
    args = parser.parse_args()

    if sys.version_info < (3, 12):
        parser.error("Python 3.12 or later is needed")
    ensure_stubs()  # before anything imports the client
    import secrets

    from tui.app import DfshaApp
    from tui.monitor import Monitor
    from tui.session import Session

    cluster = None
    if args.namenodes:
        urls = [url.strip().rstrip("/") for url in args.namenodes.split(",") if url.strip()]
        username = args.username or input("Username: ").strip()
        password = os.getenv("DFSHA_PASSWORD") or getpass.getpass("Password: ")
        problem = _check(urls, username, password)
        if problem:
            print(problem, file=sys.stderr)
            return 1
        monitor = Monitor(_names(urls), (username, password), interval=1.0)
        session = Session(monitor, {username: password})
    else:
        cluster = LocalCluster()
        monitor = Monitor(cluster.urls, cluster.admin, interval=0.15)
        users = {name: secrets.token_urlsafe(12) for name in ("ana", "leo")}
        session = Session(monitor, users, cluster)
    app = DfshaApp(monitor, session, light=args.light)
    try:
        app.run()
    finally:
        session.close()
        if cluster is not None:
            cluster.close()
    if app.failure:
        print(app.failure, file=sys.stderr)
        return 1
    return app.return_code or 0


def _names(urls: list[str]) -> dict[str, str]:
    """Names each URL as the node calls itself, or by its position if it is down."""
    import httpx

    names: dict[str, str] = {}
    for i, url in enumerate(urls, start=1):
        try:
            name = httpx.get(f"{url}/v1/ha/status", timeout=3).json()["node_id"]
        except (httpx.HTTPError, ValueError, KeyError):
            name = f"nn{i}"
        names[name if name not in names else f"{name}#{i}"] = url
    return names


def _check(urls: list[str], username: str, password: str) -> str | None:
    """Why this account cannot watch the cluster, or None if it can."""
    from client import AuthenticationError, DFShaClient, DFShaError

    client = DFShaClient(urls, timeout=5, max_retries=0)
    try:
        client.login(username, password)
        client.http.request("GET", "/v1/admin/cluster", params={"limit": 1})
    except AuthenticationError as error:
        if error.status_code == 403:
            return f"{username} is not an administrator, and only one can see the whole cluster."
        return "The username or the password is wrong."
    except DFShaError as error:
        return f"Could not open the cluster: {error}"
    finally:
        client.http.close()
    return None


if __name__ == "__main__":
    raise SystemExit(main())
