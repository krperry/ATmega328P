"""Read and write Intel HEX, the format avr-gcc and the Arduino IDE use.

Supported record types: 00 data, 01 end of file, 02 extended segment
address and 04 extended linear address.  03 and 05 (start address) are
accepted and ignored, as the AVR always starts at address 0.
"""

from __future__ import annotations


class HexError(Exception):
    pass


def parse(text: str) -> dict[int, int]:
    """Return {byte address: value} for every data byte in the file."""
    out: dict[int, int] = {}
    base = 0
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if not line.startswith(":"):
            raise HexError(f"line {n}: does not start with ':'")
        try:
            rec = bytes.fromhex(line[1:])
        except ValueError:
            raise HexError(f"line {n}: bad hex digits")
        if len(rec) < 5 or len(rec) != rec[0] + 5:
            raise HexError(f"line {n}: wrong record length")
        if sum(rec) & 0xFF:
            raise HexError(f"line {n}: checksum mismatch")
        count, addr, rtype, data = rec[0], (rec[1] << 8) | rec[2], rec[3], rec[4:-1]
        if rtype == 0x00:
            for i, b in enumerate(data):
                out[base + addr + i] = b
        elif rtype == 0x01:
            break
        elif rtype == 0x02:
            base = ((data[0] << 8) | data[1]) << 4
        elif rtype == 0x04:
            base = ((data[0] << 8) | data[1]) << 16
        elif rtype in (0x03, 0x05):
            pass
        else:
            raise HexError(f"line {n}: unknown record type {rtype:02X}")
    return out


def to_image(cells: dict[int, int], fill: int = 0xFF) -> bytes:
    """Flatten parsed cells into one image starting at address 0."""
    if not cells:
        return b""
    image = bytearray([fill]) * (max(cells) + 1)
    for a, b in cells.items():
        image[a] = b
    return bytes(image)


def _record(rtype: int, addr: int, data: bytes) -> str:
    rec = bytes([len(data), (addr >> 8) & 0xFF, addr & 0xFF, rtype]) + data
    return ":" + (rec + bytes([(-sum(rec)) & 0xFF])).hex().upper()


def dump(cells: dict[int, int] | bytes, per_line: int = 16) -> str:
    """Write {address: byte} (or a bytes image from 0) as Intel HEX."""
    if isinstance(cells, (bytes, bytearray)):
        cells = dict(enumerate(cells))
    lines = []
    upper = 0
    addrs = sorted(cells)
    i = 0
    while i < len(addrs):
        start = addrs[i]
        chunk = bytearray([cells[start]])
        i += 1
        while (i < len(addrs) and addrs[i] == start + len(chunk)
               and len(chunk) < per_line and (addrs[i] & 0xFFFF) != 0):
            chunk.append(cells[addrs[i]])
            i += 1
        if start >> 16 != upper:
            upper = start >> 16
            lines.append(_record(0x04, 0, bytes([upper >> 8, upper & 0xFF])))
        lines.append(_record(0x00, start & 0xFFFF, bytes(chunk)))
    lines.append(":00000001FF")
    return "\n".join(lines) + "\n"
