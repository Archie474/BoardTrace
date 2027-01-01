from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from importlib.resources import files
import os
from pathlib import Path
import sqlite3


class Database:
    def __init__(self, path: Path):
        self.path = path
        self.on_change: Callable[[], None] | None = None

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=3, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def migrate(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
        migrations = sorted(files(__package__).joinpath("migrations").iterdir(), key=lambda item: item.name)
        scripts = [item for item in migrations if item.name.endswith(".sql")]
        with self.transaction(write=True) as connection:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version > len(scripts):
                raise RuntimeError("BoardTrace database belongs to a newer service")
            for index, script in enumerate(scripts[version:], start=version + 1):
                if int(script.name.split("-", 1)[0]) != index:
                    raise RuntimeError("Invalid database migration sequence")
                statement = ""
                for line in script.read_text(encoding="utf-8").splitlines(keepends=True):
                    statement += line
                    if sqlite3.complete_statement(statement):
                        connection.execute(statement)
                        statement = ""
                if statement.strip():
                    raise RuntimeError("Incomplete database migration")
                connection.execute(f"PRAGMA user_version={index}")

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with closing(self.connect()) as connection:
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield connection
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
            if write and connection.total_changes and self.on_change:
                self.on_change()


@contextmanager
def exclusive_service(path: Path) -> Iterator[None]:
    """Keep one local service process per database, including crash recovery."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("A BoardTrace service already uses this database directory") from exc
        yield
