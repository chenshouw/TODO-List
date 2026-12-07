# -*- coding: utf-8 -*-
"""
TodoStorage 数据持久化单元测试。

所有测试均使用临时 SQLite 数据库，不访问项目 data 目录或用户真实任务。
"""

import contextlib
import os
import sqlite3
import tempfile
import time
import unittest
from unittest import mock

from src.models import Todo
from src.storage import (
    DEFAULT_TRASH_RETENTION_DAYS,
    DatabaseTransferError,
    DataExportError,
    TodoStorage,
)


class TodoStorageTestCase(unittest.TestCase):
    """为每个测试方法创建独立临时数据库，并在结束后清理。"""

    def setUp(self):
        """
        创建临时目录和数据库实例。

        Returns
        -------
        None
        """
        self.temp_dir = tempfile.TemporaryDirectory(prefix="todo_storage_test_")
        self.db_path = os.path.join(self.temp_dir.name, "todos.db")
        self.storage = TodoStorage(self.db_path)
        self.now = time.time()

    def tearDown(self):
        """
        关闭测试遗留连接并删除临时目录。

        Returns
        -------
        None
        """
        self.temp_dir.cleanup()

    def _make_todo(self, text, done=False, created_at=None):
        """
        创建并持久化一条测试任务。

        Parameters
        ----------
        text : str
            任务文本。
        done : bool, optional
            是否已完成，默认 False。
        created_at : float, optional
            创建时间戳；默认使用当前测试时间。

        Returns
        -------
        Todo
            已写入数据库的任务对象。
        """
        todo = Todo(
            text=text,
            done=done,
            created_at=created_at if created_at is not None else self.now,
            updated_at=created_at if created_at is not None else self.now,
        )
        self.assertTrue(self.storage.add_todo(todo))
        return todo

    @contextlib.contextmanager
    def _raw_connection(self, db_path=None):
        """
        提供会提交/回滚并最终关闭的测试数据库连接。

        Parameters
        ----------
        db_path : str, optional
            数据库路径，默认使用当前测试的主数据库。

        Yields
        ------
        sqlite3.Connection
            已开启事务上下文的数据库连接。测试辅助连接同样必须关闭，
            否则 Windows 会阻止临时目录清理。
        """
        conn = sqlite3.connect(db_path or self.db_path)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _execute(self, sql, params=()):
        """
        在测试数据库上执行写操作并提交，用于构造边界数据。

        Parameters
        ----------
        sql : str
            待执行的 SQL。
        params : tuple, optional
            SQL 参数。

        Returns
        -------
        None
        """
        with self._raw_connection() as conn:
            conn.execute(sql, params)

    def _fetch_deleted_at(self, todo_id):
        """
        读取指定任务的删除时间。

        Parameters
        ----------
        todo_id : str
            任务 ID。

        Returns
        -------
        float or None
            数据库中的 deleted_at 值。
        """
        with self._raw_connection() as conn:
            row = conn.execute(
                "SELECT deleted_at FROM todos WHERE id = ?", (todo_id,)
            ).fetchone()
        return row[0] if row else None


class DatabaseInitializationTest(TodoStorageTestCase):
    """全新数据库和旧版本数据库升级测试。"""

    def test_new_database_initializes_schema_and_index(self):
        """全新数据库应成功建表、建索引，并能正常新增和读取任务。"""
        todo = self._make_todo("新库任务")

        with self._raw_connection() as conn:
            columns = [row[1] for row in conn.execute("PRAGMA table_info(todos)")]
            indexes = {
                row[1] for row in conn.execute("PRAGMA index_list(todos)")
            }

        self.assertIn("deleted", columns)
        self.assertIn("deleted_at", columns)
        self.assertIn("idx_deleted_deleted_at", indexes)
        self.assertEqual([item.id for item in self.storage.load()], [todo.id])

    def test_legacy_database_is_migrated_and_null_deleted_at_backfilled(self):
        """缺少删除字段的旧库应自动升级，并补齐历史删除时间。"""
        legacy_path = os.path.join(self.temp_dir.name, "legacy.db")
        old_time = self.now - 86400 * 40
        with self._raw_connection(legacy_path) as conn:
            conn.execute(
                "CREATE TABLE todos ("
                "id TEXT PRIMARY KEY, text TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0, "
                "created_at REAL NOT NULL, updated_at REAL NOT NULL)"
            )
            conn.execute(
                "INSERT INTO todos (id, text, done, created_at, updated_at) "
                "VALUES ('old-deleted', '历史删除任务', 1, ?, ?)",
                (old_time, old_time),
            )
            # 旧表没有 deleted 列，先由迁移添加默认值 0，再模拟历史逻辑删除。
        storage = TodoStorage(legacy_path)
        with self._raw_connection(legacy_path) as conn:
            conn.execute(
                "UPDATE todos SET deleted = 1 WHERE id = 'old-deleted'"
            )

        # 再次初始化时补齐 deleted_at。
        storage = TodoStorage(legacy_path)
        deleted = storage.load_deleted()
        self.assertEqual(len(deleted), 1)
        self.assertEqual(deleted[0].id, "old-deleted")
        self.assertEqual(deleted[0].deleted_at, old_time)
        self.assertEqual(storage.load(), [])


