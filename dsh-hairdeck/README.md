# @local/dsh-hairdeck

把本地 HairDeck 接入 **DeepSeek Harness (DSH)** 的宿主插件：四个 `hairdeck_*` 工具分别负责环境体检、异步生成 GLB、任务管理和从骨链结果导出 VRM 0.x 角色。

普通 Node ESM 包，使用 DSH 宿主插件 API（`ctx.tools.register` / `ctx.effect`）；**无自带界面、无 npm 运行时依赖**，也不下载模型或启动 ComfyUI。

- 包名：`@local/dsh-hairdeck`，版本 `1.0.0`，`private: true`，`type: module`，主入口 `./index.js`。
- `package.json` 声明：`engines.dsh: ^0.3.0-rc.4`、`engines.node: >=20`；`dsh.bundle.patch: ./cordis.patch.yml`；`license: MIT`。
- 状态：1.0.0 已在真实 DSH 宿主里安装并调用过四个工具（含一次真实 GPU 生成与一次真实 VRM 导出）。实测细节见 [../docs/VERIFICATION.md](../docs/VERIFICATION.md)。

## 1. 文件结构

```text
dsh-hairdeck/
├─ package.json          包元数据、exports、files、DSH bundle patch 声明
├─ cordis.patch.yml      - insert: [{id: hairdeck, name: '@local/dsh-hairdeck'}]
├─ index.js              宿主插件入口：注册 4 个工具、生命周期清理
├─ lib/                  配置归一化、服务/任务管理、工具 schema
├─ locale/zh.json, en.json   插件列表里的名称与简介
├─ icon.svg              自绘 36×36 发片图标
├─ LICENSE               MIT
└─ README.md             本文
```

源码没有运行时生成或编译步骤；改动后重载/重开插件即可生效（bundle 安装是本地 link，不是拷贝）。

## 2. 前置条件

