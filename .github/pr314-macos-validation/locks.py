"""Exercise the candidate's real lock in separate macOS processes."""
import os
import select
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

binary = Path(sys.argv[1]).resolve()
scenario = sys.argv[2]

def command(path):
    env = dict(os.environ, AIV_TEST_DRIVER_LOCK_PATH=str(path))
    return ([str(binary), "-test.run=^TestDriverOwnershipLockRecoversAfterProcessDeath$"], env)

@contextmanager
def hold(path):
    args, env = command(path)
    with subprocess.Popen(args, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True) as child:
        try:
            assert select.select([child.stdout], [], [], 15)[0], "lock holder did not report readiness"
            line = child.stdout.readline()
            if line != "holding\n":
                child.stdin.close()
                child.wait(timeout=10)
                raise AssertionError(f"failed to hold {path}: {line}{child.stdout.read()}")
            yield
            child.communicate("\n", timeout=15)
            assert child.returncode == 0, f"lock holder exited {child.returncode}"
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=15)

def assert_exclusive(first, alias):
    assert os.path.samefile(first, alias)
    with hold(first):
        args, env = command(alias)
        contender = subprocess.run(args, env=env, input="\n", capture_output=True, text=True, timeout=15)
        assert contender.returncode != 0 and "timed out waiting" in contender.stdout, contender.stdout + contender.stderr
    with hold(alias):
        pass
    print(f"PASS held {first.name}; refused {alias.name} until release", flush=True)

def case_insensitive():
    with tempfile.TemporaryDirectory(dir=os.environ["AIV_TEST_CASE_INSENSITIVE_DIR"]) as path:
        root = Path(path)
        first, alias = root / "SharedState", root / "sharedstate"
        first.mkdir()
        assert_exclusive(first, alias)

def case_sensitive():
    with tempfile.TemporaryDirectory(dir=os.environ["AIV_TEST_CASE_SENSITIVE_DIR"]) as path:
        root = Path(path)
        first, other = root / "SeparateState", root / "separatestate"
        first.mkdir()
        other.mkdir()
        assert not os.path.samefile(first, other)
        with hold(first), hold(other):
            print("PASS distinct case-sensitive paths held both locks concurrently", flush=True)

def symlink():
    with tempfile.TemporaryDirectory(dir=os.environ["AIV_TEST_CASE_INSENSITIVE_DIR"]) as path:
        root = Path(path)
        first, alias = root / "State", root / "alias"
        first.mkdir()
        alias.symlink_to(first, target_is_directory=True)
        assert_exclusive(first, alias)

def permission():
    assert os.geteuid() != 0, "test requires an ordinary OS account"
    with tempfile.TemporaryDirectory() as path:
        parent = Path(path) / "search-only"
        state = parent / "project" / "state"
        state.mkdir(parents=True)
        parent.chmod(0o100)
        try:
            assert state.is_dir()
            (state / "can-write").touch()
            try:
                os.listdir(parent)
            except PermissionError as exc:
                print(f"Fixture confirmed searchable and not listable: {exc}", flush=True)
            else:
                raise AssertionError("fixture did not deny listing")
            args, env = command(state)
            result = subprocess.run(args, env=env, input="\n", capture_output=True, text=True, timeout=15)
            print(result.stdout + result.stderr, end="", flush=True)
        finally:
            parent.chmod(0o700)
        with hold(state):
            print("Control acquired the same state lock with ancestor listing restored", flush=True)
        assert result.returncode == 0 and "holding" in result.stdout, "failed to lock through a search-only ancestor"
        print("PASS state locked through a search-only ancestor", flush=True)

{"insensitive": case_insensitive, "sensitive": case_sensitive,
 "symlink": symlink, "permission": permission}[scenario]()
