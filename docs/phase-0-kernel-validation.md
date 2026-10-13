# 第 0 期核驗證報告（usd-brep v1.0.0）

**版本：** 1.0  
**日期：** 2026-10-13  
**依據：** [`project-plan.md`](project-plan.md) 第 0 期完成定義；核事實以 [`fusion360-feasibility-plan.md`](fusion360-feasibility-plan.md) 為準；分期以 [`fusion-modeling-scope.md`](fusion-modeling-scope.md) 為準。  
**本文件不是產品 UI，也不含產品實作。**

---

## 0. 裁決（先讀這段）

| 問題 | 裁決 |
|---|---|
| 第 0 期驗證本身做完了嗎？ | **是。** 官方 repro 能穩定重跑；破壞性操作都用流形／體積斷言；API 回成功但幾何錯的**不當通過**。 |
| 第 1 期 MVP（viewport／產品指令）可以開工嗎？ | **否。** |
| 現在該停在腳本，還是改核？ | **停在腳本工具。** 暫不把主核換成 OCCT。 |
| 核還能不能當底座？ | **有條件可以**：正交掃掠、一般布林、自件倒圓可用。**不能**把 API 成功當成幾何成功。鏡像聯集、斜向 `linear_sweep`、跨件 fillet、`remove_fillet` 仍會靜默錯。 |

**一句話：** 核沒壞到必須立刻換掉，但也沒過「可以開始做產品 UI」那一閘。下一步只做帶斷言的腳本層，不要開 viewport。

---

## 1. 跑了什麼

### 1.1 環境

