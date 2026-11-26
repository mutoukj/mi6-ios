"""Verify and stage GPU firmware extracted from a Mi 6 vendor image."""

import argparse
import hashlib
import json
from pathlib import Path
import struct


def reconstruct_zap(source):
    header = (source / "a540_zap.mdt").read_bytes()
    if len(header) < 52 or header[:7] != b"\x7fELF\x01\x01\x01":
        raise ValueError("Expected an ELF32 little-endian MDT")
    offset = struct.unpack_from("<I", header, 28)[0]
    stride, count = struct.unpack_from("<HH", header, 42)
    if stride != 32 or count != 3 or offset + stride * count > len(header):
        raise ValueError("Unexpected Mi 6 GPU firmware segment table")
    result = bytearray(17204)
    extents = []
    for index in range(count):
        fields = struct.unpack_from("<8I", header, offset + index * stride)
        start, length = fields[1], fields[4]
        segment = (source / f"a540_zap.b{index:02d}").read_bytes()
        end = start + length
        if (not length or length != len(segment) or end > len(result)
                or any(start < right and left < end for left, right in extents)):
            raise ValueError(f"Invalid ZAP segment {index}")
        extents.append((start, end))
        result[start:end] = segment
    return bytes(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("extracted", type=Path, help="local directory holding GPU files")
    parser.add_argument("source", type=Path, help="pinned ios_sagit source checkout")
    args = parser.parse_args()
    spec = json.loads((args.source / "boards/xiaomi/sagit/gpu-firmware.json").read_text())
    destination = args.source / "firmware/inputs/sagit-gpu"
    files = {}
    for name, expected in spec["files"].items():
        if name not in {"a530_pfp.fw", "a530_pm4.fw", "a540_gpmu.fw2", "a540_zap.mbn"}:
            raise ValueError(f"Unexpected GPU filename: {name}")
        path = args.extracted / name
        data = reconstruct_zap(args.extracted) if name == "a540_zap.mbn" and not path.exists() else path.read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"GPU file differs from the pinned sagit profile: {name}")
        target = destination / name
        if target.exists() and target.read_bytes() != data:
            raise ValueError(f"Existing GPU input differs: {target}")
        files[target] = data
    destination.mkdir(parents=True, exist_ok=True)
    for path, data in files.items():
        if not path.exists():
            path.write_bytes(data)
    print(f"Verified {len(files)} GPU inputs in {destination}")


if __name__ == "__main__":
    main()