class TrashLifecycleTest(TodoStorageTestCase):
    """逻辑删除、恢复和回收站查询测试。"""

    def test_delete_hides_todo_and_restore_returns_it(self):
        """逻辑删除后普通查询不可见，恢复后重新可见且删除时间清空。"""
        todo = self._make_todo("待恢复任务")

        self.assertTrue(self.storage.delete_todo(todo))
        self.assertEqual(self.storage.load(), [])
        self.assertEqual(self.storage.query(done=False), [])
        self.assertEqual(self.storage.count_deleted(), 1)

        trashed = self.storage.load_deleted()
        self.assertEqual(len(trashed), 1)
        self.assertEqual(trashed[0].id, todo.id)
        self.assertIsNotNone(trashed[0].deleted_at)

        self.assertTrue(self.storage.restore_todo(trashed[0]))
        active = self.storage.load()
        self.assertEqual([item.id for item in active], [todo.id])
        self.assertFalse(active[0].deleted)
        self.assertIsNone(active[0].deleted_at)
        self.assertEqual(self.storage.count_deleted(), 0)

    def test_restore_rejects_active_or_missing_todo(self):
        """恢复正常或不存在的任务应返回 False，且不产生新的删除记录。"""
        todo = self._make_todo("正常任务")

        self.assertFalse(self.storage.restore_todo(todo))
        missing = Todo(text="不存在", id="missing-id")
        self.assertFalse(self.storage.restore_todo(missing))
        self.assertEqual(self.storage.count_deleted(), 0)

    def test_repeated_delete_does_not_extend_retention(self):
        """重复删除同一回收站记录不应刷新原始删除时间。"""
        todo = self._make_todo("只删除一次")
        self.assertTrue(self.storage.delete_todo(todo))
        first_deleted_at = self._fetch_deleted_at(todo.id)

        time.sleep(0.01)
        self.assertFalse(self.storage.delete_todo(todo))
        self.assertEqual(self._fetch_deleted_at(todo.id), first_deleted_at)

    def test_count_stats_and_export_exclude_trashed_todos(self):
        """统计、CSV 和文本导出均不应包含回收站任务。"""
        visible = self._make_todo("可见任务")
        deleted = self._make_todo("删除任务")
        self.storage.delete_todo(deleted)

        stats = self.storage.count_stats()
        self.assertEqual(stats["total"], 1)
        self.assertEqual(stats["active"], 1)

        csv_path = os.path.join(self.temp_dir.name, "tasks.csv")
        txt_path = os.path.join(self.temp_dir.name, "tasks.txt")
        self.assertEqual(self.storage.export_to_csv(csv_path), 1)
        self.assertEqual(self.storage.export_to_text(txt_path), 1)
        with open(csv_path, "r", encoding="utf-8-sig") as fp:
            csv_content = fp.read()
        with open(txt_path, "r", encoding="utf-8") as fp:
            text_content = fp.read()
        self.assertIn(visible.text, csv_content)
        self.assertNotIn(deleted.text, csv_content)
        self.assertIn(visible.text, text_content)
        self.assertNotIn(deleted.text, text_content)

    def test_empty_database_exports_header_and_empty_state(self):
        """空清单不是错误：CSV/TXT 均应生成文件并返回 0。"""
        csv_path = os.path.join(self.temp_dir.name, "empty.csv")
        txt_path = os.path.join(self.temp_dir.name, "empty.txt")

        self.assertEqual(self.storage.export_to_csv(csv_path), 0)
        self.assertEqual(self.storage.export_to_text(txt_path), 0)
        self.assertTrue(os.path.isfile(csv_path))
        self.assertTrue(os.path.isfile(txt_path))
        with open(txt_path, "r", encoding="utf-8") as fp:
            self.assertIn("暂无任务", fp.read())

    def test_export_read_failure_raises_instead_of_returning_empty(self):
        """数据库查询失败必须抛出导出异常，不能被当成空清单。"""
        self._make_todo("不应被忽略")
        with mock.patch.object(
            self.storage, "_connect", side_effect=sqlite3.OperationalError("模拟读取失败")
        ):
            for export_method in (
                self.storage.export_to_csv,
                self.storage.export_to_text,
            ):
                with self.subTest(method=export_method.__name__):
                    with self.assertRaises(DataExportError) as context:
                        export_method(
                            os.path.join(self.temp_dir.name, "read_failure.out")
                        )
                    self.assertIn("读取任务数据库失败", str(context.exception))

    def test_export_invalid_timestamp_raises_before_writing(self):
        """异常时间戳应在写文件前被拒绝，避免转换崩溃和不完整导出。"""
        todo = self._make_todo("异常时间")
        self._execute(
            "UPDATE todos SET created_at = ? WHERE id = ?",
            ("not-a-timestamp", todo.id),
        )
        target = os.path.join(self.temp_dir.name, "invalid_time.txt")

        with self.assertRaises(DataExportError) as context:
            self.storage.export_to_text(target)

        self.assertIn("创建时间", str(context.exception))
        self.assertFalse(os.path.exists(target))

    def test_export_write_failure_preserves_existing_file(self):
        """写入/替换失败应抛出异常，并保留用户已有的目标文件。"""
        self._make_todo("有效任务")
        target = os.path.join(self.temp_dir.name, "existing.csv")
        original_content = "OLD-EXPORT-CONTENT"
        with open(target, "w", encoding="utf-8") as fp:
            fp.write(original_content)

        with mock.patch("src.storage.os.replace", side_effect=OSError("模拟占用")):
            with self.assertRaises(DataExportError) as context:
                self.storage.export_to_csv(target)

        self.assertIn("写入导出文件失败", str(context.exception))
        with open(target, "r", encoding="utf-8") as fp:
            self.assertEqual(fp.read(), original_content)
        temporary_files = [
            name for name in os.listdir(self.temp_dir.name)
            if name.startswith(".todo_export_")
        ]
        self.assertEqual(temporary_files, [])


