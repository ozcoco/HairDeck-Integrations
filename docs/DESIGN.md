# HairDeck 双插件设计（Blender 扩展 + DSH 插件）

> 状态（v1.0.0）：已实现，并在 Windows + RTX 4060 Laptop 8GB 上完成真实 HairDeck 的端到端验证。实测证据和未覆盖面见 [VERIFICATION.md](VERIFICATION.md)，安装/使用说明见 [根 README](../README.md)。

## 1. 范围与原则

- **直接调用已部署的 HairDeck 独立环境**：`<repoRoot>\.venv\Scripts\python.exe`、官方 `scripts\image_to_hair.py`、`hairdeck.vrm.export`。插件不复制模型、不依赖 ComfyUI、不修改 HairDeck 上游源码。
- **两个宿主各自独立可用**：Blender 扩展通过子进程调用 CLI 并把 GLB 导入场景；DSH 插件通过工具向 Agent 暴露生成、任务管理、VRM 导出能力。
- **显存友好**：HairDeck 可在 8GB 显存级 GPU 上运行，但峰值接近容量。两个插件都串行执行：Blender 侧同一时刻一个任务；DSH 侧默认 `maxConcurrent = 1`，有活跃任务时明确返回错误，不排队、不覆盖。
- **不把凭据或模型写进插件包**；运行时数据写到 HairDeck 仓库的 `plugin_data/` 下，插件升级不丢任务记录。
- **许可证边界**：本仓库自有代码 MIT；上游 HairDeck 是另一份受 Apache-2.0 许可的安装，不打包进本仓库。

## 2. DSH 插件（`dsh-hairdeck`）

- 包名 `@local/dsh-hairdeck`，Host-only（`inject: ['tools']`），不注册 client UI。入口 `index.js`，核心逻辑 `lib/core.mjs`。
- `ctx.effect(() => ctx.tools.register(tool), label)` 注册；工具定义使用宿主原生 `ToolDefinition` 结构（标准 JSON Schema 参数、`output.schema + render`），不裸 import `@deepseek-ai/dsh-tools`。
- 工具：
  - `hairdeck_status`：只读体检。Python、权重、受管 Blender 是否存在，GPU 显存，活跃任务 id。
  - `hairdeck_generate`：校验参数 → 创建 `<outputRoot>/jobs/<jobId>/` → `job.json` 原子写 → Node `spawn` 独立 venv 的 CLI `image_to_hair.py`。立即返回 `jobId`；支持可选 `waitSeconds`。
  - `hairdeck_job`：`status | wait | cancel | list`。`wait` 轮询 `job.json` 到终态或超时；`cancel` 对子进程执行 `taskkill /PID <pid> /T /F`；`list` 列出最近任务。
  - `hairdeck_vrm`：基于一个成功的生成任务和指定 seed，启动 `python -m hairdeck.vrm.export <resultDir> <seed> vrm --no-render`（`render=true` 时不加 `--no-render`），返回新的 VRM 任务 `jobId`（带 `parentJobId`）。
- 默认配置：`repoRoot = D:\AI\HairDeck`、`pythonPath = <repoRoot>\.venv\Scripts\python.exe`、`workspaceRoot = <repoRoot>\workspace`、`outputRoot = <repoRoot>\plugin_data\dsh`、`maxConcurrent = 1`。可通过插件 config 或环境变量覆盖（见包 README）。
- 子进程环境：`PYTHONUTF8=1`、`PYTHONIOENCODING=utf-8`、`PYTHONUNBUFFERED=1`、`HAIRDECK_ROOT=<workspace>`；**删除 `HAIRDECK_BLENDER`**，让独立 CLI 走受管 Blender + 已装 VRM Add-on 的 profile。`fast=true` 时添加 `HAIRDECK_FAST=1`。cwd 固定 `<repoRoot>`。
- 状态：`running | succeeded | failed | cancelled`。插件重载/DSH 重启后，若 `job.json` 仍为 running 但 PID 已不存在：根据磁盘产物（`info.json`、GLB、VRM）判定成功或失败，不重跑模型；PID 仍存活则继续视为 running，可 wait / cancel。
- 成功判据（生成）：`summary.json` 对应条目不报 `ok:false`，且 seeds 对应的 GLB 文件存在；从 `info.json` 的 `samples[]` 取 `n_cards`、`n_chains`，从顶层取 `timings`。每个变体返回所有存在的产物路径：`glb`（含头部代理）、`noheadGlb`、`chainsGlb`、`noheadChainsGlb`、`cardsJson`、`chainsJson`、`prepPng`。`outputs` 按 seed 排序。
- 成功判据（VRM）：在 `resultDir` 找到 `*_seed<N>.vrm`（优先根目录，找不到再递归）；`outputs[0] = { seed, vrm, infoJson?, checkJson?, renders? }`。VRM 需要父任务该 seed 的 `chains_seed<N>.json` 存在。
- 失败时返回 `error` 与 `logTail`（最多约 2000 字符）；完整日志在 `job.logPath`。返回值保持 JSON 安全、不含 `undefined`。
- 安装：在 DSH 中 `plugin_manager action=install_bundle target=<克隆目录>/dsh-hairdeck`（bundle patch 已随包声明）。

