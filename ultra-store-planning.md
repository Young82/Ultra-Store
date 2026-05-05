# Distributed Backup Network — Planning Document

> This document captures all design decisions made during the initial planning phase. It is intended to be used as context when resuming planning or beginning implementation with an AI assistant. Read it in full before asking questions — the decisions here are deliberate and have reasoning behind them.

---

## What This Project Is

A self-hosted, peer-to-peer file and photo backup system. Users install server software on their own hardware (a home PC, NAS, etc.) and connect their server to a small network of trusted friends and family who do the same. Each participant's data is distributed across the network in encrypted form, providing redundancy against hardware failure and connectivity issues — without relying on any commercial cloud service.

This is not a general-purpose cloud storage replacement. It is a resilience and backup system for a small circle of trusted people.

---

## Core Design Decisions

### 1. Storage model — erasure coding with dynamic k and m

Files are not simply mirrored. They are split using **erasure coding**: each file is divided into `k` data chunks and `m` parity chunks, distributed one chunk per node. Any `k` nodes can reconstruct the original file — the remaining `m` nodes can be offline simultaneously without data loss.

**k and m are derived automatically from the number of nodes:**

```
m = floor(n / 2)
k = n - m
```

This means the network always tolerates exactly 50% of nodes being offline. As the network grows, resilience scales proportionally — not capacity. This is a deliberate choice: participants value access and reliability over raw storage space.

| Nodes (n) | k (data) | m (parity) | Tolerate offline | Usable per user |
|-----------|----------|------------|------------------|-----------------|
| 1         | 1        | 0          | none             | 100% of disk    |
| 2         | 1        | 1          | 1 node           | 50% of disk     |
| 3         | 2        | 1          | 1 node           | 67% of disk     |
| 4         | 2        | 2          | 2 nodes          | 50% of disk     |
| 5         | 3        | 2          | 2 nodes          | 60% of disk     |
| 6         | 3        | 3          | 3 nodes          | 50% of disk     |

**Why uncapped m?** Capping m at a fixed value (e.g. 2) would mean that as the network grows, the proportion of failures tolerated shrinks. In a real friend network where nodes go offline at a roughly constant rate, uncapped m keeps availability constant regardless of network size. The 50% threshold is the single design constraint: keep at least half the nodes on most of the time, and the network is always accessible.

**Usable space does not grow with more nodes.** Each participant consistently gets roughly 50% of their allocated disk as usable space. What grows is resilience. Participants should understand this before joining.

### 2. Disk allocation — equal and unanimously agreed

All nodes in the network must allocate the same amount of disk space. This is set when the network is created and can only be changed by **unanimous agreement of all nodes**. Any node can block a change.

This eliminates quota accounting, variable chunk sizing, and rebalancing complexity — all of which arise in asymmetric systems.

**The n=1 special case:** With one node, there is no redundancy. The node allocates the agreed disk space but it is essentially local storage until a second node joins.

### 3. Encryption model — file contents encrypted, metadata plaintext

**File contents** are encrypted client-side before upload using a key derived from the user's password. The key never leaves the client device. Nodes store and serve ciphertext — they can never read file contents.

**Metadata** (file names, sizes, dates, folder structure) is stored in plaintext on nodes. This is a deliberate relaxation of a stricter zero-trust model, made because:

- The network consists of trusted friends and family
- Plaintext metadata allows nodes to manage the index intelligently
- It dramatically reduces client complexity (thin client model)
- It matches how most real-world trusted backup systems work

**Accepted tradeoff:** If a node is compromised or subpoenaed, file names and dates are exposed. File contents remain protected.

### 4. Architecture — thin client, smart nodes

The client (mobile app, desktop app) does as little work as possible. Heavy processing lives on the nodes.

**Client responsibilities:**
- Encrypt file contents before upload
- Decrypt file contents after download
- Hold the user's encryption key (never transmitted)
- Send upload requests to any reachable node
- Request file listings and downloads

**Node responsibilities:**
- Receive encrypted file blobs from clients
- Perform erasure coding (split into k+m chunks)
- Distribute chunks to peer nodes via node-to-node transfer
- Maintain and synchronise the shared file index
- Reconstruct files from chunks on download requests
- Serve reconstructed (still-encrypted) files to clients
- Handle rebalancing when nodes join or leave
- Manage network configuration and consensus

### 5. File index — stored on nodes, plaintext, node-managed

