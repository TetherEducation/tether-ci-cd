"""Stand-in for `gsutil cp` and `gcloud storage`, with the bucket in a local folder.

Every change to a single file is also added to history.jsonl. Each line is what
visitors could see at that moment, and what a deploy cancelled there leaves behind.
"""

import json
import os
import sys
from pathlib import Path

STATE = Path(os.environ["FAKE_GCS"])
BUCKET = STATE / "bucket.json"
HISTORY = STATE / "history.jsonl"


def load():
    return json.loads(BUCKET.read_text(encoding="utf-8")) if BUCKET.exists() else {}


def save(files):
    BUCKET.write_text(json.dumps(files), encoding="utf-8")
    with HISTORY.open("a", encoding="utf-8") as history:
        history.write(json.dumps(files) + "\n")
    if len(HISTORY.read_text(encoding="utf-8").splitlines()) == int(os.environ.get("CANCEL_AFTER", 0)):
        sys.exit("cancelled")


def gsutil(args):
    cache_control, gzip_extensions = None, []
    while args[0] != "cp":
        if args[0] == "-h":
            cache_control = args.pop(1).partition(": ")[2]
        args.pop(0)
    args.pop(0)
    while args[0].startswith("-"):
        if args[0] == "-z":
            gzip_extensions = args.pop(1).split(",")
        args.pop(0)
    *sources, destination = args
    target = destination.split("/", 3)[3]
    files = load()
    for source in map(Path, sources):
        found = {source.name: source}
        if source.is_dir():
            found = {f"{source.name}/{path.relative_to(source).as_posix()}": path
                     for path in sorted(source.rglob("*")) if path.is_file()}
        if not found:
            sys.exit(f"CommandException: No URLs matched: {source}")
        for name, path in found.items():
            files[target + name if target.endswith("/") or not target else target] = {
                "text": path.read_text(encoding="utf-8"),
                "cacheControl": cache_control,
                "gzip": path.suffix[1:] in gzip_extensions,
                "generation": len(HISTORY.read_text().splitlines()) + 1 if HISTORY.exists() else 1,
            }
            save(files)


def gcloud(args):
    if os.environ.get("GCLOUD_FAILS"):
        sys.exit("ERROR: (gcloud.storage) no access")
    files = load()
    if args[:3] == ["storage", "ls", "--json"]:
        prefix = args[3].split("/", 3)[3].removesuffix("**")
        print(json.dumps([{"url": f"gs://demo/{name}#{file['generation']}", "metadata": {"name": name, **file}}
                          for name, file in files.items() if name.startswith(prefix)]))
        return
    for url in sys.stdin.read().splitlines():
        name, _, generation = url.split("/", 3)[3].rpartition("#")
        assert str(files[name]["generation"]) == generation
        if args[:4] == ["storage", "objects", "update", "-I"]:
            files[name]["customTime"] = args[4].removeprefix("--custom-time=").replace("Z", "+00:00")
        else:
            assert args == ["storage", "rm", "-I"], args
            del files[name]
        save(files)


if __name__ == "__main__":
    sys.stdin.reconfigure(encoding="utf-8")
    {"gsutil": gsutil, "gcloud": gcloud}[sys.argv[1]](sys.argv[2:])