class PermanentCleanupTest(TodoStorageTestCase):
    """彻底删除、清空、过期清理和历史数据边界测试。"""

    def test_hard_delete_todos_only_removes_trashed_records(self):
        """批量删除只能移除回收站记录，传入活动任务 ID 也不能误删。"""
        active = self._make_todo("活动任务")
        first = self._make_todo("回收站一")
        second = self._make_todo("回收站二")
        self.storage.delete_todo(first)
        self.storage.delete_todo(second)

        removed = self.storage.hard_delete_todos([first.id, active.id, "missing"])
        self.assertEqual(removed, 1)
        self.assertEqual([item.id for item in self.storage.load()], [active.id])
        self.assertEqual([item.id for item in self.storage.load_deleted()], [second.id])

        self.assertEqual(self.storage.hard_delete_todos([]), 0)

    def test_empty_trash_preserves_all_active_tasks(self):
        """清空回收站只删除已删除记录，正常和已完成活动任务均保留。"""
        active = self._make_todo("未完成")
        done_active = self._make_todo("已完成", done=True)
        trashed = self._make_todo("已删除")
        self.storage.delete_todo(trashed)

        self.assertEqual(self.storage.empty_trash(), 1)
        remaining_ids = {item.id for item in self.storage.load()}
        self.assertEqual(remaining_ids, {active.id, done_active.id})
        self.assertEqual(self.storage.count_deleted(), 0)
        self.assertEqual(self.storage.empty_trash(), 0)

    def test_purge_expired_deleted_uses_deleted_at_and_protects_active(self):
        """仅过期的回收站记录被删除，未过期记录和旧活动任务均保留。"""
        old_active = self._make_todo(
            "很旧的活动任务", created_at=self.now - 1000 * 86400
        )
        expired = self._make_todo("过期删除")
        fresh = self._make_todo("未过期删除")
        null_time = self._make_todo("无删除时间")
        self.storage.delete_todo(expired)
        self.storage.delete_todo(fresh)
        self.storage.delete_todo(null_time)

        expired_time = self.now - (DEFAULT_TRASH_RETENTION_DAYS + 1) * 86400
        fresh_time = self.now - 86400
        self._execute(
            "UPDATE todos SET deleted_at = ? WHERE id = ?",
            (expired_time, expired.id),
        )
        self._execute(
            "UPDATE todos SET deleted_at = ? WHERE id = ?",
            (fresh_time, fresh.id),
        )
        self._execute(
            "UPDATE todos SET deleted_at = NULL WHERE id = ?", (null_time.id,)
        )

        removed = self.storage.purge_expired_deleted(now_ts=self.now)
        self.assertEqual(removed, 1)
        self.assertEqual(
            {item.id for item in self.storage.load_deleted()},
            {fresh.id, null_time.id},
        )
        self.assertEqual(
            {item.id for item in self.storage.load()}, {old_active.id}
        )

    def test_purge_boundary_is_inclusive_and_zero_days(self):
        """删除时间恰好等于截止时间时应清理；保留 0 天时立即清理。"""
        boundary = self._make_todo("边界任务")
        self.storage.delete_todo(boundary)
        boundary_time = self.now - DEFAULT_TRASH_RETENTION_DAYS * 86400
        self._execute(
            "UPDATE todos SET deleted_at = ? WHERE id = ?",
            (boundary_time, boundary.id),
        )

        self.assertEqual(
            self.storage.purge_expired_deleted(now_ts=self.now), 1
        )

        immediate = self._make_todo("立即过期")
        self.storage.delete_todo(immediate)
        self.assertEqual(
            self.storage.purge_expired_deleted(
                retention_days=0, now_ts=time.time() + 1
            ),
            1,
        )

    def test_negative_retention_days_is_rejected(self):
        """负数保留期会产生未来截止时间，应在执行 SQL 前抛出 ValueError。"""
        with self.assertRaises(ValueError):
            self.storage.purge_expired_deleted(retention_days=-1)

    def test_compact_database_succeeds_after_empty_trash(self):
        """清空回收站后 VACUUM 应成功，且活动任务仍可读取。"""
        active = self._make_todo("压缩后保留")
        trashed = self._make_todo("压缩前删除")
        self.storage.delete_todo(trashed)
        self.storage.empty_trash()

        self.assertTrue(self.storage.compact_database())
        self.assertEqual([item.id for item in self.storage.load()], [active.id])


