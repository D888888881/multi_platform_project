"""领星 OMS Track-Key 签名（复刻前端自定义 MD5，非标准 hashlib）。"""

from __future__ import annotations

import json
import time
from typing import Any


def _u32(value: int) -> int:
    return value & 0xFFFFFFFF


def _add_u32(a: int, b: int) -> int:
    a = _u32(a)
    b = _u32(b)
    low = _u32((a & 0xFFFF) + (b & 0xFFFF))
    high = _u32((a >> 16) + (b >> 16) + (low >> 16))
    return _u32((high << 16) | (low & 0xFFFF))


def _left_rotate(value: int, shift: int) -> int:
    value = _u32(value)
    return _u32((value << shift) | (value >> (32 - shift)))


def _utf8_encode(text: str) -> str:
    out: list[str] = []
    for ch in text:
        cp = ord(ch)
        if cp <= 127:
            out.append(chr(cp))
        elif cp <= 2047:
            out.append(chr(192 | (cp >> 6)))
            out.append(chr(128 | (cp & 63)))
        elif cp <= 65535:
            out.append(chr(224 | (cp >> 12)))
            out.append(chr(128 | ((cp >> 6) & 63)))
            out.append(chr(128 | (cp & 63)))
        else:
            out.append(chr(240 | (cp >> 18)))
            out.append(chr(128 | ((cp >> 12) & 63)))
            out.append(chr(128 | ((cp >> 6) & 63)))
            out.append(chr(128 | (cp & 63)))
    return "".join(out)


def _to_words(text: str) -> list[int]:
    words: list[int] = []
    for bit in range(0, len(text) * 8, 8):
        idx = bit // 8
        wi = bit >> 5
        while len(words) <= wi:
            words.append(0)
        words[wi] = _u32(words[wi] | ((ord(text[idx]) & 255) << (bit % 32)))
    return words


