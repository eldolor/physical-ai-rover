# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tools/rover/mission_collect.py

3.373.C: the mission records off the board, from the DESKTOP. One command
pulls each finished record over ssh, adds the process log's lines, the motor
frame log's rows and the what-i-saw report, checks count, bytes and hashes,
puts it in the private walks bucket under `missions/<id>/`, and checks count
and bytes again against the bucket. The board holds no cloud credentials.

    python -m tools.rover.mission_collect list
    python -m tools.rover.mission_collect collect --id <id> [--id <id>] --priority normal
    python -m tools.rover.mission_collect collect --all --priority normal
    python -m tools.rover.mission_collect prune [--delete] --priority normal

`--source DIR` takes the simulator's records on this machine instead of the
board's (`--log FILE` names the servers' log). `--to DIR` files them in a
directory instead of the bucket. The bucket is RECORDING_BUCKET, else the
recordings stack's export; the AWS profile is `--profile`, else AWS_PROFILE.

**Whole means `collected.json`.** It is written last, once the store's own
listing gave the count and bytes of everything sent, and it names each file
with its size, SHA-256 and MD5. A cut at any point leaves a record without
it, or with one the listing contradicts, and the next run sends the rest.
Nothing in the store is replaced by less: a record with a smaller or missing
file is refused before anything is sent.

`prune` is the retention (the user, 2026-12-12: 7 days after the bucket's
copy was verified). It lists what may go; only `--delete` deletes, and only
finished records whose every file hashes to what the bucket holds. An
unfinished record is never deleted (3.373.A, "Where it lives").

Frames, scans and maps show the house: they go to the private bucket and to
the staging directory (mode 700, emptied after each record), nowhere else.
"""

import argparse
import base64
import concurrent.futures
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from control.walk_store import SAFE_NAME, S3WalkStore, _is_not_found, make_s3_client   # noqa: E402
from tools.jetson import board_lock                                                    # noqa: E402
from tools.rover import mission_board                                                  # noqa: E402

PREFIX = "missions"
MANIFEST = "collected.json"
FORMAT = 1
KEEP_S = 7 * 86400.0
PUTS = 8
BUCKET_EXPORT = "vision-picar-recordings-s3-BucketName"
EXTRA = ("logs/", "what-i-saw/")
# A record's own files. The Lab's later ones (eval.json, replay-*.json) are
# not: they are left alone and never counted.
RECORD_FILE = re.compile(r"^(frame-\d+\.\w+|walk\.jsonl|trace\.jsonl|robot\.jsonl|choices\.jsonl"
                         r"|meta\.json|sensors/.+)$")


class CollectError(Exception):
    """One record that could not be taken; the others go on."""


def plain(e) -> str:
    """An error without the bucket's name or the account id, which AWS puts
    in its messages."""
    resp = getattr(e, "response", None)
    if isinstance(resp, dict):
        return f"AWS answered {(resp.get('Error') or {}).get('Code')} to {getattr(e, 'operation_name', '?')}"
    if type(e).__module__.startswith(("botocore", "boto3")):
        return type(e).__name__
    return f"{type(e).__name__}: {e}" if not isinstance(e, CollectError) else str(e)


def safe_path(rel) -> bool:
    return isinstance(rel, str) and all(SAFE_NAME.match(p) and ".." not in p for p in rel.split("/"))


# ---------- the store ----------

class S3Records:
    """`missions/<id>/...` in the walks bucket. `WalkStore` files are flat;
    a mission's are not, so this lists and puts by path on the same client."""

    remote = True

    def __init__(self, bucket, client=None):
        self.walks = S3WalkStore(bucket, prefix=PREFIX, client=client or make_s3_client())

    def _key(self, name, rel):
        if not safe_path(rel):
            raise CollectError(f"a file name the bucket's layout refuses: {rel!r}")
        return self.walks._walk_prefix(name) + rel

    def list(self, name) -> dict:
        """{path: (bytes, md5 or None, modified)}. An object put in one part
        under the bucket's AES256 encryption has its MD5 as its ETag."""
        wp, out = self.walks._walk_prefix(name), {}
        for page in self.walks._pages(Prefix=wp):
            for o in page.get("Contents", []):
                etag = str(o.get("ETag", "")).strip('"')
                when = o.get("LastModified")
                out[o["Key"][len(wp):]] = (o["Size"], etag if re.fullmatch(r"[0-9a-f]{32}", etag) else None,
                                           when.timestamp() if when is not None else None)
        return out

    def read(self, name, rel) -> bytes:
        try:
            return self.walks.client.get_object(Bucket=self.walks.bucket,
                                                Key=self._key(name, rel))["Body"].read()
        except Exception as e:
            if _is_not_found(e):
                raise FileNotFoundError(rel) from None
            raise

    def put(self, name, rel, data: bytes) -> None:
        self.walks.client.put_object(
            Bucket=self.walks.bucket, Key=self._key(name, rel), Body=data,
            ContentMD5=base64.b64encode(hashlib.md5(data).digest()).decode())


