
import os
from pathlib import Path
import pwd
import subprocess
import tempfile
from .sql import prepare_files


def check(condition, message):
    if not condition:
        raise ValueError(message)


class PgSession:
    """Use a separate temporary database per repeat and retain its session for replay."""

    def __init__(self, folder, source, postgres_bin):
        self.source = source
        self.postgres = postgres_bin
        self.builds = 0
        self.folder = folder
        self.tmp = tempfile.TemporaryDirectory(prefix="aq192_")
        self.ctl = self.sql = self.err = None

    def start(self):
        sock = Path(self.tmp.name)
        db = sock / "data"
        user = pwd.getpwuid(os.getuid()).pw_name
        env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
        env.update(PGCONNECT_TIMEOUT="10", PGCLIENTENCODING="UTF8")
        subprocess.run(
            [
                self.postgres / "initdb",
                "-D",
                db,
                "-U",
                user,
                "-E",
                "UTF8",
                "--no-locale",
                "--auth-local=peer",
                "--auth-host=reject",
            ],
            env=env,
            stdout=subprocess.DEVNULL,
            check=True,
        )
        ctl = [str(self.postgres / "pg_ctl"), "-D", str(db), "-w", "-t", "30"]
        subprocess.run(
            [
                *ctl,
                "-o",
                f"-k {sock} -p 55449 -c listen_addresses='' -c max_parallel_workers_per_gather=0",
                "-l",
                str(self.folder / "server.log"),
                "start",
            ],
            env=env,
            stdout=subprocess.DEVNULL,
            check=True,
        )
        self.ctl = ctl
        self.err = (self.folder / "psql.log").open("w")
        self.sql = subprocess.Popen(
            [
                self.postgres / "psql",
                "-X",
                "-qAt",
                "-v",
                "ON_ERROR_STOP=1",
                "-h",
                sock,
                "-p",
                "55449",
                "-U",
                user,
                "-d",
                "postgres",
            ],
            cwd=self.folder,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.err,
            text=True,
        )
        check(self.execute("SELECT 1;") == ["1"], "数据库连接失败")

    def execute(self, command):
        self.sql.stdin.write(command + "\n\\echo END_RESPONSE\n")
        self.sql.stdin.flush()
        output = []
        for line in self.sql.stdout:
            value = line.rstrip("\n")
            if value == "END_RESPONSE":
                return output
            if value:
                output.append(value)
        raise RuntimeError((self.folder / "psql.log").read_text(encoding="utf-8")[-1400:])

    def prepare(self, qs):
        prepare_files(self.folder, qs, self.source)
        script = (self.folder / "session.psql").read_text(encoding="utf-8")
        setup, found, _ = script.partition(r"\copy (SELECT * FROM sql_answers")
        check(bool(found), "找不到 SQL 预备与结果导出分界")
        (self.folder / "setup.psql").write_text(setup)
        self.execute(r"\i setup.psql")

    def answer(self, q):
        result = self.execute(f"SELECT answer::int FROM sql_answers WHERE id='{q['id']}';")
        check(result in (["0"], ["1"]), f"SQL 结果异常 {q['id']}: {result}")
        return result == ["1"]

    def close(self):
        try:
            if self.sql is not None:
                self.sql.stdin.close()
                self.sql.wait(timeout=30)
        finally:
            if self.err:
                self.err.close()
            try:
                if self.ctl:
                    subprocess.run(
                        [*self.ctl, "-m", "fast", "stop"], stdout=subprocess.DEVNULL, check=True
                    )
            finally:
                self.tmp.cleanup()
