# -*- coding: utf-8 -*-
"""
PyQt5 图形界面离屏单元测试。

通过 ``QT_QPA_PLATFORM=offscreen`` 在无显示器环境验证主窗口、回收站
的数据绑定和关键交互；所有数据库均为临时文件。
"""

import os

# 必须在导入 PyQt5 之前设置，避免测试过程中创建可见窗口或依赖桌面会话。
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import time
import unittest

from PyQt5.QtWidgets import QApplication, QMessageBox

from src.gui import TodoMainWindow, TrashDialog
from src.models import Todo
from src.storage import TodoStorage


class GuiTestCase(unittest.TestCase):
    """GUI 测试基类：共享 QApplication，每个测试使用独立临时数据库。"""

    @classmethod
    def setUpClass(cls):
        """
        创建整个测试类共享的 Qt 应用实例。

        Returns
        -------
        None
        """
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        """
        创建临时数据库、存储对象和主窗口。

        Returns
        -------
        None
        """
        import tempfile

        self.temp_dir = tempfile.TemporaryDirectory(prefix="todo_gui_test_")
        self.db_path = os.path.join(self.temp_dir.name, "todos.db")
        self.storage = TodoStorage(self.db_path)
        self.windows = []
        # 离屏测试不能等待用户关闭模态消息框；所有提示和确认均自动处理。
        self.original_message_boxes = self._suppress_message_boxes()

    def tearDown(self):
        """
        关闭并销毁测试窗口，再清理临时数据库目录。

        Returns
        -------
        None
        """
        for window in self.windows:
            window.close()
            window.deleteLater()
        self.app.processEvents()
        self._restore_message_boxes(self.original_message_boxes)
        self.temp_dir.cleanup()

    def _create_main_window(self, retention_days=30):
        """
        创建并登记主窗口，确保测试结束后销毁。

        Parameters
        ----------
        retention_days : int, optional
            回收站保留天数，默认 30 天。

        Returns
        -------
        TodoMainWindow
            已完成初始化的主窗口。
        """
        window = TodoMainWindow(self.storage, trash_retention_days=retention_days)
        self.windows.append(window)
        return window

    def _add_todo(self, text, deleted=False):
        """
        向临时数据库添加任务，可选择直接移入回收站。

        Parameters
        ----------
        text : str
            任务文本。
        deleted : bool, optional
            是否同时执行逻辑删除，默认 False。

        Returns
        -------
        Todo
            已写入的任务对象。
        """
        todo = Todo(text=text)
        self.assertTrue(self.storage.add_todo(todo))
        if deleted:
            self.assertTrue(self.storage.delete_todo(todo))
        return todo

    def _suppress_message_boxes(self):
        """
        将测试中的模态消息框替换为自动返回“确定/是”的桩函数。

        Returns
        -------
        dict
            保存原始静态方法的字典，供测试结束后恢复。
        """
        original = {
            "information": QMessageBox.information,
            "warning": QMessageBox.warning,
            "question": QMessageBox.question,
        }
        QMessageBox.information = staticmethod(lambda *args, **kwargs: QMessageBox.Ok)
        QMessageBox.warning = staticmethod(lambda *args, **kwargs: QMessageBox.Ok)
        QMessageBox.question = staticmethod(
            lambda *args, **kwargs: QMessageBox.Yes
        )
        return original

    def _restore_message_boxes(self, original):
        """
        恢复 :meth:`_suppress_message_boxes` 替换的消息框方法。

        Parameters
        ----------
        original : dict
            原始静态方法映射。

        Returns
        -------
        None
        """
        QMessageBox.information = original["information"]
        QMessageBox.warning = original["warning"]
        QMessageBox.question = original["question"]


class MainWindowTest(GuiTestCase):
    """主窗口与回收站入口测试。"""

    def test_main_window_shows_trash_count(self):
        """主窗口应加载活动任务，并在回收站按钮显示已删除数量。"""
        active = self._add_todo("活动任务")
        trashed = self._add_todo("回收站任务", deleted=True)

        window = self._create_main_window()

        self.assertEqual(len(window.todos), 1)
        self.assertEqual(window.todos[0].id, active.id)
        self.assertIn("回收站 (1)", window.trash_btn.text())
        self.assertIn("共 1 项", window.status_label.text())
        self.assertIsNotNone(trashed)

    def test_startup_cleanup_removes_only_expired_records(self):
        """主窗口启动时应清理过期记录，未过期记录继续显示在回收站数量中。"""
        expired = self._add_todo("过期任务", deleted=True)
        fresh = self._add_todo("未过期任务", deleted=True)

        old_timestamp = time.time() - 31 * 86400
        with self.storage._connect() as conn:
            conn.execute(
                "UPDATE todos SET deleted_at = ? WHERE id = ?",
                (old_timestamp, expired.id),
            )

        window = self._create_main_window()

        self.assertEqual(window.startup_purged_count, 1)
        self.assertEqual(self.storage.count_deleted(), 1)
        self.assertEqual(self.storage.load_deleted()[0].id, fresh.id)
        self.assertIn("回收站 (1)", window.trash_btn.text())

    def test_open_trash_dialog_refreshes_main_window(self):
        """回收站关闭后，主窗口应重新加载并显示恢复的任务。"""
        todo = self._add_todo("待恢复", deleted=True)
        window = self._create_main_window()

        original_exec = TrashDialog.exec_
        dialog_holder = {}

        def fake_exec(dialog):
            """直接操作对话框后返回，避免进入模态事件循环。"""
            dialog_holder["dialog"] = dialog
            dialog.table.selectRow(0)
            dialog._restore_selected()
            return TrashDialog.Accepted

        TrashDialog.exec_ = fake_exec
        try:
            window._handle_open_trash()
        finally:
            TrashDialog.exec_ = original_exec

        self.assertEqual(len(window.todos), 1)
        self.assertEqual(window.todos[0].id, todo.id)
        self.assertEqual(window.trash_btn.text(), "回收站")
        self.assertTrue(dialog_holder["dialog"].data_changed)


