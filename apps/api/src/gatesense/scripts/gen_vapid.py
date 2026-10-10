"""Generate a VAPID (Voluntary Application Server Identification) keypair.

Output is the exact format pywebpush / py_vapid and the browser's
``PushManager.subscribe({applicationServerKey})`` expect:

* public key  — the uncompressed P-256 point (65 bytes, 0x04 || X || Y),
  URL-safe base64 without padding.
* private key — the raw 32-byte ``d`` scalar, URL-safe base64 without padding
  (``py_vapid.Vapid.from_string`` reads this directly).

We build the keypair with py_vapid itself to guarantee the private-key encoding
round-trips through pywebpush unchanged.

    uv run python -m gatesense.scripts.gen_vapid
"""

from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from py_vapid import Vapid02
from py_vapid.utils import b64urlencode, num_to_bytes


def generate() -> tuple[str, str]:
    """Return (public_key_b64url, private_key_b64url)."""
    vapid = Vapid02()
    vapid.generate_keys()
    public = b64urlencode(
        vapid.public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    )
    private = b64urlencode(
        num_to_bytes(vapid.private_key.private_numbers().private_value, 32)
    )
    return public, private


def main() -> None:
    public, private = generate()
    print("# VAPID keypair — paste into apps/api/.env")
    print(f"VAPID_PUBLIC_KEY={public}")
    print(f"VAPID_PRIVATE_KEY={private}")
    print()
    print("# Frontend (apps/web/.env.local) — public key only")
    print(f"NEXT_PUBLIC_VAPID_PUBLIC_KEY={public}")


if __name__ == "__main__":
    main()
