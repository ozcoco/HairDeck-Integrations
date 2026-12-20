# HairDeck 双插件实测记录（VERIFICATION）

验证日期：2026-12-20 晚 — 2026-12-21 00:06（Asia/Shanghai）。对象：本仓库的 Blender 扩展 `hairdeck_hair_cards` 1.0.0 与 DSH 插件 `@local/dsh-hairdeck` 1.0.0，以及它们调用的本地 HairDeck（Python 3.12.10、torch 2.8.0+cu128、受管 Blender 4.2.23 + VRM Add-on 4.10.2）。主机：Windows x64、RTX 4060 Laptop 8GB、RAM 32GB。

> 记录里的「墙钟 elapsed」来自任务 created/finished 的毫秒时间；`timings.total` 是 HairDeck 内部各阶段合计，不含模型进程启动/加载交接，两者不必相等。示例输入是已部署的 HairDeck `workspace/data/demo_examples/ex01.png`（本仓库不重分发该图）。文中的 `D:\AI\HairDeck` 是默认部署目录；证据 JSON 里记录的就是该次实测的绝对路径。

## 0. 结论

| 交付物 | 已做 | 结论 |
| --- | --- | --- |
| DSH 插件 | `plugin_manager install_bundle` → applied；真实会话调用 `hairdeck_status / hairdeck_generate / hairdeck_job(list) / hairdeck_vrm`；解析输出文件 | 通过 |
| Blender 扩展 | Blender 5.3.0 无头启用已安装模块；`hairdeck.check`；`hairdeck.generate` 真正跑 GPU 生成并自动导入；保存 .blend 重新打光渲染预览 | 通过 |
| 未覆盖面 | 取消 / 失败注入 / 多平台 / 其它 Blender 版本 / VRM `render:true` / Blender UI 鼠标点验 | 未作为已测项声明（见第 6 节） |

## 1. Blender 扩展：构建、安装、端到端

### 1.1 构建与安装

构建使用 Blender 5.3 自带扩展命令（只给 `--output-filepath`；同时给 `--output-dir` 会 `FATAL_ERROR: Both output directory & output filepath set`）：

```powershell
blender --background --command extension build --source-dir blender-addon --output-filepath dist/hairdeck_hair_cards-1.0.0.zip --verbose
blender --background --command extension install-file -r user_default -e dist/hairdeck_hair_cards-1.0.0.zip
```

