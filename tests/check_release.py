"""Check the offline kit without invoking any device or bundled executable."""
from pathlib import Path, PurePosixPath
import hashlib
import io
import re
import subprocess
import sys
import tarfile


root = Path(__file__).resolve().parents[1]
skill = root / "skills" / "ascend-uboe-repair"
launcher = (skill / "scripts/hixl-d2rh").read_text(encoding="utf-8")
expected = re.search(r"^expected=([a-f0-9]{64})$", launcher, re.M).group(1)
parts = [skill / "assets" / f"hixl-d2rh-arm64-cann9.2.1.tar.gz.part{i:03d}"
         for i in range(1, 6)]
data = b"".join(f.read_bytes() for f in parts)
if hashlib.sha256(data).hexdigest() != expected:
    raise SystemExit("Corrupt HIXL payload")
with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
    for member in archive:
        path = PurePosixPath(member.name)
        if (path.is_absolute() or ".." in path.parts or path.parts[0] != "hixl-d2rh"
                or not (member.isdir() or member.isfile())):
            raise SystemExit(f"Unexpected archive entry {member.name}")
    for filename in ("run", "LICENSE", "Third_Party_Open_Source_Software_Notice",
                     "bin/hixl_comm_bench", "lib/libcann_hixl.so", "SHA256SUMS"):
        if not archive.getmember("hixl-d2rh/" + filename).size:
            raise SystemExit(f"Empty file {filename}")
    hashes = archive.extractfile("hixl-d2rh/SHA256SUMS").read().decode()
    for row in hashes.splitlines():
        digest, filename = row.split(None, 1)
        contents = archive.extractfile(str(PurePosixPath("hixl-d2rh") / filename)).read()
        if hashlib.sha256(contents).hexdigest() != digest:
            raise SystemExit(f"Checksum mismatch {filename}")
for f in [root / "README.md", *skill.rglob("*.md")]:
    body = f.read_text(encoding="utf-8")
    for dest in re.findall(r"\]\(([^)]+)\)", body):
        if dest.startswith("https://"):
            continue
        file, _, anchor = dest.partition("#")
        target = f.parent / file if file else f
        if not target.exists() or (anchor and f'id="{anchor}"' not in target.read_text(encoding="utf-8")):
            raise SystemExit(f"Missing link {f.name} -> {dest}")
for f in (skill / "scripts").iterdir():
    if f.is_file() and b"\r" in f.read_bytes():
        raise SystemExit(f"Unexpected CRLF {f.name}")
subprocess.run([sys.executable, str(skill / "scripts/uboe_check.py"), "--help"],
               check=True, stdout=subprocess.DEVNULL)
print("OK: documentation, CLI, 5 parts, archive manifest and notices", expected)
