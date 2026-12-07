# 数据库导出导入功能实施记录

## 1. 需求与决策

目标：方便在设备之间迁移完整数据，并允许直接导出/导入数据库文件。

经确认，导入同时支持：

- **整库替换**：导入后与源设备一致，本机数据被覆盖。
- **按任务 ID 合并**：保留本机独有任务；重复 ID 可跳过（默认）或用源记录覆盖。
- 两种方式均在导入前自动备份当前数据库。

## 2. 实施步骤

### 存储层

修改 [storage.py](file:///d:/TODO-List/src/storage.py)：

1. 新增 `DatabaseTransferError`，统一提供可展示的中文错误。
2. `inspect_database_file()`：
   - 拒绝当前库、不存在文件、空文件。
   - 只读执行 `PRAGMA integrity_check`。
   - 检查 `todos` 表及 `id/text/done/created_at/updated_at` 必要字段。
   - 统计活动、回收站、旧库标记及与当前库重复的 ID。
3. `export_database()` / `backup_database()`：
   - 使用 SQLite Backup API 获取一致性快照。
   - 先写目标同目录临时文件，再 `os.replace` 原子移动。
   - 导出禁止覆盖当前库；备份保存到 `data/backups/`。
4. `import_database()`：
   - 校验源库、备份当前库、同目录暂存源库、checkpoint、原子替换。
   - 清理旧 WAL/SHM，执行旧结构迁移。
   - 替换后失败时复制备份回主库并重新迁移；备份文件保留。
5. `merge_database()`：
   - 读取源库记录并兼容缺少删除字段的旧结构。
   - 新 ID 插入；重复 ID 跳过或更新全部任务字段。
   - 单事务执行，任何异常整体回滚。

### 界面层

修改 [gui.py](file:///d:/TODO-List/src/gui.py)：

1. 新增 `DataTransferDialog`：
   - 导出完整 `.db`。
   - 选择源文件后显示活动、回收站和重复 ID 数量。
   - 切换整库替换 / 合并，以及重复 ID 跳过 / 覆盖。
   - 根据模式显示不同风险确认，展示备份路径和处理结果。
2. 主窗口新增「数据迁移」按钮。
3. 关闭迁移对话框后统一重新加载任务、统计和回收站数量。
4. 默认窗口调整为 640 × 660，最小 600 × 500，保证底部按钮完整显示。

### 忽略规则

`.gitignore` 新增 `data/backups/`，防止包含个人任务的自动备份进入 Git。

## 3. 测试与发现的问题

新增 11 项数据库传输测试、4 项迁移 GUI 测试。全部测试使用临时目录。

测试过程中修正：

- 重复 ID 统计误在源库连接中查询 `main.todos`，改为查询当前库并通过临时 ID 表连接。
- 旧库合并 SQL 在默认值已经是 `0` / `NULL` 时重复写 `AS`，改为统一在外层指定别名。
- Python 3.12 无法修改 `sqlite3.Connection.execute`，事务回滚测试改为使用真实 SQLite 触发器在第二条 INSERT 时抛出 `RAISE(ABORT)`。
- 整库替换回滚改为复制备份而非移动备份，确保回滚后备份仍保留。

## 4. 验证结果

```text
Ran 39 tests
OK
```

其中：

- 28 项存储测试。
- 11 项离屏 GUI 测试。

其他检查：

- `python -m compileall -q main.py src tests`：通过。
- `git diff --check`：通过。
- 离屏布局检查：600px 最小宽度下状态、回收站、导出清单、数据迁移和清除已完成按钮均完整位于窗口内。

## 5. 使用提示

- 换设备完整迁移：旧设备「数据迁移」→ 导出 `.db`；新设备选择该文件并使用「整库替换」。
- 两台设备都有新增任务：选择「按任务 ID 合并」；默认跳过重复，避免本机记录被覆盖。
- 自动备份位于 `data/backups/`（打包后位于 exe 同目录的 `data/backups/`），不会自动清理。
- 导入后仍按原删除时间执行回收站保留期规则。

## 6. 后续加固：导出误报与逐行校验

在不改变原有两种导入模式和备份策略的前提下，追加以下修复：

1. `inspect_database_file()` 读取并校验全部任务行，不再仅依赖 `COUNT/SUM`；检查 ID、正文、`done/deleted`、时间戳及重复 ID，返回完整记录指纹。
2. 合并读取复用同一校验；整库替换在复制暂存副本后再次校验并比较指纹，防止源文件在预览后被替换。
3. 活动记录残留的 `deleted_at` 在合并及数据库初始化时统一清空；回收站记录的非法删除时间会被拒绝。
4. CSV/TXT 导出前严格读取全部任务，避免异常删除状态被静默忽略；写入采用同目录临时文件 + `os.replace`。
5. `DataExportError` 用于区分导出失败与空清单，GUI 捕获后直接提示失败，不再把已存在的旧文件当作本次成功产物。
6. 新增非法状态、非法时间、非法正文/ID、重复 ID、导出读取/写入失败、旧文件保留、空清单和 GUI 提示回归测试。

最终验证：

```text
Ran 49 tests
OK
```

## 7. 提交范围

```text
.gitignore
src/storage.py
src/gui.py
tests/test_storage.py
tests/test_gui.py
docs/README.md
docs/CHANGELOG.md
docs/data_transfer_steps.md
```

不提交 `data/`、数据库备份、构建产物或 `.trae/` 辅助计划文件。