| 項 | 值 |
|---|---|
| 套件 | `pip install usd-brep==1.0.0`（未做 GitHub clone；wheel 已足夠） |
| Wheel | `usd_brep-1.0.0-cp312-cp312-manylinux_2_34_x86_64.whl` |
| Python | 3.12.3 |
| 主機 | Linux x86_64，glibc 2.39 |
| 模組路徑 | `~/.local/lib/python3.12/site-packages/usd_brep/__init__.py` |
| 對照來源 | GitHub issue [#1](https://github.com/NVIDIA-Omniverse/usd-brep/issues/1)、[#2](https://github.com/NVIDIA-Omniverse/usd-brep/issues/2)、[#3](https://github.com/NVIDIA-Omniverse/usd-brep/issues/3)（皆 open）；上游 `v1.0.0` 的 [`KNOWN_ISSUES.md`](https://raw.githubusercontent.com/NVIDIA-Omniverse/usd-brep/v1.0.0/KNOWN_ISSUES.md) |
| 未做 | 產品 UI、GitHub push、GitHub MCP（此環境不可用） |

官方 repro 寫的是 linux **aarch64**；本機是 **x86_64**。#1–#3 與 `remove_fillet` 在兩種架構上數字對得上，不是平台偶發。

### 1.2 評分規則（符合計畫完成定義）

每個破壞性呼叫之後都查 `is_manifold_solid()` 與 `compute_volume(..., 1e-6)`，必要時再查 bbox／面數／邊數。

| 狀態 | 意思 |
|---|---|
| **核正確** | 幾何對，且流形／體積斷言通過 |
| **缺陷重現** | 與 issue / `KNOWN_ISSUES.md` 一致的錯；**這是回歸通過，不是核通過** |
| **靜默錯** | API 沒拋錯（或只拋在錯的物件上），回傳體仍報成功／流形，但形狀是錯的——**一律不當通過** |
| **未預期** | 崩潰、或與文件／官方 repro 不符 |

「API 回成功」本身從來不是通過條件。

### 1.3 測試清單

腳本：`/tmp/phase0_kernel_validation.py`（量測用，不是產品碼）。共 26 項：

- 基線：盒體積、不相交／重疊聯集、盒減柱、交集、正交掃掠、旋轉掃掠、自件 fillet、`circular_fillet`、抽殼、布林消耗輸入
- Issue #1：官方 `boolean_union(a, mirror(a))`、`boolean_difference`、變體表
- Issue #2：官方跨件 `fillet_edges`；對照「半經過大、應不改拓撲」
- Issue #3：官方斜向 `linear_sweep` + `non_manifold_linear_sweep`
- `KNOWN_ISSUES.md`：`remove_fillet`、`heal_brep`（完好盒／環面／球面／口袋圓柱／無失敗旗標）、圓／球體積精度、倒圓後鑲嵌

---

## 2. 總表

重分類後（抽殼正距離=向外、圓柱自鏡像體積不變是幾何正確，不是 #1 變體誤報）：

| 分組 | 核正確 | 缺陷重現 | 說明 |
|---|---|---|---|
| 基線實體／布林／正交掃掠／自件倒圓／抽殼 | 11 | 0 | 快樂路徑可用 |
| Issue #1 鏡像布林 | 0 | 3 | 靜默丟半邊；差集 SM_ERR 1001；變體表與上游一致 |
| Issue #2 跨件 fillet | 1 | 1 | 外件邊路徑重現；過大半徑對照正確 |
| Issue #3 斜向掃掠 | 0 | 1 | 零體積非流形；`non_manifold_linear_sweep` 正確 |
| KNOWN：`remove_fillet` | 0 | 1 | 回成功、面數／體積不變 |
| KNOWN：`heal_brep` 成功碼 | — | 1 | Python 只回 `Brep`，沒有 stage 失敗碼 |
| KNOWN：原生週期面 heal | 3 | 0 | 本庫自建環面／球面／口袋圓柱 heal 後仍流形 |
| KNOWN：圓修剪面量測 | 2 | 0 | 本機 `relative_accuracy=1e-3` 相對誤差約 0.04%，未到文件寫的 1.4% |
| KNOWN：倒圓旁三角形反轉 | 1* | 0 | 無 viewport；mesh `face_normals` 與繞向一致，**不能**當「渲染沒問題」 |

**靜默錯（閘的核心）：** #1 鏡像聯集、#2 跨件 fillet 改寫他件、#3 斜向掃掠、`remove_fillet` 假成功。

---

## 3. Issue #1–#3（必過回歸）

### 3.1 #1 `boolean_union(a, mirror(a))` 靜默丟半邊 — **缺陷重現（靜默錯）**

官方零件：`box((0,-5,0), 30,10,6) ∪ cylinder((0,0,0), 8, 6)`，再 `scale((-1,1,1))`。

| 物件 | 體積 | bbox x | 流形 |
|---|---|---|---|
| `a` | 2559.77 | [−8, 30] | True |
| `mirror(a)` | 2559.77 | [−30, 8] | True |
| `union(a, rotate180(a))` | **3913.17** | [−30, 30] | True |
| `union(a, mirror(a))` | **2559.77**（等於 `a`） | **[−8, 30]** | True |

API 成功、`manifold=True`，鏡像半邊不見。`boolean_difference(a, mirror(a))` 拋 `SM_ERR (1001)`。`boolean_merge` 同樣 1001。

變體（與上游表格一致）：

| `a` | 鏡像聯集 | 旋轉聯集 |
|---|---|---|
| 單獨圓柱（與鏡像重合） | 正確（體積不變） | 正確 |
| 穿越 x=0 的盒 | 正確（1800→3600） | 正確 |
| 盒+圓柱（官方件） | **丟掉鏡像** | 正確 3913.17 |
| 盒從 x=2 起 + 圓柱 | **丟掉鏡像** | 正確 3913.17 |
| 兩不相交圓柱 | 正確（603→905） | 正確 |

觸發條件仍是「部分修剪的圓柱面與其反射面重合」，不是「任何鏡像都會壞」。呼叫端若只看成功碼與流形，**偵測不到**。

### 3.2 #2 `fillet_edges(b, edges_of_a)` 失敗但破壞 `a` — **缺陷重現（靜默錯）**

| 時機 | faces | edges | 體積 | 流形 |
|---|---|---|---|---|
| 呼叫前 `a` | 6 | 12 | 1000 | True |
| `fillet_edges(b, vertical(a), r=1)` 拋 `SM_ERR (1001)` 之後 | **8** | **18** | 1000 | True |
| 之後對 `a` 自己的邊 fillet | `SM_ERR_INVALID_INPUT (1007)` | | | |
| 之後對 `a.copy()` fillet | 同樣 1007（傷害跟著 copy） | | | |

對照：對**自己的邊**用過大半徑（r=20）會失敗，但拓撲不變，之後 r=1 仍成功。所以這不是「fillet 失敗就改寫」，而是**外件邊路徑**特有。體積與流形都看不出 `a` 已經壞了。

### 3.3 #3 斜向 `linear_sweep` 零體積非流形 — **缺陷重現（靜默錯）**

| 方向 | 流形 | 體積 |
|---|---|---|
| `(0,0,1)` 正交 | True | 12.0000 |
| `(0.2,0,1)` | **False** | **0.0000** |
| `(1,0,1)` | **False** | **0.0000** |
| `non_manifold_linear_sweep` 方向 `(1,0,1)` | True | **8.4853**（正確） |

API 回一個身體、不拋錯。文件沒寫「方向必須垂直輪廓」。第 1 期若讓使用者斜向擠出，預設 API 會交出空的非流形體。

---

## 4. `KNOWN_ISSUES.md`

| 條目 | 本機結果 | 判定 |
|---|---|---|
| `remove_fillet` 回成功但不刪 | `circular_fillet` 後面數 26、體積 975.587；`remove_fillet` 後面數 26、體積 975.587 | **缺陷重現（靜默錯）** |
| `heal_brep` 失敗仍報成功 | Python 綁定只回 `Brep`，沒有 stage／status。完好盒 heal 後仍流形，但呼叫端無法從回傳值知道中間 stage 有沒有失敗 | **缺陷重現（API 契約）** |
| 週期面／極點 healing（他廠 CAD 缺縫） | 本庫 `create_torus`／`create_sphere`／口袋圓柱 heal 後仍流形、體積不變。文件寫的是**他廠匯入**的缺縫／重合 seam | **未用他廠 BrepArray 重現**；原生件不能當已修好 |
| `drop_curve_to_surface` 近極點 | 未做（非第 0 期主壓測面） | 未測 |
| 倒圓旁三角形法線反轉 | 倒圓圓柱／圓錐 `tessellate` report 流形、0 failures；mesh `face_normals` 與三角形繞向點積皆為 +1。這**測不到**「對 B-Rep 面法線反了」的渲染 bug | **未視覺重現**；workaround（15°）未需要也未否定 |
| 圓修剪面面積／體積誤差 | 圓柱 πr²h、球 4/3πr³，在 1e-3 相對誤差約 0.04%／0.03%，1e-6 更小 | **本機未達文件量級**；查詢仍應傳緊 `relative_accuracy` |
| 畸形 BrepArray 匯入崩潰 | 未做（避免故意崩潰行程） | 未測；匯入前仍須驗證 |
| 他廠 UV trim | 無 OCCT UsdSolid 夾具 | 未測 |
| 發行包驗證腳本假設原始碼樹 | 本次用 pip wheel，沒跑 `validate_usd.sh` | 與 wheel 路徑無關；若改用發行包需避開 |

---

## 5. 基線（核**有**用的部分）

這些在斷言下通過，代表「腳本層可以先用」的範圍：

| 操作 | 結果 |
|---|---|
| `create_box` 10×4×3 | 體積 120，流形 |
| 不相交盒聯集 | 2000 |
| 重疊盒聯集／交集 | 1500／500 |
| 盒減圓柱開孔 | 3497.3457 ≈ 4000−40π |
| 正交 `linear_sweep` 2×2×3 | 12 |
| `rotational_sweep` 矩形環 360° | 125.6633 ≈ 40π |
| 自件垂直邊 `fillet_edges` r=1 | 面 6→10，體積 1000→991.416，流形 |
| 盒 `circular_fillet` r=1 | 面 6→26，體積 1000→975.587，流形 |
| `shell_brep(+1)`／`(-1)` | 728 = 12³−10³（向外）；488 = 10³−8³（向內）；皆流形 |
| 布林消耗 | `boolean_union(a,b) is a` 為 True；不 `copy()` 就沒有輸入可重播 |

抽殼：正距離是向外加厚成殼，負距離才是向內挖空。第一次量測把期望寫成 488 是呼叫語意搞錯，不是核錯。

---

## 6. 第 0 期完成定義對照

計畫原文：回歸能穩定重現已知缺陷；破壞性操作有流形／體積斷言；沒有「API 回成功但幾何是錯的」卻被當成通過。

| 完成定義 | 本輪 |
|---|---|
| #1–#3 回歸穩定重現 | **是**（x86_64 wheel 與 aarch64 官方數字一致） |
| `remove_fillet` 假成功可重現 | **是** |
| 破壞性操作有流形／體積斷言 | **是** |
| 靜默錯不當通過 | **是**（#1／#2／#3／`remove_fillet` 都標成缺陷，不是核正確） |
| 因此可以開第 1 期 UI？ | **否**——見第 7 節 |

第 0 期要的是「量完、斷言在、不要自欺」，不是「核已無缺陷」。核仍有靜默錯，所以產品閘沒過。

---

## 7. 要不要開第 1 期、改核、還是停在腳本

可行性計畫：過不了就改 OCCT 當主核、usd-brep 只做 USD 寫出。範圍文件／產品計畫：沒過就停在腳本或改核；沒過不進 UI。

### 7.1 第 1 期 MVP：**不可開工**

第 1 期要包的就是布林、掃掠、倒圓、抽殼，還有 viewport。本輪證明：

1. **鏡像聯集**會在 `manifold=True` 下丟半邊——對稱件／對鏡特徵不可信。  
2. **斜向擠出**走公開 `linear_sweep` 會得到零體積非流形。  
3. **跨件選邊倒圓**會改寫另一個物體，且傷害能活過 `copy()` 與（上游稱）USD 往返。選取一錯就污染工作副本。  
4. **`remove_fillet` 說謊**。  
5. 參數重播（第 2 期）會放大以上靜默錯；現在開 viewport 等於把錯的固體畫成「成功」。

### 7.2 改核：**現在不切**

不立刻換 OCCT 當主核，因為：

- 正交掃掠、盒／柱一般布林、自件倒圓、抽殼在斷言下是對的；核不是「什麼都算錯」。  
- 產品要的差異化是 omniSolid `BrepArray` ↔ 精確 B-Rep。主核改 OCCT 等於先放棄這條，只留一個 USD 寫出器。  
- #1／#3 有腳本層繞開：禁止反射縮放當鏡像、或鏡像後用體積／bbox 斷言；斜向改走 `non_manifold_linear_sweep`（本機體積 8.4853）。#2 可在呼叫前檢查邊的 `edge.brep()` 是否為目標。`remove_fillet` 不要暴露。

**若腳本層仍要承諾「鏡像對稱件 + 斜向擠出 + 可還原倒圓」且不靠斷言擋，再改 OCCT 當主核。** 現在還沒到那一步。

### 7.3 現在只准做的

停在**腳本工具**（無 UI）：

- 固定 `usd-brep==1.0.0`，單執行緒。  
- 每個破壞性呼叫後：`is_manifold_solid()`、體積、必要時 bbox；失敗就當失敗。  
- 布林前 `copy()`（聯集回傳的就是被消耗的左運算元）。  
- 不要當功能賣：反射縮放鏡像聯集、公開 `linear_sweep` 斜向、跨件邊 fillet、`remove_fillet`、相信 `heal_brep` 回傳。  
- 不要開 viewport、草圖 solver、特徵樹、關節。

---

## 8. 未測／限制

- 無他廠 USD／OCCT UsdSolid 夾具，週期面 heal、UV trim、畸形 BrepArray 崩潰未實打。  
- 無渲染器，倒圓旁三角形反轉未視覺確認。  
- `drop_curve_to_surface`、驗證器發行包腳本未跑。  
- 未壓真實零件語料庫（只有原語＋官方 repro 零件）。  
- 未測 STEP／並發（計畫也不要求第 0 期做這些）。

這些不改變第 7 節裁決：#1–#3 與 `remove_fillet` 已足夠擋住第 1 期 UI。

---

## 9. 結論

usd-brep **v1.0.0** 在 Linux x86_64、Python 3.12 上裝得起來，快樂路徑實體運算可用。官方 issue #1–#3 與 `remove_fillet` 假成功**穩定重現**，而且是最糟的那一種：回成功、常常還 `manifold=True`。

**第 0 期驗證完成。第 1 期 MVP 不開工。維持腳本工具。暫不換主核。**