- 构建退出 0；发布包 `dist/hairdeck_hair_cards-1.0.0.zip` 为 21808 字节，内含 `blender_manifest.toml`、`hairdeck_runtime.py`、`__init__.py`、`LICENSE`、`README.md`（初测时为 15069 字节的代码三件套；之后仅为公开发布补入文档/许可并更新 `site_url`，代码未改）。
- 安装命令退出 0，输出 `STATUS Installed "hairdeck_hair_cards"`；安装到 `%APPDATA%\Blender Foundation\Blender\5.3\extensions\user_default\hairdeck_hair_cards\`。安装时 Blender 对其它扩展的已锁定 DLL（如 mmgpy）打印 `Failed to remove ... PermissionError`，不是本扩展的文件，未影响本扩展安装。

### 1.2 无头端到端

```powershell
blender --background --python scripts/test_blender_addon.py
```

脚本做了什么：`bpy.ops.preferences.addon_enable(module='bl_ext.user_default.hairdeck_hair_cards')` → 设 `scene.hairdeck.image_path` 为示例图、seed 12345 → `bpy.ops.hairdeck.check()` → `bpy.ops.hairdeck.generate()` → 因 `--background` 下定时器不自行回调，脚本在主线程循环 `time.sleep(0.5)` + 调 `_hairdeck_tick()` 到终态 → 检查状态/集合/材质/顶点数 → 保存 .blend 并写结果 JSON。退出码 0。

实测结果（`test-output/blender_e2e_result.json`，日志 `test-output/blender_e2e.log`）：

| 项目 | 值 |
| --- | --- |
| Blender / 启用模块 | 5.3.0；`bl_ext.user_default.hairdeck_hair_cards`（in preferences enabled） |
| 真实 job | `hd-b-20261221-000353-b4552c`，`scene.hairdeck.state=SUCCEEDED` |
| 耗时 | 墙钟约 44.1 s；HairDeck 内部 total 10.716 s（prep 6.246 / dino+dit+decode 1.740 / colors 1.168 / chains 1.110 / glb 0.267） |
| 生成量 | seed 12345：114 发卡（cards）/ 23 骨链（chains） |
| 自动导入 | 集合 `HairDeck_seed12345`：2 个对象 `hair_cards`、`spring_chains`（均 MESH）；新材质 `hair`、`spring_chains`；消息「完成：已导入 2 个对象、2 个新材质到 1 个集合（HairDeck_seed12345）。」 |
| 几何 | 21122 顶点 / 48520 面；包围盒约 `[0.452, 0.217, 0.396]` |
| 选中 GLB | `<HAIRDECK_REPO>\plugin_data\blender_jobs\jobs\hd-b-20261221-000353-b4552c\ex01\hair_seed12345_nohead_chains.glb` |
| 场景文件 | `test-output/hairdeck_blender_e2e.blend`（1165312 字节） |

预览：`scripts/preview_blender_result.py` 从上述 .blend 加载，剔除默认 Cube/相机/灯光后搭 PreviewCam 与三盏 Area 灯，用 EEVEE 渲染 `test-output/hairdeck_blender_preview.png`（900×900，815264 字节，退出 0）。已看图：深灰背景上粉色、带渐变的发片束与米黄色 spring chain 细杆完整可见，材质/顶点色存在。

## 2. DSH 插件：安装与 live 宿主调用

### 2.1 安装

`plugin_manager`：

```json
{ "action": "install_bundle", "target": "D:\\AI\\HairDeck-Integrations\\dsh-hairdeck" }
```

返回：`stage: enable`、`target: @local/dsh-hairdeck`、`version: 1.0.0`、`enabled: true`、`application: applied`、`warnings: []`，`packageResult.exitCode: 0`；pnpm 把包 link 到当前 DSH profile。随后当前会话的工具清单里实际出现 `hairdeck_status`、`hairdeck_generate`、`hairdeck_job`、`hairdeck_vrm`。

### 2.2 真实会话里的调用

以下都是安装后通过 DSH 真实工具调用得到的；证据原始内容在 `test-output/dsh_host_live.json`（`capturedAt`、`note`、`generate`、`vrm`）与 `test-output/dsh_host_live_validation.json`。

**(a) `hairdeck_status {}`** 返回 `ok: true`、`ready: true`、`vrmReady: true`、`missing: []`、`checks` 全 true（repo script、python、imageModel、colorModel、chainModel、cardVae、birefnet、sam3、dinov3、blender）；路径解析为 `repoRoot D:\AI\HairDeck`、`pythonPath ...\.venv\Scripts\python.exe`、`workspaceRoot ...\workspace`、`outputRoot ...\plugin_data\dsh`；GPU `NVIDIA GeForce RTX 4060 Laptop GPU`，`totalMiB 8188`、当时 `freeMiB 5846`；`activeJobIds: []`。

**(b) `hairdeck_job { action: "list", limit: 5 }`** 返回 2 个此前由 mock 测试写入磁盘的成功任务（`count: 2`），证明列表读盘。

**(c) `hairdeck_generate` 真实任务**：

```json
{ "image": "D:\\AI\\HairDeck\\workspace\\data\\demo_examples\\ex01.png", "seed": 12346, "variations": 1, "steps": 50, "cfg": 2, "chains": true, "colors": true, "waitSeconds": 120 }
```

- 结果：`ok: true`，job `hd-20261221-000601-dfe8`，`state: succeeded`，exitCode 0，elapsedSeconds 39.6，timings `{ prep: 6.267, dino+dit+decode: 1.681, colors: 1.11, chains: 1.096, glb: 0.253, total: 10.621 }`；
- seed 12346：nCards 105，nChains 33；resultDir `D:\AI\HairDeck\plugin_data\dsh\jobs\hd-20261221-000601-dfe8\ex01`；
- outputs[0] 七个路径（glb、noheadGlb、chainsGlb、noheadChainsGlb、cardsJson、chainsJson、prepPng）均存在；selected GLB `hair_seed12346_nohead_chains.glb` 1044716 字节。

**(d) `hairdeck_vrm` 真实任务**：

```json
{ "jobId": "hd-20261221-000601-dfe8", "seed": 12346, "render": false, "waitSeconds": 120 }
```

- 结果：`ok: true`，新 job `hd-20261221-000643-8d25`，type `vrm`，`state: succeeded`，exitCode 0，elapsedSeconds 17.2，`parentJobId: hd-20261221-000601-dfe8`；
- outputs[0]：`vrm` = `...\ex01\avatar_seed12346.vrm`；`infoJson` `...\ex01\vrm_seed12346\vrm_info.json`；`checkJson` `...\vrm_seed12346\check.json`；`otherVrmFiles` 含 `...\vrm_seed12346\avatar_gen.vrm`。

### 2.3 产物格式校验（解析 glTF 二进制头与 JSON chunk）

| 文件 | 字节 | 校验 |
| --- | --- | --- |
| `hair_seed12346_nohead_chains.glb` | 1,044,716 | magic `glTF`，version 2，declaredLength 一致，JSON chunk；2 mesh、2 node、0 skin；materials `hair`,`spring_chains`；generator trimesh |
| `avatar_seed12346.vrm` | 13,804,616 | magic `glTF`，version 2，declaredLength 一致；generator `saturday06_blender_vrm_exporter_experimental_4.10.2`；3 mesh、178 node、3 skin；13 materials（含 `Hair_gen_MToon` 及模板身体/服装槽）；extensionsUsed `KHR_materials_unlit`,`VRM`；vrmExt true，vrmMeta.title `HairDeck avatar` |

### 2.4 开发期/辅助测试（不等同 live 证据）

- `scripts/test_dsh_mock.mjs`：mock ctx 收集工具注册并执行 `hairdeck_status`；exit 0，ready true、vrmReady true。
- `scripts/test_dsh_e2e.mjs`：mock ctx 直接执行工具 handler，向默认目录写入历史成功 job；exit 0，生成 job `hd-20261220-235953-aaf2`（seed 12345，nCards 114/nChains 23，total 12.756）与 VRM `hd-20261221-000042-36c6`（elapsed 18，`avatar_seed12345.vrm` 13,822,552 字节）。JSON 证据 `scripts/test_dsh_e2e_gen.json` / `scripts/test_dsh_e2e_vrm.json`。
- 这些 mock 测试用于开发期验证；第 2.2 节的 live 调用才是安装后通过宿主实际工具注册的验证。

## 3. 与部署环境相关的已验证事实

- 底层 HairDeck 独立环境官方自检（`check_environment.py --assets --render`）全部 PASS；独立 CLI 冒烟 `scripts/image_to_hair.py` 成功。
- 同一套 HairDeck 也已通过 ComfyUI 节点部署验收（六个 `HairDeck*` 节点注册、HTTP API 工作流生成 GLB/rigged GLB/VRM）。两个插件的验证期间未启动新的 ComfyUI 工作流；没有与 HairDeck 任务并行占用 GPU。
- 曾发现：用户级环境变量 `HAIRDECK_BLENDER` 会让独立 HairDeck CLI 的 Blender/VRM 检查绕过受管 profile，导致 `VRM Add-on is not enabled`。修复为删除该持久变量，仅由 ComfyUI 的启动脚本在进程内设置；此后独立自检、DSH/Blender 插件 VRM 均通过。**不要把 HAIRDECK_BLENDER 写回用户环境变量。**

## 4. 可重复的核对方式

```powershell
# 关键文件是否存在、是否有非零长度
Get-ChildItem . -Recurse -File | Where-Object { $_.FullName -notmatch '__pycache__' } | Select-Object FullName,Length
# 实测 JSON 可解析以及关键值
$r = Get-Content './test-output/blender_e2e_result.json' -Raw -Encoding UTF8 | ConvertFrom-Json
$r.ok; $r.jobId; $r.sceneState; $r.collection; $r.vertices; $r.faces
$v = Get-Content './test-output/dsh_host_live_validation.json' -Raw -Encoding UTF8 | ConvertFrom-Json
$v.generate.state; $v.generate.outputs[0].nCards; $v.vrm.state; $v.files.glb.bytes; $v.files.vrm.skinCount
```

在已加载插件的 DSH 会话里，可调用 `hairdeck_status {}` 重新体检；`hairdeck_job { action: "list" }` 应能看到第 2.2 节的两个 live job id。重跑 Blender 测试见 1.2 节命令（会产生新 job、覆盖 test-output 里的结果 JSON/.blend；如需保留旧证据先备份）。

## 5. 文档与构建产物

| 发布包 | 字节 | SHA-256 |
| --- | --- | --- |
| `dist/hairdeck_hair_cards-1.0.0.zip` | 21808 | `ab0fcc1be13c561307e5ff49dff67f7faeff58ff862df0aa8e8757b45ca46ff9` |
| `dist/dsh-hairdeck-1.0.0.zip` | 22399 | `6edadccf74e563ecdba8f9d79360299348aa523620eac86dcab937352e3afcca` |

`dsh-hairdeck-1.0.0.zip` 顶层目录为 `dsh-hairdeck/`，包含 `package.json`、`index.js`、`lib/core.mjs`、`cordis.patch.yml`、`icon.svg`、`locale/*.json`、`README.md`、`LICENSE`；解压后把 `plugin_manager action=install_bundle` 的 `target` 指向解压出的 `dsh-hairdeck` 目录。构建后的源码压缩包已用 `zipfile.testzip()` 校验。

文档：根 `README.md`、`dsh-hairdeck/README.md`、`blender-addon/README.md`、`docs/DESIGN.md`、本文。证据：`test-output/`（blender_e2e.log / blender_e2e_result.json / dsh_host_live.json / dsh_host_live_validation.json / hairdeck_blender_e2e.blend / hairdeck_blender_preview.png）与 `scripts/test_dsh_e2e_gen.json` / `test_dsh_e2e_vrm.json`。

## 6. 未做/限制（避免误读为已验收）

- 没有做 DSH `hairdeck_job action=cancel` 的真实故障注入；取消实现存在（设 cancelRequested、Windows `taskkill /T /F`），但本次只验证成功路径。
- 没有强制模拟 Python 崩溃/缺权重/VRM 失败路径并核对错误文案；只做了正常路径和静态阅读、合成 mock 工具测试。
- 没有在 Blender 图形界面用鼠标逐一点击按钮；使用了真实 Blender 5.3.0 提供的 bpy 环境执行安装的插件代码与操作符，并保存、重开渲染其 .blend。Blender 4.2（manifest 最低声明）未实测；其它 Blender 版本需确认 bpy API 兼容。
- 没有验证 `hairdeck_vrm` 的 `render:true`（仅用了 render:false 的导出）；没有验证 `variations>1`、`fast:true`、非 ex01 图片或透明 alpha 的插件侧路径。
- 没有在非 Windows 系统上验证 DSH 插件（默认 `.venv\Scripts\python.exe`、`taskkill` 是 Windows 实现）；Blender 扩展 runtime 有跨平台路径分支，但也只在 Windows/Blender 5.3 测过。
- 两个插件都没有独立网络访问逻辑；底层 HairDeck 已部署且权重齐全，插件不会自动下载权重。
