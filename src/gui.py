# -*- coding: utf-8 -*-
"""
图形界面模块
使用 PyQt5 构建 TODO-List 桌面控件，提供简洁美观的交互界面。
"""

from PyQt5.QtCore import Qt, QSize, QDate, QTimer
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QListWidget,
    QListWidgetItem,
    QCheckBox,
    QLabel,
    QFrame,
    QButtonGroup,
    QMessageBox,
    QFileDialog,
    QSizePolicy,
    QDialog,
    QDateEdit,
    QFormLayout,
    QAbstractItemView,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QComboBox,
    QGroupBox,
)
import datetime
import math
import os
import random

from .models import Todo
from .storage import (
    DEFAULT_TRASH_RETENTION_DAYS,
    DatabaseTransferError,
    DataExportError,
    TodoStorage,
)

# 过滤模式常量，用于控制任务列表展示范围
FILTER_ALL = "all"
FILTER_ACTIVE = "active"
FILTER_DONE = "done"

# 分组模式常量，用于控制任务列表分组方式
GROUP_NONE = "none"
GROUP_BY_DATE = "by_date"
GROUP_BY_MONTH = "by_month"


class TodoItemWidget(QFrame):
    """
    单条任务的可视化控件。

    包含一个复选框、任务文本标签和删除按钮。支持双击文本进入编辑模式。
    """

    def __init__(self, todo, on_toggle=None, on_delete=None, on_update=None, parent=None):
        """
        初始化单条任务控件。

        Parameters
        ----------
        todo : Todo
            任务对象，用于渲染当前控件的状态。
        on_toggle : callable, optional
            复选框状态变化时的回调，签名为 ``on_toggle(todo)``。
        on_delete : callable, optional
            删除按钮点击时的回调，签名为 ``on_delete(todo)``。
        on_update : callable, optional
            任务文本编辑完成后的回调，签名为 ``on_update(todo, new_text)``。
        parent : QWidget, optional
            父对象，用于 Qt 对象树管理。
        """
        super(TodoItemWidget, self).__init__(parent)
        self.todo = todo
        self.on_toggle = on_toggle
        self.on_delete = on_delete
        self.on_update = on_update

        self.setFrameShape(QFrame.NoFrame)
        self.setStyleSheet(
            """
            TodoItemWidget {
                background-color: #ffffff;
                border-bottom: 1px solid #ececec;
            }
            TodoItemWidget:hover {
                background-color: #f7f7fb;
            }
            """
        )

        root_layout = QHBoxLayout(self)
        root_layout.setContentsMargins(14, 10, 14, 10)
        root_layout.setSpacing(10)

        # 复选框：标记任务完成状态
        self.checkbox = QCheckBox()
        self.checkbox.setChecked(todo.done)
        self.checkbox.setCursor(Qt.PointingHandCursor)
        self.checkbox.stateChanged.connect(self._handle_toggle)
        root_layout.addWidget(self.checkbox, 0)

        # 任务文本标签，双击可进入编辑模式
        self.text_label = QLabel(todo.text)
        self.text_label.setWordWrap(True)
        self.text_label.setTextInteractionFlags(Qt.NoTextInteraction)
        self.text_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._apply_text_style()
        root_layout.addWidget(self.text_label, 1)

        # 编辑输入框：默认隐藏，双击标签后显示
        self.text_edit = QLineEdit(todo.text)
        self.text_edit.setPlaceholderText("请输入任务内容...")
        self.text_edit.hide()
        self.text_edit.editingFinished.connect(self._handle_edit_finished)
        root_layout.addWidget(self.text_edit, 1)

        # 删除按钮
        self.delete_btn = QPushButton("✕")
        self.delete_btn.setToolTip("删除该任务（移入回收站，可恢复）")
        self.delete_btn.setCursor(Qt.PointingHandCursor)
        self.delete_btn.setFixedSize(QSize(28, 28))
        self.delete_btn.setStyleSheet(
            """
            QPushButton {
                color: #c0392b;
                background-color: transparent;
                border: none;
                font-size: 14px;
                border-radius: 14px;
            }
            QPushButton:hover {
                background-color: #fdecea;
                color: #e74c3c;
            }
            """
        )
        self.delete_btn.clicked.connect(self._handle_delete)
        root_layout.addWidget(self.delete_btn, 0)

    def _apply_text_style(self):
        """
        根据任务完成状态应用文本样式：已完成的任务使用灰色和删除线。
        """
        if self.todo.done:
            self.text_label.setStyleSheet("color: #9aa0a6; text-decoration: line-through;")
        else:
            self.text_label.setStyleSheet("color: #2c3e50; font-size: 14px;")

    def _handle_toggle(self, state):
        """
        处理复选框状态变化事件，将完成状态同步到任务对象并刷新样式。

        Parameters
        ----------
        state : int
            Qt 复选框状态常量，``Qt.Checked`` 表示选中。
        """
        self.todo.mark_done(state == Qt.Checked)
        self._apply_text_style()
        if self.on_toggle:
            self.on_toggle(self.todo)

    def _handle_delete(self):
        """
        处理删除按钮点击事件，通过回调删除对应任务。
        """
        if self.on_delete:
            self.on_delete(self.todo)

    def enter_edit_mode(self):
        """
        进入编辑模式，隐藏文本标签并显示输入框，同时将焦点切换到输入框。
        """
        self.text_label.hide()
        self.text_edit.setText(self.todo.text)
        self.text_edit.show()
        self.text_edit.setFocus()
        self.text_edit.selectAll()

    def _handle_edit_finished(self):
        """
        处理编辑完成事件（回车或失去焦点），更新任务内容后退出编辑模式。
        """
        new_text = self.text_edit.text().strip()
        if new_text and new_text != self.todo.text:
            self.todo.update_text(new_text)
            self.text_label.setText(new_text)
            if self.on_update:
                self.on_update(self.todo, new_text)
        self.text_edit.hide()
        self.text_label.show()

    def mouseDoubleClickEvent(self, event):
        """
        双击控件时进入编辑模式，双击其他位置（如按钮）由子控件自己处理。

        Parameters
        ----------
        event : QMouseEvent
            Qt 鼠标事件对象。
        """
        if event.button() == Qt.LeftButton:
            self.enter_edit_mode()
        super(TodoItemWidget, self).mouseDoubleClickEvent(event)


class GroupHeaderWidget(QFrame):
    """
    分组标题控件，用于在任务列表中显示日期或月份分组。

    显示分组名称（如"今天"、"昨天"、"2026年6月"）和该组的任务数量。
    """

    def __init__(self, title, count, parent=None):
        """
        初始化分组标题控件。

        Parameters
        ----------
        title : str
            分组显示标题，如"今天"、"2026年6月"。
        count : int
            该分组下的任务数量。
        parent : QWidget, optional
            父对象，用于 Qt 对象树管理。
        """
        super(GroupHeaderWidget, self).__init__(parent)
        self.setFrameShape(QFrame.NoFrame)
        self.setStyleSheet(
            """
            GroupHeaderWidget {
                background-color: transparent;
            }
            """
        )

        root_layout = QHBoxLayout(self)
        root_layout.setContentsMargins(14, 6, 14, 4)
        root_layout.setSpacing(10)

        self.title_label = QLabel(title)
        self.title_label.setStyleSheet(
            "color: #5e60ce; font-size: 13px; font-weight: 600;"
        )
        root_layout.addWidget(self.title_label, 1)

        self.count_label = QLabel("({0})".format(count))
        self.count_label.setStyleSheet(
            "color: #9ca3af; font-size: 12px;"
        )
        root_layout.addWidget(self.count_label, 0)


