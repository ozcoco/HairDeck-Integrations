# HairDeck Hair Cards — Blender 扩展

Blender 4.2+ 扩展（Add-on）：在 Blender 3D 视图侧栏中把一张人物图交给本地 HairDeck 生成风格化发丝卡片（hair cards）3D 模型，完成后自动导入当前场景；包含环境体检、后台任务状态、取消、结果重导与「使用当前图像」按钮。

- 扩展 id：`hairdeck_hair_cards`；用户可见名 `HairDeck Hair Cards`；版本 `1.0.0`；license `SPDX:MIT`。
- `blender_manifest.toml` 声明 `schema_version: 1.0.0`、`type: add-on`、`blender_version_min: 4.2.0`，tags `Mesh` / `Import-Export` / `Material`。
- **已实测**：Blender 5.3.0，模块 `bl_ext.user_default.hairdeck_hair_cards`，在无头 Blender 里真实生成并自动导入成功（见 [../docs/VERIFICATION.md](../docs/VERIFICATION.md)）。

## 1. 文件

| 文件 | 作用 |
| --- | --- |
| `blender_manifest.toml` | Blender 扩展清单 |
| `__init__.py` | `bpy` 侧：偏好设置、场景属性 `Scene.hairdeck`、操作符、3D 视图侧栏面板、定时器轮询、GLB 导入 |
| `hairdeck_runtime.py` | 纯 Python（不 import bpy）：路径归一化、环境体检、子进程参数、后台 JobManager、结果解析与 GLB 选择策略 |
| `../dist/hairdeck_hair_cards-1.0.0.zip` | 已构建的安装包 |
| `LICENSE` | MIT（本扩展自有代码） |

无第三方 Python 依赖；只依赖 Blender 自带 `bpy`、Python 标准库和已部署的 HairDeck 独立脚本。

## 2. 前置条件与安装

