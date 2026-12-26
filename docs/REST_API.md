# NameNode REST API and security model

This document describes the REST layer of the NameNode
(`server/nodes/namenode/api/`), the authentication and access control flow, and
how block tokens authorise operations on the data plane. The full contract is in
[API.md](API.md).

## 1. Separation of responsibilities

- **The core.** `Namenode`, in `server/nodes/namenode/core.py`, holds the inode
  tree, weighted block placement, garbage collection, replication and permission
  checks. Its operations do not depend on HTTP or FastAPI.
- **The API layer** is a thin adapter: it receives the HTTP request, extracts the
  user from the token, calls the matching `Namenode` method, turns any
  `DfshaError` into the error format of `API.md`, and returns JSON.

The API serves two very different kinds of client.

### People, applications and the CLI

1. **Authentication (`/v1/auth/*`)**: `/register`, `/login` and `/apikeys`.
2. **Files and upload plan (`/v1/files/*`)**
   - `POST /v1/files/put`: the client asks to upload a file of a given size. The
     NameNode works out how many blocks it needs and answers with an upload plan:
     which DataNodes to send them to, and the HMAC tokens to write them.
   - `POST /v1/files/commit`: once the blocks are on the DataNodes, the client
     reports their hashes and the file becomes visible.
   - `GET /v1/files/get`: tells which DataNodes hold each block.
3. **Directory tree (`/v1/fs/*`)**: `ls`, `mkdir`, `rm`, `stat`, `mv`, `acl` and
   file locks.

### DataNodes (the internal control loop)

- `POST /v1/nodes/register`: a DataNode starts and announces its address and
  capacity.
- `POST /v1/nodes/heartbeat`: it is still alive and has this much space. The
  answer carries orders, such as deleting or replicating a block.
- `POST /v1/nodes/block-report`: the full list of blocks on its disk.
- `POST /v1/nodes/block-received`: a block was received and stored.
- `POST /v1/nodes/block-corrupt`: a local copy was damaged.

### Administration and monitoring

`/v1/admin/*`, `/v1/ha/*` and `/health` give the state of the cluster, its
capacity and which NameNode leads.

## 2. Module structure

```text
server/nodes/namenode/api/
├── app.py          # create_app(), middleware (X-Request-Id), exception handlers
├── deps.py         # current user from the JWT or API key, Namenode instance
├── schemas.py      # Pydantic models of requests and responses
└── routes/
    ├── auth.py     # /v1/auth/*
    ├── fs.py       # /v1/fs/*
    ├── files.py    # /v1/files/*
    ├── groups.py   # /v1/groups/*
    ├── nodes.py    # /v1/nodes/*
    ├── admin.py    # /v1/admin/* and /health
    └── ha.py       # /v1/ha/*
```

## 3. Authentication and security flow

There are two complementary levels:

1. **Users and the NameNode (control plane).** Who you are and which paths you may
   use, with a **JWT or an API key**.
2. **Blocks and the DataNodes (data plane).** Nobody can read or write blocks on a
   DataNode without the NameNode's authorisation, with **block tokens (HMAC)**.

### Step 1: register and log in

1. `POST /v1/auth/register` with
   `{"username": "ana", "password": "a-strong-password"}`. The NameNode hashes the
   password with **Argon2id**, never stores it in plain text, and creates
   `/users/ana` with `ana` as its owner.
2. `POST /v1/auth/login` with the same body. If the password matches, it returns a
   signed JWT with the subject, the role and an expiry time. Scripts can use an API
   key from `POST /v1/auth/apikeys` instead.

### Step 2: work on the file system

Every request carries `Authorization: Bearer <token>`.

1. A FastAPI dependency in `deps.py` checks the signature and expiry of the token
   and sets the current user before the endpoint runs.
2. The NameNode checks the permissions of the path:
   - `POST /v1/fs/mkdir` on `/users/ana/projects` works, because `ana` owns
     `/users/ana`.
   - The same call on `/users/carlos/secret` is refused with `403`, unless an ACL
     gives `ana` access or `ana` is an administrator.

### Step 3: upload a file

1. `ana` calls `POST /v1/files/put` with
   `{"path": "/users/ana/video.mp4", "size": 134217728}` (two blocks of 64 MiB).
   The NameNode checks the write permission, chooses a pipeline of DataNodes for
   each block and signs a **block token** for it with HMAC-SHA256. The token names
   the user, the block, the operation and when it expires.
2. The client opens a gRPC connection to the first DataNode of each pipeline and
   calls `WriteBlock` with the token in the `x-block-token` metadata. The DataNode
   validates it before accepting any byte, and answers `UNAUTHENTICATED` if it is
   invalid or expired.
3. The client calls `POST /v1/files/commit` with the SHA-256 of the blocks. The
   NameNode checks them against the confirmed replicas and publishes the file.

### Step 4: download a file

1. `GET /v1/files/get?path=/users/ana/video.mp4`, with the JWT in the header.
2. The NameNode checks the read permission and returns the list of blocks, the live
   DataNodes that hold each one, and a read token for each block.
3. The client calls `ReadBlock` on any of those DataNodes, which validates the
   token and streams the bytes.

## 4. Tests

The API is tested with an in-memory store and a simulated clock in
`server/nodes/namenode/tests/`, with no external infrastructure.
