"""Local SQLite storage: tasks, steps, settings, approved folders and the audit log."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
    event,
    select,
)
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    relationship,
    sessionmaker,
)

from nova.config import AppSettings, upgrade_settings


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class TaskRow(Base):
    __tablename__ = "tasks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    instruction: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), index=True)
    plan: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    steps: Mapped[list[StepRow]] = relationship(
        back_populates="task", cascade="all, delete-orphan", order_by="StepRow.index"
    )


class StepRow(Base):
    __tablename__ = "steps"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    index: Mapped[int] = mapped_column(Integer)
    tool: Mapped[str] = mapped_column(String(64))
    args: Mapped[dict] = mapped_column(JSON)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32))
    result: Mapped[str | None] = mapped_column(Text, nullable=True)
    screenshot: Mapped[str | None] = mapped_column(String(260), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    task: Mapped[TaskRow] = relationship(back_populates="steps")


class SettingRow(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class ApprovedFolderRow(Base):
    __tablename__ = "approved_folders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    path: Mapped[str] = mapped_column(String(1024), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditRow(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    task_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(48))
    detail: Mapped[dict] = mapped_column(JSON)


class Database:
    def __init__(self, path: Path | str):
        url = "sqlite:///:memory:" if str(path) == ":memory:" else f"sqlite:///{Path(path)}"
        kwargs: dict = {"connect_args": {"check_same_thread": False}}
        if str(path) == ":memory:":
            from sqlalchemy.pool import StaticPool

            kwargs["poolclass"] = StaticPool
        self.engine = create_engine(url, **kwargs)

        @event.listens_for(self.engine, "connect")
        def _pragmas(conn, _record):  # pragma: no cover - trivial
            cur = conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.close()

        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)

    def session(self) -> Session:
        return self.sessions()

    # ---- settings -------------------------------------------------------
    def load_settings(self) -> AppSettings:
        with self.session() as s:
            row = s.get(SettingRow, "app")
            if row is None:
                return AppSettings()
            try:
                return AppSettings.model_validate(upgrade_settings(json.loads(row.value)))
            except Exception:
                # Corrupt or outdated settings must never stop the app from starting.
                return AppSettings()

    def save_settings(self, settings: AppSettings) -> None:
        with self.session() as s, s.begin():
            s.merge(SettingRow(key="app", value=settings.model_dump_json()))

    # ---- approved folders ----------------------------------------------
    def list_folders(self) -> list[str]:
        with self.session() as s:
            return [r.path for r in s.scalars(select(ApprovedFolderRow).order_by(ApprovedFolderRow.id))]

    def add_folder(self, path: str) -> None:
        with self.session() as s, s.begin():
            if s.scalar(select(ApprovedFolderRow).where(ApprovedFolderRow.path == path)) is None:
                s.add(ApprovedFolderRow(path=path))

    def remove_folder(self, path: str) -> bool:
        with self.session() as s, s.begin():
            row = s.scalar(select(ApprovedFolderRow).where(ApprovedFolderRow.path == path))
            if row is None:
                return False
            s.delete(row)
            return True

    # ---- audit ----------------------------------------------------------
    def audit(self, kind: str, detail: dict, task_id: str | None = None) -> None:
        with self.session() as s, s.begin():
            s.add(AuditRow(kind=kind, detail=detail, task_id=task_id))

    def audit_entries(self, limit: int = 200) -> list[AuditRow]:
        with self.session() as s:
            return list(s.scalars(select(AuditRow).order_by(AuditRow.id.desc()).limit(limit)))

    # ---- tasks ----------------------------------------------------------
    def create_task(self, task_id: str, instruction: str) -> None:
        with self.session() as s, s.begin():
            s.add(TaskRow(id=task_id, instruction=instruction, status="queued"))

    def update_task(self, task_id: str, **fields) -> None:
        with self.session() as s, s.begin():
            row = s.get(TaskRow, task_id)
            if row is None:
                return
            for k, v in fields.items():
                setattr(row, k, v)

    def add_step(self, task_id: str, index: int, tool: str, args: dict, reason: str | None) -> int:
        with self.session() as s, s.begin():
            row = StepRow(task_id=task_id, index=index, tool=tool, args=args, reason=reason,
                          status="running")
            s.add(row)
            s.flush()
            return row.id

    def finish_step(self, step_id: int, status: str, result: str | None,
                    screenshot: str | None = None) -> None:
        with self.session() as s, s.begin():
            row = s.get(StepRow, step_id)
            if row is None:
                return
            row.status, row.result, row.screenshot = status, result, screenshot
            row.finished_at = utcnow()

    def close_running_steps(self, task_id: str, status: str) -> list[int]:
        """Steps still running or waiting for approval when a task stops get a final status."""
        with self.session() as s, s.begin():
            open_states = ("running", "awaiting_approval")
            rows = list(s.scalars(select(StepRow).where(StepRow.task_id == task_id,
                                                        StepRow.status.in_(open_states))))
            for r in rows:
                r.status, r.finished_at = status, utcnow()
            return [r.id for r in rows]

    def get_task(self, task_id: str) -> TaskRow | None:
        with self.session() as s:
            row = s.get(TaskRow, task_id)
            if row is not None:
                _ = list(row.steps)  # load while session is open
            return row

    def list_tasks(self, limit: int = 50) -> list[TaskRow]:
        with self.session() as s:
            return list(s.scalars(select(TaskRow).order_by(TaskRow.created_at.desc()).limit(limit)))

    def delete_all_tasks(self) -> int:
        with self.session() as s, s.begin():
            rows = list(s.scalars(select(TaskRow)))
            for r in rows:
                s.delete(r)
            return len(rows)

    def mark_interrupted_tasks(self) -> int:
        """Tasks left 'running' by a crash or forced shutdown are marked as interrupted."""
        with self.session() as s, s.begin():
            rows = list(s.scalars(select(TaskRow).where(
                TaskRow.status.in_(["queued", "planning", "running", "awaiting_approval"]))))
            for r in rows:
                r.status, r.finished_at = "interrupted", utcnow()
                r.error = "NOVA was closed during this task."
            return len(rows)
