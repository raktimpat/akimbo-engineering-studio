"""Build and verify a deterministic, self-contained RAG Evidence Gate zipapp."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

PROJECT = Path(__file__).resolve().parent
VERSION_RE = re.compile(r"(?:0|[1-9][0-9]{0,8})\.(?:0|[1-9][0-9]{0,8})\.(?:0|[1-9][0-9]{0,8})")
TIMESTAMP = (1980, 1, 1, 0, 0, 0)


def version() -> str:
    value = (PROJECT / "VERSION").read_text(encoding="utf-8").strip()
    if not VERSION_RE.fullmatch(value):
        raise ValueError("VERSION must contain an unprefixed numeric semantic version (X.Y.Z)")
    return value


def names() -> tuple[str, str]:
    name = f"rag-evidence-gate-{version()}.pyz"
    return name, f"{name}.sha256"


def archive_bytes() -> bytes:
    """Create an executable Python ZIP archive independent of filesystem mtimes."""
    value = version()
    # The launcher is generated from our validated, numeric-only version.
    launcher = (
        "import sys\n"
        "from gate import main\n"
        "if sys.argv[1:] == ['--version']:\n"
        f"    print('rag-evidence-gate {value}')\n"
        "    raise SystemExit(0)\n"
        "raise SystemExit(main())\n"
    ).encode("utf-8")
    entries = {
        "__main__.py": launcher,
        "gate.py": (PROJECT / "gate.py").read_bytes(),
        "VERSION": (value + "\n").encode("ascii"),
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_STORED) as archive:
        for name in sorted(entries):
            info = zipfile.ZipInfo(name, date_time=TIMESTAMP)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            info.compress_type = zipfile.ZIP_STORED
            archive.writestr(info, entries[name])
    return out.getvalue()


def checksum_bytes(data: bytes, filename: str) -> bytes:
    return f"{hashlib.sha256(data).hexdigest()}  {filename}\n".encode("ascii")


def smoke(artifact_name: str, data: bytes) -> None:
    """Execute the already verified bytes from an isolated temporary directory."""
    with tempfile.TemporaryDirectory() as cwd:
        artifact = Path(cwd) / artifact_name
        artifact.write_bytes(data)
        base = [sys.executable, "-I", str(artifact)]

        def run(args: list[str], payload: bytes | None = None) -> subprocess.CompletedProcess:
            return subprocess.run(
                base + args, cwd=cwd, input=payload, capture_output=True, timeout=15
            )

        result = run(["--version"])
        if result.returncode != 0 or result.stdout.decode("utf-8").strip() != f"rag-evidence-gate {version()}":
            raise ValueError("archive version smoke failed")
        result = run(["--help"])
        if result.returncode != 0 or b"usage:" not in result.stdout:
            raise ValueError("archive help smoke failed")
        cases = [
            (0, "PASS", (PROJECT / "examples/pass.json").read_bytes()),
            (1, "FAIL", (PROJECT / "examples/fail.json").read_bytes()),
            (2, "INVALID", b"{not json}"),
        ]
        for code, status, payload in cases:
            result = run(["-"], payload)
            if result.returncode != code:
                raise ValueError(f"archive {status} exit-code smoke failed")
            try:
                report = json.loads(result.stdout)
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError(f"archive {status} report was not valid JSON") from exc
            if not isinstance(report, dict) or report.get("status") != status:
                raise ValueError(f"archive {status} JSON status smoke failed")


def verify(directory: Path) -> None:
    """Require exact source-derived bytes and sidecar before executing the artifact."""
    artifact_name, sidecar_name = names()
    artifact = directory / artifact_name
    sidecar = directory / sidecar_name
    expected = archive_bytes()
    if artifact.is_symlink() or sidecar.is_symlink():
        raise ValueError("release assets must not be symbolic links")
    # Limit reads before touching a potentially corrupted or oversized download.
    with artifact.open("rb") as stream:
        data = stream.read(len(expected) + 1)
    if data != expected:
        raise ValueError("artifact bytes differ from the canonical source-derived archive")
    expected_sidecar = checksum_bytes(expected, artifact_name)
    with sidecar.open("rb") as stream:
        checksum = stream.read(len(expected_sidecar) + 1)
    if checksum != expected_sidecar:
        raise ValueError("checksum sidecar differs from the canonical source-derived checksum")
    smoke(artifact_name, data)
    print(f"Verified {artifact_name} (SHA-256 {hashlib.sha256(data).hexdigest()})")


def build(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    artifact_name, sidecar_name = names()
    data = archive_bytes()
    # Preflight the pair and use exclusive creation again to handle races.
    outputs = [(directory / artifact_name, data),
               (directory / sidecar_name, checksum_bytes(data, artifact_name))]
    for path, _ in outputs:
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"release asset already exists: {path}")
    created: list[Path] = []
    try:
        for path, content in outputs:
            with path.open("xb") as out:
                created.append(path)
                out.write(content)
        verify(directory)
    except BaseException:
        # Never remove an existing asset; clean up only assets opened above.
        for path in created:
            path.unlink(missing_ok=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("build", "verify"))
    parser.add_argument("--directory", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.operation == "build":
            build(args.directory)
        else:
            verify(args.directory)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"Release operation failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