class ClearDoneScopeTest(TodoStorageTestCase):
    """清除已完成功能与回收站之间的隔离测试。"""

    def test_clear_done_does_not_touch_trashed_records(self):
        """重复清除已完成任务不应刷新回收站记录的删除时间。"""
        done = self._make_todo("活动已完成", done=True)
        trashed = self._make_todo("回收站已完成", done=True)
        self.storage.delete_todo(trashed)
        original_deleted_at = self._fetch_deleted_at(trashed.id)
        time.sleep(0.01)

        self.assertEqual(self.storage.clear_done(), 1)
        self.assertEqual(self._fetch_deleted_at(trashed.id), original_deleted_at)
        self.assertEqual(self.storage.count_deleted(), 2)
        # 活动已完成任务被本次清除操作移入回收站，因此应记录删除时间。
        self.assertIsNotNone(self._fetch_deleted_at(done.id))

        # 再次执行时，两条记录都已处于 deleted = 1，不应重复更新。
        self.assertEqual(self.storage.clear_done(), 0)

    def test_clear_done_before_only_targets_old_active_done_records(self):
        """按日期逻辑清除只处理截止时间前的活动已完成任务。"""
        old_done = self._make_todo(
            "较早的已完成", done=True, created_at=self.now - 10 * 86400
        )
        recent_done = self._make_todo(
            "较新的已完成", done=True, created_at=self.now
        )
        trashed = self._make_todo("回收站已完成", done=True)
        self.storage.delete_todo(trashed)
        original_deleted_at = self._fetch_deleted_at(trashed.id)

        removed = self.storage.clear_done(before_ts=self.now - 5 * 86400)

        self.assertEqual(removed, 1)
        self.assertIsNotNone(self._fetch_deleted_at(old_done.id))
        self.assertIsNone(self._fetch_deleted_at(recent_done.id))
        self.assertEqual(self._fetch_deleted_at(trashed.id), original_deleted_at)

    def test_hard_clear_done_before_only_targets_old_active_done_records(self):
        """按日期物理清除不能删除较新的活动任务或回收站历史记录。"""
        old_done = self._make_todo(
            "较早的已完成", done=True, created_at=self.now - 10 * 86400
        )
        recent_done = self._make_todo(
            "较新的已完成", done=True, created_at=self.now
        )
        trashed = self._make_todo("回收站已完成", done=True)
        self.storage.delete_todo(trashed)

        removed = self.storage.hard_clear_done(before_ts=self.now - 5 * 86400)

        self.assertEqual(removed, 1)
        # 旧任务已被物理删除，查询不到删除时间；较新的活动任务仍然存在。
        self.assertIsNone(self._fetch_deleted_at(old_done.id))
        self.assertIsNone(self._fetch_deleted_at(recent_done.id))
        self.assertIn(recent_done.id, [item.id for item in self.storage.load()])
        self.assertEqual(
            [item.id for item in self.storage.load_deleted()], [trashed.id]
        )

    def test_hard_clear_done_only_deletes_active_done_records(self):
        """物理清除已完成不能删除回收站中的已完成历史记录。"""
        done = self._make_todo("活动已完成", done=True)
        trashed = self._make_todo("回收站已完成", done=True)
        self.storage.delete_todo(trashed)

        removed = self.storage.hard_clear_done()
        self.assertEqual(removed, 1)
        self.assertIsNone(self._fetch_deleted_at(done.id))
        self.assertEqual(
            [item.id for item in self.storage.load_deleted()], [trashed.id]
        )

    def test_count_done_before_excludes_trashed_records(self):
        """按日期统计待清除数量时应排除回收站记录。"""
        self._make_todo("活动已完成", done=True)
        trashed = self._make_todo("回收站已完成", done=True)
        self.storage.delete_todo(trashed)

        self.assertEqual(self.storage.count_done_before(self.now + 1), 1)