The index is a database of all files in the network, stored on every node. It is readable by nodes (plaintext metadata) but file contents remain encrypted.

Nodes are responsible for keeping the index consistent across the network. Concurrent write conflicts are resolved by nodes — the client does not participate in conflict resolution.

---

## Data Model

Four tables form the core schema. Every node runs this database locally and keeps it synchronised with peers.

### `users`
One row per person with an account on the network.

| Column | Type | Notes |
|--------|------|-------|
| `user_id` | UUID (PK) | Permanent identity, never changes |
| `username` | TEXT | Human-readable display name |
| `password_hash` | TEXT | Argon2 or bcrypt — for authentication |
| `created_at` | TIMESTAMP | |

User quota is not stored — it is derived at query time as the sum of the user's node contributions multiplied by the k/n efficiency ratio.

### `nodes`
One row per physical server. A user may have more than one node (e.g. a home PC and a NAS). There is no unique constraint on `user_id`.

| Column | Type | Notes |
|--------|------|-------|
| `node_id` | TEXT (PK) | WireGuard public key — permanent identity |
| `user_id` | UUID (FK) | Owner |
| `wg_private_ip` | TEXT | Stable WireGuard network address e.g. 10.0.0.3 |
| `display_name` | TEXT | e.g. "Alice's home PC" |
| `location_hint` | TEXT | Free text — "home", "office", "parents' house". Informational only, never enforced |
| `status` | ENUM | `active` / `leaving` / `suspended` |
| `last_seen_at` | TIMESTAMP | Updated by gossip heartbeat — used to detect offline nodes |
| `joined_at` | TIMESTAMP | When this node joined the network |
| `disk_allocated_bytes` | INTEGER | Must match the agreed network-wide allocation |

**Multi-node users:** A user with two nodes contributes twice the disk and receives twice the usable quota proportionally. Co-located nodes (same house, same router) are not independently resilient — if both go offline simultaneously the network counts two failures. This is accepted as a known limitation for a trusted friend network. The `location_hint` field gives other participants social visibility into co-location without technical enforcement.

### `files`
One row per file backed up. Metadata is plaintext. The file contents on disk are encrypted — only the owning client can decrypt them.

| Column | Type | Notes |
|--------|------|-------|
| `file_id` | UUID (PK) | Stable — survives renames |
| `user_id` | UUID (FK) | Owner |
| `filename` | TEXT | Original filename |
| `file_path` | TEXT | Original path on client device — preserves folder structure |
| `mime_type` | TEXT | e.g. `image/jpeg` — for browsing and filtering |
| `size_bytes` | INTEGER | Original unencrypted size |
| `content_hash` | TEXT | SHA-256 of original plaintext — used to verify reconstruction |
| `created_at` | TIMESTAMP | When first uploaded |
| `modified_at` | TIMESTAMP | Last modified date on client — for sorting |
| `deleted_at` | TIMESTAMP | NULL if active. Soft delete — chunks are reclaimed separately |
| `k_value` | INTEGER | k at time of upload — required for reconstruction even after network grows |
| `m_value` | INTEGER | m at time of upload |
| `version` | INTEGER | Increments on each update — used for conflict resolution |

`updated_at` is required on `files`, `chunks`, and `chunk_placements` — a timestamp updated on every write. This is the watermark that makes catch-up queries possible.

`k_value` and `m_value` are critical. When the network gains or loses nodes, k and m change — but files already encoded under old values must still be reconstructable. Storing these per file means reconstruction is always self-contained. A background re-stripe job updates these values after a network change completes.

### `chunks`
One row per chunk of each file. A file with k=2, m=1 produces 3 chunk rows. Chunks are immutable once written — only placements change.

| Column | Type | Notes |
|--------|------|-------|
| `chunk_id` | UUID (PK) | Permanent blob identifier |
| `file_id` | UUID (FK) | Which file this belongs to |
| `chunk_index` | INTEGER | Position in the stripe: 0 to k-1 are data chunks, k to k+m-1 are parity chunks |
| `is_parity` | BOOLEAN | True if parity chunk — redundant with chunk_index but explicit for clarity |
| `size_bytes` | INTEGER | Size of this chunk on disk |
| `chunk_hash` | TEXT | SHA-256 of the encrypted chunk blob — integrity check on retrieval |

