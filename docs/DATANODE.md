# DataNode: what it does and what is pending

## 1. Current capabilities

### Data plane (gRPC)

- **Pipeline writes (`WriteBlock`)**
  - Receives blocks as a stream from clients or other DataNodes.
  - Forwards the chunks to the next node of the `pipeline` while receiving them.
  - Isolates downstream nodes that are down (`failed_downstream`) without
    affecting the local copy.
  - Checks the SHA-256 of the received bytes against the header before keeping
    the file.
  - Moves the temporary file (`.tmp`) to the final block (`.dat`) atomically and
    writes a `.sha256` sidecar with the size and hash.
- **Ranged reads (`ReadBlock`)**
  - Reads any `offset` and `length` without loading the whole block in memory.
  - Checks the SHA-256 when the whole block is read.
- **Block and health queries (`StatBlock`, `Health`)**
  - `StatBlock` returns the size and checksum of a local block without its bytes.
  - `Health` reports the state (`ok`/`degraded`), free disk space and number of
    blocks.
- **Token authentication (`BlockTokenInterceptor`)**
  - Validates the HMAC tokens (`x-block-token`) signed by the NameNode on every
    block call, including their expiry and allowed operation.
- **Directed replication (`replicate_block_to_node`)**
  - Acts as a gRPC client to stream a local block to another DataNode when the
    NameNode orders it.

### Control plane and local storage (REST)

- **Registration (`POST /v1/nodes/register`)**
  - Reads the real capacity and free space of the disk (`shutil.disk_usage`).
  - Publishes separate addresses for other DataNodes (`internal_addr`) and for
    clients (`public_addr`).
  - Takes the heartbeat and report intervals assigned by the NameNode.
- **Heartbeats and commands (`POST /v1/nodes/heartbeat`)**
  - Sends periodic heartbeats with the free and used space.
  - Receives and runs `delete` and `replicate` orders.
- **Leadership fencing by `term`**
  - Discards commands from older terms, which protects it from stale leaders.
  - When it sees a newer term, it updates its own and sends a full block report
    at once, so the new leader can rebuild the replica map in memory.
- **Disk inventory (`scan_blocks`, `POST /v1/nodes/block-report`)**
  - Scans final `.dat` files only, ignoring `.tmp` transfers and `.sha256` files.
  - Sends the full inventory of replicas periodically.
- **Real-time notifications**
  - Sends `POST /v1/nodes/block-received` when a gRPC write succeeds.
  - Sends `POST /v1/nodes/block-corrupt` when a read or integrity check fails,
    and deletes the damaged local copy.
  - Keeps an in-memory outbox with a retry loop (`outbox_flush_loop`) for short
    network cuts.
- **Idempotent deletion (`delete_block`)**
  - Removes the `.dat`, `.sha256` and any leftover `.tmp` file, and does not fail
    if the block was already gone.

## 2. Pending

### Encryption at rest (AES-256-GCM)

Blocks are currently stored unencrypted. The design is:

- `DATANODE_MASTER_KEY`: 32 random bytes encoded in Base64.
- One key per block, derived with HKDF-SHA256 from the `block_id`.
- AES-256-GCM with a fresh random 96-bit nonce before writing the `.dat` file.
- A versioned header with magic, version, nonce, plaintext size and GCM tag.
- Tag validation on every read; on failure, answer `DATA_LOSS`, notify
  `block-corrupt` and delete the damaged copy.

### Encryption in transit (TLS/mTLS)

gRPC currently uses insecure channels, and HTTP has no mutual certificates. The
design is:

- TLS on the gRPC server (`grpc.ssl_server_credentials`).
- Mutual TLS between DataNodes, validated against the cluster's certificate
  authority.
- Validation of the NameNode certificates against that same authority.

### Active transfer metric (`active_transfers`)

Count the open read and write streams and send them in the heartbeat
([API.md](API.md), Section 7), so the NameNode can balance the load better.

### Background scrubber (optional)

A task that periodically checks the SHA-256 and GCM tag of the blocks on disk, to
find silent corruption before a client reads the block.
