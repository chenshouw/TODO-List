# -*- coding: utf-8 -*-
"""
数据持久化模块（SQLite）
负责将任务列表读写到本地 SQLite 数据库，支持按日期与完成状态建立索引，
保证重启后数据不丢失。

数据库表结构
------------
``todos`` 表字段：
- id         (TEXT, PRIMARY KEY)   UUID 字符串，作为任务唯一标识
- text       (TEXT, NOT NULL)      任务内容文本
- done       (INTEGER, NOT NULL)   完成状态，0 表示未完成，1 表示已完成
- deleted    (INTEGER, NOT NULL)   逻辑删除状态，0 表示正常，1 表示已逻辑删除
- created_at (REAL, NOT NULL)      创建时间，unix 时间戳（秒级）
- updated_at (REAL, NOT NULL)      最后更新时间，unix 时间戳（秒级）
- deleted_at (REAL)                逻辑删除时间，unix 时间戳（秒级）

建立的索引
----------
- ``idx_done``         针对 ``done`` 列，便于按完成状态过滤
- ``idx_created_at``   针对 ``created_at`` 列，便于按创建时间排序 / 过滤
- ``idx_done_created`` 针对 ``(done, created_at)`` 复合索引，便于同时按
  完成状态 + 日期进行高效查询
- ``idx_deleted_deleted_at`` 针对 ``(deleted, deleted_at)`` 复合索引，
  便于回收站查询和按保留期清理
"""

import contextlib
import csv
import datetime
import hashlib
import json
import math
import os
import pathlib
import sqlite3
import sys
import tempfile
import time

from .models import Todo


# 回收站默认保留天数；超过该期限的逻辑删除记录会在应用启动时被物理清除。
DEFAULT_TRASH_RETENTION_DAYS = 30

# 导入时必须存在的基础字段；deleted/deleted_at 可由旧库迁移补齐。
REQUIRED_TODO_COLUMNS = ("id", "text", "done", "created_at", "updated_at")


class DatabaseTransferError(Exception):
    """
    数据库导出、导入或备份失败时抛出的可展示异常。

    异常消息为中文，界面可直接显示给用户；原始 SQLite 异常通过
    ``raise ... from exc`` 保留，便于开发排查。
    """


class DataExportError(Exception):
    """
    CSV/TXT 清单读取或写入失败时抛出的可展示异常。

    空清单不是错误：导出方法仍会生成只含表头或空状态说明的文件，并返回 0。
    """


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------

def get_default_data_path():
    """
    获取默认的任务数据库文件路径。

    在开发模式下将文件放置在项目根目录的 data 子目录中；
    在打包后的可执行文件目录中使用同一路径规则。

    Returns
    -------
    str
        数据库文件的绝对路径，例如 ``<project>/data/todos.db``。
    """
    if getattr(sys, "frozen", False):
        base_dir = os.path.dirname(sys.executable)
    else:
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data_dir = os.path.join(base_dir, "data")
    if not os.path.isdir(data_dir):
        os.makedirs(data_dir, exist_ok=True)
    return os.path.join(data_dir, "todos.db")


