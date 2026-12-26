# DFSha

If you keep a file on a single machine and that machine fails, you lose it.
**DFSha spreads each file over several machines so that does not happen:** it
cuts the file into blocks, keeps three copies of each block on different
machines and, when one goes down, the others rebuild the missing copies on
their own.

![A file being uploaded: its blocks travel to the machines](docs/terminal-map.png)

## Try it in one minute

You only need Git and Python 3.12 or later; no Docker and no database. The
first time, in PowerShell:

```powershell
git clone https://github.com/RiveroDeveloper/dfsha.git
cd dfsha
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

And to open it, every time:

```powershell
.venv\Scripts\python -m tui
```

On Linux or macOS it is the same, with `.venv/bin/python`. The window must be
at least 90 columns by 28 rows.

### What to do when it opens

![Home screen](docs/terminal-home.png)

1. **Press Enter** on *Show me how it works*. A seven-step tour uploads a file,
   turns a machine off, checks that the file is still whole, turns the NameNode
   off too and tries the permissions. Each step only needs Enter.
2. **Carry on by yourself.** Move with the arrows and press Enter, or click.
   The line under the buttons always says what Enter will do.
3. **Break something.** Go to a machine (`dn1` to `dn5`) or a NameNode (`nn1`,
   `nn2`) and press Enter to turn it off. Enter again turns it back on.
   With three copies, two machines can fail at once and everything can still be
   read. If you turn off a third one before the copies are rebuilt (about 6
   seconds), some blocks turn red: they were not deleted, and they come back
   when you turn on one of the machines that holds them.
4. **Upload a file of yours.** Drag it onto the window and press Enter.
5. **Type commands whenever you want**, without opening anything: they are the
   same as in the [CLI](#4-command-quick-reference). `help` explains them all.

| On the screen | What it is |
| --- | --- |
| `files` | The selected file and the blocks it was cut into. Enter moves to the next one. |
| `nn1`, `nn2` | The NameNodes. One is in charge and remembers where each block is; the other stands by. |
| `dn1` to `dn5` | The DataNodes, the machines that store the blocks. The numbers are the blocks of the selected file. |
| A moving number | A block travelling from one machine to another. |
| Red | Something is off. It is the only colour. |

![A machine turned off and its blocks copied again on the others](docs/terminal-failure.png)

A few commands to start with:

```text
ls
put "C:\my files\notes.txt" notes.txt
share notes.txt user:leo r
as leo
get /users/ana/notes.txt copy.txt
stop dn2
theme
quit
```

`as` switches between the two people of the demo, `ana` and `leo`; `theme`
switches between black and white (you can also open it with `--light`).

### What is real and what changes in this demo

The seven machines are seven real processes on your computer, with the same
code, REST and gRPC as the deployment. Turning one off kills its process. What
changes:

- Metadata is kept in a SQLite file instead of PostgreSQL.
- Times are short (4 s to give a machine up for lost, a 4 s lease for the
  NameNode) and blocks are 256 KB, so you can see everything in seconds.
- Transfers are slowed down on purpose, and the animation of a copy lasts just
  long enough to be seen. When each copy leaves and arrives is real.
- Everything is deleted when you quit. To keep data, use the
  [Docker demo](#local-demo-with-docker).

### Connect it to a cluster that is already running

```powershell
.venv\Scripts\python -m tui --namenodes http://localhost:8001,http://localhost:8002 --username demo-admin
```

It asks for the password and needs an administrator account. Machines can not
be turned off from there. With the Docker demo you will see the map, but
uploads and downloads only work from inside the Compose network, because the
DataNodes are not exposed to your computer.

## Documentation

- [Architecture](docs/ARCHITECTURE.md) and [API contract](docs/API.md)
- [NameNode REST API and security](docs/REST_API.md),
  [NameNode models](docs/NAMENODE_MODELS.md) and
  [PostgreSQL store](docs/POSTGRESQL.md)
- [DataNode](docs/DATANODE.md) and
  [gRPC block service](docs/GRPC_BLOCK_SERVICE.md)
- [Deployment on AWS](deploy/aws/README.md)

The system has NameNode services for the metadata, DataNodes for the blocks,
and a Python client with a library, a CLI and the interface above.

## Local demo with Docker

> **Development only; not safe for production.** This setup uses HTTP, gRPC
> without TLS and demo credentials, and does not encrypt the DataNode files on
> disk. Do not expose it to untrusted networks. TLS/mTLS, AES-256-GCM
> encryption and automatic PostgreSQL failover are still pending.

### 1. Requirements and start-up

You need Docker Desktop or Docker Engine with the `docker compose` plugin. Run
the following commands from the root of the repository.

In PowerShell:

```powershell
Copy-Item .env.example .env
docker compose config
docker compose up --build -d
docker compose ps
Invoke-RestMethod http://localhost:8001/health
Invoke-RestMethod http://localhost:8002/health
```

On Linux, macOS, WSL or Git Bash:

```sh
cp .env.example .env
docker compose config
docker compose up --build -d
docker compose ps
curl --fail http://localhost:8001/health
curl --fail http://localhost:8002/health
```

Wait until the services show as `running`/`healthy` in `docker compose ps`. The
first build downloads images and may take a while. The demo account set in
`.env.example` is `demo-admin`; its password is
`local-demo-password-do-not-use`. The local demo works without changing those
values. **Do not use these credentials outside this demo.** If you change
`ADMIN_USER` or `ADMIN_PASSWORD` in `.env`, use the new values in the examples
of this guide.

To check right away an upload and download of more than one block:

```sh
docker compose exec -T client python -m scripts.smoke_test
```

The smoke test logs in with the variables of `.env`, uploads and downloads a
file, and checks that the bytes and the SHA-256 match.

### 2. Start the interactive CLI

Open a terminal with a TTY at the root of the repository:

```sh
docker compose exec -it client python -m client.cli --username demo-admin shell
```

Type the password when the CLI asks for it. The session stays logged in until
you type `logout` or `exit`; it is not asked again for each operation. In the
session, type `help` to see the help and `exit` to leave. Relative remote paths
are resolved from the directory shown in the prompt (for example,
`dfsha:/users/demo-admin$`). `cd` changes that directory; `cd` with no argument
goes back to the user's home.

### 3. Try the CLI commands

`put` needs the local file to exist inside the `client` container. To create a
test file in the container's `/tmp` directory, run in another terminal:

```sh
docker compose exec -T client python -c "from pathlib import Path; Path('/tmp/demo.txt').write_text('DFSha test file\n')"
```

This local file, `/tmp/demo.txt`, is the content that `put` will upload.
`touch empty.txt`, on the other hand, creates an empty remote DFSha file in the
current remote directory; it does not create or prepare `/tmp/demo.txt`.

Now run this sequence inside the interactive session, after the `dfsha:...$`
prompt:

```text
help
pwd
ls
mkdir -p practice
cd practice
touch empty.txt
stat empty.txt
put /tmp/demo.txt upload.txt
put /tmp/demo.txt upload.txt --overwrite
ls
get upload.txt /tmp/downloaded.txt
mv upload.txt renamed.txt
acl renamed.txt
group team --create
group team --add demo-admin
group team
group team --remove demo-admin
group team --add demo-admin
acl renamed.txt group:team rw
share renamed.txt group:team r
lock renamed.txt --mode exclusive --ttl 60
```

The first `put` must show a JSON result with `"status": "committed"` and create
`upload.txt` in the current remote directory. The second one uploads the same
content again, this time asking explicitly to replace the existing file. `ls`
must show `upload.txt`; after `mv`, it must show `renamed.txt`. If `get`
answers `FILE_NOT_FOUND`, check that the previous `put` showed
`"status": "committed"` and that `ls` lists the file. If your image does not
show the result of `put`, rebuild and recreate the client with
`docker compose build client` and `docker compose up -d --no-deps client`, open
the shell again and repeat the test.

`lock` prints a JSON object with a `lock_id`. Copy that value and use it to
release the lock:

```text
unlock PASTE_THE_LOCK_ID_HERE
```

Continue the test and clean up the remote files and directories:

```text
rm empty.txt
rm renamed.txt
cd ..
rmdir practice
mkdir -p temporary/subdirectory
touch temporary/subdirectory/file.txt
rmdir -r temporary
exit
```

The downloaded file is at `/tmp/downloaded.txt` inside the container. To copy
it back to the current directory of the host, once outside the CLI:

```sh
docker compose cp client:/tmp/downloaded.txt ./downloaded.txt
```

In PowerShell, create the test file on your computer and copy it to the
container:

```powershell
Set-Content -NoNewline .\demo.txt "DFSha test file"
docker compose cp .\demo.txt client:/tmp/demo.txt
```

After `exit`, get the download back with:

```powershell
docker compose cp client:/tmp/downloaded.txt .\downloaded.txt
```

To try authentication and API keys, open the shell again and run these commands
in the interactive session:

```text
apikey create test-key
apikey list
apikey revoke PASTE_THE_KEY_ID_HERE
logout
login
```

`apikey create` returns an identifier and a secret: use the identifier to revoke
the key, and keep the secret only if you want to try a session with
`--api-key`. When you type `login`, the CLI asks for the user and password
again.

### 4. Command quick reference

These commands are typed inside the interactive session. Arguments in square
brackets are optional; `LOCAL` is a path in the container and `REMOTE` a path in
DFSha.

| Command | What it does | Example |
| --- | --- | --- |
| `help`, `exit` (`quit`) | Shows the help; ends the session. | `help` |
| `login`, `logout` | Starts or ends the session's authentication. `login` asks for the user and password again. | `logout` and then `login` |
| `pwd`, `ls [PATH]`, `cd [PATH]` | Shows the directory, lists entries and navigates. `cd` with no path goes home. | `ls`, `cd practice` |
| `stat PATH` | Shows the metadata of a file or directory. | `stat report.txt` |
| `mkdir [-p] PATH` | Creates a directory; `-p` also creates its parents. | `mkdir -p projects/dfs` |
| `touch PATH` | Creates an empty remote file. | `touch empty.txt` |
| `rmdir [-r] PATH` | Deletes an empty directory; `-r` deletes it recursively. | `rmdir projects` |
| `rm PATH` | Deletes a remote file. | `rm empty.txt` |
| `mv SOURCE TARGET` | Moves or renames a remote path. | `mv old.txt new.txt` |
| `put LOCAL REMOTE [--overwrite]` | Uploads a file from the client container. | `put /tmp/demo.txt demo.txt` |
| `get REMOTE LOCAL` | Downloads a file to the client container. | `get demo.txt /tmp/demo.txt` |
| `acl PATH` | Shows the ACL. | `acl report.txt` |
| `acl PATH SUBJECT PERMISSION` | Updates the ACL. Permissions: `r`, `rw`, `none`. | `acl report.txt user:ana r` |
| `share PATH SUBJECT PERMISSION` | Alias to grant or revoke access through the ACL. | `share report.txt group:team rw` |
| `lock PATH [--mode shared\|exclusive] [--ttl SECONDS]` | Takes a lock; keep the `lock_id` it returns. | `lock report.txt --mode exclusive --ttl 60` |
| `unlock LOCK_ID` | Releases that lock. | `unlock COPIED_ID` |
| `group NAME --create` | Creates a group. | `group team --create` |
| `group NAME [--add USERS...] [--remove USERS...]` | Shows a group or changes its members. The users must exist. | `group team --add demo-admin` |
| `apikey create [NAME]` | Creates an API key; keep the secret, because it is not shown again. | `apikey create laptop` |
| `apikey list` | Lists the API keys and their identifiers. | `apikey list` |
| `apikey revoke KEY_ID` | Revokes an API key by its identifier. | `apikey revoke COPIED_ID` |

The transfer commands tell the disk of the host from the one of the container:
`put` reads the file inside `client`, and `get` writes there.
`docker compose cp` moves files between the two. `touch` creates a new empty
file; to replace a file when uploading it, use `put ... --overwrite`. The CLI
has no random in-place writes: the write model is WORM, that is, the whole file
is replaced.

To try the administrative commands, use `group team --create` before adding
members or giving permissions to the group. The demo only creates the
administrator user; `group ... --add` needs every user to exist already.
`apikey create` shows the secret when it creates it: do not share it or paste it
in repositories.

### 5. Run one command without opening the shell

You can also run a command in a separate process. Put the global options before
the command:

```sh
docker compose exec client python -m client.cli --username demo-admin ls /users/demo-admin
docker compose exec client python -m client.cli --username demo-admin mkdir /users/demo-admin/test
```

Each process asks for the password again. To avoid logging in for every
operation, use the `shell` mode. You can also authenticate with an API key, with
the global option `--api-key` before the command.

## Python library

The client also offers ranged reads and sequential WORM writes:

```python
from client import DFShaClient

