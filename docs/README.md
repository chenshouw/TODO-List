# TODO-List 桌面应用

一个简洁、美观、实用的桌面待办事项管理应用。基于 **Python 3 + PyQt5** 开发，数据持久化使用 **SQLite**，可通过 **PyInstaller** 打包为独立 exe。

---

## 功能特性

| 功能 | 说明 |
|-----|------|
| ✅ 添加任务 | 输入框回车或点按钮添加新任务 |
| ✅ 标记完成 | 左侧圆形复选框一键切换完成状态 |
| ✅ 编辑任务 | 双击任务文本进入编辑模式，回车提交 |
| ✅ 删除任务 | 删除后移入回收站，可恢复或彻底删除 |
| ✅ 回收站 | 查看删除时间与剩余保留期，支持多选恢复/彻底删除、清理到期和清空 |
| ✅ 过期自动清理 | 已删除任务默认保留 30 天，应用启动时自动彻底清除过期数据 |
| ✅ 过滤显示 | 全部 / 未完成 / 已完成，按状态快速切换 |
| ✅ 状态统计 | 底部实时显示总条数、未完成数、已完成数及回收站数量 |
| ✅ 清除已完成 | 将已完成任务批量移入回收站（带确认弹窗） |
| ✅ 一键导出清单 | 支持导出 CSV 表格或纯文本文件 |
| ✅ 数据库迁移 | 完整导出/导入 `.db`，支持整库替换或按任务 ID 合并 |
| ✅ 导入前自动备份 | 每次导入前备份到 `data/backups/`，整库替换失败可回滚 |
| ✅ 本地数据持久化 | 数据保存到 SQLite 数据库，重启后不丢失 |

---

## 界面预览

- 标题栏：淡紫色 "我的待办清单"
- 顶部：任务输入框 + 添加按钮
- 中部：过滤切换按钮 + 任务列表（卡片式，可滚动）
- 底部：状态统计 + 回收站 + 导出清单 + 数据迁移 + 清除已完成

---

## 项目结构

```
TODO-List/
|-- main.py                    # 应用启动入口
|-- requirements.txt           # 依赖清单
|-- src/
|   |-- __init__.py            # 包声明
|   |-- models.py              # Todo 数据模型
|   |-- storage.py             # SQLite 持久化 + 导出
|   |-- gui.py                 # PyQt5 图形界面（含回收站对话框）
|-- tests/                     # 自动化单元测试（临时数据库，不碰真实数据）
|   |-- test_storage.py
|   |-- test_gui.py
|-- data/
|   |-- todos.db               # SQLite 数据库文件（运行时自动创建）
|-- docs/
|   |-- README.md              # 本说明文档
|   |-- CHANGELOG.md           # 变更记录
|-- build/                     # PyInstaller 构建临时目录（可忽略）
|-- dist/                      # 打包产物目录
    |-- TodoList-onefile/
    |   |-- TodoList-onefile.exe  # 单文件主程序（可单独复制）
    |-- TodoList-onedir/
        |-- TodoList/
            |-- TodoList.exe   # 目录版主程序
            |-- _internal/     # Python 运行时与 PyQt5 依赖
            |-- data/          # 任务数据库目录
```

---

## 快速开始

### 方式一：直接运行源码（开发模式）

```bash
# 1. 安装依赖
pip install PyQt5

# 2. 启动应用
python main.py
```

### 方式二：使用单文件 exe（Windows，便于复制）

```
文件位置：dist\TodoList-onefile\TodoList-onefile.exe
```

只需复制这一个 exe 即可在未安装 Python 的 Windows 电脑上运行。首次启动会解压运行环境，可能比目录版稍慢；任务数据仍保存在 **exe 所在目录** 的 `data\todos.db`，不会打包进 exe。

