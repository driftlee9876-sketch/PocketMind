"""Build sd.cpp's long local tensor names with standard llama.cpp RPC packets."""
from pathlib import Path
import sys


def prepare(ggml):
    source = Path(ggml) / "src/ggml-rpc/ggml-rpc.cpp"
    code = source.read_text(encoding="utf-8")
    for before, after in (
        ("char name[GGML_MAX_NAME];", "char name[64];"),
        ("snprintf(result.name, GGML_MAX_NAME,", "snprintf(result.name, sizeof(result.name),"),
    ):
        if code.count(before) != 1:
            raise ValueError("Unexpected pinned ggml RPC tensor format")
        code = code.replace(before, after)
    source.write_text(code, encoding="utf-8")


if __name__ == "__main__":
    prepare(sys.argv[1])
