from gt7telemetry.capture.crypto import MAGIC, decrypt, encrypt


def _plain(size: int = 344) -> bytes:
    buf = bytearray(size)
    buf[0:4] = MAGIC.to_bytes(4, "little")
    buf[0x4C:0x50] = b"\x01\x02\x03\x04"
    return bytes(buf)


def test_round_trip_all_heartbeats() -> None:
    for hb, size in ((b"A", 296), (b"B", 316), (b"~", 344)):
        enc = encrypt(_plain(size), iv1=0x12345678, heartbeat=hb)
        assert enc[0x4C:0x50] != b"\x01\x02\x03\x04"
        dec = decrypt(enc, heartbeat=hb)
        assert dec is not None
        assert dec[0x4C:0x50] == b"\x01\x02\x03\x04"


def test_wrong_heartbeat_key_fails_magic() -> None:
    enc = encrypt(_plain(), iv1=7, heartbeat=b"~")
    assert decrypt(enc, heartbeat=b"A") is None


def test_garbage_and_truncated_never_raise() -> None:
    assert decrypt(b"") is None
    assert decrypt(b"\x00" * 0x43) is None
    assert decrypt(bytes(range(256)) + bytes(88)) is None
