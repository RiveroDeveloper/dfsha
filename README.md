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
   same as in the [CLI](docs/DOCKER.md#4-command-quick-reference). `help` explains them all.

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
  [Docker demo](docs/DOCKER.md).

### Connect it to a cluster that is already running

```powershell
.venv\Scripts\python -m tui --namenodes http://localhost:8001,http://localhost:8002 --username demo-admin
```

It asks for the password and needs an administrator account. Machines can not
be turned off from there. With the Docker demo you will see the map, but
uploads and downloads only work from inside the Compose network, because the
DataNodes are not exposed to your computer.

## How it works

```text
              1. where do the blocks go?
  ┌────────┐ ───────────────────────────► ┌───────────┐  lease   ┌───────────┐
  │ Client │                              │ NameNode  │ ◄──────► │ NameNode  │
  └────────┘ ◄─────────────────────────── │ in charge │          │ in reserve│
      │        2. these three machines    └───────────┘          └───────────┘
      │                                         ▲
      │ 3. the block                            │ heartbeats and block reports
      ▼                                         │
  ┌────────────┐   copy   ┌────────────┐   copy   ┌────────────┐
  │ DataNode 1 │ ───────► │ DataNode 2 │ ───────► │ DataNode 3 │
  └────────────┘          └────────────┘          └────────────┘
```

**Saving a file.** The client asks the NameNode where to put the file. The
NameNode picks three machines for each block, favouring those with more free
space, and signs a permit for each one. The client sends the block to the first
machine only; that one passes it on to the second while it is still receiving
it, and the second to the third. The file becomes visible once every block has
at least two confirmed copies, so nobody ever sees half a file.

**When a machine fails.** Every machine sends a heartbeat to the NameNode. If
one goes silent, the NameNode looks up which blocks lost a copy and orders
another machine that has them to copy them again.

**When the NameNode fails.** The one in charge holds a lease that it keeps
renewing. If it stops, the one in reserve takes over with a higher term number,
and the DataNodes ignore any order that carries an older one. Block locations
are not stored: the new NameNode rebuilds them from what each machine reports.

**Checking the data.** Every block carries its SHA-256, which is checked when it
is written and when it is read. A damaged copy is deleted and rebuilt from a
healthy one.

| Part | Built with |
| --- | --- |
| NameNode | Python, FastAPI (REST), PostgreSQL, or SQLite on a single machine |
| DataNode | Python, gRPC with streaming |
| Security | Argon2 passwords, JWT, HMAC-signed block permits, users, groups and ACLs |
| Interface | Textual |
| Deployment | Docker Compose, Terraform for AWS |

### What is not done yet

- Encryption: neither the connections (TLS, mutual TLS) nor the blocks on disk
  (AES-256-GCM) are encrypted. Do not use it with sensitive data.
- Two-factor login: designed, but the server does not have it.
- PostgreSQL has a replica, but promoting it is a manual step.
- Files are replaced as a whole; they can not be edited in place.

## Documentation

- [Running it with Docker](docs/DOCKER.md): the full cluster with PostgreSQL, the
  command-line client, the Python library and the logs
- [Architecture](docs/ARCHITECTURE.md): design decisions, and what is built
- [API contract](docs/API.md) and [NameNode REST API](docs/REST_API.md)
- [DataNode](docs/DATANODE.md) and [gRPC block service](docs/GRPC_BLOCK_SERVICE.md)
- [NameNode models](docs/NAMENODE_MODELS.md) and [PostgreSQL store](docs/POSTGRESQL.md)
- [Deployment on AWS](deploy/aws/README.md)

## Tests

```powershell
.venv\Scripts\python -m pytest -q
```

They take about three minutes. The ones that need PostgreSQL are skipped unless
you [run them with Docker](docs/DOCKER.md#postgresql-tests).