class TrashDialogTest(GuiTestCase):
    """回收站表格和永久删除交互测试。"""

    def test_dialog_populates_deleted_tasks(self):
        """回收站应展示任务文本、删除时间和保留期信息。"""
        self._add_todo("第一条删除", deleted=True)
        self._add_todo("第二条删除", deleted=True)

        dialog = TrashDialog(self.storage)
        self.windows.append(dialog)

        self.assertEqual(dialog.table.rowCount(), 2)
        self.assertFalse(dialog.restore_btn.isEnabled())
        self.assertFalse(dialog.delete_selected_btn.isEnabled())
        self.assertTrue(dialog.empty_trash_btn.isEnabled())
        self.assertIn("共 2 条", dialog.info_label.text())
        self.assertIn("30 天", dialog.info_label.text())
        self.assertTrue(dialog.table.item(0, 1).text())

    def test_delete_selected_removes_only_chosen_task(self):
        """确认后彻底删除选中行，其他回收站任务和活动任务保留。"""
        active = self._add_todo("活动任务")
        first = self._add_todo("待彻底删除", deleted=True)
        second = self._add_todo("保留任务", deleted=True)
        dialog = TrashDialog(self.storage)
        self.windows.append(dialog)

        # load_deleted 按删除时间倒序；通过 ID 找到目标行，避免依赖顺序。
        target_row = next(
            row for row, todo in enumerate(dialog.todos) if todo.id == first.id
        )
        dialog.table.selectRow(target_row)
        original = self._suppress_message_boxes()
        try:
            dialog._delete_selected()
        finally:
            self._restore_message_boxes(original)

        self.assertEqual(self.storage.count_deleted(), 1)
        self.assertEqual(self.storage.load_deleted()[0].id, second.id)
        self.assertEqual([todo.id for todo in self.storage.load()], [active.id])
        self.assertTrue(dialog.data_changed)

    def test_purge_expired_keeps_unexpired_tasks(self):
        """立即清理到期只删除过期记录，未到期任务仍保留在回收站。"""
        expired = self._add_todo("已到期", deleted=True)
        fresh = self._add_todo("未到期", deleted=True)
        old_timestamp = time.time() - 31 * 86400
        with self.storage._connect() as conn:
            conn.execute(
                "UPDATE todos SET deleted_at = ? WHERE id = ?",
                (old_timestamp, expired.id),
            )

        dialog = TrashDialog(self.storage)
        self.windows.append(dialog)
        dialog._purge_expired()

        self.assertEqual(self.storage.count_deleted(), 1)
        self.assertEqual(self.storage.load_deleted()[0].id, fresh.id)
        self.assertEqual(dialog.table.rowCount(), 1)
        self.assertTrue(dialog.data_changed)

    def test_empty_trash_clears_all_and_compacts_database(self):
        """清空回收站应删除全部已删除记录，并调用数据库压缩。"""
        active = self._add_todo("活动任务")
        self._add_todo("删除一", deleted=True)
        self._add_todo("删除二", deleted=True)
        dialog = TrashDialog(self.storage)
        self.windows.append(dialog)

        compact_called = []
        original_compact = self.storage.compact_database

        def fake_compact():
            """记录压缩调用，并执行真实 VACUUM 以验证兼容性。"""
            compact_called.append(True)
            return original_compact()

        self.storage.compact_database = fake_compact
        original = self._suppress_message_boxes()
        try:
            dialog._empty_trash()
        finally:
            self._restore_message_boxes(original)

        self.assertEqual(self.storage.count_deleted(), 0)
        self.assertEqual([todo.id for todo in self.storage.load()], [active.id])
        self.assertEqual(dialog.table.rowCount(), 0)
        self.assertFalse(dialog.empty_trash_btn.isEnabled())
        self.assertEqual(compact_called, [True])


if __name__ == "__main__":
    unittest.main()