## 3. Blender 扩展（`hairdeck_hair_cards`）

- Blender 扩展（`blender --command extension build/install-file`），manifest：`schema_version="1.0.0"`、id `hairdeck_hair_cards`、type `add-on`、`blender_version_min="4.2.0"`、MIT。入口 `__init__.py`，GUI 在 3D 视图 N 面板 → HairDeck；偏好设置 AddonPreferences 可配仓库路径。
- 偏好：`repo_root` 默认 `D:\AI\HairDeck`（空时先看 env `HAIRDECK_REPO`），`python_exe` 空 = `<repo>\.venv\Scripts\python.exe`，`blender_exe` 空 = 在 `<repo>\workspace\third_party\blender` 查找受管 Blender（仅体检提示；不设 `HAIRDECK_BLENDER`），`output_root` 空 = `<repo>\plugin_data\blender_jobs`。
- 场景属性：`image_path`、`seed`、`variations (1–4)`、`steps (50)`、`cfg (2.0)`、`chains`、`colors`、`fast_sampler`、`include_head_proxy`（默认 false）、`include_chains`（默认 true）、`auto_import`（默认 true）与运行时 `job_id / state / message / log_path / result_dir / progress / result_files`。
- 操作：`hairdeck.use_active_image`（取当前活动图像/渲染结果做输入）、`hairdeck.check`（环境体检）、`hairdeck.generate`（后台线程启动 CLI，不阻塞 UI）、`hairdeck.cancel`（杀进程树并收尾）、`hairdeck.import_last`（重新导入上次结果）。
- 线程模型：worker `threading.Thread` 只做 `subprocess.Popen`（`CREATE_NO_WINDOW`、stdout/stderr 合并到日志文件、UTF-8）与写 `job.json`；**绝不从线程调用 bpy**。主线程 `bpy.app.timers.register(..., persistent=True)` 每 0.5s 轮询状态/更新 UI，终态时在主线程调用 `bpy.ops.import_scene.gltf(filepath=...)`。
- GLB 选择规则（与上游节点输出文件名一致）：`include_head_proxy=false` → `hair_seed<s>_nohead.glb`，true → `hair_seed<s>.glb`；`include_chains=true` 追加 `_chains`（例如 `hair_seed<s>_nohead_chains.glb`）。每个 seed 放入 `HairDeck_seed<s>` collection；只移动本次新增对象，不删除原场景内容。
- Blender 4.2 兼容：使用内置 `bpy.ops.import_scene.gltf` 与经典 `bpy.app.timers`；避免使用 5.x 独有 API。实际验证于 Blender 5.3.0；4.2 为声明的最低版本但未实际点验。

## 4. 验收与证据

- DSH：`node --check`、mock ctx 工具注册测试、真实宿主 `plugin_manager install_bundle` 成功启用；真实调用 `hairdeck_status` → `hairdeck_generate`（GLB）→ `hairdeck_vrm`（VRM 扩展存在），并校验二进制头、长度、mesh / skin / material 计数。
- Blender：扩展 build 校验通过；无头 Blender 5.3 启用已安装扩展 → 真实生成 → 自动导入 `HairDeck_seed12345`（2 objects / 2 materials）→ 保存 .blend → 重新打光渲染预览。
- 证据与未覆盖面：见 [VERIFICATION.md](VERIFICATION.md)。
