"""ITU-R M.493 symbol layer and the ATIS self-identification telegram.

ATIS (Automatic Transmitter Identification System, ETSI EN 300 698-1, used on
European inland waterways) sends a radio's 10-digit identity as a short digital
burst when the transmitter is keyed. The data-link layer is the maritime DSC
format of ITU-R M.493.

Symbol (character) code, Rec. ITU-R M.493:
  * a character is 10 bits: 7 information bits sent least-significant-bit first,
    then 3 check bits;
  * the check bits are the number of "B" (zero) information bits, as a 3-bit
    binary number, bit 8 most significant (so the code has a fixed, known
    Hamming weight relationship that the receiver uses to reject errors);
  * characters 0-99 carry two decimal digits; 100-127 are service symbols
    (phasing, format specifier, end-of-sequence).
  * the final character is the Error-Check Character (ECC): the modulo-2 sum
    (even parity) of the information bits of every message character.

This module only encodes/decodes that layer; the AFSK modem is in receiver.py
and the framing/diversity in framer.py. It imports nothing from the host.
"""

from __future__ import annotations

from typing import Optional

BITS = 10
INFO_BITS = 7

# Service symbols used by an ATIS self-ID telegram.
PHASING_DX = 125                 # the Dx phasing character (fills the Dx pipeline during word sync)
PHASING_RX = (111, 110, 109, 108)   # descending Rx phasing characters (the 4-slot diversity delay)
FORMAT_ATIS = 120                # format specifier: automatic transmitter identification
EOS = 127                        # end of sequence
DIVERSITY = 4                    # characters between a Dx copy and its Rx repeat

ID_DIGITS = 10                   # an ATIS identity is 10 digits
ID_SYMBOLS = ID_DIGITS // 2      # carried as 5 two-digit characters


def check_value(info: int) -> int:
    """The M.493 check number for a 7-bit information value: the count of zero bits."""
    return INFO_BITS - bin(info & 0x7F).count("1")


def symbol_bits(info: int) -> list[int]:
    """The 10 transmitted bits of a character (info 0-127): info LSB-first, then 3 check bits MSB-first."""
    info &= 0x7F
    bits = [(info >> i) & 1 for i in range(INFO_BITS)]
    c = check_value(info)
    bits += [(c >> 2) & 1, (c >> 1) & 1, c & 1]
    return bits


def decode_bits(bits: list[int]) -> tuple[int, bool]:
    """(information value, check-ok) for 10 received bits."""
    info = 0
    for i in range(INFO_BITS):
        info |= (bits[i] & 1) << i
    c = ((bits[7] & 1) << 2) | ((bits[8] & 1) << 1) | (bits[9] & 1)
    return info, c == check_value(info)


def ecc(chars: list[int]) -> int:
    """Error-check character: XOR (even vertical parity) of the information bits of the message chars."""
    v = 0
    for c in chars:
        v ^= (c & 0x7F)
    return v


def two_digits(value: int) -> str:
    return f"{value % 100:02d}"


def message_chars(identity: str) -> list[int]:
    """The message characters (format, 5 identity characters, EOS, ECC) for a 10-digit identity."""
    digits = "".join(ch for ch in identity if ch.isdigit())[:ID_DIGITS].rjust(ID_DIGITS, "0")
    body = [FORMAT_ATIS] + [int(digits[i:i + 2]) for i in range(0, ID_DIGITS, 2)] + [EOS]
    return body + [ecc(body)]


# Maritime Identification Digits -> country (a representative subset; inland-waterway
# countries and common maritime MIDs). Unknown MIDs are reported as the bare number.
MID_COUNTRY = {
    "201": "Albania", "203": "Austria", "205": "Belgium", "207": "Bulgaria", "209": "Cyprus",
    "211": "Germany", "212": "Cyprus", "215": "Malta", "218": "Germany", "219": "Denmark",
    "220": "Denmark", "226": "France", "227": "France", "228": "France", "230": "Finland",
    "232": "United Kingdom", "233": "United Kingdom", "234": "United Kingdom", "235": "United Kingdom",
    "236": "Gibraltar", "237": "Greece", "238": "Croatia", "239": "Greece", "240": "Greece",
    "244": "Netherlands", "245": "Netherlands", "246": "Netherlands", "247": "Italy", "248": "Malta",
    "250": "Ireland", "253": "Luxembourg", "255": "Madeira", "256": "Malta", "257": "Norway",
    "258": "Norway", "259": "Norway", "261": "Poland", "263": "Portugal", "265": "Sweden",
    "266": "Sweden", "269": "Switzerland", "270": "Czech Republic", "271": "Turkey", "272": "Ukraine",
    "273": "Russia", "275": "Latvia", "277": "Lithuania", "279": "Serbia",
    "303": "United States (Alaska)", "338": "United States", "366": "United States",
    "367": "United States", "368": "United States", "369": "United States", "316": "Canada",
}


def mid_country(mid: str) -> Optional[str]:
    return MID_COUNTRY.get(mid)