def _md5_core(words: list[int], bit_len: int) -> list[int]:
    state = list(words)
    wi = bit_len >> 5
    while len(state) <= wi:
        state.append(0)
    state[wi] = _u32(state[wi] | (128 << (bit_len % 32)))
    pad_index = 14 + ((bit_len + 64) >> 9 << 4)
    while len(state) <= pad_index:
        state.append(0)
    state[pad_index] = bit_len

    a, b, c, d = 1732584193, 3989678985, 2562383614, 271733878

    def _r(func: int, x: int, y: int, blk: int, sft: int, const: int) -> int:
        return _add_u32(y, _left_rotate(_add_u32(_add_u32(x, _u32(func)), _add_u32(blk, _u32(const))), sft))

    def _d(x: int, y: int, z: int, w: int, blk: int, sft: int, const: int) -> int:
        return _r(_u32((y & z) | (~y & w)), x, y, blk, sft, const)

    def _l(x: int, y: int, z: int, w: int, blk: int, sft: int, const: int) -> int:
        return _r(_u32((y & w) | (z & ~w)), x, y, blk, sft, const)

    def _u(x: int, y: int, z: int, w: int, blk: int, sft: int, const: int) -> int:
        return _r(_u32(y ^ z ^ w), x, y, blk, sft, const)

    def _h(x: int, y: int, z: int, w: int, blk: int, sft: int, const: int) -> int:
        return _r(_u32(z ^ (y | ~w)), x, y, blk, sft, const)

    for offset in range(0, len(state), 16):
        aa, bb, cc, dd = a, b, c, d
        block = state[offset : offset + 16]
        while len(block) < 16:
            block.append(0)

        a = _d(a, b, c, d, block[0], 7, -680876936)
        d = _d(d, a, b, c, block[1], 12, -389564586)
        c = _d(c, d, a, b, block[2], 17, 606105819)
        b = _d(b, c, d, a, block[3], 22, -1044525330)
        a = _d(a, b, c, d, block[4], 7, -176418897)
        d = _d(d, a, b, c, block[5], 12, 1200080426)
        c = _d(c, d, a, b, block[6], 17, -1473231341)
        b = _d(b, c, d, a, block[7], 22, -45705983)
        a = _d(a, b, c, d, block[8], 7, 1770035416)
        d = _d(d, a, b, c, block[9], 12, -1958414417)
        c = _d(c, d, a, b, block[10], 17, -42063)
        b = _d(b, c, d, a, block[11], 22, -1990404162)
        a = _d(a, b, c, d, block[12], 7, 1804603682)
        d = _d(d, a, b, c, block[13], 12, -40341101)
        c = _d(c, d, a, b, block[14], 17, -1502002290)
        b = _d(b, c, d, a, block[15], 22, 1236535329)

        a = _l(a, b, c, d, block[1], 5, -165796510)
        d = _l(d, a, b, c, block[6], 9, -1069501632)
        c = _l(c, d, a, b, block[11], 14, 643717713)
        b = _l(b, c, d, a, block[0], 20, -373897302)
        a = _l(a, b, c, d, block[5], 5, -701558691)
        d = _l(d, a, b, c, block[10], 9, 38016083)
        c = _l(c, d, a, b, block[15], 14, -660478335)
        b = _l(b, c, d, a, block[4], 20, -405537848)
        a = _l(a, b, c, d, block[9], 5, 568446438)
        d = _l(d, a, b, c, block[14], 9, -1019803690)
        c = _l(c, d, a, b, block[3], 14, -187363961)
        b = _l(b, c, d, a, block[8], 20, 1163531501)
        a = _l(a, b, c, d, block[13], 5, -1444681467)
        d = _l(d, a, b, c, block[2], 9, -51403784)
        c = _l(c, d, a, b, block[7], 14, 1735328473)
        b = _l(b, c, d, a, block[12], 20, -1926607734)

        a = _u(a, b, c, d, block[5], 4, -378558)
        d = _u(d, a, b, c, block[8], 11, -2022574463)
        c = _u(c, d, a, b, block[11], 16, 1839030562)
        b = _u(b, c, d, a, block[14], 23, -35309556)
        a = _u(a, b, c, d, block[1], 4, -1530992060)
        d = _u(d, a, b, c, block[4], 11, 1272893353)
        c = _u(c, d, a, b, block[7], 16, -155497632)
        b = _u(b, c, d, a, block[10], 23, -1094730640)
        a = _u(a, b, c, d, block[13], 4, 681279174)
        d = _u(d, a, b, c, block[0], 11, -358537222)
        c = _u(c, d, a, b, block[3], 16, -722521979)
        b = _u(b, c, d, a, block[6], 23, 76029189)
        a = _u(a, b, c, d, block[9], 4, -640364487)
        d = _u(d, a, b, c, block[12], 11, -421815835)
        c = _u(c, d, a, b, block[15], 16, 530742520)
        b = _u(b, c, d, a, block[2], 23, -995338651)

        a = _h(a, b, c, d, block[0], 6, -198630844)
        d = _h(d, a, b, c, block[7], 10, 1126891415)
        c = _h(c, d, a, b, block[14], 15, -1416354905)
        b = _h(b, c, d, a, block[5], 21, -57434055)
        a = _h(a, b, c, d, block[12], 6, 1700485571)
        d = _h(d, a, b, c, block[3], 10, -1894986606)
        c = _h(c, d, a, b, block[10], 15, -1051523)
        b = _h(b, c, d, a, block[1], 21, -2054922799)
        a = _h(a, b, c, d, block[8], 6, 1873313359)
        d = _h(d, a, b, c, block[15], 10, -30611744)
        c = _h(c, d, a, b, block[6], 15, -1560198380)
        b = _h(b, c, d, a, block[13], 21, 1309151649)
        a = _h(a, b, c, d, block[4], 6, -145523070)
        d = _h(d, a, b, c, block[11], 10, -1120210379)
        c = _h(c, d, a, b, block[2], 15, 718787259)
        b = _h(b, c, d, a, block[9], 21, -343485551)

        a = _add_u32(a, aa)
        b = _add_u32(b, bb)
        c = _add_u32(c, cc)
        d = _add_u32(d, dd)

    return [a, b, c, d]


def _md5_words(text: str) -> list[int]:
    encoded = _utf8_encode(text)
    words = _to_words(encoded)
    return _md5_core(words, len(encoded) * 8)


def _md5_hex(text: str) -> str:
    words = _md5_words(text)
    hex_chars = "0123456789abcdef"
    out: list[str] = []
    for t in range(4 * len(words)):
        byte_val = (words[t >> 2] >> ((t % 4) * 8)) & 255
        out.append(hex_chars[byte_val >> 4])
        out.append(hex_chars[byte_val & 15])
    return "".join(out)


def _md5_base64(text: str) -> str:
    words = _md5_words(text)
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
    result = ""
    bit_len = 32 * len(words)

    def byte_at(index: int) -> int:
        return (words[index >> 2] >> ((index % 4) * 8)) & 255

    for offset in range(0, bit_len, 24):
        chunk = 0
        for i in range(3):
            idx = offset // 8 + i
            if idx * 8 < bit_len:
                chunk |= byte_at(idx) << (16 - 8 * i)
        for c in range(4):
            if offset + c * 6 >= bit_len:
                break
            result += alphabet[(chunk >> (6 * (3 - c))) & 63]
    return result


def generate_track_key(body: str, timestamp_ms: int | None = None) -> str:
    """生成 Track-Key：base64(md5(ts)) + md5_hex(body) + md5_hex(ts)。"""
    ts = str(int(time.time() * 1000) if timestamp_ms is None else timestamp_ms)
    return _md5_base64(ts) + _md5_hex(body) + _md5_hex(ts)


def sign_payload(payload: dict[str, Any] | str, timestamp_ms: int | None = None) -> tuple[str, str]:
    """返回 (body_json, track_key)。"""
    if isinstance(payload, str):
        body = payload
    else:
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    return body, generate_track_key(body, timestamp_ms)