1. Windows x64 上已按 [HairDeck](https://github.com/hyz317/HairDeck) 官方文档部署：仓库（默认 `D:\AI\HairDeck`）、独立 `.venv\Scripts\python.exe`、`workspace` 中四个 ckpt（image/color/chain/pointcloud，另有 card_vae）+ BiRefNet + SAM3 + DINOv3，以及受管 Blender 4.2.23 与 VRM Add-on。该 `.venv` 是 HairDeck 的独立 Python 3.12 环境，**不是** ComfyUI 的 Python。
2. DSH 版本满足 `package.json` 的 `engines` 声明，Node ≥ 20。
3. NVIDIA GPU（显存建议 ≥ 8GB；验证机为 RTX 4060 Laptop 8GB）。

插件不安装 pip 包、不下载权重、不修改环境；它直接执行 HairDeck 的独立 Python 脚本。

## 3. 安装、更新、卸载

克隆主仓库后，在 DSH 中调用（外层工具名为 `plugin_manager`），target 指向克隆出的 `dsh-hairdeck` 目录：

```json
{ "action": "install_bundle", "target": "D:/AI/HairDeck-Integrations/dsh-hairdeck" }
```

也可以从 [Releases](https://github.com/ozcoco/HairDeck-Integrations/releases/latest) 下载 `dsh-hairdeck-1.0.0.zip`，解压后对解出的 `dsh-hairdeck` 目录执行同样的 `install_bundle`。

安装返回的关键值应为：`stage: enable`、`target: @local/dsh-hairdeck`、`enabled: true`、`application: applied`、`version: 1.0.0`。安装成功后当前会话工具清单会出现 `hairdeck_status`、`hairdeck_generate`、`hairdeck_job`、`hairdeck_vrm`。

- **更新**：改源码后重新加载/新开会话；如宿主缓存了 bundle 清单，可再次 `install_bundle` 同路径，或先 disable 再 enable。
- **临时停用**：`plugin_manager { action: "set_bundle", target: "@local/dsh-hairdeck", enabled: false }`。
- **卸载**：`plugin_manager { action: "remove_bundle", target: "@local/dsh-hairdeck" }`；历史任务产物不会被自动删除。

## 4. 配置

插件 config 对象由 `normalizeConfig`（`lib/core.mjs`）归一化，并回退到环境变量 / 默认值：

| config 字段 | 环境变量回退 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `repoRoot` | `HAIRDECK_REPO` | `D:/AI/HairDeck` | HairDeck 源码与独立 `.venv` 所在目录 |
| `pythonPath` | — | `<repoRoot>/.venv/Scripts/python.exe`（Windows） | 独立 HairDeck Python |
| `workspaceRoot` | `HAIRDECK_WORKSPACE_ROOT` | `<repoRoot>/workspace` | 模型权重与第三方目录；作为 `HAIRDECK_ROOT` 传给子进程 |
| `outputRoot` | `HAIRDECK_DSH_OUTPUT` | `<repoRoot>/plugin_data/dsh` | 任务目录、日志与生成产物 |
| `maxConcurrent` | — | `1`（夹在 1–4） | 活跃生成任务上限；8GB 显存建议保持 1 |

如果 HairDeck 不在默认位置，最省事的是**在启动 DSH 前**设置上面的环境变量（或在插件 config 中传同名字段）。`HAIRDECK_ROOT` 由插件在启动子进程时按 `workspaceRoot` 重设。

子进程环境由服务重写：`HAIRDECK_ROOT=<workspaceRoot>`、`PYTHONUTF8=1` 等；并**删除**继承的 `HAIRDECK_BLENDER`，确保 VRM 用 HairDeck 自己的受管 Blender 与已装 VRM Add-on 的 `workspace/blender_user` profile，而不被全局变量引到未装插件的 Blender。

## 5. 工具

所有工具返回 JSON。成功为 `{ ok: true, ... }`；参数、环境或任务错误为 `{ ok: false, error: "..." }`。

### 5.1 `hairdeck_status`

无参数。检查脚本、Python、权重文件、Blender、GPU 与任务列表；不加载模型、不占显存。返回要点：

- `ok`, `plugin`, `version`, `ready`, `vrmReady`
- `checks`: 逐项布尔值（script/python/imageModel/colorModel/chainModel/cardVae/birefnet/sam3/dinov3/blender 等）
- `missing`: 缺失项数组；VRM 专用缺失另报 `missingForVrm`
- `gpu`: `{ name, totalMiB, freeMiB }`（来自 `nvidia-smi`）
- `activeJobIds`: 当前活跃任务；`paths`: `repoRoot/pythonPath/workspaceRoot/outputRoot/jobsDir`；`notes` 提示

### 5.2 `hairdeck_generate`

启动一个后台 GPU 生成任务，立即返回（除非 `waitSeconds` 大于 0 且任务在预算内结束）。

| 参数 | 类型 / 范围 | 默认 | 含义 |
| --- | --- | --- | --- |
| `image`（必填） | string | — | 本地人物图片路径（png/jpg/webp 等；HairDeck 预处理支持透明背景） |
| `seed` | int 0..2147483647 | 0 | 基础种子；多变体用 seed、seed+1… |
| `variations` | int 1..4 | 1 | 生成变体数 |
| `steps` | int 1..200 | 50 | 采样步数 |
| `cfg` | number 1..10 | 2 | CFG 强度（HairDeck README 推荐 2.0） |
| `chains` | bool | true | 生成发束骨链（`*_chains.glb` / `chains_seed*.json`）；VRM 必需 |
| `colors` | bool | true | 为发卡生成顶点颜色 |
| `fast` | bool | false | 设 `HAIRDECK_FAST=1` 的快速/低质量采样，试验用 |
| `waitSeconds` | number 0..600 | 0 | 等待上限；0 = 立刻返回 jobId；到时未完成返回 `timedOut: true` 并保留 jobId |

返回 `{ ok: true, job, timedOut? }`。`job.state`：`running` → `succeeded` / `failed` / `cancelled`。成功 job 的 `outputs` 是数组（每个变体一项），每项形如：

```json
{ "seed": 12346, "nCards": 105, "nChains": 33,
  "glb": "...\\ex01\\hair_seed12346.glb",
  "noheadGlb": "...\\hair_seed12346_nohead.glb",
  "chainsGlb": "...\\hair_seed12346_chains.glb",
  "noheadChainsGlb": "...\\hair_seed12346_nohead_chains.glb",
  "cardsJson": "...\\cards_seed12346.json",
  "chainsJson": "...\\chains_seed12346.json",
  "prepPng": "...\\prep.png" }
```

`job` 主要字段：`jobId`、`type`、`state`、`createdAt/updatedAt/finishedAt`、`message`、`progress`、`image/imageStem`、`params`、`jobDir/resultDir/logPath`、`timings`（prep / dino+dit+decode / colors / chains / glb / total 秒）、`outputs`、`logTail`、`exitCode`、`error`。

### 5.3 `hairdeck_job`

| action | 必填 | 说明 |
| --- | --- | --- |
| `status` | `jobId` | 读某个任务最新状态（`ok:true, job`）；`includeLog:true` 时多带日志尾巴 |
| `wait` | `jobId` | 等任务到终态，`timeoutSeconds` 0..600（默认 60）；超时返回仍在 running 的 job 和 `timedOut:true` |
| `cancel` | `jobId` | 请求取消 running 任务；用 `taskkill /PID <pid> /T /F`（Windows）终止子进程树，状态最终变 `cancelled` |
| `list` | — | 列出最近任务（`limit` 1..50，默认 10），返回 `count` 与摘要列表；可用于找回 jobId |

当已有活跃任务时，再发起生成或 VRM 会返回错误而不是排队。DSH 重启后可从磁盘的 `job.json` 恢复任务清单。

### 5.4 `hairdeck_vrm`

从**已成功且带 chains** 的生成 job 结果导出 VRM 0.x 角色（HairDeck 内置 VRoid 模板身体 + 生成的发片/骨链组装）。

- `jobId`（必填）：父生成任务 id；
- `seed`（必填）：要导出的变体种子，必须存在于该 job 的输出；
- `render`（bool，默认 false）：是否同时渲图；
- `waitSeconds` 0..600（默认 0）：同 generate 的等待语义。

返回新的 VRM job（`jobId` 为新的 `hd-…`，`parentJobId` 指回父任务）。成功 `outputs[0]` 关键字段：`seed`、`vrm`（`avatar_seed<seed>.vrm` 的绝对路径）、`infoJson`（`vrm_seed<seed>/vrm_info.json`）、`checkJson`、`otherVrmFiles`（上游同时写出的 `avatar_gen.vrm` 等）。

## 6. 任务目录布局与状态

```text
<outputRoot>/jobs/<jobId>/
├─ job.json                 任务快照（原子写入）
├─ hairdeck.log             HairDeck CLI stdout/stderr
└─ <图片文件名去扩展>/      成功后的结果目录
   ├─ hair_seed12346.glb                带 / 不带 nohead、chains 等 4 个 GLB
   ├─ hair_seed12346_nohead.glb
   ├─ hair_seed12346_chains.glb
   ├─ hair_seed12346_nohead_chains.glb
   ├─ cards_seed12346.json / chains_seed12346.json / info.json / prep.png …
   ├─ avatar_seed12346.vrm              hairdeck_vrm 成功后
   └─ vrm_seed12346/                    vrm_info.json、check.json、avatar_gen.vrm、Blender 日志
```

（四个 GLB 是否存在取决于 `chains` / `colors` 等参数；`outputs[]` 是权威路径列表。）

- 进程退出码非 0、CLI 报状态失败、或成功退出但没有完整 GLB 时，任务标 `failed`，消息带最后一段 `logTail`，`error` 字段有原因。
- 取消后即使子进程已终止，也会先完成状态落盘再标为 `cancelled`。
- 成功以 HairDeck `info.json` 与 summary 为准，并校验所需 GLB 存在；不只看退出码。
- GPU 推理由独立 Python 子进程负责；Node 侧用 `job.json` 轮询跟踪，不阻塞事件循环。

## 7. 实测摘要

证据文件在 `../test-output/dsh_host_live.json`、`dsh_host_live_validation.json`，详细记录见 [../docs/VERIFICATION.md](../docs/VERIFICATION.md)：

- 通过真实 DSH 宿主工具调用（不是 mock）`hairdeck_status` → `ready` / `vrmReady` 均 true。
- `hairdeck_generate` seed 12346：任务 `hd-20261221-000601-dfe8`，墙钟约 39.6 s，HairDeck 内部 timings total 10.621 s，nCards 105 / nChains 33；GLB 1,044,716 字节，glTF 2.0，2 mesh（hair_cards + spring_chains）、2 material（hair, spring_chains），无 skin（对应 `noheadChains`）。
- `hairdeck_vrm`（父任务同 seed，`render:false`）：任务 `hd-20261221-000643-8d25`，墙钟约 17.2 s，VRM 13,804,616 字节，3 skin、13 material（含 `Hair_gen_MToon`），extensionsUsed 含 `KHR_materials_unlit` 和 `VRM`。

开发用验证脚本（需要已部署 HairDeck 和 Node ≥ 20，均在主仓库 `scripts/`）：

- `test_dsh_mock.mjs`：mock ctx 收集工具注册并执行 `hairdeck_status`；
- `test_dsh_e2e.mjs`：mock ctx 直接执行 handler，真实生成一次并导出 VRM，写 `test_dsh_e2e_*.json`；输入图片取环境变量 `HAIRDECK_TEST_IMAGE`，否则 `<HAIRDECK_REPO 或 D:/AI/HairDeck>/workspace/data/demo_examples/ex01.png`。

## 8. 已知限制 / 排错

- 只在 Windows + DSH 实测。`cancel` 使用 Windows `taskkill`；默认 python 路径是 `.venv\Scripts\python.exe`。其它平台需确认实现可用性后再用。
- 8GB 显存不要同时运行 ComfyUI 的 HairDeck 节点或另一个 HairDeck 任务（见根 README 的显存注意事项，含 `ollama ps` 的处理经验）。
- `hairdeck_generate` 返回 `state:running` 是正常异步结果，请保存 `job.jobId` 再 `hairdeck_job wait/status`；`timedOut:true` 不代表失败。
- VRM 导出需要 `chains:true` 且 seed 在结果中；`render:true` 会额外耗显存/时间。VRM 默认是 HairDeck 内置模板角色，不是从任意输入图重建的完整人体。
- 若 `hairdeck_status` 显示 `ready:false`，先看 `missing`：多数是 `.venv` / `workspace` 权重路径被移动，或 `repoRoot` 不对。调整后重查即可，不需要重载 ComfyUI。
- 若 VRM 报 Blender/VRM 错误：确认全局没有 `HAIRDECK_BLENDER` 指向未装 VRM Add-on 的 Blender；受管 Blender 与已安装 VRM 扩展应位于 `<workspace>\third_party\blender\` 与 `<workspace>\blender_user\extensions`。
- 工具是宿主级的，不提供对话内 3D 图形预览；GLB/VRM 可用 Blender、系统 3D 软件或 ComfyUI 预览节点打开。
- 取消、失败注入与 VRM 渲图（`render:true`）没有纳入本次实测声明；完整未覆盖面见验证文档。