class DirRecords:
    """The same layout in a directory. A file appears whole or not at all."""

    remote = False

    def __init__(self, root):
        self.root = Path(root).resolve()

    def list(self, name) -> dict:
        d, out = self.root / name, {}
        for p in d.rglob("*") if d.is_dir() else ():
            rel = p.relative_to(d).as_posix()
            if p.is_file() and safe_path(rel):
                out[rel] = (p.stat().st_size, hashlib.md5(p.read_bytes()).hexdigest(), p.stat().st_mtime)
        return out

    def read(self, name, rel) -> bytes:
        return (self.root / name / rel).read_bytes()

    def put(self, name, rel, data: bytes) -> None:
        if not safe_path(rel):
            raise CollectError(f"a file name the store refuses: {rel!r}")
        p = self.root / name / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f".{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)


def manifest_of(store, name):
    """collected.json, or None when it is absent or not one of ours."""
    try:
        m = json.loads(store.read(name, MANIFEST))
    except (FileNotFoundError, ValueError):
        return None
    ok = (isinstance(m, dict) and m.get("format") == FORMAT and m.get("name") == name
          and isinstance(m.get("record"), dict) and isinstance(m.get("extra"), dict))
    return m if ok else None


def missing_from(listing: dict, files: dict) -> list:
    """The manifest's files the listing lacks, or holds with other bytes."""
    return sorted(rel for rel, (size, _, md5) in files.items()
                  if rel not in listing or listing[rel][0] != size
                  or (listing[rel][1] is not None and listing[rel][1] != md5))


def is_whole(store, name, manifest=None, listing=None) -> bool:
    manifest = manifest or manifest_of(store, name)
    if manifest is None:
        return False
    listing = store.list(name) if listing is None else listing
    return not missing_from(listing, {**manifest["record"], **manifest["extra"]})


# ---------- the source ----------