### `chunk_placements`
One row per chunk per node. This is the only table that changes during rebalancing — chunks themselves are never rewritten. A chunk moving from one node to another is a status update and a row delete/insert here.

| Column | Type | Notes |
|--------|------|-------|
| `chunk_id` | UUID (PK, FK) | Composite primary key with node_id |
| `node_id` | TEXT (PK, FK) | WireGuard public key of the node holding this chunk |
| `status` | ENUM | `confirmed` — on disk and verified / `pending` — transfer in progress / `failed` — needs retry |
| `placed_at` | TIMESTAMP | When the chunk arrived on this node |
| `verified_at` | TIMESTAMP | Last time integrity was checked against chunk_hash |

The `status` field makes rebalancing recoverable. If a rebalance fails halfway through, `pending` rows identify exactly which transfers were in flight. On restart, the job resumes from pending transfers rather than starting over.

### How a download queries these tables

1. Look up `files` by `file_id` — get `k_value`, `m_value`, `content_hash`
2. Query `chunks` WHERE `file_id = ?` ORDER BY `chunk_index` — get all chunk IDs in reconstruction order
3. Query `chunk_placements` WHERE `chunk_id IN (...)` AND `status = 'confirmed'` — find which nodes hold confirmed chunks
4. Fetch any k confirmed chunks from reachable peer nodes
5. Verify each chunk against its `chunk_hash` before use
6. Run erasure decoding using `chunk_index` to reconstruct in correct order
7. Verify reconstructed file against `content_hash`
8. Stream encrypted file to client — client decrypts on device

### 6. Node governance — admin model

The network has two roles: admin and member.

**Admin** is held by one user — the person who created the network. Admin authority is tied to that user's account and expressed through their first registered node. If a user has multiple nodes, only their first node carries admin authority. This avoids any coordination logic between nodes about who speaks for the admin.

Admin can: approve new nodes joining, kick nodes from the network (forced exit), remove users, propose disk size changes, and transfer the admin role to another user.

Members can: upload and download their own files, view network status and node list, and trigger their own voluntary exit.

**Disk size changes remain unanimous.** This is the one operation where all members must confirm — because it directly affects everyone's hardware commitment. Admin can propose, but no one can be forced into a hardware change they didn't agree to.

**If the admin node goes offline:** Normal operations (uploads, downloads, browsing) continue unaffected. New nodes cannot join and forced removals cannot happen while admin is offline. Acceptable for a friend network.

**Admin node permanent loss:** If the admin's first node suffers permanent hardware failure without a prior transfer, admin authority is lost. Resolved socially — the admin should transfer their role before decommissioning their first node. Known limitation, not engineered around.

**Rationale:** This network is explicitly trusted. Making the founder the admin is honest about the actual trust relationship rather than pretending the system is trustless.

### 7. Node join flow

Adding a new node has four sequential phases. Each gates the next.

**Phase 1 — Invitation (out of band)**
The prospective node installs the software. On first run it generates a WireGuard keypair and displays an invite payload: public key, current IP, proposed display name, and location hint. This payload is shared with the admin out-of-band (message, QR code, in person). The admin verifies the node is reachable at the stated IP before proceeding.

**Phase 2 — Approval (admin only)**
The admin reviews the invite and approves with a single action. No polling of other nodes, no voting, no timeouts waiting for members to respond. On approval the admin broadcasts the decision and integration begins. Uploads pause at this point.

**Phase 3 — Integration**
All existing nodes add the new node as a WireGuard peer and assign it the next available private IP. The new node receives the full network config: all peer public keys and private IPs, the agreed disk allocation, current k/m values, and a full copy of the index database. The new node configures WireGuard, verifies connectivity to all peers, and writes its row to the nodes table with `status = 'pending'`.

**Phase 4 — Rebalance**
The admin node acts as rebalance coordinator. It processes files one at a time: fetches k existing chunks, reconstructs each file, re-encodes under the new k/m values, distributes new chunks across all n+1 nodes, and updates chunk_placements with `status = 'pending'` for new placements. As each transfer confirms against its chunk_hash, placements move to `confirmed`. Old placements no longer needed are deleted. Once all files have confirmed placements, the new node's status moves to `active`, the new k/m values are broadcast, and uploads resume.

**Downloads are never blocked** during any phase. The `k_value` and `m_value` on each file record mean existing files are always reconstructable under their original encoding while rebalancing proceeds.