> ⚠️ 请将 exe 放在有写入权限的普通目录（如桌面、文档或自建文件夹），不要直接放在 `C:\Program Files` 等受保护目录，否则可能无法创建或更新数据库。需要迁移现有任务时，先关闭程序，再把旧的 `data\todos.db` 复制到新 exe 所在目录的 `data\` 下。

### 方式三：使用目录版 exe（Windows，启动较快）

```
进入目录：dist\TodoList-onedir\TodoList\
双击运行：TodoList.exe
```

> ⚠️ 注意：onedir 模式下需保留 `_internal` 目录与 `TodoList.exe` 在同一目录，勿单独移动 exe 或删除其中的 DLL。

---

## 使用说明

| 操作 | 步骤 |
|-----|------|
| **新建任务** | 在顶部输入框输入任务内容 → 回车或点击「添加」 |
| **标记完成** | 点击任务左侧的圆形复选框，再次点击可取消 |
| **编辑任务** | 双击任务文本 → 进入编辑模式 → 修改后回车提交 |
| **删除任务** | 点击任务右侧的 ✕ → 输入确认码 →「移入回收站」；也可勾选「永久删除」直接删除 |
| **恢复任务** | 点击底部「回收站」→ 选中一条或多条任务 →「恢复选中」 |
| **彻底删除** | 在回收站选中任务 →「彻底删除选中」；「清理到期」只删除过期记录，「清空回收站」删除全部 |
| **过滤显示** | 点击「全部 / 未完成 / 已完成」切换视图 |
| **导出清单** | 点击底部「导出清单」 → 选择保存位置与格式 |
| **数据库迁移** | 点击底部「数据迁移」→ 导出完整 `.db`，或选择另一台设备的数据库导入 |
| **清除已完成** | 点击底部「清除已完成」→ 确认后将当前已完成项移入回收站 |

### 回收站保留规则

- 普通列表、统计和导出均不包含回收站任务。
- 逻辑删除记录默认保留 **30 天**，从 `deleted_at`（删除时间）开始计算。
- 每次启动应用时，自动物理删除超过保留期的记录；也可在回收站点击「清理到期」立即处理，未到期记录仍可恢复。
- 历史遗留的 `deleted = 1 AND deleted_at IS NULL` 记录，升级时会使用 `updated_at`（缺失时使用 `created_at`）补齐删除时间；仍无有效时间的记录不会被自动清理，可在回收站手动删除。
- 「清空回收站」会执行 SQLite `VACUUM` 整理数据库文件；日常删除或过期清理后，SQLite 也会复用空闲页，但文件大小不一定立即缩小。
- 彻底删除和清空操作不可恢复，执行前请确认不再需要这些任务。

### 数据库迁移（换电脑 / 备份恢复）

点击底部「数据迁移」：

1. **导出**：点击「导出数据库文件」，选择保存位置，得到一个 `.db` 文件。该文件包含活动任务、完成状态和回收站，可复制到 U 盘、网盘或另一台电脑。
2. **导入**：点击「选择数据库文件」，选中另一台设备导出的 `.db`。程序会先校验完整性、任务字段和逐行数据，并显示活动、回收站和重复 ID 数量。空 ID/正文、非 `0/1` 的完成或删除状态、无效时间戳及重复 ID 会被拒绝，并提示具体记录和字段；活动任务残留的删除时间会自动清空。
3. **选择导入方式**：

| 方式 | 适用场景 | 行为 |
|-----|---------|------|
| **按任务 ID 合并** | 两台设备各自新增过任务 | 保留本机独有任务，加入源库新 ID；重复 ID 默认跳过，也可选择用源记录覆盖 |
| **整库替换** | 希望本机与源设备完全一致 | 本机任务和回收站全部被源库替代；导入后自动升级旧版结构 |

安全规则：

- 两种导入方式都会先把当前数据库备份到 `data/backups/todos_before_*.db`，备份不会自动删除。
- 整库替换后如果旧库迁移失败，会自动恢复导入前数据库；若文件被其他程序占用导致回滚失败，请关闭占用程序后使用备份手工恢复。
- 合并在单个事务中执行，中途失败会回滚本次全部新增/更新。
- 相同 ID 的“覆盖”会同步内容、完成状态、创建/更新时间及回收站状态，请谨慎选择。
- 导入完成后，主列表、统计和回收站数量会自动刷新。
- CSV / TXT 只是可读清单，不包含回收站，也不能用于数据库导入。

### 导出格式

| 格式 | 扩展名 | 说明 |
|-----|--------|------|
| **CSV 表格** | `.csv` | UTF-8 + BOM 编码，**Excel 打开不乱码**。包含列：序号 / 状态 / 内容 / 创建时间 / 最后更新时间 |
| **纯文本** | `.txt` | 人类可读格式，分「未完成」「已完成」两节，带统计信息与时间戳 |

---

## 模块与 API 说明

### src.models.Todo

[models.py](file:///d:/TODO-List/src/models.py)

任务数据对象，字段：

- `id`：UUID 字符串，任务唯一标识
- `text`：任务内容文本
- `done`：布尔值，是否已完成
- `created_at`：创建时间戳（Unix 时间，秒级）
- `updated_at`：最后更新时间戳

核心方法：

| 方法 | 说明 |
|-----|------|
| `mark_done(done=True)` | 标记为完成或未完成，刷新 updated_at |
| `update_text(text)` | 更新任务文本，文本变化时返回 True |
| `to_dict()` | 转换为字典，便于序列化 |
| `Todo.from_dict(data)` | 从字典构造 Todo 对象（类方法） |

### src.storage.TodoStorage

[storage.py](file:///d:/TODO-List/src/storage.py)

**SQLite** 数据持久化管理器，默认数据库路径 `data/todos.db`。

#### 数据读写 API

| 方法 | 说明 |
|-----|------|
| `load()` | 读取全部任务列表（按创建时间倒序） |
| `add_todo(todo)` | 新增一条任务 |
| `update_todo(todo)` | 更新任务文本与更新时间 |
| `update_done(todo)` | 更新任务完成状态与更新时间 |
| `delete_todo(todo)` | 将正常任务逻辑删除并记录删除时间 |
| `restore_todo(todo)` | 恢复回收站中的任务 |
| `load_deleted()` | 按删除时间倒序读取回收站任务 |
| `count_deleted()` | 统计回收站任务数量 |
| `hard_delete_todos(todo_ids)` | 按 ID 批量彻底删除回收站记录 |
| `empty_trash()` | 清空回收站，返回删除条数 |
| `purge_expired_deleted(retention_days, now_ts)` | 物理删除超过保留期的记录，默认 30 天 |
| `compact_database()` | 执行 `VACUUM`，回收 SQLite 文件空闲页 |
| `export_database(target_path)` | 一致性导出完整数据库（含回收站） |
| `inspect_database_file(path)` | 只读校验源库并统计活动、回收站和重复 ID |
| `backup_database(reason)` | 在 `data/backups/` 创建当前库备份 |
| `import_database(path)` | 整库替换，导入前备份，失败自动回滚 |
| `merge_database(path, overwrite_duplicates)` | 按 ID 事务合并，可跳过或覆盖重复记录 |
| `clear_done(before_ts)` | 将当前可见的已完成任务移入回收站，返回条数 |
| `hard_clear_done(before_ts)` | 物理删除当前可见的已完成任务，不影响回收站 |
| `count_stats()` | 返回统计字典 `{'total', 'active', 'done'}` |
| `query(done, start_ts, end_ts)` | 按完成状态与日期区间查询（可组合使用） |
| `save(todos)` | 整表覆盖写入（兼容旧 JSON 接口） |

#### 导出 API

| 方法 | 说明 |
|-----|------|
| `export_to_csv(file_path)` | 原子导出 CSV 表格（UTF-8 + BOM），返回条数；失败抛出 `DataExportError` |
| `export_to_text(file_path)` | 原子导出人类可读纯文本清单，返回条数；失败抛出 `DataExportError` |

### src.gui.TodoMainWindow

[gui.py](file:///d:/TODO-List/src/gui.py)

应用主窗口，负责构建 UI、处理用户交互、调用存储层。通过顶层函数 `run_app()` 启动 Qt 事件循环。

---

## 数据库结构

### todos 表

| 列名 | 类型 | 说明 |
|-----|------|------|
| `id` | TEXT | 主键，UUID 字符串 |
| `text` | TEXT | 任务内容 |
| `done` | INTEGER | 0 表示未完成，1 表示已完成 |
| `deleted` | INTEGER | 0 表示正常，1 表示在回收站 |
| `created_at` | REAL | 创建时间戳（Unix 时间，秒级） |
| `updated_at` | REAL | 最后更新时间戳 |
| `deleted_at` | REAL | 逻辑删除时间戳；未删除或恢复后为 NULL |

### 索引（提升查询性能）

| 索引名 | 列 | 用途 |
|-------|---|-----|
| `idx_done` | `done` | 按完成状态过滤 |
| `idx_created_at` | `created_at` | 按创建时间排序/区间查询 |
| `idx_done_created` | `done, created_at` | 复合索引，支持按状态 + 时间查询 |
| `idx_deleted_deleted_at` | `deleted, deleted_at` | 回收站筛选与过期数据清理 |

如需直接查看数据库内容，可使用任意 SQLite 客户端（如 **DB Browser for SQLite**）打开 `data/todos.db`。

---

## 打包部署（Windows exe）

项目使用 **PyInstaller** 打包为桌面应用。

### 安装打包工具

```bash
pip install pyinstaller
```

### 打包命令（onefile 单文件模式）

在项目根目录的 PowerShell 中执行：

```powershell
python -m PyInstaller --noconfirm --clean --onefile --windowed `
    --name TodoList-onefile `
    --distpath dist\TodoList-onefile `
    --workpath build\onefile `
    --specpath build\onefile `
    main.py
```

