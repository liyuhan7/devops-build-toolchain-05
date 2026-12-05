"""扫描运行证据中的疑似密钥，输出脱敏位置。"""

import argparse
from pathlib import Path
import os
import sys

from scripts.secret_scan import scan_text


def text_files(path):
    if path.is_symlink():
        return
    if path.is_file():
        yield path
    elif path.is_dir():
        def raise_walk_error(error):
            raise error

        for folder, dirs, files in os.walk(path, onerror=raise_walk_error):
            dirs[:] = sorted(name for name in dirs if name != ".git")
            for name in sorted(files):
                file = Path(folder) / name
                if not file.is_symlink() and file.is_file():
                    yield file


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", type=Path, nargs="+")
    args = parser.parse_args(argv)
    checked = hits = errors = 0
    for path in args.paths:
        count = 0
        try:
            for file in text_files(path):
                with file.open("rb") as stream:
                    if b"\x00" in stream.read(4096):
                        continue
                    stream.seek(0)
                    found = scan_text(stream.read().decode("utf-8", errors="replace"), file)
                count += 1
                hits += len(found)
                for match in found:
                    print("FOUND", match)
            if count == 0:
                raise ValueError("没有可读文本")
        except (OSError, ValueError) as error:
            errors += 1
            print(f"SCAN_ERROR {path}: {error}", file=sys.stderr)
        checked += count
    print(f"runtime log scan: text_files={checked} hits={hits} errors={errors}")
    return 2 if errors else int(bool(hits))


if __name__ == "__main__":
    raise SystemExit(main())
