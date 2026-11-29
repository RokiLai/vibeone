"""End-to-end encryption primitives for VibeOne Relay (ECDH P-256 + HKDF-SHA256 + AES-256-GCM)."""

import base64
import hashlib
import json
import os
import re
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Tuple

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

PROTOCOL_SALT_PREFIX = "vibeone-relay-v1"
PROTOCOL_INFO_PREFIX = "vibeone-relay-aes256gcm"
PAIR_CODE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def generate_pair_code() -> str:
    raw = "".join(secrets.choice(PAIR_CODE_ALPHABET) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


def normalize_pair_code(code: str) -> str:
    s = str(code or "").strip().upper()
    if not s:
        return ""
    cleaned = "".join(ch for ch in s if ch.isalnum())
    if len(cleaned) == 8 and all(ch in PAIR_CODE_ALPHABET for ch in cleaned):
        return f"{cleaned[:4]}-{cleaned[4:]}"
    return s


def validate_custom_pair_code(code: str) -> str:
    norm = normalize_pair_code(code)
    if not re.fullmatch(r"[A-Z0-9_-]{4,32}", norm):
        raise ValueError("配对码需为 4-32 位字母、数字、连字符(-)或下划线(_)")
    return norm


def b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def b64url_decode(encoded: str) -> bytes:
    s = str(encoded or "").strip()
    pad = "=" * ((4 - len(s) % 4) % 4)
    return base64.urlsafe_b64decode(s + pad)


def export_public_key_b64(public_key: ec.EllipticCurvePublicKey) -> str:
    raw = public_key.public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    return b64url_encode(raw)


def load_public_key_b64(pub_b64: str) -> ec.EllipticCurvePublicKey:
    raw = b64url_decode(pub_b64)
    if len(raw) != 65 or raw[0] != 0x04:
        raise ValueError("Invalid uncompressed P-256 public key")
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)


def generate_keypair() -> Tuple[ec.EllipticCurvePrivateKey, str]:
    private_key = ec.generate_private_key(ec.SECP256R1())
    return private_key, export_public_key_b64(private_key.public_key())


@dataclass
class RelayIdentity:
    device_id: str
    private_key: ec.EllipticCurvePrivateKey
    public_key_b64: str
    host_secret: str
    pair_code: str = ""

    @classmethod
    def generate(cls, device_id: str = "", pair_code: str = "") -> "RelayIdentity":
        priv, pub_b64 = generate_keypair()
        dev_id = device_id.strip() or f"dev_{secrets.token_hex(8)}"
        host_secret = secrets.token_urlsafe(24)
        code = normalize_pair_code(pair_code) or generate_pair_code()
        return cls(
            device_id=dev_id,
            private_key=priv,
            public_key_b64=pub_b64,
            host_secret=host_secret,
            pair_code=code,
        )

    @classmethod
    def load_or_create(cls, path: Path, device_id: str = "", pair_code: str = "") -> "RelayIdentity":
        path = Path(path)
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            priv = serialization.load_pem_private_key(
                data["private_key_pem"].encode("utf-8"),
                password=None,
            )
            if not isinstance(priv, ec.EllipticCurvePrivateKey):
                raise ValueError("Invalid relay identity private key")
            pub_b64 = export_public_key_b64(priv.public_key())
            saved_id = str(data.get("device_id") or "").strip()
            final_id = device_id.strip() or saved_id or f"dev_{secrets.token_hex(8)}"
            host_secret = str(data.get("host_secret") or "").strip() or secrets.token_urlsafe(24)
            saved_code = str(data.get("pair_code") or "").strip()
            final_code = (
                normalize_pair_code(pair_code)
                or normalize_pair_code(saved_code)
                or generate_pair_code()
            )
            ident = cls(
                device_id=final_id,
                private_key=priv,
                public_key_b64=pub_b64,
                host_secret=host_secret,
                pair_code=final_code,
            )
            if final_id != saved_id or not data.get("host_secret") or final_code != saved_code:
                ident.save(path)
            return ident

        ident = cls.generate(device_id=device_id, pair_code=pair_code)
        ident.save(path)
        return ident

    def rotate_pair_code(self, path: Path) -> str:
        self.pair_code = generate_pair_code()
        self.save(path)
        return self.pair_code

    def set_pair_code(self, path: Path, new_code: str) -> str:
        self.pair_code = validate_custom_pair_code(new_code)
        self.save(path)
        return self.pair_code

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        pem = self.private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode("utf-8")
        payload = {
            "device_id": self.device_id,
            "public_key_b64": self.public_key_b64,
            "private_key_pem": pem,
            "host_secret": self.host_secret,
            "pair_code": self.pair_code,
        }
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def derive_session_key(
    private_key: ec.EllipticCurvePrivateKey,
    peer_pub_b64: str,
    device_id: str,
) -> bytes:
    """Derive 32-byte AES-256-GCM key via ECDH P-256 + HKDF-SHA256."""
    my_pub_b64 = export_public_key_b64(private_key.public_key())
    peer_pub = load_public_key_b64(peer_pub_b64)
    shared_secret = private_key.exchange(ec.ECDH(), peer_pub)

    first_pub, second_pub = sorted((my_pub_b64, peer_pub_b64))
    salt_material = f"{PROTOCOL_SALT_PREFIX}|{first_pub}|{second_pub}".encode("utf-8")
    salt = hashlib.sha256(salt_material).digest()
    info = f"{PROTOCOL_INFO_PREFIX}|{device_id}".encode("utf-8")

    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        info=info,
    )
    return hkdf.derive(shared_secret)


def build_frame_aad(device_id: str, client_id: str, seq: int) -> bytes:
    return f"{device_id}|{client_id}|{int(seq)}".encode("utf-8")


def encrypt_frame(
    key: bytes,
    payload: Dict[str, Any],
    *,
    device_id: str,
    client_id: str,
    seq: int,
) -> Dict[str, Any]:
    iv = os.urandom(12)
    aad = build_frame_aad(device_id, client_id, seq)
    plaintext = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ct = AESGCM(key).encrypt(iv, plaintext, aad)
    return {
        "type": "frame",
        "device_id": device_id,
        "client_id": client_id,
        "seq": int(seq),
        "iv": b64url_encode(iv),
        "ct": b64url_encode(ct),
    }


def decrypt_frame(key: bytes, envelope: Dict[str, Any]) -> Dict[str, Any]:
    device_id = str(envelope.get("device_id") or "")
    client_id = str(envelope.get("client_id") or "")
    seq = int(envelope.get("seq") or 0)
    iv = b64url_decode(str(envelope.get("iv") or ""))
    ct = b64url_decode(str(envelope.get("ct") or ""))
    if len(iv) != 12:
        raise ValueError("Invalid AES-GCM IV length")
    aad = build_frame_aad(device_id, client_id, seq)
    raw = AESGCM(key).decrypt(iv, ct, aad)
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Decrypted relay frame must be a JSON object")
    return data
