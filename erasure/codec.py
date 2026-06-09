"""Reed-Solomon erasure coding over GF(2^8) via a Cauchy generator matrix.

Any k of the k+m produced shares can reconstruct the original data.
galois is used in place of zfec because it provides pure-Python (NumPy-backed)
GF arithmetic with no C compilation required.
"""

import numpy as np
import galois

GF = galois.GF(2**8)


def _cauchy_matrix(k: int, m: int) -> galois.FieldArray:
    """Build a (k+m)×k Cauchy matrix over GF(2^8).

    Uses x = [0..k+m-1] and y = [k+m..2k+m-1] as disjoint index sequences,
    guaranteeing that any k×k submatrix is invertible.
    """
    total = k + m
    x = GF(np.arange(total, dtype=int))
    y = GF(np.arange(total, total + k, dtype=int))
    # Broadcast to (total, k) then invert element-wise — safe since x ∩ y = ∅
    return GF(1) / (x.reshape(-1, 1) + y.reshape(1, -1))


def encode(data: bytes, k: int, m: int) -> list[bytes]:
    """Split data into k+m shares. Any k shares can recover the original.

    The caller must store len(data) separately to strip padding on decode.
    """
    if k == 1 and m == 0:
        return [data]

    total = k + m
    # Pad so length is divisible by k.
    rem = len(data) % k
    if rem:
        data += b"\x00" * (k - rem)

    block_size = len(data) // k
    D = GF(np.frombuffer(data, dtype=np.uint8).reshape(k, block_size))
    G = _cauchy_matrix(k, m)
    out = G @ D  # (total, block_size) in GF(2^8)
    return [bytes(out[i].view(np.ndarray).astype(np.uint8)) for i in range(total)]


def decode(
    shares: list[bytes],
    indices: list[int],
    k: int,
    m: int,
    original_size: int,
) -> bytes:
    """Reconstruct from any k shares.

    Args:
        shares:        Exactly k share blobs (any k of the k+m produced by encode).
        indices:       The 0-based position of each provided share in the stripe.
        original_size: Byte length of the original data (used to strip padding).
    """
    if k == 1 and m == 0:
        return shares[0][:original_size]

    G = _cauchy_matrix(k, m)
    idx = np.array(indices[:k], dtype=int)
    G_sub = G[idx, :]  # k×k submatrix — guaranteed invertible by Cauchy construction
    S = GF(np.stack([np.frombuffer(s, dtype=np.uint8) for s in shares[:k]]))
    D = np.linalg.inv(G_sub) @ S  # k×block_size
    return bytes(D.view(np.ndarray).flatten().astype(np.uint8))[:original_size]


def compute_km(n: int) -> tuple[int, int]:
    """Derive k and m from the number of active nodes.

    m = floor(n/2), k = n - m
    Guarantees the network tolerates exactly 50% of nodes being offline.
    """
    m = n // 2
    return n - m, m