class ClearDoneDialog(QDialog):
    """
    清除已完成任务的对话框，支持日期选择和随机数验证。
    """

    def __init__(self, storage, parent=None):
        """
        初始化对话框。

        Parameters
        ----------
        storage : TodoStorage
            数据存储实例，用于查询任务数量。
        parent : QWidget, optional
            父窗口对象。
        """
        super(ClearDoneDialog, self).__init__(parent)
        self.storage = storage
        self.random_code = self._generate_random_code()
        self._build_ui()
        self._apply_style()

    def _generate_random_code(self):
        """生成4位随机数"""
        return "{:04d}".format(random.randint(0, 9999))

    def _build_ui(self):
        self.setWindowTitle("清除已完成任务")
        self.setMinimumWidth(400)

        layout = QVBoxLayout(self)

        # 日期选择
        self.use_date_check = QCheckBox("只清除指定日期之前的任务")
        self.use_date_check.setChecked(False)
        self.use_date_check.toggled.connect(self._toggle_date_edit)

        self.date_edit = QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDate(QDate.currentDate())
        self.date_edit.setDisplayFormat("yyyy-MM-dd")
        self.date_edit.setEnabled(False)

        form_layout = QFormLayout()
        form_layout.addRow(self.use_date_check, self.date_edit)
        layout.addLayout(form_layout)

        # 随机数验证
        code_label = QLabel("请输入以下4位随机数以确认操作：")
        self.code_display = QLabel(self.random_code)
        self.code_display.setStyleSheet("font-size: 24px; font-weight: bold; color: #5e60ce; padding: 10px; background-color: #f7f7fb; border-radius: 6px;")
        self.code_input = QLineEdit()
        self.code_input.setPlaceholderText("请输入4位随机数")

        code_input_layout = QFormLayout()
        code_input_layout.addRow(code_label, self.code_display)
        code_input_layout.addRow("验证数字：", self.code_input)
        layout.addLayout(code_input_layout)

        # 按钮
        btn_layout = QHBoxLayout()
        self.ok_btn = QPushButton("确定清除")
        self.ok_btn.setStyleSheet("background-color: #e74c3c; color: white; padding: 8px 20px; font-weight: bold;")
        self.ok_btn.clicked.connect(self._on_ok_clicked)

        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)

        btn_layout.addStretch()
        btn_layout.addWidget(self.ok_btn)
        btn_layout.addWidget(cancel_btn)
        layout.addLayout(btn_layout)

    def _apply_style(self):
        self.setStyleSheet(
            """
            QPushButton {
                padding: 8px 16px;
                border-radius: 6px;
            }
            """
        )

    def _toggle_date_edit(self, checked):
        self.date_edit.setEnabled(checked)

    def _on_ok_clicked(self):
        input_code = self.code_input.text().strip()
        if input_code != self.random_code:
            QMessageBox.warning(self, "验证失败", "输入的随机数不正确！")
            self.random_code = self._generate_random_code()
            self.code_display.setText(self.random_code)
            self.code_input.clear()
            return

        self.accept()

    def get_before_timestamp(self):
        """
        获取用户选择的日期对应的时间戳（当天结束时）。

        Returns
        -------
        float or None
            若启用了日期选择，返回该日期23:59:59的时间戳；否则返回None。
        """
        if not self.use_date_check.isChecked():
            return None

        qdate = self.date_edit.date()
        # 设置为当天的23:59:59
        dt = datetime.datetime(qdate.year(), qdate.month(), qdate.day(), 23, 59, 59)
        return dt.timestamp()


class DeleteTodoDialog(QDialog):
    """
    删除单个任务的对话框，支持逻辑删除和物理删除选项。
    """

    # 返回值常量
    RESULT_LOGICAL_DELETE = 1
    RESULT_HARD_DELETE = 2

    def __init__(self, todo_text, parent=None):
        """
        初始化对话框。

        Parameters
        ----------
        todo_text : str
            要删除的任务文本内容。
        parent : QWidget, optional
            父窗口对象。
        """
        super(DeleteTodoDialog, self).__init__(parent)
        self.todo_text = todo_text
        self.random_code = self._generate_random_code()
        self._build_ui()

    def _generate_random_code(self):
        return "{:04d}".format(random.randint(0, 9999))

    def _build_ui(self):
        self.setWindowTitle("删除任务")
        self.setMinimumWidth(400)

        layout = QVBoxLayout(self)

        # 任务信息
        info_label = QLabel("您即将删除以下任务：")
        task_label = QLabel(self.todo_text)
        task_label.setStyleSheet("font-weight: bold; padding: 10px; background-color: #fff3cd; border-radius: 6px; color: #856404;")
        layout.addWidget(info_label)
        layout.addWidget(task_label)
        layout.addSpacing(10)

        # 选项
        self.hard_delete_check = QCheckBox("永久删除（物理删除，不可恢复）")
        self.hard_delete_check.setChecked(False)
        self.hard_delete_check.toggled.connect(self._toggle_hard_delete)
        layout.addWidget(self.hard_delete_check)

        # 随机数验证
        code_label = QLabel("请输入以下4位随机数以确认操作：")
        self.code_display = QLabel(self.random_code)
        self.code_display.setStyleSheet("font-size: 24px; font-weight: bold; color: #5e60ce; padding: 10px; background-color: #f7f7fb; border-radius: 6px;")
        self.code_input = QLineEdit()
        self.code_input.setPlaceholderText("请输入4位随机数")

        code_input_layout = QFormLayout()
        code_input_layout.addRow(code_label, self.code_display)
        code_input_layout.addRow("验证数字：", self.code_input)
        layout.addLayout(code_input_layout)

        # 按钮
        btn_layout = QHBoxLayout()
        self.logical_btn = QPushButton("移入回收站")
        self.logical_btn.clicked.connect(lambda: self._on_delete_clicked(self.RESULT_LOGICAL_DELETE))
        
        self.hard_btn = QPushButton("永久删除")
        self.hard_btn.clicked.connect(lambda: self._on_delete_clicked(self.RESULT_HARD_DELETE))
        self.hard_btn.setEnabled(False)
        self.hard_btn.setStyleSheet("background-color: #c0392b; color: white; font-weight: bold;")

        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)

        btn_layout.addStretch()
        btn_layout.addWidget(self.logical_btn)
        btn_layout.addWidget(self.hard_btn)
        btn_layout.addWidget(cancel_btn)
        layout.addLayout(btn_layout)

    def _toggle_hard_delete(self, checked):
        self.hard_btn.setEnabled(checked)
        if checked:
            self.logical_btn.setEnabled(False)
        else:
            self.logical_btn.setEnabled(True)

    def _on_delete_clicked(self, result_code):
        input_code = self.code_input.text().strip()
        if input_code != self.random_code:
            QMessageBox.warning(self, "验证失败", "输入的随机数不正确！")
            self.random_code = self._generate_random_code()
            self.code_display.setText(self.random_code)
            self.code_input.clear()
            return

        self.done(result_code)


