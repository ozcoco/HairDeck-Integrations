# HairDeck Integrations

把本地部署的 [HairDeck](https://github.com/hyz317/HairDeck)（人物图 → 风格化发丝卡片 3D 模型）接入 **DeepSeek Harness (DSH)** 与 **Blender** 的两个社区开源扩展。

> 这是非官方社区项目，与 HairDeck 上游作者无隶属关系。本仓库**不包含** HairDeck 源码、模型权重或示例人物图；使用前请先在其官方仓库完成部署。

![Blender 扩展生成并自动导入的发丝卡片与骨链](test-output/hairdeck_blender_preview.png)

*预览：Blender 扩展真实生成并自动导入的发片（粉色顶点色）与 spring chain 骨链（米黄色细杆）。*

## 包含的插件

| 组件 | 标识 / 版本 | 能力 | 详细文档 |
| --- | --- | --- | --- |
| DSH 宿主插件 | `@local/dsh-hairdeck` 1.0.0 | 4 个模型工具：环境体检、异步生成 GLB、任务查询/等待/取消/列表、从骨链结果导出 VRM 0.x 角色 | [dsh-hairdeck/README.md](dsh-hairdeck/README.md) |
| Blender 扩展（Add-on） | `hairdeck_hair_cards` 1.0.0 / **HairDeck Hair Cards** | 3D 视图侧栏填图或取当前图像 → 后台调用 HairDeck → 自动把选中的 GLB 发片导入为场景集合；含环境体检、取消、按选项重导 | [blender-addon/README.md](blender-addon/README.md) |

两者只是**调用已经独立部署好的 HairDeck**（其仓库、独立 `.venv` 与 `workspace` 权重）：不复制模型、不修改上游源码、不依赖 ComfyUI 进程，也不需要额外安装 pip/npm 运行时依赖。

## 已验证环境

- Windows 11 x64，NVIDIA RTX 4060 Laptop 8GB，32 GB 内存。
- HairDeck 独立环境：Python 3.12.10、torch 2.8.0+cu128；`workspace` 内有官方权重、受管 Blender 4.2.23 LTS 与 VRM Add-on 4.10.2。
- DSH 宿主实测：`plugin_manager` 安装后，通过真实会话工具调用完成一次生成（105 发卡 / 33 骨链）与一次 VRM 导出（13.8 MB，3 个 skin）。
- Blender 5.3.0 无头实测：启用已安装扩展、真实 GPU 生成、自动导入 2 个网格 / 2 个材质，21122 顶点 / 48520 面，并重新渲染预览。
- 完整证据、文件名、耗时与未覆盖范围见 [docs/VERIFICATION.md](docs/VERIFICATION.md)。

## 获取

```powershell
git clone https://github.com/ozcoco/HairDeck-Integrations.git D:\AI\HairDeck-Integrations
```

也可以只下载 [Releases](https://github.com/ozcoco/HairDeck-Integrations/releases/latest) 的构建产物：`hairdeck_hair_cards-1.0.0.zip`（Blender 安装包）与 `dsh-hairdeck-1.0.0.zip`（DSH bundle 目录包）。仓库里的 [dist/hairdeck_hair_cards-1.0.0.zip](dist/hairdeck_hair_cards-1.0.0.zip) 也可直接安装。

默认配置假设 HairDeck 部署在 `D:\AI\HairDeck`。放在别处时，下文的环境变量 / 配置项和 Blender 偏好设置都可以改路径。

## 快速开始：DSH 插件

1. 按 [HairDeck 官方文档](https://github.com/hyz317/HairDeck) 部署独立环境（`scripts\setup\windows.ps1 -Workspace` 或手工创建 `.venv` 并下载权重），确认该仓库的 `scripts\check_environment.py --assets --render` 能通过。
2. 克隆本仓库（见上）。
3. 在 DSH 会话中请它安装本地 bundle，把路径换成你的克隆目录：

```json
{ "action": "install_bundle", "target": "D:\\AI\\HairDeck-Integrations\\dsh-hairdeck" }
```

   外层工具名是 `plugin_manager`。安装成功后会话工具表会出现 `hairdeck_status`、`hairdeck_generate`、`hairdeck_job`、`hairdeck_vrm`。
4. 先调用 `hairdeck_status {}`：`ready`、`vrmReady` 为 `true`、`missing` 为空即可用。然后调用 `hairdeck_generate { "image": "D:\\AI\\HairDeck\\workspace\\data\\demo_examples\\ex01.png", "seed": 12346, "waitSeconds": 120 }` 生成；更多见插件 README。

路径覆盖（在启动 DSH 前设置环境变量）：`HAIRDECK_REPO`、`HAIRDECK_WORKSPACE_ROOT`、`HAIRDECK_DSH_OUTPUT`；插件 config 还接受 `repoRoot`、`pythonPath`、`workspaceRoot`、`outputRoot`、`maxConcurrent`。

## 快速开始：Blender 扩展

1. 打开 Blender → 偏好设置 → 扩展/插件 → **Install from Disk…** → 选择 Release 或仓库 `dist\` 里的 `hairdeck_hair_cards-1.0.0.zip` → 启用 **HairDeck Hair Cards**。要求 Blender ≥ 4.2（在 5.3.0 实测；4.2 的 UI 未实际点验）。
2. 在偏好设置的 **HairDeck Hair Cards** 偏好里设置 **HairDeck 仓库路径**（默认 `D:\AI\HairDeck`，也可用环境变量 `HAIRDECK_REPO`）；Python 可执行文件、任务输出目录可按需覆盖。
3. 3D 视图按 `N` → **HairDeck** 页签 → 填人物图绝对路径，或在图像编辑器打开图后点 **Use Active Image / Render** → 按需调整 Seed、变体数、步数、CFG、骨链、上色等 → **Generate Hair**。
4. 完成后会自动把 GLB 导入到新集合 `HairDeck_seed<seed>`（如 `HairDeck_seed12345`），里面有 `hair_cards` 和 `spring_chains`；日志、任务目录与更多选项见 [blender-addon/README.md](blender-addon/README.md)。

从源码重新打包（把 `blender` 换成你的 Blender 可执行文件）：

```powershell
blender --background --command extension build --source-dir <克隆目录>\blender-addon --output-filepath <克隆目录>\dist\hairdeck_hair_cards-1.0.0.zip --verbose
```

## 显存与使用边界

- 在 8GB 显存（RTX 4060 Laptop）上通过 HairDeck 的 offload 完成真实生成与 VRM；同一时刻只跑一个 HairDeck 任务，**不要**与 ComfyUI 的 HairDeck 节点或另一个插件任务并行。DSH 插件的 `maxConcurrent=1` 只约束它自己。
- 如果报显存不足，可先 `ollama ps` 看是否有 Ollama 模型占用；必要时 `ollama stop <模型>`（按需重载，不丢数据），不需要杀 Ollama 进程或关掉无关程序，之后重试或查看 `hairdeck_status` 的 `gpu.freeMiB`。
- DSH 插件只提供 host 工具，没有图形面板；一次一个活跃任务，忙时返回错误而不排队；取消用 Windows `taskkill /T /F` 杀子进程树。VRM 导出需要生成时 `chains=true`，且目标 seed 存在于结果中；VRM 身体是 HairDeck 内置 VRoid 模板，不是从输入图重建的全身。
- Blender 扩展只做「生成 GLB + 导入场景」，不包含 VRM 导出按钮；`spring_chains` 是发束骨链的可视化/变形辅助，不等于已经绑定到完整角色骨架的蒙皮。
- 两个插件目前只在 Windows 上实测。插件本身不下载权重、不上传数据、不访问网络；真实推理全部由已部署的 HairDeck 完成。

## 仓库结构

```text
HairDeck-Integrations/
├─ README.md                        本文件
├─ LICENSE                          MIT（覆盖本仓库两个插件）
├─ THIRD_PARTY_NOTICES.md           上游依赖与商标归属说明
├─ docs/
│  ├─ DESIGN.md                     设计、边界、数据流
│  └─ VERIFICATION.md               实测记录、格式校验、未覆盖面
├─ dsh-hairdeck/                    DSH 插件源码、README、LICENSE、package.json
├─ blender-addon/                   Blender 扩展源码、README、LICENSE、blender_manifest.toml
├─ dist/hairdeck_hair_cards-1.0.0.zip   预构建的 Blender 扩展安装包
├─ scripts/                         验证脚本（Blender 无头 E2E、DSH mock/E2E）
└─ test-output/                     实测结果 JSON、日志、.blend 场景与预览 PNG
```

## 许可证与致谢

- 本仓库中两个插件的**自有代码**采用 [MIT](LICENSE) 许可证；子目录里也各有一份相同的 `LICENSE`。
- 上游 [hyz317/HairDeck](https://github.com/hyz317/HairDeck) 采用 Apache License 2.0，需要单独安装和获取；本仓库不打包也不重新分发它。详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
- 感谢 HairDeck 作者提供开源的发丝卡片生成管线，以及 DSH、Blender 社区提供的宿主扩展接口。

欢迎 issue / PR 反馈兼容问题或改进（非官方社区维护）。
