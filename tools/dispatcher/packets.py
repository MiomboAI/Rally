"""Bounded private, content-addressed inputs. No caller-supplied worker paths."""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import re

from . import checkpoint, mailbox, scope

LIMIT = checkpoint.LIMIT
WIRE_LIMIT = LIMIT * 2
RETURN_LIMIT = 16 * 1024


def digest(data):
    return hashlib.sha256(data).hexdigest()


def validate_names(names):
    """Input files may include ordinary spaces, dotfiles and Unicode."""
    if not names:
        raise ValueError("empty input bundle")
    for name in names:
        if (not name.isprintable() or "\\" in name
                or any(part in ("", ".", "..") for part in name.split("/"))):
            raise ValueError("invalid input file name " + repr(name))
    paths = set(names)
    if any(str(parent) in paths for name in names for parent in Path(name).parents):
        raise ValueError("input file name collides with an input directory")


def capture(root):
    root = Path(root).absolute()
    if root.resolve(strict=True) != root or not root.is_dir():
        raise ValueError("input must be an ordinary directory")
    names = []
    for file in root.rglob("*"):
        if file.is_symlink():
            raise ValueError("links are not supported in input bundles")
        if not file.is_dir():
            names.append(str(file.relative_to(root)))
    if len(names) > 2048:
        raise ValueError("too many input files")
    validate_names(names)
    entries, total = {}, 0
    for name in sorted(names):
        data = checkpoint.read_file(root, name)
        total += len(data)
        if total > LIMIT:
            raise ValueError("input exceeds 16 MiB")
        entries[name] = base64.b64encode(data).decode()
    encoded = json.dumps(entries, separators=(",", ":")).encode()
    unpack(encoded)
    return encoded


def unpack(encoded):
    if len(encoded) > WIRE_LIMIT:
        raise ValueError("oversized input")
    data = json.loads(encoded)
    if not isinstance(data, dict) or len(data) > 2048:
        raise ValueError("invalid input manifest")
    validate_names(list(data))
    files = {name: base64.b64decode(value, validate=True) for name, value in data.items()}
    if sum(map(len, files.values())) > LIMIT:
        raise ValueError("oversized input")
    # Support sha256sum READY manifests and READY markers with a separate checksum file.
    for name in ("READY", "SHA256SUMS", "SHA256SUMS.txt"):
        if name not in files:
            continue
        for line in files[name].splitlines():
            match = re.fullmatch(rb"([a-fA-F0-9]{64}) [ *](.+)", line)
            if match:
                path = match[2].decode().removeprefix("./")
                if path not in files or digest(files[path]) != match[1].decode().lower():
                    raise ValueError("input checksum mismatch")
    return files


def stage(home, key, root):
    if not mailbox.KEY.fullmatch(key):
        raise ValueError("invalid request ID")
    encoded = capture(root)
    with mailbox.directory(home, mailbox.local_project(home), create=True) as fd:
        try:
            mailbox.publish(fd, key + ".bundle", json.loads(encoded), WIRE_LIMIT)
        except FileExistsError:
            if fetch(home, mailbox.local_project(home), key) != encoded:
                raise ValueError("input changed for existing request ID")
    return digest(encoded)


def fetch(home, project, key):
    if not mailbox.KEY.fullmatch(key):
        raise ValueError("invalid request ID")
    with mailbox.directory(home, project) as fd:
        return json.dumps(mailbox.read(fd, key + ".bundle", WIRE_LIMIT), separators=(",", ":")).encode()


def install(run, expected, encoded):
    scope.unit(run)
    if digest(encoded) != expected:
        raise ValueError("corrupt private transfer")
    files = unpack(encoded)
    root = scope.STATE / "inputs" / run
    if root.resolve() != root:
        raise ValueError("redirected input directory")
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name, data in files.items():
        dest = root / name
        dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with dest.open("xb") as stream:
            stream.write(data)
        dest.chmod(0o400)
    if digest(capture(root)) != expected:
        raise ValueError("staged input verification failed")
    return dict(run=run, digest=expected)


def transfer(routes, job, attempt):
    origin = job["request_origin"]
    data = routes.request(origin["source"], "exchange", dict(
        fetch=origin["request"], project=origin["confined"],
        worker=origin["worker"], os=routes.nodes[origin["source"]]["os"]))
    encoded = json.dumps(data["bundle"], separators=(",", ":")).encode()
    expected = job["input_digest"]
    if data.get("worker") != origin["worker"] or digest(encoded) != expected:
        raise ValueError("source packet digest mismatch")
    unpack(encoded)
    run = attempt["run"]
    receipt = routes.request(attempt["machine"], "import-input", dict(run=run, digest=expected),
                             data=encoded, timeout=60)
    if receipt != dict(run=run, digest=expected):
        raise ValueError("worker did not verify private input")


class InvalidReturn(ValueError):
    """Public return diagnostics that contain no private paths or file contents."""


def result(run):
    scope.unit(run)
    path = scope.STATE / "returns" / run
    try:
        expected = checkpoint.read_file(path, "READY").decode().split(maxsplit=1)
    except FileNotFoundError:
        return None  # No return has been published yet.
    except (OSError, ValueError) as exc:
        raise InvalidReturn("review READY is unreadable or invalid") from exc
    if not expected or not re.fullmatch("[0-9a-f]{64}", expected[0]):
        raise InvalidReturn("review READY lacks a valid SHA-256 digest")
    try:
        data = checkpoint.read_file(path, "review.md")
    except FileNotFoundError as exc:
        raise InvalidReturn("review.md is missing after READY") from exc
    except (OSError, ValueError) as exc:
        raise InvalidReturn("review.md could not be read or changed during collection") from exc
    if len(data) > RETURN_LIMIT:
        raise InvalidReturn("review.md exceeds the 16 KiB return limit")
    if expected[0] != digest(data):
        raise InvalidReturn("review.md checksum does not match READY")
    return dict(sha256=expected[0], content=base64.b64encode(data).decode())