**Rebalance cancellation:** If the coordinator (admin node) goes offline during rebalance, any active node can declare the rebalance cancelled after 30 minutes of coordinator silence. Cancellation means: delete all `pending` placements created during this rebalance, remove the new node's row from `nodes`, revert k/m to previous values, lift the upload pause. The old `confirmed` placements were never touched — rollback is purely additive cleanup. The network returns to exactly its prior state. The prospective node may attempt to join again when the admin is back online.

### 8. Node exit — rebalance before disconnect

**Voluntary exit:** The exiting node notifies the admin. The system checks that n-1 nodes still satisfies k+m — if not, exit is blocked until the network can safely absorb the loss. If viable: uploads pause, all chunks on the exiting node are redistributed across remaining nodes, the exiting node wipes its local data, and the network re-locks with updated k/m values.

**Forced exit (admin kick):** The admin broadcasts the kick decision, acts as rebalance coordinator to redistribute chunks away from the kicked node, then removes the kicked node from WireGuard config on all peers — revoking network access. The kicked node still holds encrypted chunk blobs locally but cannot read them. The rebalance ensures complete copies exist elsewhere before access is revoked.

Exit is blocked if the remaining nodes cannot satisfy the minimum k+m requirement.

### 8. Node-to-node communication — WireGuard

Nodes communicate over a **WireGuard** network. WireGuard is free, open-source software (built into the Linux kernel, available on Windows/macOS/iOS/Android). It provides:

- Encrypted tunnels between all nodes automatically
- Node identity via public/private keypairs (generated at first run)
- NAT traversal for most home network configurations
- A stable private IP address per node (e.g. 10.0.0.1, 10.0.0.2...) that never changes regardless of the node's real home IP

**Why this matters:** Home ISPs assign dynamic IP addresses. WireGuard's private IPs are stable — so all application-layer communication uses these fixed addresses. Real IP changes are handled invisibly by WireGuard underneath.

Each node's public key is its permanent identity. Adding a peer means sharing one public key. The node software configures WireGuard automatically — users never interact with it directly.

### 9. Node discovery — gossip protocol with manual fallback

Nodes use a **gossip protocol** to share and maintain peer address information:

- When a new node is added, its current IP and WireGuard public key are entered manually (accurate at that moment)
- Nodes share updated address information with each other organically during normal communication
- If a node's address becomes stale (e.g. IP changed and gossip hasn't propagated), users can intervene manually to correct it

No relay server is required. The network has no external dependencies for discovery.

**Limitation:** If all nodes go offline simultaneously, the network cannot reform automatically without a known bootstrap address. For a small friend network where at least one node is usually on, this is acceptable.

---

## Network Lifecycle States

### Forming
A new network is being created. One node initiates, proposes disk size and parity values, and invites others via a join token. All founding nodes must confirm before the network goes live. Minimum nodes to go live = k + m (at least 2 for any redundancy).

### Steady state
Normal operation. Clients upload encrypted files to any reachable node. Nodes handle erasure coding, distribution, and index updates. Clients request files by ID and decrypt locally on receipt.

### Config change
Any node proposes a change (disk size, parity scheme). All nodes are notified and must accept. If any node rejects or fails to respond within a timeout, the proposal is cancelled. If all accept, uploads pause, data is re-striped, and the new config locks in.

### Node joining
A prospective node shares its WireGuard public key with an existing member. All current nodes must unanimously accept. On acceptance, the new node is assigned a private IP, the network rebalances chunks to include the new node, and k/m values update automatically.

### Node exit
Described in section 7 above.

### Degraded
Fewer than k+m nodes are online. Reads still work if at least k nodes are reachable. Writes are blocked. The network heals automatically when offline nodes return. If a node appears permanently gone, remaining nodes initiate the node-exit flow.

---

## Upload and Download Flows

### Upload
1. Client encrypts file with user's personal key
2. Client sends encrypted blob + metadata to any reachable node
3. Node generates a file ID, splits blob into k+m chunks via erasure coding
4. Node distributes chunks to peer nodes (one per node) via WireGuard
5. Node updates the shared index across all nodes
6. Node confirms success to client

### Download
1. Client requests file by ID from any reachable node
2. Node looks up chunk map in index
3. Node fetches k chunks from whichever peers are online (only k needed)
4. Node reconstructs the file locally
5. Node streams the encrypted file to client
6. Client decrypts on-device

