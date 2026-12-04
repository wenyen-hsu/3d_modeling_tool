[English](README.md)｜繁體中文

# 3D 建模工具

[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

這是一套可在本機執行的開源實體建模軟體：畫零件草圖、重播時間軸、驅動開鏈組裝，並匯出 STEP、STL 或 USD，讓更多人不必綁在封閉的 CAD 帳號下就能建模。

仍在開發中。下面的指令是 `main` 目前實際跑得起來的路徑。這個 repo 不呼叫 Grok 或 xAI API。

## 使命

做出一個人人都能更方便使用的開源建模軟體。

## 怎麼做出來的

以 Grok Build 與 Devin 共同開發。Grok Build 是這個專案的主要夥伴，Devin 是另一位。

Commit 與 pull request 裡沒有出現「Grok Build」這幾個字。Repo 裡看得到的紀錄如下：

- `main` 上 26 個 commit 裡，25 個作者是 wenyen-hsu。另一個作者是 Cursor Agent：[8a7c418](https://github.com/wenyen-hsu/3d_modeling_tool/commit/8a7c418ee81bb722a731b7d76476ac8faf6a864b) 加入倒角、Pin-Slot、Planar 關節，以及 `docs/fusion-design-composition.md`。這個 commit 就是分支 `cursor/fusion-design-match-c7ab`。
- 其他 `cursor/*` 分支指向已經在 `main` 上、作者仍是 wenyen-hsu 的 commit。例子：[61ef925](https://github.com/wenyen-hsu/3d_modeling_tool/commit/61ef925cfd7a6e30ac4b687663d0f62277cd7c81) 在 `cursor/design-modeling-v1-7e84`（放樣、孔、陣列、spline、球關節）。
- Devin AI 撰寫 `devin/*` 上的 commit（453 個）。這些 commit 不在 `main`。例子：[57460e9](https://github.com/wenyen-hsu/3d_modeling_tool/commit/57460e928966d3b98b94cb8fc41707496d562cf8)，分支 `devin/1795190551-cad-workbench`。從這些分支開出的 pull request 包含 [#1](https://github.com/wenyen-hsu/3d_modeling_tool/pull/1)。[#6](https://github.com/wenyen-hsu/3d_modeling_tool/pull/6) 與 [#7](https://github.com/wenyen-hsu/3d_modeling_tool/pull/7) 合進 `devin/1795193440-macos-integration`，沒有合進 `main`。
- 初始 commit [119e0d9](https://github.com/wenyen-hsu/3d_modeling_tool/commit/119e0d9ccd755956bfb40a1c334d797067cf4b55) 記錄 Claude 為共同作者。這與 Grok Build、Devin 是分開的紀錄。

## 安裝

Python 3.12。下面兩行曾在 Python 3.12.3 上執行過：

```bash
python3 -m pip install -r requirements.txt
python3 -m pip install 'cadquery-ocp==7.8.1.1.post1'
```

`requirements.txt` 釘住 `usd-brep==1.0.0`、`pin==4.1.0` 與 `usd-core==26.8`。旋轉、布林、倒圓，以及 STEP／STL 匯出會 `import OCP`。該檔沒有釘這個綁定。下面的檢查用的是 `cadquery-ocp`。

## 快速開始

```bash
python3 scripts/phase0/harness.py
python3 scripts/phase1/viewer.py --check
python3 scripts/phase1/viewer.py --host 127.0.0.1 --port 8765 --no-open
```

開啟 http://127.0.0.1:8765/ 。前兩行是檢查。第三行提供頁面，不會打開瀏覽器。用 Ctrl-C 停止。`--host` 與 `--port` 可改位址。若要由指令開啟瀏覽器，拿掉 `--no-open`。

操作細節在 [`usage.md`](usage.md)。

## 功能

只列 `main` 上的程式做得到的事。這份程式的重點是一套可以在本機執行、也可以讀原始碼的建模器，常見步驟是工具列按鈕，而不是直接呼叫幾何核。

- **本機、可檢查。** `scripts/phase1/viewer.py` 提供 `scripts/phase1/static/index.html`。實體只經 `scripts/phase0/safe.py` 建立（釘住 `usd-brep` 1.0.0；該核做不到的操作改走 OCCT）。不需要帳號。
- **工具列。** Sketch、Create、Modify、Planes、Axes、Points、Joints。
- **在目前工作平面上畫草圖。** 線、圓、弧、矩形、多邊形、封閉曲線、投影實體邊，以及建構幾何。約束：coincident、horizontal、vertical、parallel、tangent、concentric、equal、distance、radius。欠約束的點可以拖曳。過約束時會點名互相衝突的約束。編輯工具：trim、extend、offset、角落倒圓、mirror。封閉迴路可以擠出或旋轉。
- **建立與修改。** 工具列：box、extrude、revolve、sweep（預設路徑 `L`、`U`、`straight`、`zigzag`、`round_elbow`）、loft、輪廓擠出、boolean、mirror、fillet、chamfer、shell、planar cut、move、press/pull、hole、矩形陣列、圓形陣列，以及辨識後的 unfillet。`safe.py` 的腳本 API 也能做圓柱與球。原始的 `remove_fillet` 維持拒絕。
- **改一個數字再重播。** 左側時間軸可改特徵參數（數字，或像 `d1*2` 這樣的運算式），並從根重建。參數表驅動整條時間軸。重播失敗會停在失敗的那一步，並保留上一個成功的實體。Save 與 Open 把指令紀錄存成 JSON，放在 `scripts/phase1/sessions/`，不是 `.f3d`。
- **工作特徵。** 世界 XY／XZ／YZ 平面、偏移平面、三點平面、軸加點平面、中間平面、世界軸、兩點軸、兩平面軸、邊上的軸、原點、XYZ 點、中點，以及軸與平面的交點。
- **可驅動的開鏈關節。** Rigid、revolute、slider、cylindrical、pin-slot、planar、ball。檔案寫入 UsdPhysics 關節。運動是 Pinocchio 正向運動學，不是 PhysX，也沒有接觸。關節限制會讓驅動停下。齒輪式的 motion link 套用一個比例。閉環會被拒絕。Multi 把目前的實體存成具名零件。Arm 加上 Sequence 會跑 `arm_reach` 運動研究。
- **匯出。** STEP 與 STL 走 OCCT，並做體積往返（`POST /api/export`）。USD 寫出帶 UsdPhysics 關節的開鏈組裝。

`scripts/phase0/harness.py` 與 `python3 scripts/phase1/viewer.py --check` 涵蓋這些路徑。

## 架構

```mermaid
flowchart LR
  browser["Browser toolbar<br/>scripts/phase1/static/index.html"]
  viewer["viewer.py<br/>HTTP :8765"]
  history["history.py<br/>timeline and parameters"]
  sketch["sketch.py + solver.py"]
  safe["safe.py"]
  joints["joints.py"]
  usd["usd-brep 1.0.0"]
  occt["OCCT via OCP"]
  pin["Pinocchio + UsdPhysics"]
  browser --> viewer --> history
  history --> sketch
  history --> safe
  viewer --> joints
  safe --> usd
  safe --> occt
  joints --> pin
```

## 示範

2026-11-24 親手檢查留下的靜態圖。說明在 [`docs/v3-test-report.md`](docs/v3-test-report.md)。

![檢視器裡的方塊](media/v3-test/01-box.png)

![參數驅動的方塊](media/v3-test/02-params-box.png)

![草圖偏移後擠出](media/v3-test/03-sketch-offset-extrude.png)

![多零件驅動停在關節限制](media/v3-test/04-multi-drive-limit.png)

![齒輪運動連動](media/v3-test/05-gears-link.png)

![USD 匯出狀態](media/v3-test/06-export-usd-status.png)

![STEP 匯出狀態](media/v3-test/07-export-step-status.png)

待辦：補一支工具列操作的短 GIF。這個 repo 只有 PNG 靜態圖，沒有收進 GIF。

## 路線圖

`main` 上已經比較好上手的本機建模，列在功能一節。程式裡還沒有的項目：

| 項目 | 狀態 |
|---|---|
| Grok 整合，讓人可以用日常語句要求一個建模步驟。這個 repo 目前不呼叫 Grok 或 xAI API。 | 規劃中 |

依 [`docs/next-plan.md`](docs/next-plan.md)，這份程式仍不做：接觸、PhysX、FEA、鈑金、CAM、工程圖，以及 Fusion `.f3d`。

## 授權

Apache License, Version 2.0。全文在 [LICENSE](LICENSE)。

Copyright 2026 Wen-Yen Hsu

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
