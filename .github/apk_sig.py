#!/usr/bin/env python3
import struct
import sys
from pathlib import Path

SIG_MAGIC = b"APK Sig Block 42"
ALIGN = 4096


def find_eocd(data: bytes) -> int:
    min_off = max(0, len(data) - 65557)
    pos = len(data) - 22
    while pos >= min_off:
        if data[pos : pos + 4] == b"PK\x05\x06":
            comment_len = struct.unpack_from("<H", data, pos + 20)[0]
            if pos + 22 + comment_len == len(data):
                return pos
        pos -= 1
    raise ValueError("ZIP EOCD not found")


def find_sig_block(f) -> tuple[int, int, int, int]:
    f.seek(0, 2)
    file_size = f.tell()
    tail_len = min(file_size, 65557)
    f.seek(file_size - tail_len)
    tail = f.read(tail_len)
    rel_eocd = find_eocd(tail)
    eocd_offset = (file_size - tail_len) + rel_eocd
    cd_size, cd_offset = struct.unpack_from("<II", tail, rel_eocd + 12)
    if cd_offset + cd_size > eocd_offset:
        raise ValueError("Invalid Central Directory offset/size")
    sig_start = cd_offset
    if cd_offset >= 32:
        f.seek(cd_offset - 24)
        size2, magic = struct.unpack("<Q16s", f.read(24))
        if magic == SIG_MAGIC and 24 <= size2 <= cd_offset - 8:
            cand_start = cd_offset - size2 - 8
            f.seek(cand_start)
            (size1,) = struct.unpack("<Q", f.read(8))
            if size1 == size2:
                sig_start = cand_start
    return sig_start, cd_offset, cd_size, eocd_offset


def extract(src: Path, out: Path) -> None:
    with src.open("rb") as f:
        sig_start, cd_offset, _, _ = find_sig_block(f)
        if sig_start == cd_offset:
            raise ValueError(f"No APK Signing Block found in {src}")
        f.seek(sig_start)
        out.write_bytes(f.read(cd_offset - sig_start))


def apply(in_apk: Path, sig_file: Path, out_apk: Path) -> None:
    sig_block = sig_file.read_bytes()
    if len(sig_block) < 32 or sig_block[-16:] != SIG_MAGIC:
        raise ValueError(f"Invalid APK Signing Block: {sig_file}")
    with in_apk.open("rb") as fin, out_apk.open("wb") as fout:
        sig_start, cd_offset, _, eocd_offset = find_sig_block(fin)
        fin.seek(0)
        remaining = sig_start
        while remaining > 0:
            chunk = fin.read(min(1048576, remaining))
            if not chunk:
                raise EOFError("Unexpected EOF copying APK entries")
            fout.write(chunk)
            remaining -= len(chunk)
        pad = (ALIGN - (sig_start % ALIGN)) % ALIGN
        if pad:
            fout.write(b"\x00" * pad)
        fout.write(sig_block)
        new_cd_offset = fout.tell()
        if new_cd_offset >= 0xFFFFFFFF:
            raise ValueError("APK exceeds 4 GiB ZIP32 limit")
        fin.seek(cd_offset)
        cd_and_eocd = bytearray(fin.read())
        struct.pack_into("<I", cd_and_eocd, (eocd_offset - cd_offset) + 16, new_cd_offset)
        fout.write(cd_and_eocd)


def main() -> None:
    if len(sys.argv) == 4 and sys.argv[1] == "extract":
        extract(Path(sys.argv[2]), Path(sys.argv[3]))
    elif len(sys.argv) == 5 and sys.argv[1] == "apply":
        apply(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))
    else:
        print("Usage: apk_sig.py extract <src.apk> <out.sigblock> | apply <in.apk> <sig.sigblock> <out.apk>", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
