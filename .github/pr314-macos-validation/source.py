"""Identify the tested source independently of the one-off validation files."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

workflow = ".github/workflows/pr314-macos-lock.yml"
support = ".github/pr314-macos-validation/"
paths = subprocess.check_output(["git", "ls-files", "-z"]).decode().split("\0")
source = {
    name: hashlib.sha256(Path(name).read_bytes()).hexdigest()
    for name in sorted(set(paths) - {""})
    if name != workflow and not name.startswith(support) and Path(name).is_file()
}
payload = (json.dumps(source, indent=2) + "\n").encode()
digest = hashlib.sha256(payload).hexdigest()
Path(sys.argv[1]).write_bytes(payload)
print(f"candidate source manifest: {len(source)} files, SHA256 {digest}")
if digest != "9cb5a1f9488fa57fea4c667e5171cd0c505de744e2c6952042772070835412c8":
    raise SystemExit("candidate source identity mismatch")
