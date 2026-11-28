"""启动临时、仅回环监听的 MySQL 8.0.39，运行真实集成测试后自动销毁。

不读取或改动已安装 MySQL 服务的数据目录、账号、端口及配置。
"""

import argparse
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pymysql


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysqld", type=Path)
    parser.add_argument("pytest_args", nargs="*")
    args = parser.parse_args()
    executable = args.mysqld
    if executable is None:
        located = shutil.which("mysqld")
        mysql = shutil.which("mysql")
        executable = (
            Path(located) if located else Path(mysql).with_name("mysqld.exe") if mysql else None
        )
    if executable is None or not executable.is_file():
        parser.error("请使用 --mysqld 指定 MySQL 8.0.39 mysqld.exe")
    version = subprocess.check_output([str(executable), "--version"], text=True)
    if "8.0.39" not in version:
        parser.error("集成测试需要 MySQL 8.0.39")
    root = Path(__file__).resolve().parents[1]
    temp_root = root / ".local"
    temp_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="mysql-test-", dir=temp_root) as directory:
        target = Path(directory).resolve()
        assert target.is_relative_to(temp_root.resolve())
        with (target / "server.log").open("w", encoding="utf-8") as log:
            common = [
                str(executable),
                "--no-defaults",
                f"--basedir={executable.parent.parent}",
                f"--datadir={target / 'data'}",
            ]
            hidden = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.run(
                common + ["--initialize-insecure", "--console"],
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=hidden,
                check=True,
                timeout=90,
            )
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            process = subprocess.Popen(
                common
                + [
                    f"--port={port}",
                    "--bind-address=127.0.0.1",
                    "--mysqlx=OFF",
                    "--skip-log-bin",
                    "--innodb-buffer-pool-size=64M",
                    "--innodb-redo-log-capacity=64M",
                    "--console",
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=hidden,
            )
            try:
                deadline = time.monotonic() + 45
                while True:
                    if process.poll() is not None:
                        raise RuntimeError("临时 MySQL 启动失败")
                    try:
                        connection = pymysql.connect(
                            host="127.0.0.1", port=port, user="root", connect_timeout=1
                        )
                        break
                    except pymysql.Error:
                        if time.monotonic() > deadline:
                            raise RuntimeError("临时 MySQL 启动超时") from None
                        time.sleep(0.2)
                with connection, connection.cursor() as cursor:
                    cursor.execute(
                        "CREATE DATABASE stzb_test CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"
                    )
                env = dict(os.environ)
                env["STZB_TEST_DATABASE_URL"] = (
                    f"mysql+pymysql://root@127.0.0.1:{port}/stzb_test?charset=utf8mb4"
                )
                print(f"Isolated MySQL 8.0.39 ready on loopback port {port}", flush=True)
                return subprocess.call(
                    [sys.executable, "-m", "pytest", *(args.pytest_args or ["-m", "mysql", "-q"])],
                    cwd=root,
                    env=env,
                )
            finally:
                try:
                    connection = pymysql.connect(
                        host="127.0.0.1", port=port, user="root", connect_timeout=1
                    )
                    with connection, connection.cursor() as cursor:
                        cursor.execute("SHUTDOWN")
                except pymysql.Error:
                    pass
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    process.wait(timeout=10)


if __name__ == "__main__":
    raise SystemExit(main())
