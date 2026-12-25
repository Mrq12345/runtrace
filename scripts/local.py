"""Start the two local services using the current Python environment and a built Java jar."""
import argparse
from contextlib import ExitStack, contextmanager, nullcontext
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_JAR = ROOT / "backend" / "target" / "experiment-relay.jar"


def available_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


@contextmanager
def running(command, *, log_path, environment, cwd, health_url):
    with log_path.open("wb") as log:
        process = subprocess.Popen(command, cwd=cwd, env=environment, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 35
            while process.poll() is None and time.monotonic() < deadline:
                try:
                    with urlopen(health_url, timeout=1) as response:
                        if response.status == 200:
                            break
                except (OSError, URLError):
                    time.sleep(0.2)
            else:
                log.flush()
                tail = log_path.read_text(encoding="utf-8", errors="replace")[-5000:]
                raise RuntimeError(f"Service did not start on {health_url}\n{tail}")
            yield process
        finally:
            if process.poll() is None:
                if os.name == "nt":
                    # Windows virtual environments use a launcher with a child interpreter.
                    subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
                else:
                    process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def java_service(jar, app_port, agent_port, data, logs, extra_environment=None):
    database = (data / "relay").resolve().as_posix()
    return running(["java", "-jar", str(jar.resolve())], cwd=ROOT, log_path=logs / "java.log",
                   environment={**os.environ, "APP_PORT": str(app_port), "APP_BIND_ADDRESS": "127.0.0.1",
                                "RELAY_DB_URL": os.environ.get("RELAY_DB_URL", f"jdbc:h2:file:{database};WRITE_DELAY=0"),
                                "AGENT_BASE_URL": f"http://127.0.0.1:{agent_port}", **(extra_environment or {})},
                   health_url=f"http://127.0.0.1:{app_port}/api/health")


def agent_service(agent_port, logs, extra_environment=None):
    command = [sys.executable, "-m", "uvicorn", "relay_agent:app", "--host", "127.0.0.1",
               "--port", str(agent_port)]
    return running(command, cwd=ROOT / "agent", log_path=logs / "agent.log",
                   environment={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", **(extra_environment or {})},
                   health_url=f"http://127.0.0.1:{agent_port}/health")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jar", type=Path, default=DEFAULT_JAR)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--agent-port", type=int, default=8000)
    parser.add_argument("--data", type=Path)
    parser.add_argument("--logs", type=Path, help="Store service logs in this directory")
    parser.add_argument("--demo-group", action="store_true", help="Start two local demo accounts with temporary passwords")
    args = parser.parse_args()
    if not args.jar.is_file():
        parser.error("Missing jar. Run mvn -f backend/pom.xml package first, or pass --jar.")
    if args.port == args.agent_port:
        parser.error("The Web and agent ports must differ.")
    environment = {}
    accounts = {}
    if args.demo_group:
        accounts = {username: secrets.token_urlsafe(18) for username in ("alice", "bob")}
        environment = {"RELAY_GROUP_MODE": "true", "RELAY_GROUP_USERS": json.dumps(accounts), "RELAY_SECURE_COOKIE": "false"}
    group = args.demo_group or os.environ.get("RELAY_GROUP_MODE", "false").lower() == "true"
    data = args.data or ROOT / "data" / ("group-demo" if args.demo_group else "group" if group else ".")
    if args.logs:
        args.logs.mkdir(parents=True, exist_ok=True)
    log_directory = nullcontext(args.logs) if args.logs else tempfile.TemporaryDirectory(prefix="relay-logs-")
    try:
        with log_directory as logs, ExitStack() as services:
            agent = services.enter_context(agent_service(args.agent_port, Path(logs), {
                "RELAY_GRAPH_DB": os.environ.get("RELAY_GRAPH_DB", str((data / "diagnosis.sqlite").resolve())),
            }))
            java = services.enter_context(java_service(args.jar, args.port, args.agent_port, data, Path(logs), environment))
            print(f"Experiment Relay: http://127.0.0.1:{args.port}/", flush=True)
            for user, password in accounts.items():
                print(f"Demo account: {user} / {password}", flush=True)
            print(f"Logs: {logs}. Ctrl+C to stop.", flush=True)
            while agent.poll() is None and java.poll() is None:
                time.sleep(0.5)
            raise SystemExit("A service stopped unexpectedly.")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