class TrashDialog(QDialog):
    """
    回收站对话框。

    展示已逻辑删除的任务及其删除时间，支持恢复选中任务、彻底删除选中
    任务和清空回收站。所有永久删除操作都需要用户再次确认。
    """

    def __init__(self, storage, parent=None, retention_days=DEFAULT_TRASH_RETENTION_DAYS):
        """
        初始化回收站对话框并加载数据。

        Parameters
        ----------
        storage : TodoStorage
            数据存储实例，负责回收站查询与变更。
        parent : QWidget, optional
            父窗口对象。
        retention_days : int, optional
            回收站保留天数，用于展示剩余保留时间，默认 30 天。
        """
        super(TrashDialog, self).__init__(parent)
        self.storage = storage
        self.retention_days = retention_days
        self.todos = []
        self.data_changed = False

        self.setWindowTitle("回收站")
        self.resize(620, 460)
        self.setMinimumSize(QSize(480, 340))
        self._build_ui()
        self._apply_style()
        self._refresh()

    def _build_ui(self):
        """构建说明文字、任务表格和操作按钮。"""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        self.info_label = QLabel()
        self.info_label.setWordWrap(True)
        self.info_label.setStyleSheet("color: #6b7280; font-size: 12px;")
        layout.addWidget(self.info_label)

        self.table = QTableWidget(0, 3)
        self.table.setObjectName("trashTable")
        self.table.setHorizontalHeaderLabels(["任务内容", "删除时间", "保留剩余"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.horizontalHeader().setHighlightSections(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._update_selection_buttons)
        layout.addWidget(self.table, 1)

        button_layout = QHBoxLayout()
        self.restore_btn = QPushButton("恢复选中")
        self.restore_btn.setToolTip("将选中的任务恢复到主清单")
        self.restore_btn.clicked.connect(self._restore_selected)

        self.delete_selected_btn = QPushButton("彻底删除选中")
        self.delete_selected_btn.setObjectName("dangerButton")
        self.delete_selected_btn.clicked.connect(self._delete_selected)

        self.purge_expired_btn = QPushButton("清理到期")
        self.purge_expired_btn.setToolTip("立即永久删除超过保留期的任务，未到期任务继续保留")
        self.purge_expired_btn.clicked.connect(self._purge_expired)

        self.empty_trash_btn = QPushButton("清空回收站")
        self.empty_trash_btn.setObjectName("dangerButton")
        self.empty_trash_btn.clicked.connect(self._empty_trash)

        self.close_btn = QPushButton("关闭")
        self.close_btn.clicked.connect(self.reject)

        button_layout.addWidget(self.restore_btn)
        button_layout.addWidget(self.delete_selected_btn)
        button_layout.addWidget(self.purge_expired_btn)
        button_layout.addWidget(self.empty_trash_btn)
        button_layout.addStretch()
        button_layout.addWidget(self.close_btn)
        layout.addLayout(button_layout)

    def _apply_style(self):
        """设置回收站表格及危险操作按钮的样式。"""
        self.setStyleSheet(
            """
            QDialog {
                background-color: #f4f5fb;
            }
            QPushButton {
                background-color: #5e60ce;
                color: white;
                border: none;
                border-radius: 6px;
                padding: 7px 14px;
                font-size: 12px;
            }
            QPushButton:hover {
                background-color: #4c4fb5;
            }
            QPushButton:disabled {
                background-color: #d1d5db;
                color: #6b7280;
            }
            QPushButton#dangerButton {
                background-color: #ffffff;
                color: #c0392b;
                border: 1px solid #f0b4ad;
            }
            QPushButton#dangerButton:hover {
                background-color: #fdecea;
            }
            QTableWidget#trashTable {
                background-color: #ffffff;
                alternate-background-color: #fafafe;
                border: 1px solid #e5e7eb;
                border-radius: 8px;
                selection-background-color: #e0e7ff;
                selection-color: #1f2937;
                font-size: 13px;
            }
            QHeaderView::section {
                background-color: #eef0fa;
                color: #4b5563;
                border: none;
                padding: 8px 10px;
                font-size: 12px;
                font-weight: 600;
            }
            """
        )

    def _format_deleted_at(self, todo):
        """
        格式化任务删除时间。

        Parameters
        ----------
        todo : Todo
            回收站任务。

        Returns
        -------
        str
            ``YYYY-MM-DD HH:MM`` 格式的时间；缺少删除时间时返回“时间未知”。
        """
        timestamp = todo.deleted_at or todo.updated_at or todo.created_at
        if not timestamp:
            return "时间未知"
        return datetime.datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")

    def _format_remaining(self, todo):
        """
        计算并展示任务距离自动清理的剩余天数。

        Parameters
        ----------
        todo : Todo
            回收站任务。

        Returns
        -------
        str
            剩余天数文本；历史记录没有删除时间时提示手动处理，已到期时
            提示“已到期”。按天向上取整，避免显示 0 天造成误解。
        """
        if todo.deleted_at is None:
            return "可手动清理"
        elapsed_days = (datetime.datetime.now().timestamp() - todo.deleted_at) / 86400.0
        remaining_days = self.retention_days - elapsed_days
        if remaining_days <= 0:
            return "已到期"
        return "约 {0} 天".format(max(1, int(math.ceil(remaining_days))))

    def _refresh(self):
        """重新读取回收站并刷新表格、说明和按钮可用状态。"""
        self.todos = self.storage.load_deleted()
        self.table.setRowCount(len(self.todos))

        for row, todo in enumerate(self.todos):
            text_item = QTableWidgetItem(todo.text)
            text_item.setToolTip(todo.text)
            text_item.setData(Qt.UserRole, todo.id)
            time_item = QTableWidgetItem(self._format_deleted_at(todo))
            remaining_item = QTableWidgetItem(self._format_remaining(todo))
            time_item.setTextAlignment(Qt.AlignCenter)
            remaining_item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(row, 0, text_item)
            self.table.setItem(row, 1, time_item)
            self.table.setItem(row, 2, remaining_item)

        has_items = bool(self.todos)
        has_selection = bool(self._selected_rows())
        self.restore_btn.setEnabled(has_selection)
        self.delete_selected_btn.setEnabled(has_selection)
        self.empty_trash_btn.setEnabled(has_items)
        self.purge_expired_btn.setEnabled(has_items)

        self.info_label.setText(
            "共 {0} 条。删除后的任务默认保留 {1} 天，到期后自动永久清除；"
            "恢复后会回到主清单。".format(len(self.todos), self.retention_days)
        )

    def _selected_rows(self):
        """
        获取当前选中的表格行号。

        Returns
        -------
        list of int
            升序、去重后的行号列表。
        """
        selection_model = self.table.selectionModel()
        if selection_model is None:
            return []
        return sorted({index.row() for index in selection_model.selectedRows()})

    def _selected_todos(self):
        """
        获取选中行对应的任务对象。

        Returns
        -------
        list of Todo
            与当前选中行对应的任务；无效行会被跳过。
        """
        return [self.todos[row] for row in self._selected_rows() if row < len(self.todos)]

    def _update_selection_buttons(self):
        """根据是否存在选中行，更新恢复和彻底删除按钮的可用状态。"""
        has_selection = bool(self._selected_rows())
        self.restore_btn.setEnabled(has_selection)
        self.delete_selected_btn.setEnabled(has_selection)

    def _mark_changed(self):
        """标记回收站数据已变化，供主窗口在关闭后统一刷新。"""
        self.data_changed = True

    def _restore_selected(self):
        """恢复选中的回收站任务，并刷新列表。"""
        selected = self._selected_todos()
        if not selected:
            QMessageBox.information(self, "提示", "请先选择要恢复的任务。")
            return

        restored = 0
        for todo in selected:
            if self.storage.restore_todo(todo):
                restored += 1
        if restored:
            self._mark_changed()
            QMessageBox.information(self, "恢复成功", "已恢复 {0} 条任务。".format(restored))
        else:
            QMessageBox.warning(self, "恢复失败", "所选任务可能已被处理，请刷新后重试。")
        self._refresh()

    def _delete_selected(self):
        """在用户确认后永久删除选中的回收站任务。"""
        selected = self._selected_todos()
        if not selected:
            QMessageBox.information(self, "提示", "请先选择要彻底删除的任务。")
            return

        answer = QMessageBox.question(
            self,
            "确认彻底删除",
            "确定永久删除选中的 {0} 条任务吗？\n此操作不可恢复。".format(len(selected)),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return

        removed = self.storage.hard_delete_todos([todo.id for todo in selected])
        if removed:
            self._mark_changed()
            QMessageBox.information(self, "删除成功", "已永久删除 {0} 条任务。".format(removed))
        else:
            QMessageBox.warning(self, "删除失败", "未能删除所选任务，请检查数据库状态。")
        self._refresh()

    def _purge_expired(self):
        """
        立即清理超过保留期的任务。

        与清空回收站不同，该操作只删除 ``deleted_at`` 已超过保留期限的
        记录；确认后执行并刷新表格和主窗口数量。没有到期数据时仅提示，
        不删除任何未到期任务。
        """
        answer = QMessageBox.question(
            self,
            "确认清理到期任务",
            "将永久删除回收站中超过 {0} 天保留期的任务，此操作不可恢复。\n"
            "未到期任务会继续保留，是否继续？".format(self.retention_days),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return

        removed = self.storage.purge_expired_deleted(
            retention_days=self.retention_days
        )
        if removed > 0:
            self._mark_changed()
            QMessageBox.information(
                self,
                "清理完成",
                "已永久清除 {0} 条超过 {1} 天保留期的任务。".format(
                    removed, self.retention_days
                ),
            )
        else:
            QMessageBox.information(self, "清理完成", "当前没有已到期的回收站任务。")
        self._refresh()

    def _empty_trash(self):
        """经二次确认后清空回收站，并压缩数据库回收空闲磁盘页。"""
        if not self.todos:
            QMessageBox.information(self, "提示", "回收站已经是空的。")
            return

        answer = QMessageBox.question(
            self,
            "确认清空回收站",
            "将永久删除回收站中的全部 {0} 条任务，此操作不可恢复。\n"
            "是否继续？".format(len(self.todos)),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return

        removed = self.storage.empty_trash()
        if removed <= 0:
            QMessageBox.warning(self, "清空失败", "清空回收站失败，请检查数据库是否被占用。")
            self._refresh()
            return

        self._mark_changed()
        compacted = self.storage.compact_database()
        message = "已永久删除 {0} 条任务。".format(removed)
        if compacted:
            message += "\n数据库空间已整理。"
        QMessageBox.information(self, "清空成功", message)
        self._refresh()


class DataTransferDialog(QDialog):
    """
    数据库迁移对话框。

    提供完整数据库导出，以及“整库替换”和“按任务 ID 合并”两种导入方式。
    所有导入在执行前展示源库统计和风险确认，存储层负责自动备份与回滚。
    """

    MODE_REPLACE = "replace"
    MODE_MERGE = "merge"
    DUPLICATE_SKIP = "skip"
    DUPLICATE_OVERWRITE = "overwrite"

    def __init__(self, storage, parent=None):
        """
        初始化数据迁移对话框。

        Parameters
        ----------
        storage : TodoStorage
            当前数据存储实例。
        parent : QWidget, optional
            父窗口对象。
        """
        super(DataTransferDialog, self).__init__(parent)
        self.storage = storage
        self.source_path = None
        self.source_info = None
        self.data_changed = False

        self.setWindowTitle("数据迁移")
        self.setMinimumWidth(540)
        self.resize(580, 500)
        self._build_ui()
        self._apply_style()

    def _build_ui(self):
        """构建导出、导入模式、源库预览和底部操作区域。"""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(14)

        title = QLabel("导出 / 导入数据库")
        title.setStyleSheet("font-size: 18px; font-weight: bold; color: #4c4fb5;")
        layout.addWidget(title)

        intro = QLabel(
            "数据库文件包含全部任务、完成状态和回收站，可用于设备迁移或备份。\n"
            "CSV / TXT 清单不包含回收站，不能用于完整恢复。"
        )
        intro.setWordWrap(True)
        intro.setStyleSheet("color: #6b7280; font-size: 12px;")
        layout.addWidget(intro)

        export_group = QGroupBox("1. 导出到另一台设备")
        export_layout = QHBoxLayout(export_group)
        export_hint = QLabel("将当前完整数据库保存为 .db 文件。")
        export_hint.setWordWrap(True)
        self.export_db_btn = QPushButton("导出数据库文件")
        self.export_db_btn.clicked.connect(self._export_database)
        export_layout.addWidget(export_hint, 1)
        export_layout.addWidget(self.export_db_btn, 0)
        layout.addWidget(export_group)

        import_group = QGroupBox("2. 从数据库文件导入")
        import_layout = QVBoxLayout(import_group)
        import_layout.setSpacing(10)

        choose_layout = QHBoxLayout()
        self.source_label = QLabel("尚未选择数据库文件")
        self.source_label.setWordWrap(True)
        self.source_label.setStyleSheet("color: #6b7280;")
        self.choose_source_btn = QPushButton("选择数据库文件")
        self.choose_source_btn.clicked.connect(self._choose_source)
        choose_layout.addWidget(self.source_label, 1)
        choose_layout.addWidget(self.choose_source_btn, 0)
        import_layout.addLayout(choose_layout)

        mode_layout = QFormLayout()
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("按任务 ID 合并（保留本机独有任务）", self.MODE_MERGE)
        self.mode_combo.addItem("整库替换（本机数据将被覆盖）", self.MODE_REPLACE)
        self.mode_combo.currentIndexChanged.connect(self._update_mode_controls)
        mode_layout.addRow("导入方式：", self.mode_combo)

        self.duplicate_combo = QComboBox()
        self.duplicate_combo.addItem("跳过重复 ID，保留本机记录", self.DUPLICATE_SKIP)
        self.duplicate_combo.addItem("用导入记录覆盖同 ID 任务", self.DUPLICATE_OVERWRITE)
        mode_layout.addRow("重复任务：", self.duplicate_combo)
        import_layout.addLayout(mode_layout)

        self.preview_label = QLabel("选择文件后，将在这里显示任务数量和重复 ID。")
        self.preview_label.setWordWrap(True)
        self.preview_label.setStyleSheet(
            "background-color: #f7f7fb; border-radius: 6px; padding: 10px;"
        )
        import_layout.addWidget(self.preview_label)

        self.import_btn = QPushButton("开始导入")
        self.import_btn.setObjectName("dangerButton")
        self.import_btn.setEnabled(False)
        self.import_btn.clicked.connect(self._import_database)
        import_layout.addWidget(self.import_btn, 0, Qt.AlignRight)
        layout.addWidget(import_group)

        backup_dir = os.path.join(os.path.dirname(os.path.abspath(self.storage.db_path)), "backups")
        backup_label = QLabel(
            "安全说明：每次导入前都会自动备份当前数据库到：\n{0}\n"
            "备份不会自动删除；如导入失败，整库替换会尝试自动回滚。".format(backup_dir)
        )
        backup_label.setWordWrap(True)
        backup_label.setStyleSheet("color: #6b7280; font-size: 11px;")
        layout.addWidget(backup_label)

        button_layout = QHBoxLayout()
        button_layout.addStretch()
        self.close_btn = QPushButton("关闭")
        self.close_btn.clicked.connect(self.reject)
        button_layout.addWidget(self.close_btn)
        layout.addLayout(button_layout)

        self._update_mode_controls()

    def _apply_style(self):
        """设置迁移对话框、分组框和危险操作按钮样式。"""
        self.setStyleSheet(
            """
            QDialog { background-color: #f4f5fb; }
            QGroupBox {
                background-color: #ffffff;
                border: 1px solid #e5e7eb;
                border-radius: 8px;
                margin-top: 12px;
                padding: 12px;
                font-weight: 600;
                color: #374151;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 12px;
                padding: 0 6px;
            }
            QPushButton {
                background-color: #5e60ce;
                color: white;
                border: none;
                border-radius: 6px;
                padding: 7px 14px;
                font-size: 12px;
            }
            QPushButton:hover { background-color: #4c4fb5; }
            QPushButton:disabled { background-color: #d1d5db; color: #6b7280; }
            QPushButton#dangerButton { background-color: #c0392b; }
            QPushButton#dangerButton:hover { background-color: #a93226; }
            QComboBox {
                background-color: #ffffff;
                border: 1px solid #d1d5db;
                border-radius: 6px;
                padding: 6px 10px;
                min-height: 20px;
            }
            QLabel { font-size: 12px; }
            """
        )

    def _update_mode_controls(self):
        """整库替换时禁用重复策略，合并时允许选择跳过或覆盖。"""
        is_merge = self.mode_combo.currentData() == self.MODE_MERGE
        self.duplicate_combo.setEnabled(is_merge)
        if is_merge:
            self.import_btn.setText("开始合并")
        else:
            self.import_btn.setText("确认并替换数据库")

    def _default_export_path(self):
        """
        生成带时间戳的默认导出文件路径。

        Returns
        -------
        str
            用户“文档”目录下的建议数据库文件名。
        """
        documents = os.path.join(os.path.expanduser("~"), "Documents")
        if not os.path.isdir(documents):
            documents = os.path.expanduser("~")
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        return os.path.join(documents, "todo_backup_{0}.db".format(timestamp))

    def _export_database(self):
        """通过文件保存对话框选择目标，并导出完整数据库。"""
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "导出完整数据库",
            self._default_export_path(),
            "SQLite 数据库 (*.db);;所有文件 (*.*)",
        )
        if not file_path:
            return
        if not os.path.splitext(file_path)[1]:
            file_path += ".db"
        try:
            result = self.storage.export_database(file_path)
        except DatabaseTransferError as exc:
            QMessageBox.warning(self, "导出失败", str(exc))
            return

        stats = result["stats"]
        QMessageBox.information(
            self,
            "导出成功",
            "完整数据库已导出：\n{0}\n\n当前活动任务 {1} 项，回收站记录 {2} 项。".format(
                result["path"], stats["total"], self.storage.count_deleted()
            ),
        )

    def _choose_source(self):
        """选择并只读校验源数据库，更新数量预览和导入按钮状态。"""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择要导入的数据库",
            os.path.expanduser("~"),
            "SQLite 数据库 (*.db *.sqlite *.sqlite3);;所有文件 (*.*)",
        )
        if not file_path:
            return

        try:
            info = self.storage.inspect_database_file(file_path)
        except DatabaseTransferError as exc:
            self.source_path = None
            self.source_info = None
            self.import_btn.setEnabled(False)
            self.source_label.setText("所选文件无效，请重新选择。")
            self.preview_label.setText(str(exc))
            QMessageBox.warning(self, "无法读取数据库", str(exc))
            return

        self.source_path = info["path"]
        self.source_info = info
        self.source_label.setText(self.source_path)
        legacy_text = "；旧版结构，导入后自动升级" if info["legacy_schema"] else ""
        self.preview_label.setText(
            "源库共 {0} 条：活动 {1} 条，回收站 {2} 条；与本机重复 ID {3} 个{4}。".format(
                info["total"], info["active"], info["deleted"],
                info["duplicate_ids"], legacy_text
            )
        )
        self.import_btn.setEnabled(True)

    def _confirm_import(self, mode, overwrite):
        """
        根据当前模式生成并显示导入确认框。

        Parameters
        ----------
        mode : str
            ``MODE_REPLACE`` 或 ``MODE_MERGE``。
        overwrite : bool
            合并时是否覆盖重复 ID。

        Returns
        -------
        bool
            用户选择“是”返回 True，否则返回 False。
        """
        if mode == self.MODE_REPLACE:
            message = (
                "将使用源数据库替换本机全部数据，本机现有任务和回收站都会被覆盖。\n"
                "此操作不可直接撤销，但会先自动备份当前数据库。\n\n是否继续？"
            )
        elif overwrite:
            message = (
                "将合并源库任务，并用源记录覆盖本机相同 ID 的任务。\n"
                "本机独有任务会保留；覆盖可能改变这些任务的内容、完成或删除状态。\n"
                "导入前会自动备份当前数据库。是否继续？"
            )
        else:
            message = (
                "将合并源库中的新任务，重复 ID 默认保留本机记录。\n"
                "本机独有任务和回收站不会被删除，导入前会自动备份。\n\n是否继续？"
            )
        answer = QMessageBox.question(
            self, "确认导入数据库", message,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        return answer == QMessageBox.Yes

    def _import_database(self):
        """执行用户选择的整库替换或合并，并显示结果和备份路径。"""
        if not self.source_path or not self.source_info:
            QMessageBox.information(self, "提示", "请先选择有效的数据库文件。")
            return

        mode = self.mode_combo.currentData()
        overwrite = (
            mode == self.MODE_MERGE
            and self.duplicate_combo.currentData() == self.DUPLICATE_OVERWRITE
        )
        if not self._confirm_import(mode, overwrite):
            return

        try:
            if mode == self.MODE_REPLACE:
                result = self.storage.import_database(self.source_path)
                message = (
                    "整库导入完成：活动任务 {0} 条，回收站 {1} 条。\n"
                    "导入前备份：\n{2}"
                ).format(result["active"], result["deleted"], result["backup_path"])
            else:
                result = self.storage.merge_database(self.source_path, overwrite)
                message = (
                    "合并完成：新增 {0} 条，更新 {1} 条，跳过重复 {2} 条。\n"
                    "导入前备份：\n{3}"
                ).format(
                    result["inserted"], result["updated"],
                    result["skipped"], result["backup_path"]
                )
        except DatabaseTransferError as exc:
            QMessageBox.warning(self, "导入失败", str(exc))
            return

        self.data_changed = True
        QMessageBox.information(self, "导入成功", message)
        self.accept()


class TodoMainWindow(QMainWindow):
    """
    TODO-List 主窗口。

    负责构建整体布局、管理任务列表的渲染和用户交互，并通过 TodoStorage
    持久化任务数据。
    """

    def __init__(self, storage=None, trash_retention_days=DEFAULT_TRASH_RETENTION_DAYS):
        """
        初始化主窗口，包括 UI 构建、样式设置和初始数据加载。

        Parameters
        ----------
        storage : TodoStorage, optional
            数据存储实例，如不指定则使用默认路径创建新实例。
        trash_retention_days : int, optional
            回收站保留天数，默认 30 天；启动时自动清理超过期限的记录。
            主要供测试或后续配置化使用。
        """
        super(TodoMainWindow, self).__init__()
        self.storage = storage if storage else TodoStorage()
        self.trash_retention_days = trash_retention_days
        self.todos = []
        self.current_filter = FILTER_ALL
        self.current_group = GROUP_NONE
        self.startup_purged_count = 0

        self.setWindowTitle("我的待办清单")
        self.resize(640, 660)
        self.setMinimumSize(QSize(600, 500))

        self._build_ui()
        self._apply_style()
        self._run_startup_trash_cleanup()
        self._load_todos()
        self._refresh_list()

    # ------------------------------------------------------------------
    # UI 构建
    # ------------------------------------------------------------------

    def _build_ui(self):
        """
        构建并组装窗口中的所有控件。

        布局结构如下：
        - 顶部：输入框 + 添加按钮
        - 中部：过滤切换按钮组
        - 主体：任务列表（可滚动）
        - 底部：状态统计 + 导出清单按钮 + 清除按钮
        """
        central = QWidget()
        self.setCentralWidget(central)

        layout = QVBoxLayout(central)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        # 标题
        self.title_label = QLabel("我的待办清单")
        title_font = QFont()
        title_font.setPointSize(18)
        title_font.setBold(True)
        self.title_label.setFont(title_font)
        self.title_label.setAlignment(Qt.AlignCenter)
        self.title_label.setStyleSheet("color: #5e60ce; margin: 4px 0;")
        layout.addWidget(self.title_label)

        # 输入区
        input_container = QHBoxLayout()
        input_container.setSpacing(10)

        self.input_edit = QLineEdit()
        self.input_edit.setPlaceholderText("输入新任务后按回车或点击添加...")
        self.input_edit.returnPressed.connect(self._handle_add_todo)
        input_container.addWidget(self.input_edit, 1)

        self.add_btn = QPushButton("添加")
        self.add_btn.setCursor(Qt.PointingHandCursor)
        self.add_btn.setFixedHeight(36)
        self.add_btn.clicked.connect(self._handle_add_todo)
        input_container.addWidget(self.add_btn, 0)

        layout.addLayout(input_container)

        # 过滤切换
        filter_container = QHBoxLayout()
        filter_container.setSpacing(6)

        self.filter_group = QButtonGroup(self)
        self.filter_group.setExclusive(True)

        self.btn_all = self._create_filter_button("全部", FILTER_ALL, True)
        self.btn_active = self._create_filter_button("未完成", FILTER_ACTIVE, False)
        self.btn_done = self._create_filter_button("已完成", FILTER_DONE, False)

        filter_container.addWidget(self.btn_all)
        filter_container.addWidget(self.btn_active)
        filter_container.addWidget(self.btn_done)

        filter_container.addStretch()

        # 分组切换按钮
        self.group_group = QButtonGroup(self)
        self.group_group.setExclusive(True)

        self.btn_group_none = self._create_group_button("不分", GROUP_NONE, True)
        self.btn_group_date = self._create_group_button("按日期", GROUP_BY_DATE, False)
        self.btn_group_month = self._create_group_button("按月份", GROUP_BY_MONTH, False)

        filter_container.addWidget(self.btn_group_none)
        filter_container.addWidget(self.btn_group_date)
        filter_container.addWidget(self.btn_group_month)

        layout.addLayout(filter_container)

        # 任务列表
        self.list_widget = QListWidget()
        self.list_widget.setFrameShape(QFrame.NoFrame)
        self.list_widget.setStyleSheet(
            """
            QListWidget {
                background-color: #ffffff;
                border-radius: 10px;
                padding: 4px;
            }
            QListWidget::item {
                padding: 0px;
                margin: 0px;
            }
            QScrollBar:vertical {
                background: transparent;
                width: 8px;
            }
            QScrollBar::handle:vertical {
                background: #c7c9d1;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical:hover {
                background: #8a8f9b;
            }
            """
        )
        layout.addWidget(self.list_widget, 1)

        # 底部：状态统计 + 导出清单按钮 + 清除按钮
        bottom_container = QHBoxLayout()

        self.status_label = QLabel("共 0 项")
        self.status_label.setStyleSheet("color: #6b7280; font-size: 12px;")
        bottom_container.addWidget(self.status_label, 1)

        # 回收站入口，按钮文字同步显示待处理数量。
        self.trash_btn = QPushButton("回收站")
        self.trash_btn.setObjectName("trashButton")
        self.trash_btn.setCursor(Qt.PointingHandCursor)
        self.trash_btn.setStyleSheet(
            """
            QPushButton {
                color: #5e60ce;
                background-color: transparent;
                border: 1px solid #c7c9d1;
                border-radius: 6px;
                padding: 4px 10px;
                font-size: 12px;
            }
            QPushButton:hover {
                color: #3f429c;
                border-color: #5e60ce;
                background-color: #eef0fa;
            }
            """
        )
        self.trash_btn.clicked.connect(self._handle_open_trash)
        bottom_container.addWidget(self.trash_btn, 0)

        # 导出清单按钮
        self.export_btn = QPushButton("导出清单")
        self.export_btn.setCursor(Qt.PointingHandCursor)
        self.export_btn.setStyleSheet(
            """
            QPushButton {
                color: #5e60ce;
                background-color: transparent;
                border: 1px solid #c7c9d1;
                border-radius: 6px;
                padding: 4px 12px;
                font-size: 12px;
            }
            QPushButton:hover {
                color: #3f429c;
                border-color: #5e60ce;
                background-color: #eef0fa;
            }
            """
        )
        self.export_btn.clicked.connect(self._handle_export)
        bottom_container.addWidget(self.export_btn, 0)

        # 数据库级导入/导出入口，用于设备间完整迁移。
        self.data_transfer_btn = QPushButton("数据迁移")
        self.data_transfer_btn.setCursor(Qt.PointingHandCursor)
        self.data_transfer_btn.setStyleSheet(
            """
            QPushButton {
                color: #5e60ce;
                background-color: transparent;
                border: 1px solid #c7c9d1;
                border-radius: 6px;
                padding: 4px 10px;
                font-size: 12px;
            }
            QPushButton:hover {
                color: #3f429c;
                border-color: #5e60ce;
                background-color: #eef0fa;
            }
            """
        )
        self.data_transfer_btn.clicked.connect(self._handle_open_data_transfer)
        bottom_container.addWidget(self.data_transfer_btn, 0)

        self.clear_done_btn = QPushButton("清除已完成")
        self.clear_done_btn.setCursor(Qt.PointingHandCursor)
        self.clear_done_btn.setStyleSheet(
            """
            QPushButton {
                color: #6b7280;
                background-color: transparent;
                border: 1px solid #d1d5db;
                border-radius: 6px;
                padding: 4px 12px;
                font-size: 12px;
            }
            QPushButton:hover {
                color: #e74c3c;
                border-color: #f5b7b1;
                background-color: #fef5f3;
            }
            """
        )
        self.clear_done_btn.clicked.connect(self._handle_clear_done)
        bottom_container.addWidget(self.clear_done_btn, 0)

        layout.addLayout(bottom_container)

    def _create_filter_button(self, text, mode, checked=False):
        """
        创建过滤切换按钮，并加入按钮组中。

        Parameters
        ----------
        text : str
            按钮显示文本。
        mode : str
            对应过滤模式常量。
        checked : bool, optional
            初始是否选中。

        Returns
        -------
        QPushButton
            创建完成的按钮实例。
        """
        btn = QPushButton(text)
        btn.setCheckable(True)
        btn.setChecked(checked)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setProperty("filter_mode", mode)
        btn.setMinimumHeight(30)
        btn.clicked.connect(lambda _=False, m=mode: self._handle_filter_changed(m))
        self.filter_group.addButton(btn)
        return btn

    def _create_group_button(self, text, mode, checked=False):
        """
        创建分组切换按钮，并加入按钮组中。

        Parameters
        ----------
        text : str
            按钮显示文本。
        mode : str
            对应分组模式常量。
        checked : bool, optional
            初始是否选中。

        Returns
        -------
        QPushButton
            创建完成的按钮实例。
        """
        btn = QPushButton(text)
        btn.setCheckable(True)
        btn.setChecked(checked)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setProperty("group_mode", mode)
        btn.setMinimumHeight(30)
        btn.clicked.connect(lambda _=False, m=mode: self._handle_group_changed(m))
        self.group_group.addButton(btn)
        return btn

    def _apply_style(self):
        """
        应用全局样式表，为窗口、输入框、按钮等设置统一的现代外观。
        """
        self.setStyleSheet(
            """
            QMainWindow, QWidget {
                background-color: #f4f5fb;
            }
            QLineEdit {
                background-color: #ffffff;
                border: 1px solid #d1d5db;
                border-radius: 8px;
                padding: 8px 12px;
                font-size: 14px;
                color: #2c3e50;
                selection-background-color: #c7d2fe;
            }
            QLineEdit:focus {
                border: 1px solid #5e60ce;
            }
            QPushButton {
                background-color: #5e60ce;
                color: white;
                border: none;
                border-radius: 8px;
                padding: 6px 18px;
                font-size: 13px;
                font-weight: 500;
            }
            QPushButton:hover {
                background-color: #4c4fb5;
            }
            QPushButton:pressed {
                background-color: #3f429c;
            }
            QPushButton:checked {
                background-color: #5e60ce;
                color: white;
            }
            QPushButton[filter_mode="all"]:checked,
            QPushButton[filter_mode="active"]:checked,
            QPushButton[filter_mode="done"]:checked {
                background-color: #5e60ce;
                color: white;
                border: 1px solid #5e60ce;
            }
            QPushButton[filter_mode="all"],
            QPushButton[filter_mode="active"],
            QPushButton[filter_mode="done"] {
                background-color: #ffffff;
                color: #374151;
                border: 1px solid #d1d5db;
                padding: 4px 14px;
                border-radius: 14px;
                font-size: 12px;
            }
            QPushButton[filter_mode="all"]:hover,
            QPushButton[filter_mode="active"]:hover,
            QPushButton[filter_mode="done"]:hover {
                border-color: #5e60ce;
                color: #5e60ce;
            }
            QPushButton[group_mode="none"]:checked,
            QPushButton[group_mode="by_date"]:checked,
            QPushButton[group_mode="by_month"]:checked {
                background-color: #10b981;
                color: white;
                border: 1px solid #10b981;
            }
            QPushButton[group_mode="none"],
            QPushButton[group_mode="by_date"],
            QPushButton[group_mode="by_month"] {
                background-color: #ffffff;
                color: #374151;
                border: 1px solid #d1d5db;
                padding: 4px 12px;
                border-radius: 14px;
                font-size: 12px;
            }
            QPushButton[group_mode="none"]:hover,
            QPushButton[group_mode="by_date"]:hover,
            QPushButton[group_mode="by_month"]:hover {
                border-color: #10b981;
                color: #10b981;
            }
            QCheckBox::indicator {
                width: 18px;
                height: 18px;
                border-radius: 9px;
                border: 2px solid #c7c9d1;
                background: white;
            }
            QCheckBox::indicator:hover {
                border-color: #5e60ce;
            }
            QCheckBox::indicator:checked {
                background: #5e60ce;
                border: 2px solid #5e60ce;
                image: none;
            }
            """
        )

    # ------------------------------------------------------------------
    # 数据与列表管理
    # ------------------------------------------------------------------

    def _load_todos(self):
        """
        从持久化存储中加载任务列表。

        Notes
        -----
        读取失败时不会抛出异常，而是以空列表继续运行，保证应用可用性。
        """
        self.todos = self.storage.load()

    def _filtered_todos(self):
        """
        根据当前过滤模式返回需要显示的任务列表。

        使用 SQLite 存储层的 ``query`` 接口进行高效查询，
        借助 ``idx_done_created`` 复合索引提高过滤 + 排序性能。

        Returns
        -------
        list of Todo
            经过过滤后的任务对象列表。
        """
        if self.current_filter == FILTER_ACTIVE:
            return self.storage.query(done=False)
        if self.current_filter == FILTER_DONE:
            return self.storage.query(done=True)
        return self.storage.load()

    def _get_date_key(self, timestamp, mode):
        """
        根据时间戳和分组模式生成分组键。

        Parameters
        ----------
        timestamp : float
            Unix 时间戳。
        mode : str
            分组模式，应为 ``GROUP_BY_DATE`` 或 ``GROUP_BY_MONTH``。

        Returns
        -------
        tuple
            (key, title) 元组，key 用于分组排序，title 用于显示。
        """
        dt = datetime.datetime.fromtimestamp(timestamp)
        today = datetime.date.today()
        todo_date = dt.date()

        if mode == GROUP_BY_DATE:
            delta = (today - todo_date).days
            if delta == 0:
                return (0, "今天")
            elif delta == 1:
                return (1, "昨天")
            elif delta == 2:
                return (2, "前天")
            elif delta < 7:
                week_days = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"]
                return (delta, week_days[todo_date.weekday()])
            else:
                return (100 + todo_date.toordinal(), "{0}年{1}月{2}日".format(dt.year, dt.month, dt.day))
        elif mode == GROUP_BY_MONTH:
            return (dt.year * 100 + dt.month, "{0}年{1}月".format(dt.year, dt.month))
        return (0, "")

    def _group_todos(self, todos):
        """
        根据当前分组模式对任务列表进行分组。

        Parameters
        ----------
        todos : list of Todo
            待分组的任务列表。

        Returns
        -------
        list of tuples
            每个元素为 (title, key, todo_list)，按时间倒序排列。
        """
        if self.current_group == GROUP_NONE:
            return [("", 0, todos)]

        groups = {}
        for todo in todos:
            key, title = self._get_date_key(todo.created_at, self.current_group)
            if key not in groups:
                groups[key] = {"title": title, "todos": []}
            groups[key]["todos"].append(todo)

        sorted_groups = sorted(groups.items(), key=lambda x: x[0])
        return [(g["title"], k, g["todos"]) for k, g in sorted_groups]

    def _refresh_list(self):
        """
        根据当前过滤模式和分组模式刷新列表视图，并更新底部统计信息。

        Notes
        -----
        该方法会先清空列表再重新构建，对于小规模数据已经足够高效；
        如果未来需要支持大规模任务，可以改为增量更新。
        """
        self.list_widget.clear()
        visible = self._filtered_todos()

        if not visible:
            empty_item = QListWidgetItem(self.list_widget)
            empty_label = QLabel(self._empty_hint_text())
            empty_label.setAlignment(Qt.AlignCenter)
            empty_label.setStyleSheet("color: #9ca3af; padding: 30px 0; font-size: 13px;")
            empty_item.setSizeHint(empty_label.sizeHint())
            self.list_widget.addItem(empty_item)
            self.list_widget.setItemWidget(empty_item, empty_label)
            self._update_status_label()
            return

        grouped = self._group_todos(visible)
        for title, _, todo_list in grouped:
            if title:
                header_item = QListWidgetItem(self.list_widget)
                header_widget = GroupHeaderWidget(title, len(todo_list))
                header_item.setSizeHint(header_widget.sizeHint())
                self.list_widget.addItem(header_item)
                self.list_widget.setItemWidget(header_item, header_widget)

            for todo in todo_list:
                item = QListWidgetItem(self.list_widget)
                widget = TodoItemWidget(
                    todo,
                    on_toggle=self._handle_todo_toggled,
                    on_delete=self._handle_todo_deleted,
                    on_update=self._handle_todo_updated,
                )
                item.setSizeHint(widget.sizeHint())
                self.list_widget.addItem(item)
                self.list_widget.setItemWidget(item, widget)

        self._update_status_label()

    def _empty_hint_text(self):
        """
        根据当前过滤模式返回空列表时的提示文案。

        Returns
        -------
        str
            空状态提示文本。
        """
        if self.current_filter == FILTER_ACTIVE:
            return "太棒了，当前没有未完成的任务！"
        if self.current_filter == FILTER_DONE:
            return "还没有已完成的任务。"
        return "暂无任务，在上方输入框添加你的第一项吧！"

    def _update_status_label(self):
        """
        计算并更新底部状态栏的统计信息文本。

        使用 SQLite 聚合函数直接统计，避免在 UI 线程做 list 遍历。
        """
        stats = self.storage.count_stats()
        total = stats["total"]
        active = stats["active"]
        done = stats["done"]
        self.status_label.setText("共 {0} 项 · 未完成 {1} · 已完成 {2}".format(total, active, done))
        self._update_trash_button()

    def _update_trash_button(self):
        """查询回收站数量并更新入口按钮文本，查询失败时仍保留默认文案。"""
        trash_count = self.storage.count_deleted()
        if trash_count > 0:
            self.trash_btn.setText("回收站 ({0})".format(trash_count))
        else:
            self.trash_btn.setText("回收站")

    def _run_startup_trash_cleanup(self):
        """
        启动时清理超过保留期的回收站任务。

        存储层会捕获数据库异常并返回 0，因此清理失败不会阻断应用启动。
        若确实清理了数据，则在主窗口进入事件循环后显示一次结果提示。
        """
        self.startup_purged_count = self.storage.purge_expired_deleted(
            retention_days=self.trash_retention_days
        )
        if self.startup_purged_count > 0:
            # QTimer 确保提示在主窗口进入事件循环后显示，不阻塞初始化。
            QTimer.singleShot(0, self._show_startup_cleanup_message)

    def _show_startup_cleanup_message(self):
        """显示本次启动自动清理的结果提示。"""
        QMessageBox.information(
            self,
            "回收站自动清理",
            "已自动彻底清除 {0} 条超过 {1} 天保留期的任务。".format(
                self.startup_purged_count, self.trash_retention_days
            ),
        )

    # ------------------------------------------------------------------
    # 事件处理
    # ------------------------------------------------------------------

    def _handle_add_todo(self):
        """
        处理添加任务事件：获取输入内容并添加到任务列表，持久化到 SQLite。

        输入为空字符串或仅包含空白时会被忽略并弹出提示。
        """
        text = self.input_edit.text().strip()
        if not text:
            self.input_edit.setFocus()
            return
        new_todo = Todo(text=text)
        if self.storage.add_todo(new_todo):
            self.todos.insert(0, new_todo)
        self.input_edit.clear()
        self._refresh_list()

    def _handle_todo_toggled(self, todo):
        """
        任务完成状态切换时的回调：更新数据库中该任务的完成状态并刷新列表。

        Parameters
        ----------
        todo : Todo
            状态被改变的任务对象。
        """
        self.storage.update_done(todo)
        self._refresh_list()

    def _handle_todo_deleted(self, todo):
        """
        任务删除时的回调：显示确认对话框，根据用户选择执行逻辑/物理删除。

        Parameters
        ----------
        todo : Todo
            要删除的任务对象。
        """
        dialog = DeleteTodoDialog(todo.text[:50] + ("..." if len(todo.text) > 50 else ""), self)
        result = dialog.exec_()

        if result == DeleteTodoDialog.RESULT_LOGICAL_DELETE:
            if self.storage.delete_todo(todo):
                try:
                    self.todos.remove(todo)
                except ValueError:
                    pass
                self._refresh_list()
                QMessageBox.information(self, "已移入回收站", "任务已移入回收站，可在回收站中恢复。")
        elif result == DeleteTodoDialog.RESULT_HARD_DELETE:
            if self.storage.hard_delete_todo(todo):
                try:
                    self.todos.remove(todo)
                except ValueError:
                    pass
                self._refresh_list()
                QMessageBox.information(self, "删除成功", "任务已永久删除！")

    def _handle_open_trash(self):
        """
        打开回收站对话框，并在关闭后重新加载主清单和回收站数量。

        对话框内的恢复或永久删除会直接写入数据库，因此无论以何种方式
        关闭对话框，主窗口都重新查询，避免内存列表与数据库状态不一致。
        """
        dialog = TrashDialog(self.storage, self, self.trash_retention_days)
        dialog.exec_()
        self._load_todos()
        self._refresh_list()

    def _handle_open_data_transfer(self):
        """
        打开数据库迁移对话框，并在关闭后重新加载全部任务数据。

        无论对话框是完成导入还是直接关闭，都从数据库重新查询活动任务、
        统计和回收站数量，避免导入后界面仍保留旧的内存列表。
        """
        dialog = DataTransferDialog(self.storage, self)
        dialog.exec_()
        self._load_todos()
        self._refresh_list()

    def _handle_todo_updated(self, todo, new_text):
        """
        任务内容更新后的回调：更新数据库中该任务的文本内容。

        Parameters
        ----------
        todo : Todo
            被更新的任务对象。
        new_text : str
            更新后的任务文本内容。
        """
        self.storage.update_todo(todo)

    def _handle_filter_changed(self, mode):
        """
        过滤模式切换时的回调，刷新列表显示。

        Parameters
        ----------
        mode : str
            新的过滤模式，应为 ``FILTER_ALL`` / ``FILTER_ACTIVE`` / ``FILTER_DONE`` 之一。

        Notes
        -----
        实际数据查询借助 SQLite 的 ``idx_done_created`` 复合索引完成。
        """
        self.current_filter = mode
        self._refresh_list()

    def _handle_group_changed(self, mode):
        """
        分组模式切换时的回调，刷新列表显示。

        Parameters
        ----------
        mode : str
            新的分组模式，应为 ``GROUP_NONE`` / ``GROUP_BY_DATE`` / ``GROUP_BY_MONTH`` 之一。
        """
        self.current_group = mode
        self._refresh_list()

    def _handle_export(self):
        """
        处理「导出清单」按钮事件：选择 CSV/TXT 路径并导出全部活动任务。

        空清单仍允许生成文件；只有存储层明确抛出导出异常时才提示失败。
        不再通过返回条数和目标文件是否存在猜测导出结果，避免写入失败时
        把已有旧文件误报为“空清单导出成功”。
        """
        default_name = "待办清单_{0}".format(datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
        default_dir = os.path.join(os.path.expanduser("~"), "Documents")
        if not os.path.isdir(default_dir):
            default_dir = os.path.expanduser("~")

        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "导出待办清单",
            os.path.join(default_dir, default_name + ".csv"),
            "CSV 表格 (*.csv);;文本文件 (*.txt);;所有文件 (*.*)",
        )

        if not file_path:
            return

        ext = os.path.splitext(file_path)[1].lower()
        if ext == ".txt":
            export_method = self.storage.export_to_text
            fmt = "文本文件"
        else:
            if ext != ".csv":
                file_path += ".csv"
            export_method = self.storage.export_to_csv
            fmt = "CSV 表格"

        try:
            count = export_method(file_path)
        except DataExportError as exc:
            QMessageBox.warning(self, "导出失败", str(exc))
            return
        except (OSError, TypeError, ValueError) as exc:
            # 兼容自定义存储实现或时间字段异常，避免界面因未预期异常直接中断。
            QMessageBox.warning(
                self, "导出失败", "导出文件时出现问题：{0}".format(exc)
            )
            return

        if count == 0:
            QMessageBox.information(
                self,
                "导出成功",
                "当前清单为空，已导出 {0}：\n\n{1}".format(fmt, file_path),
            )
        else:
            QMessageBox.information(
                self,
                "导出成功",
                "已成功导出 {0} 项 ({1})：\n\n{2}".format(count, fmt, file_path),
            )

    def _handle_clear_done(self):
        """
        清除已完成任务的处理：显示对话框，根据用户选择将任务移入回收站。
        """
        stats = self.storage.count_stats()
        done_count = stats["done"]
        if done_count == 0:
            QMessageBox.information(self, "提示", "当前没有已完成的任务可清除。")
            return

        dialog = ClearDoneDialog(self.storage, self)
        if dialog.exec_() != QDialog.Accepted:
            return

        before_ts = dialog.get_before_timestamp()
        if before_ts is not None:
            count = self.storage.count_done_before(before_ts)
            if count == 0:
                QMessageBox.information(self, "提示", "该日期之前没有已完成的任务。")
                return
        else:
            count = done_count

        deleted = self.storage.clear_done(before_ts)
        if before_ts is None:
            self.todos = [t for t in self.todos if not t.done]
        else:
            self.todos = [t for t in self.todos if (not t.done) or (t.created_at > before_ts)]

        self._refresh_list()
        QMessageBox.information(
            self,
            "清除成功",
            "已将 {0} 条任务移入回收站，可在回收站中恢复或彻底删除。".format(deleted),
        )


def run_app():
    """
    启动 TODO-List 应用程序的顶层入口。

    该函数会创建 QApplication 与主窗口，并进入事件循环。

    Returns
    -------
    int
        Qt 应用退出码，通常 ``0`` 表示正常退出。
    """
    import sys
    app = QApplication(sys.argv)
    font = app.font()
    font.setPointSize(10)
    app.setFont(font)
    window = TodoMainWindow()
    window.show()
    return app.exec_()