产物位置：

```
dist\TodoList-onefile\TodoList-onefile.exe
```

该 exe 已包含 Python 运行时、PyQt5 和 SQLite，可单独复制分发，无需安装 Python。启动时会将运行环境解压到系统临时目录，因此首次启动通常比目录版慢；任务数据不写入临时目录，而是保存在 exe 旁的 `data\` 目录。

### 打包命令（onedir 目录模式，启动较快）

```powershell
python -m PyInstaller --noconfirm --clean --windowed `
    --name TodoList `
    --distpath dist\TodoList-onedir `
    --workpath build\onedir `
    --specpath build\onedir `
    main.py
```

产物位置：

```
dist\TodoList-onedir\TodoList\TodoList.exe
```

可将整个 `TodoList` 文件夹复制/压缩分发到其他 Windows 机器，无需安装 Python。

参数说明：

| 参数 | 作用 |
|-----|------|
| `--windowed` | 不显示黑色控制台窗口 |
| `--onefile` | 打包为单文件 exe（启动较慢） |
| `--onedir` | 默认模式，生成文件夹（启动快，稳定） |
| `--name` | 指定产物名称 |
| `--clean` | 构建前清理缓存 |
| `--noconfirm` | 无需交互确认 |

---

## 技术栈

| 类别 | 技术/版本 |
|-----|----------|
| **语言** | Python 3.7+（建议 3.10+） |
| **GUI 框架** | PyQt5 5.15+ |
| **数据持久化** | Python 内置 `sqlite3` 模块 + SQLite 3.x |
| **打包工具** | PyInstaller |
| **开发平台** | Windows 10/11 |