class Source:
    """The board over ssh, or this machine's own records."""

    def __init__(self, directory=None, **ask):
        self.local = directory is not None
        self.ask = {k: v for k, v in ask.items() if v is not None}
        if self.local:
            for key in ("saw", "frame_log"):        # as typed here, not from the source's own folder
                if key in self.ask:
                    self.ask[key] = str(Path(self.ask[key]).expanduser().resolve())
            self.ask["root"] = str(Path(directory).resolve())
        else:
            self.ask["stack"] = True

    def command(self, verb, **more) -> list:
        token = {} if self.local else {"token": os.environ.get("PICAR_BOARD_TOKEN", "")}
        ask = json.dumps({**self.ask, **token, **more, "verb": verb})
        code = Path(mission_board.__file__).read_text()
        return [sys.executable, "-c", code, ask] if self.local else board_lock.remote(code, ask)

    def call(self, verb, timeout=600, **more) -> dict:
        try:
            r = subprocess.run(self.command(verb, **more), capture_output=True, text=True,
                               timeout=timeout, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise CollectError(f"{verb}: no answer in {timeout:.0f} s") from None
        if r.returncode:
            raise CollectError(f"{verb}: {(r.stderr.strip() or 'exit %d' % r.returncode)[-400:]}")
        try:
            return json.loads(r.stdout)
        except ValueError:
            raise CollectError(f"{verb}: the answer was cut") from None

    def records(self) -> list:
        """Every record. No directory at all is an error, never "none"."""
        got = self.call("list")
        if not got["root_found"]:
            raise CollectError("no missions directory at the source")
        return got["records"]

    def pull(self, name, into: Path) -> dict:
        """The record into `into`, checked against the manifest that ends the
        stream; that manifest."""
        with contextlib.ExitStack() as stack:
            err = stack.enter_context(open(into / ".stderr", "w+b"))
            proc = subprocess.Popen(self.command("pull", name=name), stdout=subprocess.PIPE,
                                    stderr=err, stdin=subprocess.DEVNULL)
            stack.callback(_end, proc)
            got, manifest, broken = {}, None, None
            try:
                with tarfile.open(fileobj=proc.stdout, mode="r|") as tar:
                    for member in tar:
                        if not member.isreg() or manifest is not None:
                            raise CollectError(f"an entry no record has: {member.name!r}")
                        if member.name == "manifest.json":
                            manifest = json.loads(tar.extractfile(member).read())
                            continue
                        if not member.name.startswith(("record/", "extra/")) or not safe_path(member.name):
                            raise CollectError(f"a file name no record has: {member.name!r}")
                        got[member.name] = _save(tar.extractfile(member), into / member.name)
                while proc.stdout.read(65536):      # tar's padding, so the writer can end
                    pass
            except (tarfile.TarError, EOFError, ValueError) as e:
                broken = e
            except CollectError:
                proc.kill()
                raise
            code = proc.wait(timeout=60)
            err.seek(0)
            said = err.read().decode("utf-8", "replace").strip()[-400:]
        if code == mission_board.REFUSED:
            raise CollectError(f"left alone: {said}")
        if code or broken is not None or manifest is None:
            raise CollectError(f"the pull was cut ({said or broken or 'exit %d' % code})")
        want = {**{"record/" + r: v for r, v in manifest["record"].items()},
                **{"extra/" + r: v for r, v in manifest["extra"].items()}}
        if manifest["changed"]:
            raise CollectError("it changed while it was read")
        if want != got:
            raise CollectError(f"{len(got)} files arrived, not the {len(want)} the source hashed")
        if not manifest["record"]:
            raise CollectError("it holds no file")
        return manifest


def _end(proc):
    if proc.poll() is None:
        proc.kill()
    proc.stdout.close()
    proc.wait()


def _save(f, path: Path) -> list:
    path.parent.mkdir(parents=True, exist_ok=True)
    sha, size = hashlib.sha256(), 0
    with open(path, "wb") as out:
        while block := f.read(1024 * 1024):
            out.write(block)
            sha.update(block)
            size += len(block)
    return [size, sha.hexdigest()]


# ---------- one record into the store ----------

def _entry(data: bytes) -> list:
    return [len(data), hashlib.sha256(data).hexdigest(), hashlib.md5(data).hexdigest()]


def refuse_less(name, record, old, listing) -> None:
    """Raises when the store holds more of the record than the source does."""
    more = sorted(rel for rel, held in listing.items() if RECORD_FILE.match(rel)
                  and (rel not in record or held[0] > record[rel][0]))
    more += sorted(rel for rel in (old or {}).get("record", {}) if rel not in record and rel not in more)
    if more:
        raise CollectError(f"the store holds more than the source: {len(more)} files, {more[0]} first; "
                           "nothing was sent")


def file_record(store, name, staged: Path, pulled: dict, source: str, say=lambda *_: None,
                clock=time.time) -> dict:
    """The staged record into the store, and collected.json once the store's
    listing shows it whole. {"files", "bytes", "sent", "kept"}."""
    old, listing = manifest_of(store, name), store.list(name)
    record = {rel: _entry((staged / "record" / rel).read_bytes()) for rel in pulled["record"]}
    extra = {rel: _entry((staged / "extra" / rel).read_bytes()) for rel in pulled["extra"]}
    if [v[:2] for v in (*record.values(), *extra.values())] != \
            [list(v) for v in (*pulled["record"].values(), *pulled["extra"].values())]:
        raise CollectError("a staged file changed on this disk")
    refuse_less(name, record, old, listing)
    # A log line rotated away since an earlier run, or a report the robot has
    # dropped: the store's fuller copy stays, and is named as it is.
    kept = sorted(rel for rel, held in listing.items() if rel.startswith(EXTRA)
                  and (rel not in extra or held[0] > extra[rel][0]))
    for rel in kept:
        extra[rel] = _entry(store.read(name, rel))
    files = {**record, **extra}
    todo = [rel for rel in missing_from(listing, files) if rel not in kept]
    # An object whose MD5 the listing cannot give is sent again, not trusted.
    todo += [rel for rel in files if rel not in todo and rel not in kept and listing[rel][1] is None]

    def send(rel):
        part = "record" if rel in record else "extra"
        store.put(name, rel, (staged / part / rel).read_bytes())
    with concurrent.futures.ThreadPoolExecutor(PUTS) as pool:
        jobs = [pool.submit(send, rel) for rel in todo]
        try:
            for job in concurrent.futures.as_completed(jobs):
                job.result()
        except BaseException:
            for job in jobs:
                job.cancel()
            raise
    after = store.list(name)
    wrong = missing_from(after, files)
    held = {rel: after[rel][0] for rel in files if rel in after}
    count, size = len(files), sum(v[0] for v in files.values())
    if wrong or len(held) != count or sum(held.values()) != size:
        raise CollectError(f"the store's copy is not whole: {len(held)} of {count} files, "
                           f"{sum(held.values())} of {size} bytes")
    same = old is not None and old["record"] == record and old["extra"] == extra
    keys = ("newest_mtime_ns", "parts")
    if (not same or any(old.get(k) != pulled[k] for k in keys)
            or (not parts_final(old) and parts_final(pulled))):
        now = clock()
        manifest = {"format": FORMAT, "name": name, "source": source,
                    **{k: pulled.get(k) for k in ("state", "unfinished", "why", "kind", "body", "outcome",
                                                  "started_at", "ended_at", "newest_mtime_ns", "skipped",
                                                  "notes", "parts", "pulled_at")},
                    "files": count, "bytes": size,
                    # The retention counts from here: new bytes start it over.
                    "verified_at": old["verified_at"] if same else round(now, 3),
                    "verified": old["verified"] if same else
                    datetime.datetime.fromtimestamp(now, datetime.timezone.utc).isoformat(timespec="seconds"),
                    "record": record, "extra": extra}
        store.put(name, MANIFEST, json.dumps(manifest, indent=1).encode())
        if manifest_of(store, name) != json.loads(json.dumps(manifest)):
            raise CollectError("collected.json did not read back as written")
    return {"files": count, "bytes": size, "sent": len(todo), "kept": len(kept),
            "log_cut": pulled["notes"].get("log_segments_cut")}


def parts_final(m) -> bool:
    """Read late enough that no line of this mission can still be logged."""
    return m.get("ended_at") is None or m["pulled_at"] > m["ended_at"] + mission_board.LATE_LOG_S


def up_to_date(store, row) -> bool:
    """The store's copy is whole, the source has not changed since, and
    neither have the parts beside it."""
    m = manifest_of(store, row["name"])
    return (m is not None and m.get("parts") == row["parts"] and parts_final(m) and m.get("newest_mtime_ns") == row["newest_mtime_ns"]
            and len(m["record"]) == row["files"]
            and sum(v[0] for v in m["record"].values()) == row["bytes"]
            and is_whole(store, row["name"], m))


def collect(source, store, staging: Path, ids=None, say=print) -> dict:
    """Every record asked for (`ids` None: all). {name: result}; a result
    with `error` was not taken."""
    rows = {r["name"]: r for r in source.records()}
    results = {}
    for name in (ids if ids is not None else rows):
        row = rows.get(name)
        if row is None:
            results[name] = {"error": "no such record"}
        elif row["state"] == "unreadable":
            results[name] = {"error": f"it cannot be read ({row['why']})"}
        elif row["state"] not in mission_board.TAKEN:
            left = f"{row['state']}, left alone ({row['why'] or 'closed under a minute ago'})"
            results[name] = {"error": left} if ids is not None else {"left": left}
        else:
            try:
                if up_to_date(store, row):
                    results[name] = {"files": None, "sent": 0, "already": True}
                else:
                    results[name] = _one(source, store, staging, name)
                results[name].update(state=row["state"], unfinished=row["unfinished"])
            except Exception as e:  # noqa: BLE001 -- one record's failure is not the next one's
                results[name] = {"error": plain(e)}
        say(line(name, results[name]))
    return results


def _one(source, store, staging: Path, name) -> dict:
    part = staging / (name + ".part")
    shutil.rmtree(part, ignore_errors=True)
    part.mkdir(mode=0o700)
    try:
        pulled = source.pull(name, part)
        return file_record(store, name, part, pulled, "local" if source.local else "board")
    finally:
        shutil.rmtree(part, ignore_errors=True)


def line(name, r) -> str:
    if "error" in r:
        return f"{name}  NOT TAKEN: {r['error']}"
    if "left" in r:
        return f"{name}  {r['left']}"
    mark = f"{r['state']}{', UNFINISHED' if r['unfinished'] else ''}"
    if r.get("already"):
        return f"{name}  {mark}: whole in the store already, 0 files sent"
    return (f"{name}  {mark}: {r['files']} files, {r['bytes']:,} bytes, whole in the store "
            f"({r['sent']} files sent, {r['kept']} fuller copies kept)"
            + (f"; damaged log segments, read as far as they go: {', '.join(r['log_cut'])}"
               if r.get("log_cut") else ""))


# ---------- the retention ----------

def prunable(source, store, row, now) -> tuple:
    """(digest, None) when the source's copy may go, else (None, why not)."""
    if row["state"] not in mission_board.TAKEN:
        return None, row["state"]
    if row["unfinished"]:               # 3.373.A, "Where it lives": never deleted
        return None, "unfinished, never deleted"
    if row["skipped"]:
        return None, "it holds files the bucket does not"
    m = manifest_of(store, row["name"])
    if m is None:
        return None, "not in the store"
    listing = store.list(row["name"])
    if not is_whole(store, row["name"], m, listing):
        return None, "the store's copy is not whole"
    # The younger of two clocks: this desktop's when it verified, and the
    # store's own on the files. Not on collected.json, which a later look at
    # the same files rewrites.
    since = max(float(m["verified_at"]), *(listing[rel][2] or 0.0 for rel in (*m["record"], *m["extra"])))
    if now - since < KEEP_S:
        return None, f"verified {(now - since) / 86400:.1f} days ago, kept for 7"
    if not up_to_date(store, row):
        return None, "changed since, or its late parts are not in the store: collect it again"
    got = source.call("hashes", name=row["name"])
    if got["skipped"] or got["record"] != {rel: v[:2] for rel, v in m["record"].items()}:
        return None, "its files are not the ones the store holds"
    return mission_board.digest(got["record"]), None


def prune(source, store, delete=False, now=None, say=print) -> dict:
    """{name: "deleted" | "may go" | why it stays | "error: ..."}."""
    now = time.time() if now is None else now
    if delete and not store.remote:
        raise CollectError("--delete needs the bucket's copy, not a directory's")
    results = {}
    for row in source.records():
        name = row["name"]
        try:
            digest, why = prunable(source, store, row, now)
            if digest is None:
                results[name] = f"stays: {why}"
            elif not delete:
                results[name] = "may go"
            else:
                source.call("delete", name=name, digest=digest)
                results[name] = "deleted"
        except Exception as e:  # noqa: BLE001 -- what is not certain stays
            results[name] = f"error: {plain(e)}"
        say(f"{name}  {results[name]} ({row['files']} files, {row['bytes']:,} bytes)")
    return results


# ---------- the command ----------

def bucket_name(given=None) -> str:
    name = given or os.environ.get("RECORDING_BUCKET", "").strip()
    if name:
        return name
    import boto3
    pages = boto3.client("cloudformation").get_paginator("list_exports").paginate()
    for page in pages:
        for e in page["Exports"]:
            if e["Name"] == BUCKET_EXPORT:
                return e["Value"]
    raise CollectError(f"no walks bucket: set RECORDING_BUCKET (no export {BUCKET_EXPORT})")


@contextlib.contextmanager
def staging_dir(path):
    """This run's own staging directory; one collector at a time."""
    d = Path(path).expanduser()
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(d, 0o700)
    with open(d / ".lock", "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise CollectError("another collector is running") from None
        for left in d.glob("*.part"):       # a killed run's frames
            shutil.rmtree(left, ignore_errors=True)
        yield d


def needs_the_lock(args) -> bool:
    """True when this call must run under the board's lock and does not yet."""
    return args.source is None and args.verb != "list" and not os.environ.get("PICAR_BOARD_TOKEN")


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[1],
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="verb", required=True)
    for verb in ("list", "collect", "prune"):
        s = sub.add_parser(verb)
        s.add_argument("--source", help="a missions directory on this machine (default: the board)")
        s.add_argument("--root", help="the board's missions directory, when it is not picar-stack's")
        s.add_argument("--log", action="append", help="the servers' log at the source (repeat)")
        s.add_argument("--saw", help="the what-i-saw directory at the source")
        s.add_argument("--frame-log", help="the motor frame log's directory at the source")
        if verb == "list":
            continue
        s.add_argument("--to", help="a directory instead of the walks bucket")
        s.add_argument("--profile", help="the AWS profile (default: AWS_PROFILE)")
        s.add_argument("--priority", choices=board_lock.LEVELS,
                       help="the board lock's queue (or PICAR_LOCK_PRIORITY)")
        s.add_argument("--wait", default="0", help="seconds to wait for a busy board")
        if verb == "collect":
            s.add_argument("--staging", default="~/.picar-missions")
            which = s.add_mutually_exclusive_group(required=True)
            which.add_argument("--id", action="append")
            which.add_argument("--all", action="store_true")
        else:
            s.add_argument("--delete", action="store_true", help="delete what may go (default: list it)")
    args = p.parse_args(argv)
    if needs_the_lock(args):
        level = ["--priority", args.priority] if args.priority else []
        return board_lock.main(["run", *level, "--wait", args.wait, "--why", f"3.373.C {args.verb} records",
                                "--", sys.executable, str(Path(__file__).resolve()), *argv])
    source = Source(args.source, root=args.root, logs=args.log, saw=args.saw, frame_log=args.frame_log)
    try:
        if args.verb == "list":
            got = source.records()
            for r in got:
                print(f"{r['name']}  {r['state']}{', UNFINISHED' if r['unfinished'] else ''}  "
                      f"{r['files']} files  {r['bytes']:,} bytes  {r['body']}"
                      + (f"  ({r['why']})" if r["why"] else ""))
            print(f"{len(got)} records, {sum(r['bytes'] for r in got):,} bytes")
            return 0
        if args.profile:
            os.environ["AWS_PROFILE"] = args.profile
        store = DirRecords(args.to) if args.to else S3Records(bucket_name())
        if args.verb == "prune":
            results = prune(source, store, delete=args.delete)
            print(f"{sum(v == 'deleted' for v in results.values())} deleted, "
                  f"{sum(v == 'may go' for v in results.values())} may go, of {len(results)}")
            return int(any(v.startswith("error") for v in results.values()))
        with staging_dir(args.staging) as staging:
            results = collect(source, store, staging, None if args.all else list(dict.fromkeys(args.id)))
        print(f"{sum('error' not in r and 'left' not in r for r in results.values())} whole in the store, "
              f"{sum('left' in r for r in results.values())} left alone, "
              f"{sum('error' in r for r in results.values())} not taken")
        return int(any("error" in r for r in results.values()))
    except Exception as e:  # noqa: BLE001 -- said in one line, without the bucket's name
        print(f"mission_collect: {plain(e)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