class DatabaseTransferTest(TodoStorageTestCase):
    """数据库文件导出、整库替换和按 ID 合并测试。"""

    def _other_storage(self, name="device_a.db"):
        """
        创建另一台设备的临时存储实例。

        Parameters
        ----------
        name : str, optional
            临时目录内的数据库文件名。

        Returns
        -------
        tuple
            ``(TodoStorage, str)``，包含实例和数据库路径。
        """
        path = os.path.join(self.temp_dir.name, name)
        return TodoStorage(path), path

    def _backup_files(self):
        """
        列出当前数据库自动备份目录中的文件。

        Returns
        -------
        list of str
            备份文件完整路径，按修改时间排序。
        """
        backup_dir = os.path.join(self.temp_dir.name, "backups")
        if not os.path.isdir(backup_dir):
            return []
        return [
            os.path.join(backup_dir, name)
            for name in os.listdir(backup_dir)
            if name.endswith(".db")
        ]

    def test_export_contains_active_and_trashed_records(self):
        """导出文件应保留活动任务、回收站和删除时间，并可独立打开。"""
        active = self._make_todo("活动任务")
        trashed = self._make_todo("回收站任务", done=True)
        self.storage.delete_todo(trashed)

        target = os.path.join(self.temp_dir.name, "export", "device_a.db")
        result = self.storage.export_database(target)

        self.assertEqual(result["path"], os.path.abspath(target))
        self.assertTrue(os.path.isfile(target))
        exported = TodoStorage(target)
        self.assertEqual([item.id for item in exported.load()], [active.id])
        self.assertEqual(
            [item.id for item in exported.load_deleted()], [trashed.id]
        )
        self.assertEqual(exported.count_stats()["total"], 1)

    def test_export_rejects_overwriting_current_database(self):
        """导出目标等于当前库时应拒绝，避免破坏正在使用的数据。"""
        with self.assertRaises(DatabaseTransferError):
            self.storage.export_database(self.db_path)

    def test_inspect_reports_counts_and_duplicate_ids(self):
        """源库预览应返回活动、回收站、旧库标记及与本机重复的 ID 数。"""
        shared = self._make_todo("双方共有")
        other, other_path = self._other_storage("source_preview.db")
        other.add_todo(shared)
        source_deleted = Todo(text="源库回收站")
        other.add_todo(source_deleted)
        other.delete_todo(source_deleted)
        other.add_todo(Todo(text="源库独有"))

        info = self.storage.inspect_database_file(other_path)

        self.assertEqual(info["total"], 3)
        self.assertEqual(info["active"], 2)
        self.assertEqual(info["deleted"], 1)
        self.assertEqual(info["duplicate_ids"], 1)
        self.assertFalse(info["legacy_schema"])

    def test_import_replaces_database_and_backup_preserves_old_data(self):
        """整库替换后应与源库一致，导入前备份应保留本机旧任务。"""
        old = self._make_todo("本机旧任务")
        source, source_path = self._other_storage("source_replace.db")
        source_active = Todo(text="源库活动")
        source_trashed = Todo(text="源库回收站")
        source.add_todo(source_active)
        source.add_todo(source_trashed)
        source.delete_todo(source_trashed)

        result = self.storage.import_database(source_path)

        self.assertEqual(result["total"], 2)
        self.assertTrue(os.path.isfile(result["backup_path"]))
        self.assertEqual([item.text for item in self.storage.load()], ["源库活动"])
        self.assertEqual(len(self.storage.load_deleted()), 1)
        self.assertNotIn(old.id, [item.id for item in self.storage.load()])

        backup = TodoStorage(result["backup_path"])
        self.assertEqual([item.id for item in backup.load()], [old.id])

    def test_import_legacy_database_migrates_after_replace(self):
        """导入缺少删除字段的旧库后应自动迁移并可正常使用回收站。"""
        source_path = os.path.join(self.temp_dir.name, "legacy_import.db")
        old_time = self.now - 1000
        with self._raw_connection(source_path) as conn:
            conn.execute(
                "CREATE TABLE todos ("
                "id TEXT PRIMARY KEY, text TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0, "
                "created_at REAL NOT NULL, updated_at REAL NOT NULL)"
            )
            conn.execute(
                "INSERT INTO todos (id, text, done, created_at, updated_at) "
                "VALUES ('legacy-1', '旧库任务', 1, ?, ?)",
                (old_time, old_time),
            )

        result = self.storage.import_database(source_path)

        self.assertTrue(result["legacy_schema"])
        self.assertEqual(self.storage.count_stats()["done"], 1)
        restored = self.storage.load()[0]
        self.assertFalse(restored.deleted)
        self.assertTrue(self.storage.delete_todo(restored))
        self.assertIsNotNone(self.storage.load_deleted()[0].deleted_at)

    def test_import_rejects_invalid_sources_without_writing(self):
        """非数据库、缺表、空文件和当前库都应在备份/替换前被拒绝。"""
        current = self._make_todo("不能丢失")
        text_path = os.path.join(self.temp_dir.name, "not_a_database.db")
        with open(text_path, "w", encoding="utf-8") as fp:
            fp.write("this is not sqlite")

        missing_table_path = os.path.join(self.temp_dir.name, "missing_table.db")
        with self._raw_connection(missing_table_path) as conn:
            conn.execute("CREATE TABLE other (id TEXT PRIMARY KEY)")

        empty_path = os.path.join(self.temp_dir.name, "empty.db")
        open(empty_path, "wb").close()

        for path in (text_path, missing_table_path, empty_path, self.db_path):
            with self.subTest(path=path):
                with self.assertRaises(DatabaseTransferError):
                    self.storage.import_database(path)

        self.assertEqual([item.id for item in self.storage.load()], [current.id])
        self.assertEqual(self._backup_files(), [])

    def test_import_rolls_back_when_post_replace_migration_fails(self):
        """替换后的迁移失败时应恢复导入前数据，并保留备份文件。"""
        old = self._make_todo("回滚后仍存在")
        source, source_path = self._other_storage("source_rollback.db")
        source.add_todo(Todo(text="不应留在主库"))
        original_ensure = self.storage._ensure_database
        calls = {"count": 0}

        def failing_ensure():
            """导入后的第一次迁移故意失败，之后恢复时允许成功。"""
            calls["count"] += 1
            if calls["count"] == 1:
                raise sqlite3.OperationalError("模拟迁移失败")
            return original_ensure()

        self.storage._ensure_database = failing_ensure
        with self.assertRaises(DatabaseTransferError):
            self.storage.import_database(source_path)

        self.assertEqual([item.id for item in self.storage.load()], [old.id])
        self.assertEqual(len(self._backup_files()), 1)

    def test_merge_skip_duplicates_preserves_local_and_adds_new(self):
        """跳过重复合并应新增源库独有 ID，保留本机同 ID 和本机独有任务。"""
        shared = self._make_todo("本机版本")
        local_only = self._make_todo("本机独有")
        source, source_path = self._other_storage("source_merge_skip.db")
        source_shared = Todo(
            text="源库版本", done=True, id=shared.id,
            created_at=shared.created_at, updated_at=shared.updated_at,
        )
        source_new = Todo(text="源库新增")
        source.add_todo(source_shared)
        source.add_todo(source_new)

        result = self.storage.merge_database(source_path, overwrite_duplicates=False)

        self.assertEqual(result["inserted"], 1)
        self.assertEqual(result["updated"], 0)
        self.assertEqual(result["skipped"], 1)
        todos = {item.id: item for item in self.storage.load()}
        self.assertEqual(todos[shared.id].text, "本机版本")
        self.assertFalse(todos[shared.id].done)
        self.assertIn(local_only.id, todos)
        self.assertIn(source_new.id, todos)
        self.assertTrue(os.path.isfile(result["backup_path"]))

    def test_merge_overwrite_duplicates_updates_all_task_fields(self):
        """覆盖重复应同步源记录的内容、完成状态和回收站状态。"""
        shared = self._make_todo("本机旧文本")
        local_only = self._make_todo("本机独有")
        source, source_path = self._other_storage("source_merge_overwrite.db")
        source_shared = Todo(
            text="源库新文本", done=True, id=shared.id,
            created_at=shared.created_at, updated_at=shared.updated_at + 10,
        )
        source.add_todo(source_shared)
        source.delete_todo(source_shared)
        source.add_todo(Todo(text="源库新增"))

        result = self.storage.merge_database(source_path, overwrite_duplicates=True)

        self.assertEqual(result["inserted"], 1)
        self.assertEqual(result["updated"], 1)
        self.assertEqual(result["skipped"], 0)
        self.assertIn(local_only.id, [item.id for item in self.storage.load()])
        trashed = self.storage.load_deleted()
        self.assertEqual(len(trashed), 1)
        self.assertEqual(trashed[0].id, shared.id)
        self.assertEqual(trashed[0].text, "源库新文本")
        self.assertTrue(trashed[0].done)

    def test_merge_legacy_source_uses_default_active_fields(self):
        """合并旧库时缺少 deleted/deleted_at 应按正常任务处理。"""
        source_path = os.path.join(self.temp_dir.name, "legacy_merge.db")
        with self._raw_connection(source_path) as conn:
            conn.execute(
                "CREATE TABLE todos ("
                "id TEXT PRIMARY KEY, text TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0, "
                "created_at REAL NOT NULL, updated_at REAL NOT NULL)"
            )
            conn.execute(
                "INSERT INTO todos VALUES ('legacy-merge', '旧库合并', 0, ?, ?)",
                (self.now, self.now),
            )

        result = self.storage.merge_database(source_path)

        self.assertEqual(result["inserted"], 1)
        self.assertEqual(self.storage.load()[0].id, "legacy-merge")

    def test_invalid_source_rows_are_rejected_before_backup_or_import(self):
        """非法状态、时间、正文和 ID 应在预览及两种导入入口被拒绝。

        每个子用例使用独立源文件，但共享当前库；全部断言完成后再统一检查
        当前任务和备份目录，确保任何非法源都没有触发备份或写入。
        """
        current = self._make_todo("本机任务")
        invalid_cases = [
            (
                "done = 2",
                "UPDATE todos SET done = 2",
                "完成状态",
            ),
            (
                "deleted = 2",
                "UPDATE todos SET deleted = 2",
                "删除状态",
            ),
            (
                "created_at text",
                "UPDATE todos SET created_at = 'not-a-time'",
                "创建时间",
            ),
            (
                "updated_at infinite",
                "UPDATE todos SET updated_at = ?",
                "更新时间",
            ),
            (
                "blob text",
                "UPDATE todos SET text = zeroblob(4)",
                "任务内容",
            ),
            (
                "blank id",
                "UPDATE todos SET id = '   '",
                "任务 ID",
            ),
            (
                "trashed invalid deleted_at",
                "UPDATE todos SET deleted = 1, deleted_at = 'bad'",
                "删除时间",
            ),
        ]

        for name, sql, expected_message in invalid_cases:
            with self.subTest(case=name):
                source, source_path = self._other_storage(
                    "invalid_{0}.db".format(name.replace(" ", "_"))
                )
                source.add_todo(Todo(text="待校验"))
                params = (float("inf"),) if "?" in sql else ()
                with self._raw_connection(source_path) as conn:
                    conn.execute(sql, params)

                with self.assertRaises(DatabaseTransferError) as context:
                    self.storage.inspect_database_file(source_path)
                self.assertIn(expected_message, str(context.exception))

                with self.assertRaises(DatabaseTransferError):
                    self.storage.import_database(source_path)
                with self.assertRaises(DatabaseTransferError):
                    self.storage.merge_database(source_path)

        self.assertEqual(
            [item.id for item in self.storage.load()], [current.id]
        )
        self.assertEqual(self._backup_files(), [])

    def test_active_deleted_at_is_normalized_by_replace_and_merge(self):
        """活动记录残留的删除时间可安全清理，两种导入均不应保留歧义。"""
        for mode in ("replace", "merge"):
            with self.subTest(mode=mode):
                local = self._make_todo("本机_{0}".format(mode))
                source, source_path = self._other_storage(
                    "active_deleted_at_{0}.db".format(mode)
                )
                source_todo = Todo(text="源库_{0}".format(mode))
                source.add_todo(source_todo)
                with self._raw_connection(source_path) as conn:
                    conn.execute(
                        "UPDATE todos SET deleted = 0, deleted_at = 'stale' WHERE id = ?",
                        (source_todo.id,),
                    )

                if mode == "replace":
                    self.storage.import_database(source_path)
                else:
                    self.storage.merge_database(source_path)

                with self._raw_connection() as conn:
                    row = conn.execute(
                        "SELECT deleted_at FROM todos WHERE id = ?",
                        (source_todo.id,),
                    ).fetchone()
                self.assertIsNone(row[0])
                if mode == "merge":
                    self.assertIn(
                        local.id, [item.id for item in self.storage.load()]
                    )
                # 清理本轮子任务，避免影响下一种模式的数量与重复 ID。
                self.storage.hard_delete_todos([
                    item.id for item in self.storage.load_deleted()
                ])
                with self._raw_connection() as conn:
                    conn.execute("DELETE FROM todos")

    def test_duplicate_source_ids_are_rejected(self):
        """绕过主键构造的重复 ID 应被逐行扫描发现并拒绝导入。"""
        source_path = os.path.join(self.temp_dir.name, "duplicate_ids.db")
        with self._raw_connection(source_path) as conn:
            conn.execute(
                "CREATE TABLE todos ("
                "id TEXT, text TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0, "
                "deleted INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, "
                "updated_at REAL NOT NULL, deleted_at REAL)"
            )
            for _ in range(2):
                conn.execute(
                    "INSERT INTO todos "
                    "(id, text, done, deleted, created_at, updated_at, deleted_at) "
                    "VALUES ('same-id', '重复', 0, 0, ?, ?, NULL)",
                    (self.now, self.now),
                )

        with self.assertRaises(DatabaseTransferError) as context:
            self.storage.inspect_database_file(source_path)
        self.assertIn("重复任务 ID", str(context.exception))

    def test_merge_failure_rolls_back_all_rows(self):
        """合并中途发生数据库错误时，已插入的前序任务也必须回滚。"""
        source, source_path = self._other_storage("source_merge_failure.db")
        source.add_todo(Todo(text="第一条应回滚"))
        source.add_todo(Todo(text="第二条触发失败"))
        # 使用真实 SQLite 触发器让第二条源任务的 INSERT 失败，避免修改
        # Python 3.12 不可变的 sqlite3.Connection 内置方法。
        with self._raw_connection(self.db_path) as conn:
            conn.execute(
                "CREATE TRIGGER fail_second_merge_insert "
                "BEFORE INSERT ON todos "
                "WHEN NEW.text = '第二条触发失败' "
                "BEGIN SELECT RAISE(ABORT, '模拟合并写入失败'); END"
            )

        with self.assertRaises(DatabaseTransferError):
            self.storage.merge_database(source_path)

        with self._raw_connection(self.db_path) as conn:
            conn.execute("DROP TRIGGER IF EXISTS fail_second_merge_insert")

        self.assertEqual(self.storage.load(), [])
        self.assertEqual(len(self._backup_files()), 1)


if __name__ == "__main__":
    unittest.main()