---

## 开发与测试

### 1. 自动化测试

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
python -m unittest discover -s tests -v
```

测试使用独立临时数据库，覆盖数据库初始化/旧库迁移、删除与恢复、过期清理、批量彻底删除、清空回收站、清除已完成隔离及主要 GUI 交互，不访问真实任务数据。

### 2. 代码语法检查

```bash
python -m compileall -q main.py src tests
```

### 3. 运行应用

```bash
python main.py
```

### 4. 手动功能验证建议

1. 添加 5 条任务
2. 标记 2 条为已完成
3. 切换「未完成 / 已完成 / 全部」过滤
4. 编辑某条任务文本
5. 删除一条任务，确认主列表不可见且回收站数量增加
6. 打开回收站恢复该任务，确认其重新出现在主列表
7. 再次删除并彻底删除，确认不可恢复且回收站数量减少
8. 分别导出为 CSV 与 TXT，用 Excel / 记事本打开验证内容
9. 点击「清除已完成」，确认已完成项进入回收站且未重复刷新历史删除时间
10. 关闭应用后重新打开，验证数据持久化和回收站数量

---

## 常见问题

**Q：双击 exe 没反应？**  
A：如果使用目录版，确保 `TodoList.exe` 与 `_internal` 目录在同一文件夹下，勿单独移动 exe；如果使用单文件版，确认只复制了 `TodoList-onefile.exe`，并将其放在有写入权限的目录。单文件版首次启动需要解压，等待几秒后再观察。

**Q：任务数据保存在哪里？**  
A：exe 所在目录的 `data\todos.db` 文件。单文件 exe 本身不包含任务数据，删除或替换 exe 不会删除旁边的数据库，但移动 exe 时若想保留任务，应同时移动其 `data` 目录。

**Q：导出 CSV 后 Excel 打开出现乱码？**  
A：不会，导出使用 UTF-8 + BOM 编码，Excel 2016+ 可正确识别。

**Q：导出清单时提示失败，原文件会被破坏吗？**<br>
A：不会直接覆盖。CSV/TXT 会先写入同目录临时文件，成功后再替换目标；数据库读取失败、异常任务数据或写入失败都会明确提示，不再误报为空清单导出成功。空清单仍会正常生成只含表头或“暂无任务”的文件。

**Q：导入时提示“数据校验失败”怎么办？**<br>
A：根据提示中的任务 ID、记录序号和字段名修复源数据库，或改用此前导出的正常备份。校验不会修改本机数据，也不会在预览阶段创建导入备份。

**Q：删除的任务会永久保留吗？**

A：不会。删除后可在回收站恢复；超过 30 天的记录会在应用启动时自动彻底清除，也可以在回收站手动彻底删除或清空。

**Q：为什么删除后数据库文件没有立刻变小？**

A：SQLite 会先复用删除记录释放的页。清空回收站时会自动执行 `VACUUM` 整理文件；大量过期数据自动清理后，也可备份数据库并手动执行 `VACUUM`。

**Q：如何备份数据？**  
A：直接复制 `data\todos.db` 到安全位置即可。也可使用「导出清单」功能定期导出副本。升级到回收站版本前，建议先备份该文件。

---

## 开发记录

详见 [CHANGELOG.md](file:///d:/TODO-List/docs/CHANGELOG.md)。

---

## License

MIT
