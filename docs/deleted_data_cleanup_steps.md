# 已删除任务清理功能实施记录

## 1. 问题与目标

任务执行逻辑删除后，普通列表、查询、统计和导出都会排除记录，同时缺少回收站、恢复和物理清理入口，导致数据库中的死数据持续累积。

本次目标：

- 已删除任务可查看、恢复和彻底删除。
- 默认保留 30 天，启动时自动清理过期数据，并支持立即清理到期数据。
- 清空回收站后整理 SQLite 文件空间。
- 保证正常任务不会被回收站清理逻辑误删。
- 补齐自动化测试和项目文档。

## 2. 调研发现

- `todos` 表已有 `deleted`、`deleted_at` 字段，但界面没有管理入口。
- `clear_done()` 和 `hard_clear_done()` 原来未限制 `deleted = 0`，会重复处理回收站记录。
- `_ensure_database()` 在全新数据库上先执行 `ALTER TABLE`、后建表，首次初始化会失败。
- SQLite 原有连接上下文只提交/回滚，不关闭连接；Windows 下测试临时数据库无法删除。
- 项目原先没有自动化测试。
- 工作区已有与本需求无关的 `src/models.py` 周期任务字段改动和 `todos.db` 二进制改动，本次保持不修改、不暂存、不提交。

## 3. 实施步骤

### 步骤一：修复数据库初始化与连接管理

- 调整为“先 `CREATE TABLE IF NOT EXISTS`，再检查并补充旧库字段，最后创建索引”。
- 对历史 `deleted = 1 AND deleted_at IS NULL` 记录，使用 `updated_at`、`created_at` 依次补齐删除时间。
- 新增 `idx_deleted_deleted_at(deleted, deleted_at)` 索引。
- 将 `_connect()` 改为上下文管理器：正常退出提交、异常回滚，最终始终关闭连接。

### 步骤二：扩展存储层

在 [storage.py](file:///d:/TODO-List/src/storage.py) 中新增：

| 接口 | 用途 |
|------|------|
| `load_deleted()` | 按删除时间倒序读取回收站 |
| `count_deleted()` | 统计回收站数量 |
| `restore_todo(todo)` | 恢复单条任务并清空删除时间 |
| `hard_delete_todos(todo_ids)` | 批量彻底删除回收站记录，每批最多 500 个 ID |
| `empty_trash()` | 清空回收站 |
| `purge_expired_deleted(retention_days=30, now_ts=None)` | 按删除时间清理过期记录，支持测试注入当前时间 |
| `compact_database()` | 执行 `VACUUM`，回收数据库文件空闲页 |

安全约束：

- 批量删除、清空和过期清理的 SQL 均包含 `deleted = 1`。
- 过期清理额外要求 `deleted_at IS NOT NULL AND deleted_at <= cutoff`。
- 负数保留期抛出 `ValueError`，避免计算出未来截止时间。
- 重复逻辑删除不会刷新原始 `deleted_at`，避免延长保留期。
- `clear_done()`、`hard_clear_done()` 均增加 `deleted = 0` 条件，日期分支和全量分支都已覆盖。

### 步骤三：实现回收站界面

在 [gui.py](file:///d:/TODO-List/src/gui.py) 中新增 `TrashDialog`：

- 展示任务内容、删除时间和剩余保留天数。
- 支持多选恢复、彻底删除选中、清理到期、清空回收站。
- 永久删除操作显示不可恢复确认。
- 清空成功后调用 `VACUUM`。
- 主窗口新增“回收站 (N)”入口，关闭对话框后重新加载主列表、统计和回收站数量。
- 主窗口启动时执行一次过期清理；有清理结果时在事件循环启动后提示。
- 单条删除按钮和确认框文案调整为“移入回收站”，并保留用户主动选择“永久删除”的路径。

### 步骤四：补充自动化测试

新增：

- [test_storage.py](file:///d:/TODO-List/tests/test_storage.py)：17 项测试。
- [test_gui.py](file:///d:/TODO-List/tests/test_gui.py)：7 项离屏 GUI 测试。
- [__init__.py](file:///d:/TODO-List/tests/__init__.py)：测试包声明。

覆盖范围：

1. 全新数据库初始化和旧库迁移。
2. 历史空删除时间补齐。
3. 删除后普通查询、统计和导出不可见。
4. 恢复、重复删除、无效恢复。
5. 批量删除的活动任务保护。
6. 清空回收站的活动任务保护。
7. 过期、未过期、无删除时间和边界时间。
8. 保留 0 天及负数参数。
9. `VACUUM` 后数据可读。
10. 清除已完成的全量/日期分支与回收站隔离。
11. 主窗口回收站数量、启动清理、关闭后刷新。
12. 回收站表格、选中删除、立即清理到期和清空压缩。

测试全部使用 `tempfile.TemporaryDirectory()` 创建的临时数据库，不读取、不修改真实 `data/todos.db`。

### 步骤五：文档与规范检查

- 更新 [README.md](file:///d:/TODO-List/docs/README.md) 的功能、操作、保留规则、API、表结构、索引和测试命令。
- 更新 [CHANGELOG.md](file:///d:/TODO-List/docs/CHANGELOG.md) 的 v1.5 变更记录。
- 本次新增/修改代码行宽均不超过 120 字符，沿用项目现有 Python 命名和 4 空格缩进；未对旧代码做全文件重排版。

## 4. 验证结果

### 单元测试

执行命令：

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
python -m unittest discover -s tests -v
```

结果：

```text
Ran 24 tests
OK
```

### 编译检查

```powershell
python -m compileall -q main.py src tests
```

结果：通过，无编译错误。

### 差异与布局检查

- `git diff --check`：通过。
- 离屏检查默认 520 × 640 主窗口：状态、回收站、导出和清除按钮均完整位于窗口内。

## 5. 数据安全与升级提示

- 升级前建议备份 `data/todos.db`。
- 第一次启动新版本会自动迁移旧库；如果历史删除时间早于 30 天，对应记录可能在启动清理时被永久删除。
- 没有有效 `deleted_at` 且无法通过 `updated_at` / `created_at` 补齐的记录不会被自动清理，可在回收站手动处理。
- `DELETE` 释放的空间通常由 SQLite 复用，文件不一定立即缩小；清空回收站时会执行 `VACUUM`。

## 6. 提交范围

仅暂存以下本功能相关文件：

```text
src/storage.py
src/gui.py
tests/__init__.py
tests/test_storage.py
tests/test_gui.py
docs/README.md
docs/CHANGELOG.md
docs/deleted_data_cleanup_steps.md
```

不包含 `src/models.py`、`todos.db` 和 `.trae/` 下的辅助计划文件。测试通过后使用提交信息：

```text
feat: 增加回收站与过期删除数据清理
```
