"""Replay compression: lzma for new chunks and stylesheets, zlib on a Python built without lzma; zstd is only read.

AgentCake writes what every Python it runs on (3.11 and newer) can read: lzma (xz), which python.org's installers,
Debian's and Ubuntu's python3, the Docker python images and uv's Pythons all have, or zlib on a Python built without
liblzma. An AgentCake before 0.6.5 wrote zstd when the Python had compression.zstd (3.14). A Python without it raises
CodecUnavailable for such a chunk or stylesheet, and `agentcake doctor` counts them; on a Python with it, the night's
recompression rewrites them with lzma (recompress.py). Every chunk names its codec in its header (replay_chunks.py), so
a reader never guesses.

writer_codec(cfg) is the codec new chunks use; level_for(codec, purpose) the level storage.json gives it for live
writes ("live") or for the night recompression ("archive"); compressor() compresses a chunk in pieces; readable() lists
the codecs this Python reads; iter_decompress() gives a chunk's bytes back in blocks of at most read_block_bytes, so a
reader never holds a whole session's replay in memory.
"""
import zlib

from agentcake.storage_config import SETTINGS

try:
    import lzma as LZMA
except ImportError:  # a Python built without liblzma
    LZMA = None
try:
    from compression import zstd as ZSTD
except ImportError:  # Python < 3.14, or one built without libzstd
    ZSTD = None

WRITTEN = ("lzma", "zlib")  # what AgentCake writes; zstd, which an AgentCake before 0.6.5 wrote, is only read


class CodecUnavailable(RuntimeError):
    """A chunk or a stylesheet was written with a codec this Python cannot read. lacking: the codec, when it is one
    AgentCake reads that this Python lacks (zstd, lzma), so that a Python that has it reads the data; None for a codec
    AgentCake does not know, which no Python reads."""

    def __init__(self, message, lacking=None):
        super().__init__(message)
        self.lacking = lacking


class CorruptPayload(ValueError):
    """A chunk's compressed bytes do not decompress."""


def readable():
    """The codecs this Python reads."""
    return tuple(codec for codec, module in (("lzma", LZMA), ("zlib", zlib), ("zstd", ZSTD)) if module is not None)


def writer_codec(cfg=SETTINGS):
    """storage.json's codec when this Python has it, else its fallback."""
    return cfg["codec"] if cfg["codec"] in readable() else cfg["fallback_codec"]


def level_for(codec, purpose, cfg=SETTINGS):
    return cfg["levels"][codec][purpose]


def _need(codec):
    if codec == "zstd" and ZSTD is None:
        raise CodecUnavailable("zstd-compressed replay data (an AgentCake before 0.6.5 wrote it) needs a Python with "
                               "compression.zstd (3.14 or newer) to be read", lacking=codec)
    if codec == "lzma" and LZMA is None:
        raise CodecUnavailable("lzma-compressed replay data needs a Python built with the lzma module", lacking=codec)
    if codec not in ("lzma", "zlib", "zstd"):
        raise CodecUnavailable(f"unknown replay codec {codec!r}")


def compressor(codec, level):
    """An object with compress(bytes) -> bytes and flush() -> bytes that ends the compressed stream."""
    if codec not in WRITTEN:
        raise ValueError(f"AgentCake writes {' or '.join(WRITTEN)}, not {codec!r}")
    _need(codec)
    return LZMA.LZMACompressor(preset=level) if codec == "lzma" else zlib.compressobj(level)


def iter_decompress(codec, blob, block):
    """The decompressed bytes of one complete compressed stream, in pieces of at most `block` bytes."""
    _need(codec)
    errors = (zlib.error, getattr(LZMA, "LZMAError", zlib.error), getattr(ZSTD, "ZstdError", zlib.error))
    try:
        if codec == "zlib":
            yield from _zlib_blocks(blob, block)
        else:
            yield from _stream_blocks(codec, LZMA.LZMADecompressor() if codec == "lzma" else ZSTD.ZstdDecompressor(),
                                      blob, block)
    except errors as e:
        raise CorruptPayload(f"{codec}: {e}") from e


def _stream_blocks(codec, d, blob, block):
    """lzma's and zstd's decompressors: given all the input at once, then asked for the rest a block at a time."""
    yield d.decompress(blob, block)
    while not d.eof:
        if d.needs_input:
            raise CorruptPayload(f"{codec}: the chunk ends before its stream does")
        yield d.decompress(b"", block)
    if d.unused_data:
        raise CorruptPayload(f"{codec}: bytes after the end of the stream")


def _zlib_blocks(blob, block):
    d = zlib.decompressobj()
    data = blob
    while data and not d.eof:
        yield d.decompress(data, block)
        data = d.unconsumed_tail
    yield d.flush()
    if not d.eof or d.unused_data:
        raise CorruptPayload("zlib: the chunk is cut short or has bytes after its end")