- 已部署 [HairDeck](https://github.com/hyz317/HairDeck) 仓库（默认 `D:\AI\HairDeck`），含独立 `.venv\Scripts\python.exe` 和 `workspace` 权重。扩展的 **Check Environment** 会检查这些项；不依赖 ComfyUI。
- 扩展生成 GLB **不需要**外部调用 Blender 来导出：扩展已在 Blender 内运行，导入用内置 `bpy.ops.import_scene.gltf`。
- 图形界面安装：Blender → 偏好设置 → 扩展/插件 → **Install from Disk…** → 选 Release 或 `dist\hairdeck_hair_cards-1.0.0.zip` → 启用 **HairDeck Hair Cards**。
- 命令行安装（把 `blender` 换成你的可执行文件路径；PowerShell 示例）：

  ```powershell
  & 'D:\AI\Blender\5.3\blender.exe' --background --command extension install-file -r user_default -e 'D:\AI\HairDeck-Integrations\dist\hairdeck_hair_cards-1.0.0.zip'
  ```

  实际安装目录取决于 Blender 版本与用户配置（Windows 默认在 `%APPDATA%\Blender Foundation\Blender\<版本>\extensions\user_default\hairdeck_hair_cards\`）。
- 重新构建（从主仓库根运行；只用 `--output-filepath`，不要同时给 `--output-dir`）：

  ```powershell
  blender --background --command extension build --source-dir blender-addon --output-filepath dist/hairdeck_hair_cards-1.0.0.zip --verbose
  ```

- 其它 Blender 版本需 ≥ 4.2.0。在偏好设置 → Add-ons/Extensions 里找到 **HairDeck Hair Cards**；面板位于 3D 视图侧栏的 **HairDeck** 页签。

## 3. 使用：3D 视图侧栏 → HairDeck

1. 打开 Blender，在 3D 视图按 `N` 展开侧栏，点 **HairDeck** 页签。
2. 输入人物图：在顶部输入框填本地图片绝对路径（例如 `D:\AI\HairDeck\workspace\data\demo_examples\ex01.png`）；或在图像编辑器里打开图片后点 **Use Active Image / Render**。后者依次找：当前图像编辑器的图像（`edit_image` / `IMAGE_EDITOR` 区域的图）、活动物体的 Image Texture 节点图像，最后是 **Render Result**；不是磁盘文件的图像会先保存成 PNG 到 `<outputRoot>\inputs\<stem>_<unix>.png`。
3. **生成参数**（存在当前 Scene 的 `scene.hairdeck` 上）：

   | 标签 | 属性名 | 范围/默认 | 说明 |
   | --- | --- | --- | --- |
   | Seed | `seed` | 0..2147483647，默认 0 | 基础种子；变体依次用 seed、seed+1… |
   | 变体数 | `variations` | 1..4，默认 1 | 每次 Job 生成多个 seed 的结果，全部按导入选项导入（各自集合） |
   | 采样步数 | `steps` | 1..200，默认 50 | 传给 HairDeck CLI `--steps` |
   | CFG | `cfg` | 1.0..10.0，默认 2.0 | 传给 `--cfg` |
   | 生成发束骨链 | `chains` | 默认 true | 生成带 spring chain 的 GLB 与 chains JSON；关闭时加 `--no-chains` |
   | 给发卡上色 | `colors` | 默认 true | 关闭时加 `--no-colors` |
   | 快速采样（试验） | `fast_sampler` | 默认 false | 子进程设 `HAIRDECK_FAST=1`，低质量快速试跑 |

4. **导入选项**：

   | 标签 | 属性名 | 默认 | 效果 |
   | --- | --- | --- | --- |
   | 包含头部代理 | `include_head_proxy` | false | false 选 `*_nohead.glb`（推荐）；true 选带头部代理的 `hair_*.glb` |
   | 导入带骨链的 GLB | `include_chains` | true | true 优先选带骨链的 `*_chains` 版本（能看到发束细杆）；false 选不带骨链的干净发片 |
   | 完成后自动导入 | `auto_import` | true | 任务成功后自动 `import_scene.gltf`；关掉也可稍后点 Import Last Result |

5. 点 **Generate Hair**。若环境体检未通过、图片路径无效或已有活跃任务，操作符会以状态消息/报告拒绝并返回 CANCELLED，不启动子进程；体检失败时面板保留 `check_report`。启动后后台线程跑 HairDeck 独立 Python（`scripts/image_to_hair.py`），Blender 主线程不阻塞，`bpy.app.timers` 约每 0.2–0.5 秒读快照更新场景属性。
6. 面板「生成任务」区显示 `状态：RUNNING / SUCCEEDED / FAILED / IMPORT_FAILED / CANCELLED`、消息、Job id、结果目录、日志路径、已选 GLB 数。**Cancel** 仅在 RUNNING 可用；底层用 `taskkill /PID <pid> /T /F`（Windows）或 terminate（其他平台）终止子进程树。**Import Last Result** 按当前导入选项把上次成功 Job 的 GLB 再导一次（不改已有对象）。
7. **Check Environment**：不加载模型、不占 GPU；输出 PASS/MISS/OPT 形式的体检报告，面板只显示 `RESULT:`、`Python:`、`[MISS]`、`[FAIL]` 等关键行。缺必需项时 Generate 会拒绝；结果会记录到 `scene.hairdeck.check_report`。

### 选中哪一个 GLB

每个 seed 的输出有 `glb`、`noheadGlb`、`chainsGlb`、`noheadChainsGlb`。`choose_glb()` 按当前选项优先选：`include_chains=true` 时先 `noheadChainsGlb`（不包含头部代理）或 `chainsGlb`（包含头部代理），再回退到不带骨链的对应版本，最后依次回退任何存在的 `chainsGlb`/`noheadChainsGlb`/`glb`/`noheadGlb`。如果生成时关闭了 chains，会安全回退到存在的无骨链版本。

### 导入后的场景结构

- 对每份选中的 GLB 调用 `bpy.ops.import_scene.gltf(filepath=...)`，只把本次**新增**的对象重新链到以文件名 `hair_seed<seed>` 中 seed 命名的集合，如 `HairDeck_seed12345`；同 seed 集合已存在就复用。
- 默认导入选项（无头部代理、带骨链）的典型结果：集合内 2 个网格对象 `hair_cards`（发卡片）与 `spring_chains`（弹簧骨链可视化），材质 `hair` 与 `spring_chains`。带顶点色的发色来自 GLB。
- 导入成功场景状态 `SUCCEEDED`，消息如「完成：已导入 2 个对象、2 个新材质到 1 个集合（HairDeck_seed12345）。」；即使生成成功但 GLB 导入报错，状态会是 `IMPORT_FAILED` 并带错误消息，结果文件仍在磁盘。
- 扩展不删除原场景对象（默认 Cube/灯光/相机保持）；验证预览脚本另存场景后临时移除了它们用于渲染。

## 4. 偏好设置（路径覆盖）

Blender 偏好设置 → Add-ons/Extensions → **HairDeck Hair Cards** 展开偏好设置：

| 标签 | 属性 | 留空时默认 |
| --- | --- | --- |
| HairDeck 仓库路径 | `repo_root` | `HAIRDECK_REPO` 环境变量，否则 `D:\AI\HairDeck` |
| Python 可执行文件 | `python_exe` | `<仓库>\.venv\Scripts\python.exe` |
| 受管 Blender（仅 VRM，可选） | `blender_exe` | 仅用于体检里的可选提示/发现 `workspace\third_party\blender`；不影响 GLB 生成与导入 |
| 任务输出目录 | `output_root` | `<仓库>\plugin_data\blender_jobs` |

改动后点 HairDeck 面板里的 **Check Environment**。这些值在每次开始任务时读取，运行中的任务不受之后修改影响。子进程环境会设 `HAIRDECK_ROOT=<workspace>`、`PYTHONUTF8` / `PYTHONIOENCODING` / `PYTHONUNBUFFERED`，并移除继承的 `HAIRDECK_BLENDER`、`PYTHONPATH`、`HAIRDECK_FAST`；只有 `fast_sampler` 才设 `HAIRDECK_FAST=1`。

## 5. 任务输出布局

```text
<outputRoot>/jobs/<jobId>/          例如 <repo>\plugin_data\blender_jobs\jobs\hd-b-20261221-000353-b4552c
├─ job.json                         任务快照（状态、pid、参数、输出列表、日志尾巴）
├─ hairdeck.log                     HairDeck CLI stdout/stderr
└─ ex01/                            以输入图片文件名去扩展名命名（官方 CLI 的输出目录）
   ├─ hair_seed12345.glb / *_nohead.glb / *_chains.glb / *_nohead_chains.glb
   ├─ cards_seed12345.json / chains_seed12345.json / info.json / prep.png …
<outputRoot>/inputs/                 Use Active Image 保存的非磁盘图 PNG
```

Job id 形如 `hd-b-YYYYMMDD-HHMMSS-<6位>`；`job.json` 原子写入，job 结束后 `logTail` 保留末尾日志。成功判定：CLI 退出码为 0、读取 `info.json` 与父目录 summary，确认对应 seed 的结果成功且所选 GLB 存在；否则 `failed` 并附日志尾巴。

## 6. 实测与验证

已用真实 GPU 完成的 Blender 无头端到端（脚本 `../scripts/test_blender_addon.py`）：

```powershell
blender --background --python scripts/test_blender_addon.py
```

- 启用扩展 `bpy.ops.preferences.addon_enable(module='bl_ext.user_default.hairdeck_hair_cards')` → `FINISHED`；
- `hairdeck.check` 报告 READY（Python 3.12.10）；
- 输入示例图 `ex01.png`，`hairdeck.generate` 启动 Job `hd-b-20261221-000353-b4552c`，seed 12345，墙钟约 44.1 秒 / HairDeck 内部 total 10.716 秒；114 发卡、23 骨链；
- 自动导入集合 `HairDeck_seed12345`：`hair_cards`、`spring_chains` 两个 MESH，材质 `hair`、`spring_chains`，21122 顶点 / 48520 面，包围盒尺寸约 0.452 × 0.217 × 0.396（Blender 单位）；
- 结果 JSON 在 `../test-output/blender_e2e_result.json`，完整日志 `../test-output/blender_e2e.log`，测试场景 `../test-output/hairdeck_blender_e2e.blend`，预览图 `../test-output/hairdeck_blender_preview.png`（用 `preview_blender_result.py` 重新打光渲染）。

测试脚本的可选环境变量：`HAIRDECK_TEST_MODULE`（默认 `bl_ext.user_default.hairdeck_hair_cards`）、`HAIRDECK_TEST_IMAGE`（默认 `<HAIRDECK_REPO 或 D:\AI\HairDeck>\workspace\data\demo_examples\ex01.png`）、`HAIRDECK_TEST_OUTPUT`（默认 `<仓库>\test-output`）。运行会写入新的 job 并覆盖 `test-output` 的结果文件；需保留旧证据时先备份。

## 7. 限制与排错

- **只做 GLB 生成与导入**：本 Blender 扩展不含 VRM 导出/绑定操作符；需要 VRM 角色请用 DSH 插件的 `hairdeck_vrm` 或 HairDeck 官方脚本。生成的 `*_chains` GLB 中的 `spring_chains` 是可视化发束骨链，不等于已绑定到头部/骨架的角色蒙皮。
- 当前一次只允许一个活跃生成任务；已有任务时 Generate 被拒绝。不要同时在 ComfyUI 或 DSH 里跑另一个 HairDeck 任务（同 8GB 显存，见根 README）。
- `RUNNING` 时关闭 Blender 会中断 UI 轮询；后台 Python 子进程可能继续，重新打开后可用 Job id 查看日志/产物（不会自动恢复面板状态）。取消用 Cancel，等状态变 `CANCELLED` 后确认磁盘上的子进程退出。
- 若按钮无反应或报 bpy 注册错误：确认扩展启用且没有同名旧版本同时安装；查看 Blender 的 Python 控制台（Window → Toggle System Console / 启动终端）中的 bpy 报错。
- 面板中文/英文混排：按钮文本沿用 Add-on 的英文 `bl_label`，字段名大部分是中文。预览/切换图像后记得点 **Use Active Image / Render** 重新取图。
- 测试脚本默认用 PATH 里的 `blender`；若不在 PATH，请用可执行文件全路径运行，例如 `& 'D:\AI\Blender\5.3\blender.exe' --background --python scripts/test_blender_addon.py`。
