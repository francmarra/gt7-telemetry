"""Salsa20 decryption of GT7 telemetry packets.

Constants verified against the community reverse engineering: Nenkai's PDTools
(SimulatorInterfaceCryptorGT7.cs, SimulatorInterfaceClient.cs), Bornhall's gt7telemetry
and snipem's gt7dashboard.
"""

from Crypto.Cipher import Salsa20

KEY: bytes = b"Simulator Interface Packet GT7 ver 0.0"[:32]
MAGIC: int = 0x47375330  # "G7S0" read as a little-endian uint32
IV_OFFSET: int = 0x40

XOR_KEYS: dict[bytes, int] = {b"A": 0xDEADBEAF, b"B": 0xDEADBEEF, b"~": 0x55FABB4F}
PACKET_SIZES: dict[bytes, int] = {b"A": 296, b"B": 316, b"~": 344}


def _nonce(iv1: int, heartbeat: bytes) -> bytes:
    iv2 = (iv1 ^ XOR_KEYS[heartbeat]) & 0xFFFFFFFF
    return iv2.to_bytes(4, "little") + iv1.to_bytes(4, "little")


def decrypt(packet: bytes, heartbeat: bytes = b"~") -> bytes | None:
    """Return the decrypted packet, or None if it is too short or the magic does not match."""
    if len(packet) < IV_OFFSET + 4:
        return None
    iv1 = int.from_bytes(packet[IV_OFFSET : IV_OFFSET + 4], "little")
    plain: bytes = Salsa20.new(key=KEY, nonce=_nonce(iv1, heartbeat)).decrypt(packet)
    if int.from_bytes(plain[0:4], "little") != MAGIC:
        return None
    return plain


def encrypt(plain: bytes, iv1: int, heartbeat: bytes = b"~") -> bytes:
    """Inverse of decrypt, used to build test fixtures: the IV is stored in clear at 0x40."""
    enc = bytearray(Salsa20.new(key=KEY, nonce=_nonce(iv1, heartbeat)).encrypt(plain))
    enc[IV_OFFSET : IV_OFFSET + 4] = iv1.to_bytes(4, "little")
    return bytes(enc)