client = DFShaClient("http://namenode1:8000")
try:
    client.login("demo-admin", password)
    with client.open("/users/demo-admin/file.txt", lock="shared") as remote_file:
        remote_file.seek(1024)
        data = remote_file.read(256)

    with client.open("/users/demo-admin/generated.bin", "wb") as remote_file:
        remote_file.write(b"first part")
        remote_file.write(b" and second part")
finally:
    client.http.close()
```

`open()` in read mode fetches only the requested ranges. `open(..., "wb")` keeps
the bytes temporarily and uploads a complete version when it closes. Random
in-place changes are not supported. To upload or download a whole local file,
use `put_file()` and `get_file()`.

## Topology, logs and shutdown

The demo uses 1 MiB blocks, replication factor 3, a write quorum of two replicas
and five DataNodes. The services share a private Compose network, so the client
is best run inside the `client` service. NameNodes and DataNodes write their
application events to the Docker logs. Each message has a date, service and
level; `WARNING` is shown in yellow, `ERROR` in red and informational messages
in cyan when the terminal supports colours. Successful health checks are shown;
only successful heartbeats and block reports are hidden, since they are frequent
traffic between nodes. If you still see lines like `httpx: HTTP Request ...
heartbeat ... 200 OK`, update and recreate the containers with the current
version of the code:

```sh
docker compose up --build -d namenode1 namenode2 datanode1 datanode2 datanode3 datanode4 datanode5
```

This command keeps the volumes. Do not use `docker compose down -v` to update.
In the `client` service, the interactive shell prints its own text directly to
the terminal; its messages are not logs of a long-running service.

### Check that the components are up

From the root of the repository, look at the state of every service:

```sh
docker compose ps
```

Look for `Up ... (healthy)` on the NameNodes, DataNodes and PostgreSQL. If a
service is `unhealthy`, `exited` or restarting, inspect its own logs with the
examples below. The logs of `namenode1` and `namenode2` also show
`GET /health ... 200`; each DataNode periodically shows `Health OK` with the free
space and the number of blocks. PostgreSQL does not print every successful
`pg_isready`: its `healthy` state appears in `docker compose ps`.

### Read logs one by one or by group

`--follow` keeps the view open; leave with `Ctrl+C`. `--tail=100` shows up to 100
earlier lines per service before following the new messages. Choose a single
service to isolate it:

```sh
docker compose logs --follow --tail=100 namenode1
docker compose logs --follow --tail=100 namenode2
docker compose logs --follow --tail=100 datanode1
docker compose logs --follow --tail=100 postgres-primary
docker compose logs --follow --tail=100 postgres-replica
```

To watch a group, pass several service names:

```sh
docker compose logs --follow --tail=100 namenode1 namenode2
docker compose logs --follow --tail=100 datanode1 datanode2 datanode3 datanode4 datanode5
docker compose logs --follow --tail=100 postgres-primary postgres-replica
```

To inspect every component of the demo at once:

```sh
docker compose logs --follow --tail=100
```

To look mainly for errors and important events on Linux, macOS, WSL or Git Bash,
leave the stream open and filter the messages:

```sh
docker compose logs --follow --tail=200 namenode1 namenode2 datanode1 datanode2 datanode3 datanode4 datanode5 | grep --line-buffered -Ei 'WARNING|ERROR|CRITICAL|dead|replic|stored block|failed|UNAVAILABLE'
```

In PowerShell, to check the recent messages without leaving the stream open:

```powershell
docker compose logs --tail=300 namenode1 namenode2 datanode1 datanode2 datanode3 datanode4 datanode5 |
    Select-String -Pattern 'WARNING|ERROR|CRITICAL|dead|replic|stored block|failed|UNAVAILABLE'