### Browse
1. Client sends browse request (optionally filtered by date, type, etc.)
2. Node queries local index for the user's files
3. Node returns file listing with metadata
4. Client renders — no decryption required (metadata is plaintext)

### New device setup
1. Client authenticates with credentials to any reachable node
2. Node verifies identity, issues session token
3. Client requests file listing — index is already on nodes, nothing to sync
4. User loads encryption key (password-derived or imported)
5. All files immediately browseable and downloadable

---

## Index Synchronisation

The index uses **eventual consistency** — the right model for a background backup tool where users don't watch uploads happen in real time. There is no coordination cost on the upload hot path.

### Three mechanisms working together

**1. Broadcast on upload**
When a node receives an upload it becomes the primary for that transaction. It writes to its own index immediately and confirms success to the client. In the background it broadcasts the new index entry to all peer nodes. Each peer applies the update using version number conflict resolution. The client never waits for peers to confirm — upload completion is immediate from the user's perspective.

**2. Timestamp-based catch-up**
When a node comes back online after being offline it requests all index changes it missed. It checks its own index for the most recent `updated_at` timestamp and asks any peer: "send me all changes since timestamp X." The peer returns a batch of changed records. The returning node applies them using conflict resolution rules. This requires no knowledge of what specifically was missed — just a watermark timestamp.

**3. Periodic checksum reconciliation**
Once per hour (configurable), each node picks a random peer and requests a checksum of that peer's index — a hash of all file IDs and version numbers. If checksums match, nothing to do. If they differ, the node requests only the specific differing records and applies them. This is the safety net that catches lost broadcasts and clock drift edge cases. For a backup tool with moderate data it costs milliseconds in the common case.

### Conflict resolution rules

When two nodes have conflicting versions of the same record, every node applies the same deterministic rules independently:

| Situation | Rule |
|-----------|------|
| Incoming version higher than local | Apply incoming, overwrite local |
| Incoming version lower than local | Discard incoming |
| Same version, later timestamp | Later timestamp wins |
| Same version, same timestamp | Lexicographically higher node ID wins |
| Record exists locally, incoming is a delete with higher version | Delete wins |
| Record deleted locally, incoming is an update with higher version | Update wins |

The lexicographic node ID tiebreaker is important — without a deterministic final rule, two nodes could independently reach different conclusions from the same conflict, causing permanent index divergence.

### Clock synchronisation

Conflict resolution relies on timestamps being roughly accurate across nodes. NTP (Network Time Protocol) must be running on every node — it is enabled by default on most Linux distributions and available on Windows and macOS. Clocks within one second of each other are sufficient. This is a soft operational requirement, not something the software enforces.

---

## Open Questions (Not Yet Resolved)

These were identified during planning but not yet worked through. They are the next things to address.

| Question | Why it matters |
|----------|---------------|
| ~~How does the chunk map get stored within the node's index database?~~ | ~~Resolved — see Data Model section.~~ |
| ~~How does a new node formally join an existing network?~~ | ~~Resolved — see Node Join Flow and Admin Model sections.~~ |
| ~~How are index updates synchronised across nodes?~~ | ~~Resolved — eventual consistency via broadcast, timestamp catch-up, and periodic checksum reconciliation. See Index Synchronisation section.~~ |
| ~~What happens to a user's data if they personally leave the network?~~ | ~~Resolved — see User Departure section.~~ |
| ~~How are index updates synchronised across nodes?~~ | ~~Resolved — eventual consistency via broadcast, timestamp catch-up, and periodic checksum reconciliation. See Index Synchronisation section.~~ |
| ~~How is the user's encryption key managed across devices?~~ | ~~Resolved — random key encrypted by password-derived key, stored on nodes. See Encryption Key Management section.~~ |
| What does the node software's internal architecture look like? | Two distinct interfaces needed: client-to-node (user-facing API) and node-to-node (peer protocol). These need separate design. |

---

## Technology Decisions Made