def _row_to_todo(row):
    """
    将数据库查询结果（字典或元组）转换为 Todo 对象。

    Parameters
    ----------
    row : dict or sqlite3.Row
        包含字段：id, text, done, deleted, created_at, updated_at, deleted_at。

    Returns
    -------
    Todo
        任务对象。
    """
    return Todo(
        text=row["text"],
        done=bool(row["done"]),
        id=row["id"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        deleted=bool(row["deleted"]),
        deleted_at=row["deleted_at"],
    )


def _record_location(row, row_number):
    """
    生成导入校验错误中的记录位置，便于用户定位问题数据。

    Parameters
    ----------
    row : dict or sqlite3.Row
        待校验的任务行。
    row_number : int
        记录在源库扫描顺序中的序号，从 1 开始。

    Returns
    -------
    str
        类似“第 2 条记录（任务 ID：xxx）”的中文位置描述。
    """
    location = "第 {0} 条记录".format(row_number)
    try:
        task_id = row["id"]
    except (IndexError, KeyError, TypeError):
        task_id = None
    if task_id is not None:
        location += "（任务 ID：{0}）".format(str(task_id)[:80])
    return location


def _validate_flag_value(value, field_name, location):
    """
    校验 done/deleted 标志必须能明确解释为整数 0 或 1。

    SQLite 的动态类型允许把 2、普通文本等写入 INTEGER 列；这些值既不会
    被 ``= 0`` 查到，也不会被 ``= 1`` 查到，因此不能进入导入流程。
    字符串 ``"0"`` / ``"1"`` 同样拒绝，避免静默改变源数据语义。

    Parameters
    ----------
    value : Any
        数据库中的原始标志值。
    field_name : str
        字段中文名，用于生成错误消息。
    location : str
        记录位置描述。

    Returns
    -------
    int
        规范化后的 0 或 1。

    Raises
    ------
    DatabaseTransferError
        值不是数值 0/1、为布尔值或无法转换为有限数值时抛出。
    """
    valid = not isinstance(value, bool) and isinstance(value, (int, float))
    if valid:
        try:
            numeric = float(value)
            valid = math.isfinite(numeric) and numeric in (0.0, 1.0)
        except (OverflowError, ValueError):
            valid = False
    if not valid:
        raise DatabaseTransferError(
            "{0}的{1}值无效：{2!r}；该字段必须为 0 或 1。".format(
                location, field_name, value
            )
        )
    return int(value)


def _validate_timestamp_value(value, field_name, location, allow_none=False):
    """
    校验时间戳是可转换为本地日期的有限数值。

    Parameters
    ----------
    value : Any
        数据库中的原始时间戳。
    field_name : str
        字段中文名，用于生成错误消息。
    location : str
        记录位置描述。
    allow_none : bool, optional
        是否允许 None；仅 deleted_at 允许为空，默认 False。

    Returns
    -------
    float or None
        规范化后的 Unix 时间戳；允许为空且原值为 None 时返回 None。

    Raises
    ------
    DatabaseTransferError
        时间戳缺失、不是数值、非有限值或超出当前平台日期支持范围时抛出。
    """
    if value is None and allow_none:
        return None
    valid = not isinstance(value, bool) and isinstance(value, (int, float))
    if valid:
        try:
            numeric = float(value)
            if not math.isfinite(numeric):
                raise ValueError("时间戳不是有限数值")
            # 仅做转换验证，不改变时区；显示时仍沿用应用原有本地时间逻辑。
            datetime.datetime.fromtimestamp(numeric)
            return numeric
        except (OverflowError, OSError, TypeError, ValueError) as exc:
            raise DatabaseTransferError(
                "{0}的{1}无效：{2!r}；请修复源数据库中的时间字段。".format(
                    location, field_name, value
                )
            ) from exc
    raise DatabaseTransferError(
        "{0}的{1}无效：{2!r}；该字段必须是 Unix 时间戳数值{3}。".format(
            location,
            field_name,
            value,
            "或 NULL" if allow_none else "",
        )
    )


def _source_rows_fingerprint(rows):
    """
    为已校验的源任务行生成稳定内容指纹。

    用于整库替换前比较“预览时的源库”和“实际复制的暂存副本”。只比较数量
    会漏掉同数量下的正文、状态或时间变化，因此对排序后的完整规范化记录
    计算 SHA-256。

    Parameters
    ----------
    rows : iterable of dict
        :func:`_validate_todo_row` 返回的规范化记录。

    Returns
    -------
    str
        64 位十六进制 SHA-256 摘要；空任务集也有确定的摘要。
    """
    canonical_rows = sorted(rows, key=lambda row: row["id"])
    payload = json.dumps(
        canonical_rows, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _validate_todo_row(row, row_number):
    """
    校验并规范化一条待导入或导出的任务记录。

    除检查字段存在性外，还检查正文、ID、状态值和时间戳，防止结构合法但
    内容异常的数据在导入后“消失”，或在 CSV/TXT 导出、日期分组时崩溃。

    Parameters
    ----------
    row : dict or sqlite3.Row
        包含 id、text、done、created_at、updated_at、deleted、deleted_at。
    row_number : int
        记录扫描序号，从 1 开始，仅用于错误定位。

    Returns
    -------
    dict
        包含规范化字段的新字典。活动记录的 deleted_at 会统一置为 None；
        回收站记录的 deleted_at 保留 None，以兼容历史数据。

    Raises
    ------
    DatabaseTransferError
        任一必填字段缺失或值不符合要求时抛出，消息包含记录位置和字段名。
    """
    location = _record_location(row, row_number)
    values = {}
    for field in ("id", "text", "done", "created_at", "updated_at", "deleted", "deleted_at"):
        try:
            values[field] = row[field]
        except (IndexError, KeyError, TypeError) as exc:
            raise DatabaseTransferError(
                "{0}缺少必要字段 {1}。".format(location, field)
            ) from exc

    task_id = values["id"]
    if not isinstance(task_id, str) or not task_id.strip():
        raise DatabaseTransferError(
            "{0}的任务 ID 为空或不是文本。".format(location)
        )
    text = values["text"]
    if not isinstance(text, str) or not text.strip():
        raise DatabaseTransferError(
            "{0}的任务内容为空或不是文本。".format(location)
        )

    done = _validate_flag_value(values["done"], "完成状态 done", location)
    deleted = _validate_flag_value(values["deleted"], "删除状态 deleted", location)
    created_at = _validate_timestamp_value(
        values["created_at"], "创建时间 created_at", location
    )
    updated_at = _validate_timestamp_value(
        values["updated_at"], "更新时间 updated_at", location
    )
    if deleted == 0:
        # 活动任务不应携带删除时间；无论原值是否有效都统一清理，避免后续
        # 恢复、保留期统计歧义，也不因这项可安全修复的历史残留拒绝导入。
        deleted_at = None
    else:
        deleted_at = _validate_timestamp_value(
            values["deleted_at"], "删除时间 deleted_at", location, allow_none=True
        )

    return {
        "id": task_id,
        "text": text,
        "done": done,
        "created_at": created_at,
        "updated_at": updated_at,
        "deleted": deleted,
        "deleted_at": deleted_at,
    }


# ---------------------------------------------------------------------------
# TodoStorage
# ---------------------------------------------------------------------------

class TodoStorage(object):
    """
    任务数据存储管理器（基于 SQLite）。

    提供对任务的增删改查与过滤查询，支持按日期和完成状态建立索引，
    读写过程包含基本错误处理，避免单次异常导致整个应用崩溃。

    Attributes
    ----------
    db_path : str
        SQLite 数据库文件的绝对路径。
    """

    # 建表与索引的 SQL 常量，在构造函数中首次连接时执行
    _CREATE_TABLE_SQL = """
        CREATE TABLE IF NOT EXISTS todos (
            id         TEXT PRIMARY KEY,
            text       TEXT NOT NULL,
            done       INTEGER NOT NULL DEFAULT 0,
            deleted    INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            deleted_at REAL
        );
    """

    _CREATE_INDEX_SQLS = [
        "CREATE INDEX IF NOT EXISTS idx_done         ON todos(done);",
        "CREATE INDEX IF NOT EXISTS idx_created_at   ON todos(created_at);",
        "CREATE INDEX IF NOT EXISTS idx_done_created ON todos(done, created_at);",
        "CREATE INDEX IF NOT EXISTS idx_deleted_deleted_at "
        "ON todos(deleted, deleted_at);",
    ]

    def __init__(self, db_path=None):
        """
        初始化数据存储管理器。

        会在给定路径下自动创建 ``todos`` 表以及必要的索引。

        Parameters
        ----------
        db_path : str, optional
            指定数据库文件路径，如不指定则使用 :func:`get_default_data_path` 返回的路径。
        """
        self.db_path = db_path if db_path else get_default_data_path()
        self._ensure_database()

    # ------------------------------------------------------------------
    # 初始化 / 连接
    # ------------------------------------------------------------------

    def _ensure_database(self):
        """
        创建数据库文件所在目录，初始化表结构、旧库字段与索引。

        执行顺序必须是“先建表，再检查字段”：全新数据库在首次连接时还没有
        ``todos`` 表，若先执行 ``PRAGMA table_info`` 后的升级判断，虽然
        PRAGMA 本身不会报错，但随后的 ``ALTER TABLE`` 会因表不存在而失败。
        """
        dir_name = os.path.dirname(self.db_path)
        if dir_name and not os.path.isdir(dir_name):
            os.makedirs(dir_name, exist_ok=True)
        with self._connect() as conn:
            # 新库直接创建完整表；已有数据库执行该语句不会改变原表。
            conn.execute(self._CREATE_TABLE_SQL)

            # 检查并添加 deleted 和 deleted_at 列（用于升级现有数据库）。
            cursor = conn.cursor()
            cursor.execute("PRAGMA table_info(todos)")
            columns = [row[1] for row in cursor.fetchall()]

            if "deleted" not in columns:
                conn.execute(
                    "ALTER TABLE todos ADD COLUMN deleted INTEGER NOT NULL DEFAULT 0"
                )
            if "deleted_at" not in columns:
                conn.execute("ALTER TABLE todos ADD COLUMN deleted_at REAL")

            # 早期版本的逻辑删除可能没有记录删除时间。用最后更新时间补齐，
            # 使这些历史数据也能按照统一保留期被清理；再退化为创建时间。
            conn.execute(
                "UPDATE todos SET deleted_at = COALESCE(updated_at, created_at) "
                "WHERE deleted = 1 AND deleted_at IS NULL"
            )
            # 活动记录残留的删除时间没有业务意义，统一清空；合并导入也使用
            # 相同规范化规则，避免两种导入方式产生不同的恢复/清理行为。
            conn.execute("UPDATE todos SET deleted_at = NULL WHERE deleted = 0")

            # 建索引必须放在新增字段之后，保证旧库也能创建 deleted_at 索引。
            for sql in self._CREATE_INDEX_SQLS:
                conn.execute(sql)

    @contextlib.contextmanager
    def _connect(self):
        """
        创建并管理一个 SQLite 连接及其事务生命周期。

        正常退出上下文时提交事务，发生异常时回滚，最后始终关闭连接。
        不能只依赖 ``with sqlite3.connect(...)``：该上下文管理器只负责
        提交或回滚，不会关闭连接；在 Windows 上会导致临时数据库文件被
        占用而无法删除。

        Yields
        ------
        sqlite3.Connection
            已将 ``row_factory`` 设置为 ``sqlite3.Row`` 的连接对象。

        Raises
        ------
        sqlite3.Error
            数据库连接、提交或回滚失败时向上抛出，由各业务方法捕获处理。
        """
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # 增删改查
    # ------------------------------------------------------------------

    def load(self):
        """
        从数据库加载任务列表（排除已逻辑删除的），按创建时间倒序排序。

        Returns
        -------
        list of Todo
            读取到的任务对象列表；若表为空或读取失败则返回空列表。
        """
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT id, text, done, deleted, created_at, updated_at, deleted_at "
                    "FROM todos WHERE deleted = 0 ORDER BY created_at DESC"
                ).fetchall()
            return [_row_to_todo(r) for r in rows]
        except sqlite3.Error as exc:
            print("读取任务数据库失败：{0}".format(exc))
            return []

    def load_deleted(self):
        """
        加载回收站中的任务，按删除时间倒序排列。

        Returns
        -------
        list of Todo
            已逻辑删除的任务列表；查询失败时返回空列表。
        """
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT id, text, done, deleted, created_at, updated_at, deleted_at "
                    "FROM todos WHERE deleted = 1 "
                    "ORDER BY COALESCE(deleted_at, updated_at, created_at) DESC"
                ).fetchall()
            return [_row_to_todo(row) for row in rows]
        except sqlite3.Error as exc:
            print("读取回收站失败：{0}".format(exc))
            return []

    def count_deleted(self):
        """
        统计回收站中的任务数量。

        Returns
        -------
        int
            已逻辑删除的任务条数；查询失败时返回 0。
        """
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM todos WHERE deleted = 1"
                ).fetchone()
            return row["cnt"] if row and row["cnt"] is not None else 0
        except sqlite3.Error as exc:
            print("统计回收站失败：{0}".format(exc))
            return 0

    def query(self, done=None, start_ts=None, end_ts=None):
        """
        按完成状态与日期时间范围查询任务（排除已逻辑删除的）。

        这是索引（``idx_done`` / ``idx_created_at`` / ``idx_done_created``）
        真正发挥作用的查询入口，外部调用者可用它做各种筛选展示。

        Parameters
        ----------
        done : bool, optional
            若为 True 则只查已完成，False 只查未完成，None 不做该条件限制。
        start_ts : float, optional
            起始 unix 时间戳（秒级），包含该时刻。
        end_ts : float, optional
            结束 unix 时间戳（秒级），包含该时刻。

        Returns
        -------
        list of Todo
            满足条件的任务对象列表，按创建时间倒序排列。
        """
        clauses = ["deleted = 0"]
        params = []
        if done is not None:
            clauses.append("done = ?")
            params.append(1 if done else 0)
        if start_ts is not None:
            clauses.append("created_at >= ?")
            params.append(float(start_ts))
        if end_ts is not None:
            clauses.append("created_at <= ?")
            params.append(float(end_ts))

        sql = (
            "SELECT id, text, done, deleted, created_at, updated_at, deleted_at FROM todos "
            "WHERE " + " AND ".join(clauses) + " ORDER BY created_at DESC"
        )
        try:
            with self._connect() as conn:
                rows = conn.execute(sql, params).fetchall()
            return [_row_to_todo(r) for r in rows]
        except sqlite3.Error as exc:
            print("查询任务失败：{0}".format(exc))
            return []

    def add_todo(self, todo):
        """
        新增一条任务到数据库。

        Parameters
        ----------
        todo : Todo
            要新增的任务对象。若其 ``id`` 未指定会由 :class:`Todo` 自身自动生成。

        Returns
        -------
        bool
            成功返回 True，失败返回 False。
        """
        try:
            with self._connect() as conn:
                conn.execute(
                    "INSERT INTO todos (id, text, done, deleted, created_at, updated_at, deleted_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        todo.id,
                        todo.text,
                        1 if todo.done else 0,
                        1 if todo.deleted else 0,
                        todo.created_at,
                        todo.updated_at,
                        todo.deleted_at,
                    ),
                )
            return True
        except sqlite3.Error as exc:
            print("新增任务失败：{0}".format(exc))
            return False

    def update_todo(self, todo):
        """
        更新任务的文本内容与 ``updated_at`` 字段。

        Parameters
        ----------
        todo : Todo
            已修改过内容的任务对象，必须包含有效的 ``id``。

        Returns
        -------
        bool
            成功返回 True，失败返回 False。
        """
        try:
            with self._connect() as conn:
                conn.execute(
                    "UPDATE todos SET text = ?, updated_at = ? WHERE id = ?",
                    (todo.text, todo.updated_at, todo.id),
                )
            return True
        except sqlite3.Error as exc:
            print("更新任务失败：{0}".format(exc))
            return False

    def update_done(self, todo):
        """
        更新任务的完成状态与 ``updated_at`` 字段。

        Parameters
        ----------
        todo : Todo
            包含新完成状态的任务对象，必须包含有效的 ``id``。

        Returns
        -------
        bool
            成功返回 True，失败返回 False。
        """
        try:
            with self._connect() as conn:
                conn.execute(
                    "UPDATE todos SET done = ?, updated_at = ? WHERE id = ?",
                    (1 if todo.done else 0, todo.updated_at, todo.id),
                )
            return True
        except sqlite3.Error as exc:
            print("更新任务完成状态失败：{0}".format(exc))
            return False

    def delete_todo(self, todo):
        """
        对任务进行逻辑删除（不是物理删除）。

        Parameters
        ----------
        todo : Todo
            要删除的任务对象（以 ``id`` 作为删除依据）。

        Returns
        -------
        bool
            实际将正常任务标记为已删除时返回 True；任务已在回收站、不存在
            或数据库操作失败时返回 False。重复删除不会刷新删除时间，避免
            意外延长回收站保留期限。
        """
        try:
            now = time.time()
            with self._connect() as conn:
                cur = conn.execute(
                    "UPDATE todos SET deleted = 1, deleted_at = ?, updated_at = ? "
                    "WHERE id = ? AND deleted = 0",
                    (now, now, todo.id),
                )
            return cur.rowcount > 0
        except sqlite3.Error as exc:
            print("逻辑删除任务失败：{0}".format(exc))
            return False

    def restore_todo(self, todo):
        """
        将回收站中的一条任务恢复为正常状态。

        仅当记录当前满足 ``deleted = 1`` 时才执行更新，避免把不存在或已恢复
        的任务误报为恢复成功。

        Parameters
        ----------
        todo : Todo
            要恢复的任务对象，以其 ``id`` 作为恢复依据。

        Returns
        -------
        bool
            实际恢复至少一条记录返回 True；记录不存在、未被删除或数据库
            操作失败时返回 False。
        """
        try:
            now = time.time()
            with self._connect() as conn:
                cur = conn.execute(
                    "UPDATE todos SET deleted = 0, deleted_at = NULL, updated_at = ? "
                    "WHERE id = ? AND deleted = 1",
                    (now, todo.id),
                )
            return cur.rowcount > 0
        except sqlite3.Error as exc:
            print("恢复任务失败：{0}".format(exc))
            return False

    def hard_delete_todo(self, todo):
        """
        对任务进行物理删除（从数据库中永久移除）。

        Parameters
        ----------
        todo : Todo
            要物理删除的任务对象（以 ``id`` 作为删除依据）。

        Returns
        -------
        bool
            成功返回 True，失败返回 False。
        """
        try:
            with self._connect() as conn:
                conn.execute("DELETE FROM todos WHERE id = ?", (todo.id,))
            return True
        except sqlite3.Error as exc:
            print("物理删除任务失败：{0}".format(exc))
            return False

    def hard_delete_todos(self, todo_ids):
        """
        按任务 ID 批量物理删除回收站记录。

        SQL 始终附带 ``deleted = 1``，因此即使调用方传入正常任务的 ID，
        也不会通过该接口删除活动任务。ID 数量较多时按每批 500 个拆分，
        避免超出旧版 SQLite 的参数数量上限；所有批次处于同一事务中。

        Parameters
        ----------
        todo_ids : iterable of str
            待彻底删除的任务 ID 集合。

        Returns
        -------
        int
            实际删除的记录条数；空输入或数据库失败时返回 0。

        Raises
        ------
        TypeError
            当 ``todo_ids`` 为 None 或其他不可迭代对象时，由 ``list()``
            转换抛出；数据库异常则会在方法内部捕获并返回 0。
        """
        ids = list(todo_ids)
        if not ids:
            return 0

        deleted_count = 0
        try:
            with self._connect() as conn:
                # sqlite3 的上下文管理器在正常退出时提交，异常时回滚。
                for start in range(0, len(ids), 500):
                    batch = ids[start:start + 500]
                    placeholders = ",".join("?" for _ in batch)
                    cur = conn.execute(
                        "DELETE FROM todos WHERE deleted = 1 AND id IN ({0})".format(
                            placeholders
                        ),
                        batch,
                    )
                    deleted_count += cur.rowcount if cur.rowcount > 0 else 0
            return deleted_count
        except sqlite3.Error as exc:
            print("批量彻底删除任务失败：{0}".format(exc))
            return 0

    def empty_trash(self):
        """
        清空回收站，永久删除全部已逻辑删除的任务。

        Returns
        -------
        int
            实际删除的记录条数；回收站为空或数据库失败时返回 0。

        Notes
        -----
        删除条件固定为 ``deleted = 1``，不会触碰正常任务。SQLite 执行
        DELETE 后通常不会立即缩小文件，如需回收磁盘文件空间应再调用
        :meth:`compact_database`。数据库异常会在内部处理并打印。
        """
        try:
            with self._connect() as conn:
                cur = conn.execute("DELETE FROM todos WHERE deleted = 1")
            return cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
        except sqlite3.Error as exc:
            print("清空回收站失败：{0}".format(exc))
            return 0

    def purge_expired_deleted(self, retention_days=DEFAULT_TRASH_RETENTION_DAYS, now_ts=None):
        """
        物理删除超过保留期限的回收站任务。

        保留期以 ``deleted_at`` 为准；删除时间为 NULL 的历史记录不会在
        这里被猜测性删除，仍可由用户在回收站中手动清理。正常任务不受影响。

        Parameters
        ----------
        retention_days : int or float, optional
            回收站保留天数，必须大于等于 0，默认 30 天。设置为 0 时，
            只要删除时间不晚于当前时刻就会被清理。
        now_ts : float, optional
            用于计算截止时间的当前 Unix 时间戳，主要供单元测试注入；
            默认使用 :func:`time.time`。

        Returns
        -------
        int
            实际物理删除的记录条数；没有过期数据或数据库失败时返回 0。

        Raises
        ------
        ValueError
            当 ``retention_days`` 为负数时抛出，防止计算出未来截止时间
            而误删尚未到期的数据。
        """
        if retention_days < 0:
            raise ValueError("回收站保留天数不能为负数")

        current_ts = time.time() if now_ts is None else float(now_ts)
        cutoff_ts = current_ts - float(retention_days) * 86400.0
        try:
            with self._connect() as conn:
                cur = conn.execute(
                    "DELETE FROM todos "
                    "WHERE deleted = 1 AND deleted_at IS NOT NULL AND deleted_at <= ?",
                    (cutoff_ts,),
                )
            return cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
        except sqlite3.Error as exc:
            print("清理过期回收站任务失败：{0}".format(exc))
            return 0

    def compact_database(self):
        """
        执行 SQLite ``VACUUM``，回收删除数据后未使用的文件页。

        Returns
        -------
        bool
            压缩成功返回 True；数据库繁忙、存在活动事务或其他 SQLite
            错误时打印原因并返回 False。

        Notes
        -----
        ``VACUUM`` 会重写整个数据库，数据量大时可能耗时并需要额外磁盘
        空间，因此只在用户手动清空回收站后调用，不在每次启动时执行。
        """
        try:
            # 使用独立连接，避免调用方事务尚未提交时执行 VACUUM。
            conn = sqlite3.connect(self.db_path)
            try:
                conn.execute("VACUUM")
            finally:
                conn.close()
            return True
        except sqlite3.Error as exc:
            print("压缩数据库失败：{0}".format(exc))
            return False

    def clear_done(self, before_ts=None):
        """
        对当前可见的已完成任务进行逻辑删除，可选指定日期时间。

        已在回收站中的记录不会被重复更新，也不会因此刷新删除时间。

        Parameters
        ----------
        before_ts : float, optional
            若指定，则只清除该时间戳之前创建的已完成任务。
            若不指定，则清除所有当前可见的已完成任务。

        Returns
        -------
        int
            实际逻辑删除的任务条数；若出错则返回 0。
        """
        try:
            now = time.time()
            with self._connect() as conn:
                if before_ts is not None:
                    cur = conn.execute(
                        "UPDATE todos SET deleted = 1, deleted_at = ?, updated_at = ? "
                        "WHERE done = 1 AND deleted = 0 AND created_at <= ?",
                        (now, now, before_ts),
                    )
                else:
                    cur = conn.execute(
                        "UPDATE todos SET deleted = 1, deleted_at = ?, updated_at = ? "
                        "WHERE done = 1 AND deleted = 0",
                        (now, now),
                    )
                return cur.rowcount if cur.rowcount else 0
        except sqlite3.Error as exc:
            print("逻辑清除已完成任务失败：{0}".format(exc))
            return 0

    def hard_clear_done(self, before_ts=None):
        """
        对当前可见的已完成任务进行物理删除，可选指定日期时间。

        回收站中的记录由回收站专用接口管理，此方法不会删除它们。

        Parameters
        ----------
        before_ts : float, optional
            若指定，则只物理删除该时间戳之前创建的活动已完成任务。
            若不指定，则物理删除所有当前可见的已完成任务。

        Returns
        -------
        int
            实际物理删除的任务条数；若出错则返回 0。
        """
        try:
            with self._connect() as conn:
                if before_ts is not None:
                    cur = conn.execute(
                        "DELETE FROM todos WHERE done = 1 AND deleted = 0 "
                        "AND created_at <= ?",
                        (before_ts,),
                    )
                else:
                    cur = conn.execute(
                        "DELETE FROM todos WHERE done = 1 AND deleted = 0"
                    )
                return cur.rowcount if cur.rowcount else 0
        except sqlite3.Error as exc:
            print("物理清除已完成任务失败：{0}".format(exc))
            return 0

    # ------------------------------------------------------------------
    # 数据库备份、导出与迁移
    # ------------------------------------------------------------------

    def _backup_directory(self):
        """
        返回导入前自动备份目录。

        Returns
        -------
        str
            数据库所在目录下的 ``backups`` 文件夹绝对路径；不存在时自动创建。

        Raises
        ------
        DatabaseTransferError
            目录创建失败时抛出。
        """
        data_dir = os.path.dirname(os.path.abspath(self.db_path))
        backup_dir = os.path.join(data_dir, "backups")
        try:
            os.makedirs(backup_dir, exist_ok=True)
        except OSError as exc:
            raise DatabaseTransferError("无法创建数据库备份目录：{0}".format(exc)) from exc
        return backup_dir

    def _ensure_transfer_target_available(self, target_path, allow_current=False):
        """
        检查导出/备份目标是否可写，并阻止覆盖正在使用的数据库。

        Parameters
        ----------
        target_path : str
            目标数据库路径。
        allow_current : bool, optional
            是否允许目标等于当前库，默认 False。备份到当前库没有意义，
            导出也必须生成独立文件。

        Raises
        ------
        DatabaseTransferError
            目标为空、是目录，或与当前库是同一文件时抛出。
        """
        if not target_path:
            raise DatabaseTransferError("未选择数据库文件路径。")
        target = os.path.abspath(target_path)
        current = os.path.abspath(self.db_path)
        if not allow_current and os.path.normcase(target) == os.path.normcase(current):
            raise DatabaseTransferError("导出文件不能覆盖当前正在使用的数据库，请选择其他位置。")
        if os.path.isdir(target):
            raise DatabaseTransferError("导出目标是文件夹，请选择具体的 .db 文件名。")
        parent = os.path.dirname(target)
        if parent and not os.path.isdir(parent):
            try:
                os.makedirs(parent, exist_ok=True)
            except OSError as exc:
                raise DatabaseTransferError("无法创建导出目录：{0}".format(exc)) from exc

    def _copy_database_atomically(self, source_path, target_path):
        """
        使用 SQLite Backup API 生成一致性数据库副本并原子移动到目标。

        Backup API 会处理源库正在写入的情况，避免直接复制文件得到半份数据。
        副本先写入目标同目录的临时文件，成功后通过 ``os.replace`` 替换目标；
        失败时删除临时文件，已有目标保持不变。

        Parameters
        ----------
        source_path : str
            源数据库路径，可以是当前正在使用的库。
        target_path : str
            目标数据库路径。

        Raises
        ------
        DatabaseTransferError
            源库无法读取、备份失败或临时文件移动失败时抛出。
        """
        target = os.path.abspath(target_path)
        target_dir = os.path.dirname(target)
        temp_path = None
        source_conn = None
        target_conn = None
        try:
            fd, temp_path = tempfile.mkstemp(
                prefix=".todo_transfer_", suffix=".db", dir=target_dir
            )
            os.close(fd)
            source_conn = sqlite3.connect(source_path)
            target_conn = sqlite3.connect(temp_path)
            source_conn.backup(target_conn)
            target_conn.close()
            target_conn = None
            source_conn.close()
            source_conn = None
            os.replace(temp_path, target)
            temp_path = None
        except (sqlite3.Error, OSError) as exc:
            raise DatabaseTransferError("复制数据库失败：{0}".format(exc)) from exc
        finally:
            if target_conn is not None:
                target_conn.close()
            if source_conn is not None:
                source_conn.close()
            if temp_path and os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except OSError:
                    pass

    def _read_validated_source_rows(self, conn, columns):
        """
        从源数据库读取全部任务并逐行校验，同时拒绝重复任务 ID。

        Parameters
        ----------
        conn : sqlite3.Connection
            已打开的源数据库连接，需将 row_factory 设置为 sqlite3.Row。
        columns : iterable of str
            源库 ``todos`` 表实际拥有的列名。

        Returns
        -------
        list of dict
            规范化后的任务记录，字段与 :func:`_validate_todo_row` 相同。

        Raises
        ------
        DatabaseTransferError
            任一行数据无效或同一任务 ID 出现多次时抛出。
        sqlite3.Error
            查询源库失败时向上抛出，由调用方包装为迁移异常。
        """
        column_set = set(columns)
        deleted_select = "deleted" if "deleted" in column_set else "0"
        deleted_at_select = "deleted_at" if "deleted_at" in column_set else "NULL"
        rows = conn.execute(
            "SELECT id, text, done, {0} AS deleted, created_at, updated_at, "
            "{1} AS deleted_at FROM todos".format(deleted_select, deleted_at_select)
        ).fetchall()

        validated_rows = []
        first_row_by_id = {}
        for row_number, raw_row in enumerate(rows, 1):
            row = _validate_todo_row(raw_row, row_number)
            task_id = row["id"]
            if task_id in first_row_by_id:
                raise DatabaseTransferError(
                    "源数据库中存在重复任务 ID：{0}（第 {1} 条与第 {2} 条）。"
                    "请先修复源库主键或重复记录后再导入。".format(
                        task_id[:80], first_row_by_id[task_id], row_number
                    )
                )
            first_row_by_id[task_id] = row_number
            validated_rows.append(row)
        return validated_rows

    def inspect_database_file(self, file_path):
        """
        只读校验数据库文件并统计其中的任务。

        允许缺少 ``deleted`` / ``deleted_at`` 的旧版数据库；基础字段或任务表
        缺失、完整性检查失败、文件不是 SQLite 数据库时抛出异常。

        Parameters
        ----------
        file_path : str
            待导入的数据库路径。

        Returns
        -------
        dict
            包含 ``total``、``active``、``deleted``、``duplicate_ids``、
            ``legacy_schema`` 和 ``path`` 的统计信息。重复 ID 指源库与当前
            数据库主键相同的记录数量。

        Raises
        ------
        DatabaseTransferError
            文件不存在、无法读取、完整性检查失败或结构不符合要求时抛出。
        """
        path = os.path.abspath(file_path)
        current = os.path.abspath(self.db_path)
        if os.path.normcase(path) == os.path.normcase(current):
            raise DatabaseTransferError("不能导入当前正在使用的数据库，请选择另一台设备导出的文件。")
        if not os.path.isfile(path):
            raise DatabaseTransferError("所选文件不存在，请重新选择。")
        try:
            if os.path.getsize(path) == 0:
                raise DatabaseTransferError("所选文件为空，不是有效的数据库。")
        except OSError as exc:
            raise DatabaseTransferError("无法读取所选文件：{0}".format(exc)) from exc

        uri = pathlib.Path(path).as_uri() + "?mode=ro"
        conn = None
        try:
            conn = sqlite3.connect(uri, uri=True)
            conn.row_factory = sqlite3.Row
            integrity = conn.execute("PRAGMA integrity_check").fetchall()
            if not integrity or any(row[0] != "ok" for row in integrity):
                detail = integrity[0][0] if integrity else "未知完整性错误"
                raise DatabaseTransferError("数据库完整性校验失败：{0}".format(detail))

            table = conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'todos'"
            ).fetchone()
            if table is None:
                raise DatabaseTransferError("所选文件中缺少 todos 任务表，不是有效的待办数据库。")

            columns = [row[1] for row in conn.execute("PRAGMA table_info(todos)")]
            missing = [name for name in REQUIRED_TODO_COLUMNS if name not in columns]
            if missing:
                raise DatabaseTransferError(
                    "所选数据库缺少必要字段：{0}".format(", ".join(missing))
                )

            has_deleted = "deleted" in columns
            has_deleted_at = "deleted_at" in columns
            # 不能只依赖 COUNT/SUM：异常状态值会让预览总数与实际可导入数
            # 不一致，因此这里完整读取并校验每一行后再统计。
            source_rows = self._read_validated_source_rows(conn, columns)
            source_ids = {row["id"] for row in source_rows}
            total = len(source_rows)
            deleted = sum(1 for row in source_rows if row["deleted"] == 1)
            active = total - deleted
            duplicate_ids = 0
            if source_ids:
                # 重复数必须查询“当前库”，不能在源库连接中自连接 main.todos。
                # 临时表避免大量 ID 拼接成超长 SQL。
                with self._connect() as current_conn:
                    current_conn.execute(
                        "CREATE TEMP TABLE IF NOT EXISTS _transfer_ids "
                        "(id TEXT PRIMARY KEY)"
                    )
                    current_conn.executemany(
                        "INSERT OR IGNORE INTO _transfer_ids(id) VALUES (?)",
                        [(task_id,) for task_id in source_ids],
                    )
                    duplicate_ids = current_conn.execute(
                        "SELECT COUNT(*) FROM main.todos AS t "
                        "INNER JOIN temp._transfer_ids AS s ON s.id = t.id"
                    ).fetchone()[0]

            return {
                "path": path,
                "total": total,
                "active": active,
                "deleted": deleted,
                "duplicate_ids": duplicate_ids,
                "legacy_schema": not (has_deleted and has_deleted_at),
                "fingerprint": _source_rows_fingerprint(source_rows),
            }
        except DatabaseTransferError:
            # 行校验错误已经包含具体记录和字段，不应再被包装成 SQLite 读取失败。
            raise
        except sqlite3.Error as exc:
            raise DatabaseTransferError(
                "无法读取数据库文件，请确认它是本应用导出的有效 .db 文件。\n"
                "详细信息：{0}".format(exc)
            ) from exc
        finally:
            if conn is not None:
                conn.close()

    def export_database(self, target_path):
        """
        将完整任务数据库导出为独立的 SQLite 文件。

        导出内容包括正常任务、回收站、删除时间及其他数据库对象。与 CSV
        清单不同，该文件可用于另一台设备的完整恢复或合并。

        Parameters
        ----------
        target_path : str
            目标 ``.db`` 文件路径；已存在的文件会被原子替换。

        Returns
        -------
        dict
            包含 ``path`` 和导出时 ``count_stats()`` 统计的字典。

        Raises
        ------
        DatabaseTransferError
            目标等于当前数据库、路径不可写或备份失败时抛出。
        """
        self._ensure_transfer_target_available(target_path)
        self._copy_database_atomically(self.db_path, target_path)
        return {"path": os.path.abspath(target_path), "stats": self.count_stats()}

    def backup_database(self, reason="manual"):
        """
        在自动备份目录创建当前数据库的一致性副本。

        Parameters
        ----------
        reason : str, optional
            备份文件名前缀，例如 ``before_import``；只允许字母、数字和下划线，
            其他字符会被替换为下划线，避免路径注入。

        Returns
        -------
        str
            备份文件完整路径。

        Raises
        ------
        DatabaseTransferError
            备份目录创建或数据库复制失败时抛出。
        """
        safe_reason = "".join(
            char if char.isalnum() or char == "_" else "_" for char in str(reason)
        )
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        backup_path = os.path.join(
            self._backup_directory(), "todos_{0}_{1}.db".format(safe_reason, timestamp)
        )
        self._copy_database_atomically(self.db_path, backup_path)
        return backup_path

    def _remove_sidecar_files(self, db_path):
        """
        删除指定数据库的 WAL/SHM 辅助文件。

        整库替换后，旧库遗留的 WAL 可能与新主库不匹配，必须一并清理。
        本方法只在当前没有活动连接的替换流程中调用。

        Parameters
        ----------
        db_path : str
            主数据库路径。

        Returns
        -------
        None

        Raises
        ------
        OSError
            文件存在但无法删除时抛出，由导入流程转换为回滚或展示异常。
        """
        for suffix in ("-wal", "-shm"):
            sidecar = db_path + suffix
            if os.path.exists(sidecar):
                os.remove(sidecar)

    def import_database(self, source_path):
        """
        用源数据库整库替换当前数据库，并在导入前自动备份。

        流程：校验源库 → 备份当前库 → 复制源库到临时文件 → 替换主库 →
        迁移旧结构。若替换或迁移失败，则使用备份恢复原库；回滚后再次
        执行结构迁移，尽量保证应用仍可运行。

        Parameters
        ----------
        source_path : str
            源数据库文件路径。

        Returns
        -------
        dict
            ``inspect_database_file()`` 的源库统计，并附加 ``backup_path``。

        Raises
        ------
        DatabaseTransferError
            源库无效、备份/替换失败或迁移失败且无法回滚时抛出。异常消息
            会包含备份位置（如果已创建），便于手工恢复。
        """
        info = self.inspect_database_file(source_path)
        backup_path = self.backup_database("before_import")
        current_path = os.path.abspath(self.db_path)
        staged_path = None
        replaced = False
        try:
            data_dir = os.path.dirname(current_path)
            fd, staged_path = tempfile.mkstemp(
                prefix=".todo_import_", suffix=".db", dir=data_dir
            )
            os.close(fd)
            # 先复制到同目录，确保 os.replace 是同盘原子操作。
            self._copy_database_atomically(source_path, staged_path)
            # 源文件可能在预览后被替换；替换前对即将落盘的副本再校验一次，
            # 防止非法状态或时间戳绕过最初的选择检查。
            staged_info = self.inspect_database_file(staged_path)
            if staged_info["fingerprint"] != info["fingerprint"]:
                raise DatabaseTransferError(
                    "源数据库在导入过程中发生了变化，请重新选择文件后再试。"
                )

            # 将当前库可能存在的 WAL 合并回主库，再关闭所有连接。
            with self._connect() as conn:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

            os.replace(staged_path, current_path)
            staged_path = None
            replaced = True
            self._remove_sidecar_files(current_path)
            self._ensure_database()

            info["backup_path"] = backup_path
            return info
        except (sqlite3.Error, OSError, DatabaseTransferError) as exc:
            rollback_error = None
            if replaced:
                try:
                    # 复制而不是移动备份，确保回滚后备份文件仍然保留。
                    self._copy_database_atomically(backup_path, current_path)
                    self._remove_sidecar_files(current_path)
                    self._ensure_database()
                except (sqlite3.Error, OSError, DatabaseTransferError) as restore_exc:
                    rollback_error = restore_exc

            if rollback_error is not None:
                raise DatabaseTransferError(
                    "导入失败，且自动回滚未成功：{0}\n"
                    "请关闭其他正在使用数据库的程序后，使用备份手动恢复：{1}".format(
                        rollback_error, backup_path
                    )
                ) from exc
            raise DatabaseTransferError(
                "整库导入失败，原数据库未更改。\n"
                "导入前备份：{0}\n详细信息：{1}".format(backup_path, exc)
            ) from exc
        finally:
            if staged_path and os.path.exists(staged_path):
                try:
                    os.remove(staged_path)
                except OSError:
                    pass

    def _read_source_rows_for_merge(self, source_path):
        """
        读取并校验源库任务，兼容缺少删除字段的旧数据库。

        通常 :meth:`merge_database` 已先调用 :meth:`inspect_database_file`；
        本方法会在独立连接中再次校验，避免源文件在两步之间被外部程序替换
        后绕过数据检查。

        Parameters
        ----------
        source_path : str
            已通过结构检查的源数据库路径。

        Returns
        -------
        list of dict
            规范化后的任务记录，字段与 :func:`_validate_todo_row` 相同。

        Raises
        ------
        DatabaseTransferError
            任一行数据无效或存在重复 ID 时抛出。
        sqlite3.Error
            查询失败时抛出，由合并方法统一转换。
        """
        conn = sqlite3.connect(source_path)
        conn.row_factory = sqlite3.Row
        try:
            columns = [
                row[1] for row in conn.execute("PRAGMA table_info(todos)").fetchall()
            ]
            return self._read_validated_source_rows(conn, columns)
        finally:
            conn.close()

    def merge_database(self, source_path, overwrite_duplicates=False):
        """
        按任务 ID 将源库合并到当前数据库。

        本机独有 ID 始终保留。源库新 ID 执行 INSERT；重复 ID 在
        ``overwrite_duplicates=False`` 时跳过，为 True 时用源记录覆盖全部
        任务字段。整个合并处于同一事务，任何错误都会回滚。

        Parameters
        ----------
        source_path : str
            源数据库路径。
        overwrite_duplicates : bool, optional
            是否覆盖同 ID 的本机记录，默认 False（保留本机、跳过重复）。

        Returns
        -------
        dict
            包含 ``inserted``、``updated``、``skipped``、``total``、
            ``backup_path`` 和 ``overwrite_duplicates`` 的结果。

        Raises
        ------
        DatabaseTransferError
            源库无效、备份失败或合并事务失败时抛出；失败时当前数据库回滚，
            导入前备份仍保留。
        """
        info = self.inspect_database_file(source_path)
        try:
            source_rows = self._read_source_rows_for_merge(os.path.abspath(source_path))
        except DatabaseTransferError:
            raise
        except sqlite3.Error as exc:
            raise DatabaseTransferError("读取源数据库任务失败：{0}".format(exc)) from exc
        if _source_rows_fingerprint(source_rows) != info["fingerprint"]:
            raise DatabaseTransferError(
                "源数据库在导入过程中发生了变化，请重新选择文件后再试。"
            )
        backup_path = self.backup_database("before_merge")

        inserted = 0
        updated = 0
        skipped = 0
        try:
            with self._connect() as conn:
                existing_ids = {
                    row[0] for row in conn.execute("SELECT id FROM todos").fetchall()
                }
                for row in source_rows:
                    task_id = row["id"]
                    values = (
                        task_id,
                        row["text"],
                        1 if row["done"] else 0,
                        1 if row["deleted"] else 0,
                        row["created_at"],
                        row["updated_at"],
                        row["deleted_at"],
                    )
                    if task_id not in existing_ids:
                        conn.execute(
                            "INSERT INTO todos "
                            "(id, text, done, deleted, created_at, updated_at, deleted_at) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?)",
                            values,
                        )
                        existing_ids.add(task_id)
                        inserted += 1
                    elif overwrite_duplicates:
                        conn.execute(
                            "UPDATE todos SET text = ?, done = ?, deleted = ?, "
                            "created_at = ?, updated_at = ?, deleted_at = ? WHERE id = ?",
                            values[1:] + (task_id,),
                        )
                        updated += 1
                    else:
                        skipped += 1

            return {
                "inserted": inserted,
                "updated": updated,
                "skipped": skipped,
                "total": len(source_rows),
                "backup_path": backup_path,
                "overwrite_duplicates": bool(overwrite_duplicates),
                "duplicate_ids": info["duplicate_ids"],
            }
        except (sqlite3.Error, OSError) as exc:
            raise DatabaseTransferError(
                "合并导入失败，本次合并已回滚。\n导入前备份：{0}\n详细信息：{1}".format(
                    backup_path, exc
                )
            ) from exc

    # ------------------------------------------------------------------
    # 统计信息
    # ------------------------------------------------------------------

    def count_stats(self):
        """
        返回任务整体统计信息（排除已逻辑删除的）：总数 / 未完成数 / 已完成数。

        Returns
        -------
        dict
            形如 ``{"total": N, "active": M, "done": K}`` 的字典。
        """
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT "
                    "COUNT(*) AS total, "
                    "SUM(CASE WHEN done = 0 THEN 1 ELSE 0 END) AS active, "
                    "SUM(CASE WHEN done = 1 THEN 1 ELSE 0 END) AS done "
                    "FROM todos WHERE deleted = 0"
                ).fetchone()
            total = row["total"] if row else 0
            active = row["active"] if row and row["active"] is not None else 0
            done = row["done"] if row and row["done"] is not None else 0
            return {"total": total, "active": active, "done": done}
        except sqlite3.Error as exc:
            print("查询任务统计失败：{0}".format(exc))
            return {"total": 0, "active": 0, "done": 0}

    def count_done_before(self, before_ts):
        """
        统计指定时间之前创建的已完成任务数量。

        Parameters
        ----------
        before_ts : float
            指定的时间戳。

        Returns
        -------
        int
            指定时间前的已完成任务数（排除已逻辑删除的）。
        """
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM todos WHERE done = 1 AND deleted = 0 AND created_at <= ?",
                    (before_ts,),
                ).fetchone()
            return row["cnt"] if row and row["cnt"] is not None else 0
        except sqlite3.Error as exc:
            print("查询任务统计失败：{0}".format(exc))
            return 0

    # ------------------------------------------------------------------
    # 导出功能
    # ------------------------------------------------------------------

    def _load_validated_active_rows_for_export(self):
        """
        严格读取任务并返回活动记录，供 CSV/TXT 导出使用。

        普通 :meth:`load` 为保证主窗口可用会吞掉查询异常并返回空列表，但
        导出不能把“读取失败”误当成“没有任务”。这里直接使用独立连接读取
        全部记录并校验，再过滤活动任务；这样 ``deleted = 2`` 等既不在主列表
        也不在回收站的异常状态不会被当作“不存在”而静默忽略。

        Returns
        -------
        list of dict
            按创建时间倒序排列的规范化活动任务记录。

        Raises
        ------
        DataExportError
            数据库查询失败或存在无法安全导出的异常记录时抛出。
        """
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT id, text, done, deleted, created_at, updated_at, deleted_at "
                    "FROM todos ORDER BY created_at DESC"
                ).fetchall()
        except sqlite3.Error as exc:
            raise DataExportError("读取任务数据库失败：{0}".format(exc)) from exc

        validated = []
        for index, row in enumerate(rows, 1):
            try:
                normalized = _validate_todo_row(row, index)
            except DatabaseTransferError as exc:
                raise DataExportError(
                    "任务数据异常，已停止导出，避免生成不完整清单。\n{0}".format(exc)
                ) from exc
            if normalized["deleted"] == 0:
                validated.append(normalized)
        return validated

    def _write_text_export_atomically(self, file_path, encoding, writer):
        """
        将清单写入目标同目录的临时文件，成功后再原子替换目标。

        这样可避免写入中途失败留下半个 CSV/TXT，也不会直接截断用户已有的
        导出文件。临时文件与目标位于同一目录，保证 ``os.replace`` 为同盘
        原子操作；失败时清理临时文件并抛出可展示异常。

        Parameters
        ----------
        file_path : str
            用户选择的最终导出路径。
        encoding : str
            文本编码，例如 ``utf-8-sig`` 或 ``utf-8``。
        writer : callable
            接收已打开的文本文件对象并写入内容的回调。

        Returns
        -------
        None

        Raises
        ------
        DataExportError
            目标为空、路径是目录、临时文件创建/写入/替换失败时抛出。
        """
        if not file_path:
            raise DataExportError("未选择导出文件路径。")
        target = os.path.abspath(file_path)
        if os.path.isdir(target):
            raise DataExportError("导出目标是文件夹，请选择具体的文件名。")
        target_dir = os.path.dirname(target)
        if target_dir and not os.path.isdir(target_dir):
            try:
                os.makedirs(target_dir, exist_ok=True)
            except OSError as exc:
                raise DataExportError("无法创建导出目录：{0}".format(exc)) from exc

        temp_path = None
        try:
            fd, temp_path = tempfile.mkstemp(
                prefix=".todo_export_", suffix=".tmp", dir=target_dir
            )
            with os.fdopen(fd, "w", encoding=encoding, newline="") as fp:
                writer(fp)
                fp.flush()
                os.fsync(fp.fileno())
            os.replace(temp_path, target)
            temp_path = None
        except (OSError, TypeError, ValueError, csv.Error) as exc:
            raise DataExportError(
                "写入导出文件失败：{0}\n目标路径：{1}".format(exc, target)
            ) from exc
        finally:
            if temp_path and os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except OSError:
                    pass

    def export_to_csv(self, file_path):
        """
        将当前所有活动任务导出为 CSV 文件（排除已逻辑删除的）。

        CSV 列顺序与表头：序号, 状态, 内容, 创建时间, 最后更新时间。
        默认使用 UTF-8 + BOM 编码，保证 Excel 打开不乱码。

        Parameters
        ----------
        file_path : str
            导出文件的绝对或相对路径。

        Returns
        -------
        int
            成功导出的任务行数（不含表头行）；空清单返回 0。

        Raises
        ------
        DataExportError
            数据库读取、数据校验或文件写入失败时抛出，不再以返回 0 表示失败。
        """
        todos = self._load_validated_active_rows_for_export()

        def write_rows(fp):
            """写入 CSV 表头和当前任务行；由原子写入辅助函数调用。"""
            writer = csv.writer(fp)
            writer.writerow(["序号", "状态", "内容", "创建时间", "最后更新时间"])
            for idx, todo in enumerate(todos, 1):
                status = "已完成" if todo["done"] else "未完成"
                created = datetime.datetime.fromtimestamp(
                    todo["created_at"]
                ).strftime("%Y-%m-%d %H:%M:%S")
                updated = datetime.datetime.fromtimestamp(
                    todo["updated_at"]
                ).strftime("%Y-%m-%d %H:%M:%S")
                writer.writerow([
                    idx, status, todo["text"], created, updated
                ])

        self._write_text_export_atomically(file_path, "utf-8-sig", write_rows)
        return len(todos)

    def export_to_text(self, file_path):
        """
        将当前所有活动任务导出为纯文本清单（排除已逻辑删除的）。

        文本包含整体统计信息以及每条任务的状态标记与时间信息。

        Parameters
        ----------
        file_path : str
            导出文件的绝对或相对路径。

        Returns
        -------
        int
            成功导出的任务行数；空清单返回 0。

        Raises
        ------
        DataExportError
            数据库读取、统计、数据校验或文件写入失败时抛出。
        """
        todos = self._load_validated_active_rows_for_export()
        total = len(todos)
        done_count = sum(1 for todo in todos if todo["done"])
        active_count = total - done_count

        def write_rows(fp):
            """写入统计信息和分组任务；所有数据均已在写文件前完成校验。"""
            now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            fp.write("我的待办清单\n")
            fp.write("导出时间：{0}\n".format(now))
            fp.write("共 {0} 项 · 未完成 {1} · 已完成 {2}\n".format(
                total, active_count, done_count))
            fp.write("-" * 40 + "\n\n")

            if not todos:
                fp.write("（暂无任务）\n")
                return

            active_items = [todo for todo in todos if not todo["done"]]
            done_items = [todo for todo in todos if todo["done"]]
            if active_items:
                fp.write("【未完成】\n")
                for idx, todo in enumerate(active_items, 1):
                    created = datetime.datetime.fromtimestamp(
                        todo["created_at"]
                    ).strftime("%Y-%m-%d %H:%M")
                    fp.write("  {0}. {1}  ({2})\n".format(
                        idx, todo["text"], created
                    ))
                fp.write("\n")

            if done_items:
                fp.write("【已完成】\n")
                for idx, todo in enumerate(done_items, 1):
                    updated = datetime.datetime.fromtimestamp(
                        todo["updated_at"]
                    ).strftime("%Y-%m-%d %H:%M")
                    fp.write("  {0}. [v] {1}  ({2})\n".format(
                        idx, todo["text"], updated
                    ))
                fp.write("\n")

        self._write_text_export_atomically(file_path, "utf-8", write_rows)
        return len(todos)

    # ------------------------------------------------------------------
    # 向后兼容的 save 方法（外部若仍有直接调用 save 也能工作）
    # ------------------------------------------------------------------

    def save(self, todos):
        """
        与旧版 JSON 存储接口保持兼容：将传入的任务列表整体写入数据库。

        实现方式是先清空表，再逐条插入新数据。对于普通应用规模而言性能足够；
        如果有大规模数据场景，应直接使用增删改查单条接口。

        Parameters
        ----------
        todos : list of Todo
            要持久化的任务对象列表。

        Returns
        -------
        bool
            保存成功返回 True，失败返回 False。

        Raises
        ------
        TypeError
            当 ``todos`` 不是列表时抛出。
        """
        if not isinstance(todos, list):
            raise TypeError("save 方法需要接收 Todo 列表参数")
        try:
            with self._connect() as conn:
                conn.execute("DELETE FROM todos")
                for todo in todos:
                    conn.execute(
                        "INSERT INTO todos (id, text, done, deleted, created_at, updated_at, deleted_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (
                            todo.id,
                            todo.text,
                            1 if todo.done else 0,
                            1 if todo.deleted else 0,
                            todo.created_at,
                            todo.updated_at,
                            todo.deleted_at,
                        ),
                    )
            return True
        except sqlite3.Error as exc:
            print("保存任务数据库失败：{0}".format(exc))
            return False
