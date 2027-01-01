"""Decoding of the pages served by the BCB SGS website."""

# The pages declare no charset and are written as Windows-1252: curly quotes,
# dashes and bullets sit in 0x80-0x9F, where latin-1 has only control characters.
# The five bytes cp1252 leaves undefined (0x81, 0x8D, 0x8F, 0x90, 0x9D) keep their
# latin-1 value.
_CP1252_BY_C1 = {
    byte: bytes([byte]).decode("cp1252")
    for byte in range(0x80, 0xA0)
    if byte not in (0x81, 0x8D, 0x8F, 0x90, 0x9D)
}


def decode_page(content: bytes) -> str:
    """Decode the raw bytes of an SGS page. Never fails.

    Args:
        content: The bytes as the server sent them.

    Returns:
        str: The text, read as cp1252 (latin-1 for the undefined bytes).
    """
    return content.decode("latin-1").translate(_CP1252_BY_C1)