| Component | Decision | Reason |
|-----------|----------|--------|
| Redundancy scheme | Erasure coding (Reed-Solomon or similar) | Tolerates partial node loss, scales with network |
| k/m values | Derived dynamically from node count | Keeps 50% availability guarantee constant as network grows |
| Node communication | WireGuard | Free, handles encryption + identity + NAT, stable private IPs |
| Node discovery | Gossip protocol | No external dependencies, works for small trusted networks |
| File encryption | Client-side, password-derived key | Nodes never see plaintext contents |
| Metadata | Plaintext on nodes | Enables thin client, trusted network assumption |
| Index location | Distributed across all nodes | Redundant, no single point of failure |
| Disk allocation | Equal per node, unanimously agreed | Eliminates quota complexity |
| Multi-node users | Allowed, no enforcement | Trusted network — social accountability handles co-location risk |
| User quota | Derived, not stored | Sum of node contributions × k/n efficiency ratio |

---

## Key Constraints to Keep in Mind

- **Usable space per user ≈ 50% of their allocated disk.** This does not change as the network grows. The benefit of growth is resilience, not capacity. Set this expectation with users upfront.
- **The 50% availability rule.** The system works as long as more than half the nodes are online simultaneously. For a home server network this is almost always true, but it is the single failure condition users need to understand.
- **Every node join or exit triggers a full re-stripe.** All files must be re-encoded under the new k/m values. For large datasets this is a significant background operation. Node changes should not be treated as lightweight events.
- **Encryption key loss = data loss.** If a user loses their password and has no key backup, their files are permanently inaccessible even though the chunks still exist on nodes. Key management is a critical UX problem.
- **WireGuard requires at least one node with a reachable endpoint** for initial peer connections. Most home networks satisfy this. Nodes behind very restrictive NAT may need another already-connected node to broker the initial handshake.

---

## What This Project Is Not

- It is not a replacement for commercial cloud storage (Google Drive, iCloud, Dropbox)
- It is not designed for strangers or untrusted participants
- It is not a high-performance content delivery system
- It does not provide search, AI organisation, or automatic photo tagging (these would be future features)
- It does not provide unlimited storage — each user's quota is fixed by the agreed disk allocation

---

## User Departure

A user leaving is distinct from a node exit. It involves three things: their data, their disk contribution, and their account.

**Their data:** All their file records are soft-deleted (`deleted_at = now()`). A background job clears their chunk blobs from all nodes and reclaims the space. Since this is a backup tool, data is wiped on departure by default — retaining encrypted blobs that serve no one wastes everyone's disk. Index deletions propagate to all nodes via normal sync.

**Their disk contribution:** Their node was storing other people's chunks. The standard node exit rebalance runs first — chunks are redistributed off their node before the user account is removed. If their departure would drop n below k+m, departure is blocked until the network can safely absorb the loss.

**Their account:** Once their node has exited and data cleanup is confirmed complete, their user record is tombstoned then purged.

**Departure flow:**
1. User or admin initiates departure
2. Node exit rebalance runs — chunks redistributed, node leaves WireGuard network
3. All user's file records soft-deleted
4. Background job clears chunk blobs from all nodes, reclaims space
5. Index deletions propagate via normal sync
6. User record tombstoned, then purged after cleanup confirms complete

Admin-forced removal follows the same flow, initiated by the admin.

---

## Encryption Key Management

The encryption key must reach all of a user's devices without ever being transmitted to nodes. The chosen approach is a **random key encrypted by a password-derived key**.

**How it works:**
At account creation, the node software generates a random 256-bit encryption key. It derives a key-encryption-key (KEK) from the user's password using Argon2. It encrypts the encryption key with the KEK and stores the result on nodes as an `encrypted_key` field on the user record. The raw encryption key and raw password never touch the nodes.

On any new device, the user enters their password. The device fetches `encrypted_key` from any reachable node, derives the KEK from the password locally, decrypts the encryption key, and holds it in memory for the session.

**Why not password-derived keys directly?** If the key is derived from the password, changing the password changes the key — making all existing encrypted data unreadable until every file is re-encrypted. With a stored encrypted key, changing the password just means re-encrypting the key blob. Existing file data is untouched.

**Schema addition:** One column on the `users` table: `encrypted_key` (TEXT) — the encryption key encrypted with the KEK. Never the raw key.

**Key loss:** If a user forgets their password, the `encrypted_key` on nodes is useless and all their data is permanently inaccessible. The client software must strongly encourage users to export a recovery key (the raw encryption key) at account setup and store it somewhere safe — a password manager or printed paper. This is a UX requirement. The software cannot enforce it but should make it very hard to skip.

---

*Planning session conducted with Claude (Anthropic). Resume planning by providing this document as context and continuing from the open questions section.*