```

You can test the detection of a failure by stopping a DataNode:

```sh
docker compose stop datanode1
docker compose logs --follow namenode1 namenode2
docker compose start datanode1
```

Successful heartbeats and block reports are left out to reduce noise; successful
health checks, HTTP errors and failure warnings do appear. When a DataNode stores
a block, its logs show `Stored block` with the ID and size. If it rejects a
replica, look for `WARNING` or `ERROR` and check the address and port in the
error. Detection and repair take time. PostgreSQL has a hot-standby replica, but
both NameNodes connect to the primary: automatic promotion and the change of DSN
are not implemented. Manual promotion is described in
[POSTGRESQL.md](docs/POSTGRESQL.md).

To shut the demo down and keep the data:

```sh
docker compose down
```

**Do not run `docker compose down -v` if you want to keep the state:** that
command deletes the volumes with the PostgreSQL data and the blocks.

## Tests and lint

With Python 3.12 or later and the dependencies installed in the local
environment:

```sh
python -m pytest -q
python -m ruff check client scripts/smoke_test.py server/nodes/namenode/api/routes/files.py server/nodes/namenode/api/routes/groups.py server/nodes/namenode/api/schemas.py server/nodes/namenode/tests/test_api.py
python -m unittest discover -s client/tests
```

The tests that need PostgreSQL read the `POSTGRES_TEST_DSN` variable. Without it,
pytest marks them as skipped, which is why you may see a summary like
`55 skipped`. You do not need to create another database or publish the
PostgreSQL port: Compose already starts `postgres-primary`, and `namenode1` is
connected to its private network. Run the suite from that container to use the
same PostgreSQL database:

```sh
docker compose exec -T namenode1 sh -lc 'POSTGRES_TEST_DSN="$POSTGRES_DSN" python -m pytest -q'
```

The command reuses, inside the container, the DSN the NameNode works with,
without copying the password to the terminal or exposing PostgreSQL to the host.
The tests create an isolated temporary schema in that database and delete it when
they finish; do not point `POSTGRES_TEST_DSN` to a production database. Do not
run this command while someone else is using the demo.

The `client` container is not connected to the private PostgreSQL network, and
Compose does not publish that port, so `localhost:5432` does not work from your
computer.

## Security and deployment

The Compose setup is a local integration environment, not a production
installation. TLS for HTTP/gRPC, mTLS, AES-256-GCM encryption, cloud firewall
rules and automatic PostgreSQL failover are still pending. There is a base
infrastructure with Terraform for AWS and RDS in
[deploy/aws/README.md](deploy/aws/README.md); it opens no services to the
Internet and is not a production-ready deployment while TLS/mTLS is pending.
