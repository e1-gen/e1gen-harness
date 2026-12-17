#!/usr/bin/env python3
"""Render @HOME@ and @MEMORY_DIR@ placeholders in a config template."""
import sys


def main():
    if len(sys.argv) != 5:
        sys.exit("usage: render.py SRC DST HOME MEMORY_DIR")
    src, dst, home, memory_dir = sys.argv[1:]
    with open(src) as handle:
        text = handle.read()
    text = text.replace("@HOME@", home).replace("@MEMORY_DIR@", memory_dir)
    with open(dst, "w") as handle:
        handle.write(text)


if __name__ == "__main__":
    main()
