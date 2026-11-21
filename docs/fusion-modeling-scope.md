# Fusion 360 建模範圍（僅 Design 工作區）

**版本：** 1.1  
**日期：** 2026-10-13  
**依據：** [`fusion360-feasibility-plan.md`](fusion360-feasibility-plan.md)（usd-brep `v1.0.0`／`c9c5979` 研究）  
**本文件不重做核調研**；核能力、授權、已知缺陷以可行性計畫為準。關節方案依據公開 USD／Omniverse／Pinocchio／Drake／Autodesk 文件，見第 6 節。

**已排除（使用者決定）：** CAM、2D 工程圖、雲端協作、模擬（含 FEA）、渲染、電子。這些不再進入路線圖。

**組裝（2026-10-13 更新）：** 不再預設排除。改為單零件歷史穩定之後的後期：**關節 + 驅動運動**。不進 MVP。不是接觸動力學，不是 FEA。

---

## 1. 「Fusion 360 建模」包含什麼

此處的「建模」= Fusion **Design 工作區**裡做零件形狀的那一組能力，不是整個 Fusion。對照時用終端使用者任務，不用 USD／kernel 術語。

### 1.1 納入範圍（單零件）

| 能力 | Fusion Design 裡實際是什麼 | 產品必須有的最低標準 |
|---|---|---|
| **草圖** | 在草圖平面上畫線、圓、弧、矩形、多邊形、樣條；投影邊、建構幾何、封閉輪廓 | 可指定平面、畫封閉輪廓、把輪廓交給擠出／旋轉 |
| **約束** | 幾何約束（重合、平行、水平／垂直、相切、同心、相等）+ 尺寸約束 + 使用者變數 | 欠約束可拖、過約束可診斷、改尺寸後輪廓更新 |
| **時間軸／歷史** | 每個擠出、倒圓、布林都是可回頭編輯的特徵；失敗特徵可停在該步 | 改參數或草圖後整棵樹重播，選取的面／邊在重播後仍找得到 |
| **實體** | 原語、擠出、旋轉、掃掠、放樣、孔、布林、倒圓／倒角、抽殼、陣列 | 單零件可從輪廓做到倒圓抽殼的閉合固體 |
| **曲面** | 補面、修剪、縫合、加厚、部分掃掠／放樣 | 能建薄殼、縫成固體；不要求 Class-A 或 T-spline |
| **直接編輯** | Press/Pull、移動面、刪除面、在歷史件上做非歷史修改 | 至少能破壞性移面／切平面；識別式 Push/Pull 列為後期 |
| **工作特徵** | 建構平面、軸、點、座標系；後續草圖與特徵的參考 | 從面／邊／點派生平面與軸，並可被草圖與擠出引用 |

### 1.2 組裝與關節：後期納入，不是 MVP

Fusion Design **也包含**元件與關節。Autodesk 文件把關節定義成「一次指定相對運動的自由度」，而不是逐條 mate：[Joint reference](https://help.autodesk.com/cloudhelp/ENU/Fusion-Assemble/files/GUID-448D0BF0-6CD8-4E2F-AF94-58BAB7F716EC.htm) 列七種——Rigid、Revolute、Slider、Cylindrical、Pin-Slot、Planar、Ball。驅動方式是 Drive Joint／Motion Study（給角度或位移的起迄與步數），不是解應力。[Create realistic motion in assemblies](https://www.autodesk.com/learn/ondemand/tutorial/create-realistic-motion-in-assemblies) 另有 joint limits、motion link；**contact set 是可選、用來擋干涉，不定義運動**。

| 階段 | 內容 | 何時 |
|---|---|---|
| **排除（MVP～第 4 期）** | 不做元件樹、關節、驅動 | 草圖與單零件歷史未穩之前 |
| **第 5 期：關節 + 驅動運動** | 多零件、UsdPhysics 關節、驅動一個（或少數）DOF、開鏈正向運動學寫回 Xform | 單零件歷史穩定之後（2026-10-13 列入） |
| **第 5 期不做** | 接觸／碰撞回應、摩擦、重力彈跳、FEA、完整運動學閉環保證 | 另開，見第 6.4 節 |

「建模產品」在第 5 期之前仍指單零件。第 5 期才加機構運動。

### 1.3 仍不算建模（維持排除）

鈑金展開、塑膠件精靈、執行緒規格庫、T-spline／Form、網格逆向、生成式設計、STEP 認證、Fusion `.f3d` 相容、FEA——都不是「有草圖＋實體就順便有」。

---

## 2. usd-brep 已覆蓋 vs 必須自建

usd-brep 是幾何核 + USD 交換，不是 Design 工作區。下表只談建模層。細節與 API 名見可行性計畫第 2、3 節。

| 建模能力 | usd-brep 已有 | 必須自建 |
|---|---|---|
| **草圖** | 曲線原語、2D 布林、輪廓偏移、`create_planar_faces` | 草圖平面、繪圖工具、封閉偵測、投影邊、建構幾何、草圖 UI |
| **約束** | 無。文件裡的 constraint 是 schema／連續性，不是 2D solver | **整顆 2D 約束求解器** + 尺寸變數 + 欠／過約束診斷 |
| **時間軸／歷史** | `evaluate_csg_tree` 只能重播布林；GUI 只有腳本 undo。Kernel `SmFeature` **未公開** | **應用層特徵 DAG**、rollback、失敗特徵、參數捲動 |
| **選取持久化** | 當下可走訪 face／edge／vertex | SO-006 body ID 由建立節點穩定派生；face／edge 仍使用幾何查詢，不承諾拓樸指紋 |
| **實體** | 原語、擠出／旋轉／掃掠／管、布林、倒圓倒角、抽殼、切割、縫合、查詢 | Viewer 支援 Box／Cylinder 獨立 body 與明確 target/tool 的 Join／Cut／Intersect；輸入複製、安全驗證、歷史重播；斷開結果保留為複合 body，不分拆編輯片段 |
| **曲面** | NURBS、直紋／蒙皮／掃掠／旋轉、修剪、面－面 fillet、stitch | 補面工作流、加厚策略、控制點雕塑（後期） |
| **直接編輯** | 變換、切割、布林、stitch | Press/Pull 與鄰面延伸、特徵識別 |
| **工作特徵** | 平面原語、任意平面切割／投影 | 建構平面／軸／點物件、對草圖與特徵的引用圖 |
| **顯示／檔案** | 鑲嵌、Hydra 暫時網格、USD `BrepArray`、`.smb` | 產品 viewport、Undo、文件模型（`SmBrep` 工作副本，USD 只存檔） |
| **組裝／關節** | 未公開剛性 `SmAssembly`；USD 可擺 Xform。**沒有** UsdPhysics、關節或驅動 API（核內無對應符號） | 元件樹、關節原點、第 6 節選定的運動求解器、把結果寫回 `UsdGeom` Xform |

**一句話：** 核能算「輪廓已經是曲線之後」的實體／曲面。Fusion 建模的硬骨頭——**草圖約束**、**特徵樹**、以及後期的**關節驅動**——usd-brep 都沒有。縮範圍不會讓前兩項消失；關節只是被排到歷史穩定之後。

核操作還是消耗性／就地修改：布林吃掉輸入，倒圓改原件。歷史必須在應用層 `copy()` 再重播，不能把 kernel 當時間軸。Viewer 的 Combine 不是 Fusion 等同；物理屬性與單一實體匯出明確針對作用中 body，組立元件不作為布林 operands，亦未驗證原生 macOS。

---

## 3. 修正後的 Go / No-Go（僅建模）

| 目標 | 裁決 | 理由 |
|---|---|---|
| 用 usd-brep **單獨**做出 Fusion Design 級建模 | **No-Go** | 草圖 solver 與特徵樹仍是從零建設；核也沒有工作特徵圖、選取持久化或關節 |
| 用 usd-brep 當**幾何核**，自建草圖＋歷史，做成 Design 建模器 | **有條件 Go** | 實體／曲面運算夠當底座；條件是承認 solver／特徵樹是主工程，且核有已知靜默錯誤 |
| 第一個可出貨產品（無關節、無完整 Fusion 時間軸） | **Go** | 直接／程式化單零件建模可先出；約束與可編輯歷史分期加上 |
| 第一產品就承諾「改尺寸整棵樹更新」 | **No-Go** | 那等於同時交 solver + 特徵樹 + 選取穩定 + 核回歸；應當第 2–3 期目標，不是 MVP |
| 第 5 期：UsdPhysics 關節 + 開鏈驅動運動 | **有條件 Go** | schema 與運動學庫都是公開 API；條件是當運動學做，不當 PhysX／接觸步進 |
| 第 5 期就做接觸／碰撞／剛體動力學 | **No-Go** | 見第 6.4 節；那是另一個模擬器，不是 Fusion Drive Joint |

相對原可行性計畫：拿掉 CAM／工程圖／協作之後，**單零件難點沒變小**。關節是第三顆求解器，已排到歷史之後，不進 MVP。

**建議策略：** 核用 usd-brep。第一產品賣精確實體編輯。草圖先當「無約束輪廓板」。時間軸先當「可重播巨集」。等核回歸與選取穩定後，再把 2D solver 與可編輯特徵樹當 Design 對標；再下一期才做關節驅動。

---

## 4. 建議的第一產品

**定位：** 單零件、USD 原生的精確 B-Rep 建模器。使用者用原語與輪廓做出可倒圓、可抽殼的固體，存成 omniSolid USD。**不是**「打開就能當 Fusion Design」，也**沒有**關節。

**要有：**

- 工作副本在行程內 `SmBrep`；USD 只負責存檔與顯示，不當即時編輯格式
- 原語、無約束輪廓、擠出／旋轉／掃掠、布林、倒圓、抽殼、移動、平面切割
- 最少工作特徵：世界平面 + 從面偏移的建構平面（軸／點可下一期）
- Viewport：鑲嵌著色 + B-Rep 邊，可選面／邊
- 應用層指令記錄（可重播巨集），**不要標成參數時間軸**
- 匯出 USD／`.smb`／經鑲嵌的 STL；匯入 USD BrepArray、mesh、OCCT `.brep`
- 每個破壞性操作後檢查流形與體積（鏡像布林、斜向掃掠、跨件 fillet 已知會靜默錯）

**不要有：** 約束求解、可編輯特徵樹、組裝／關節／驅動、孔規格庫、T-spline、STEP 認證、接觸模擬、FEA，以及已排除的 CAM／工程圖／協作／渲染／電子。

---

## 5. 分期路線圖（已刪除非建模）

只排 Design 建模依賴。不估完工日曆。草圖與歷史仍在關節之前。

**第 0 期 — 核驗證（必過閘）**  
壓測布林、鏡像、斜向掃掠、倒圓、healing。為可行性計畫所列 issue #1–#3 與 `KNOWN_ISSUES.md` 建回歸。沒過就停在腳本工具，或改核。

**第 1 期 — 直接建模 MVP = 第一產品**  
第 4 節。單零件、無約束輪廓、核運算、viewport、USD 存檔。**無關節。**

**第 2 期 — 應用層歷史（仍不是 Fusion 時間軸）**  
指令 DAG：節點 = 操作 + 參數 + 選取查詢。改參數從根重播。選取用幾何查詢，不用指標。這是可參數化的巨集；UI 不要叫「時間軸」，直到第 3 期草圖也接上。

**第 3 期 — 草圖 + 2D 約束（最大一塊）**  
外接獨立 2D solver（例如 SolveSpace 衍生或商業核）。先做重合、水平／垂直、平行、相切、線性／徑向尺寸。草圖輸出曲線，再餵擠出／旋轉。欠約束拖曳與過約束診斷是這期的完成定義，不是下一期。

**第 4 期 — 工作特徵齊全 + 直接編輯加強**  
完整平面／軸／點；草圖與特徵可引用它們。Press/Pull 若要做，在歷史穩定後再做，避免兩套編輯模型互打。單零件歷史在此期結束時必須穩定——這是第 5 期的閘。

**第 5 期（2026-10-13 列入）— 關節 + 驅動運動**  
前置：第 2 期歷史可用，第 4 期單零件穩定。建議路徑見第 6.5 節。

- 多零件元件 + USD Xform／instance（剛性放置是這期的子集，不再單獨立一期「可刪」）
- 以 **UsdPhysics** 關節 prim 為檔案真相（`PhysicsFixedJoint`／`RevoluteJoint`／`PrismaticJoint`／`SphericalJoint`，可加 `PhysicsDriveAPI` 存目標）
- 用 **Pinocchio** 做開鏈 `forwardKinematics(model, data, q)`，把 `data.oMi` 寫回各元件 Xform
- 第一批對標 Fusion：Rigid、Revolute、Slider；Cylindrical 用共軸 revolute+prismatic 或 D6 近似
- Drive = 掃 `q` 的上下限與步數（Fusion Drive Joint），**不是** PhysX 彈簧力步進
- 閉環（四連桿）列這期加項，用 Pinocchio `RigidConstraintModel` 做逆幾何；做不到就明講「僅開鏈」
- **不做：** 接觸集、碰撞回應、摩擦、重力、FEA

**不再排程：** CAM、工程圖、雲端協作、FEA／結構模擬、渲染、電子、T-spline、生成式、`.f3d`。接觸動力學不當第 5 期完成定義。

---

## 6. 關節驅動機構：可走的路（2026-10-13）

目標對齊 Fusion Design 的 **joint-driven motion**：指定關節類型與原點，再驅動角度／位移，看連桿跟著走。不是 FEA。usd-brep 只提供各零件的精確剛體幾何；運動是另一層。

### 6.1 方案比較

| 方案 | 公開能力（文件／API） | 和 USD-first 的契合 | 適不適合當 v1 求解器 |
|---|---|---|---|
| **UsdPhysics schema** | 正式 schema，不是模擬器。[Rigid Body Physics in USD](https://openusd.org/release/wp_rigid_body_physics.html) 定義 `PhysicsJoint` 與其子型 `PhysicsFixedJoint`、`RevoluteJoint`、`PrismaticJoint`、`SphericalJoint`、`DistanceJoint`，以及 D6；`PhysicsDriveAPI` 是 multi-apply，對 revolute 用 `angular`、prismatic 用 `linear`，公式為 `stiffness*(targetPosition-position)+damping*(targetVelocity-velocity)`。[UsdPhysicsRevoluteJoint](https://openusd.org/release/api/class_usd_physics_revolute_joint.html) 有 `physics:axis`（X/Y/Z）與角度上下限。`ArticulationRootAPI` 把子樹標成減座標關節。關節預設 `collisionEnabled=false`（兩剛體之間）。 | **檔案層本命。** 關節活在同一 USD stage，之後可給 Omniverse 讀。usd-brep 的 `BrepArray` 當零件幾何，關節當兄弟 prim。 | **當作者格式，不當求解器。** Schema 自己不算 FK。 |
| **Omniverse / PhysX** | [ovphysx Joints](https://nvidia-omniverse.github.io/PhysX/ovphysx/latest/simulation_setup/joints.html) 消費上述 UsdPhysics 類型；articulation 支援 Fixed／Prismatic／Revolute／Spherical／線性軸鎖定的 D6，**不支援 Distance**。[Omni Physics Articulations](https://docs.omniverse.nvidia.com/kit/docs/omni_physics/latest/dev_guide/rigid_bodies_articulations/articulations.html)：減座標、關節誤差為零、組態=根位姿+關節角；**不可對非根 link 設 pose／velocity**；迴路要另外解析。Drive 在 runtime 當力／加速度。 | 同一套 UsdPhysics 資產可在 Kit 裡播。依賴 PhysX／Kit 執行期，不是輕量內嵌。 | **當後期播放器，不當 v1。** 步進的是動力學；Fusion Drive Joint 是運動學掃參。 |
| **幾何 3D mate 求解器** | [SolveSpace Technology](https://solvespace.github.io/solvespace-web/tech.html)：約束變方程式，修正牛頓法；組裝用 point-coincident、point-on-face、Same Orientation 消 6 DOF（[Assemblies tutorial](https://solvespace.com/box.pl)）。[Siemens D-Cubed 3D DCM](https://www.siemens.com/en-us/products/plm-components/d-cubed/3d-dcm/)：商業 3D 約束核，標榜組裝定位與機構運動學。 | 語意接近 SolidWorks mate，**不像** Fusion 的「一種關節一次給齊 DOF」。結果是剛體 Xform，可寫進 USD，但不會自動長出 `PhysicsRevoluteJoint`。SolveSpace 本體 GPLv3，商業產品要談授權。 | **當備援 UX**（若堅持逐條 mate）。不要當 USD 關節的主路徑。 |
| **Pinocchio** | [README](https://github.com/stack-of-tasks/pinocchio)：剛體演算法庫，含 FK 與閉環。Python：`forwardKinematics(model, data, q)` 把各關節全域位姿寫入 `data`（[expose-kinematics.cpp](https://github.com/stack-of-tasks/pinocchio/blob/0a64d89b/bindings/python/algorithm/expose-kinematics.cpp)）。關節型：`JointModelRX/Y/Z`、`JointModelPX/Y/Z`、未對齊 revolute／prismatic、spherical、planar、free flyer。閉環例：`RigidConstraintModel` + 逆幾何，見 [simulation-closed-kinematic-chains.py](https://github.com/stack-of-tasks/pinocchio/blob/0a64d89b/examples/simulation-closed-kinematic-chains.py)。接觸／`constraintDynamics`／LCABA 存在，但**可不用**。 | 輕、C++／Python。從 UsdPhysics 關節建 `Model`，FK 後寫回 Xform。不強迫碰撞網格。 | **v1 求解器首選。** 對齊「改 q → 零件跟著走」。 |
| **Drake MultibodyPlant** | [Joint](https://drake.mit.edu/doxygen_cxx/classdrake_1_1multibody_1_1_joint.html)：`SetPositions`／`GetPositions`。[MultibodyPlant](https://drake.mit.edu/doxygen_cxx/classdrake_1_1multibody_1_1_multibody_plant.html)：`AddJoint<RevoluteJoint/PrismaticJoint>`、`WeldFrames`；文件把 SceneGraph 標成「視覺與接觸」，運動學查詢（`CalcRelativeTransform` 等）不需要接觸。[InverseKinematics](https://drake.mit.edu/doxygen_cxx/classdrake_1_1multibody_1_1_inverse_kinematics.html) 用數學規劃；可 `Joint::Lock`。接觸走 SceneGraph + 離散／連續模擬，預設還會 sample hydroelastic 等昂貴結果。 | 能力完整，依賴重。同一套可日後加接觸，但 v1 會把 Kit 級複雜度提早拉進來。 | **備援求解器。** 開鏈 FK 不夠或要多目標 IK 時再換。 |

usd-brep 在這張表裡只當「每個 link 的精確剛體」。Hydra 鑲嵌可當顯示，**不是**碰撞形。

### 6.2 為什麼 v1 不上完整接觸動力學引擎

1. **Fusion 的主路徑不是接觸。** Drive Joint／Motion Study 掃關節參數；contact set 是可選擋干涉，不產生運動（Autodesk 組裝教材與 Joint types 說明）。
2. **UsdPhysics 把接觸當模擬器隱式約束。** 提案要求 collision shape（Capsule／Cube／Mesh 等近似）與材料（摩擦、恢復係數）。那是網格物理，不是 B-Rep 核。
3. **usd-brep 的 tessellate 為顯示。** 弦高／角度公差會改接觸點；倒圓旁三角形反轉已是已知問題。拿顯示網格做接觸，機構會「咬住」或穿透。
4. **PhysX articulation 的驅動是力。** `PhysicsDriveAPI` 是限力阻尼彈簧。Fusion 使用者期望的是「這根軸 0°→90°、20 步」。用彈簧追目標會欠阻尼、過衝，還要調 stiffness／damping。
5. **減座標 articulation 限制。** Omni Physics：不能對非根 link 設 pose；Distance 關節不進 articulation；迴路要額外處理。CAD 拖某一中間件，和這套假設相反。
6. **不是 FEA，也不要假裝是。** 接觸步進（PhysX、Drake SAP／hydroelastic、Pinocchio 摩擦接觸）解的是衝擊與互補問題。那是模擬產品，會把碰撞網格、時間步、調參變成主工程。

v1 的正確模型：**關節圖 + 廣義座標 q + 正向（必要時逆）運動學 + 寫 Xform。** 接觸最多做成「步進後用 `brep_relationship`／距離做靜態干涉報告」，不回饋力。

### 6.3 能出貨的運動 vs 不能承諾的

**第 5 期可以承諾**

- 元件樹；剛性組（Fusion Rigid / Rigid Group ≈ `PhysicsFixedJoint`／焊死）
- 開鏈 Revolute／Slider，含上下限
- Drive：對一個主動關節掃 `targetPosition`（角度或位移），其餘由 FK 決定
- 結果寫回 USD Xform，viewport 重鑲嵌各 `BrepArray`
- 同一檔可被 Omniverse 當 UsdPhysics 資產打開（播放行為取決於對方是否跑 PhysX，我們不依賴）

**第 5 期只能當加項或明講限制**

- 閉環（四連桿）：Pinocchio 有例，但不保證 CAD 級收斂與欠／過約束診斷
- Cylindrical／Pin-Slot／Planar／Ball：UsdPhysics 可用 D6 或 Spherical 近似；Pinocchio 有對應關節型，但 Fusion 的「關節原點對齊」UI 仍要自建
- Motion link（轉一圈對應滑一段）：應用層比例，不是核

**第 5 期不承諾**

- 接觸集、碰撞回應、堆疊、摩擦、彈性碰撞
- 重力下的動態、馬達扭矩、穩定時間步
- 對任意中間零件做「按住拖、全圖重解」且永遠有唯一解（那是 3D DCM 級幾何 solver）
- FEA、柔體、間隙、公差堆疊

### 6.4 主路徑與備援

**主路徑：UsdPhysics 作者 + Pinocchio 開鏈 FK**

1. 零件仍是 usd-brep `SmBrep`／`BrepArray`。
2. 關節寫成 UsdPhysics prim（`body0`／`body1`、local pose、axis、limit）。驅動目標寫在 `PhysicsDriveAPI` 的 `targetPosition`（我們讀這個數，**不執行**彈簧力公式）。
3. 解析成 Pinocchio `Model`（revolute → `JointModelR*`，slider → `JointModelP*`，rigid → 固定配置）。
4. 使用者 Drive 時改 `q`，呼叫 `pinocchio.forwardKinematics(model, data, q)`，把各 joint placement 寫回元件 Xform。
5. 需要時再跑靜態干涉查詢，不步進接觸。

這樣檔案是 USD-native，求解器是運動學，之後若要在 Omniverse 播同一檔，不必改作者格式。

**備援：Drake MultibodyPlant（只做運動學）**

若閉環或「同時驅動兩個關節 + 鎖其餘」在 Pinocchio 逆幾何裡不穩，改用 `MultibodyPlant`：`AddJoint`／`WeldFrames`、`SetPositions`、`CalcRelativeTransform`，必要時 `InverseKinematics`。**不要**為了 v1 接 SceneGraph 接觸。Drake 較重，當第二實作，不當預設依賴。

**不選為 v1 主求解器**

- 只用 PhysX 步進：錯模型（力 vs 參數）。
- 只用 SolveSpace／3D DCM：對不齊 UsdPhysics，GPL／商業授權另案。若第 3 期草圖已嵌 SolveSpace 2D，3D 組裝可當實驗，不要取代關節 schema。

### 6.5 對 Fusion 關節型的對照（第 5 期）

| Fusion（[Joint reference](https://help.autodesk.com/cloudhelp/ENU/Fusion-Assemble/files/GUID-448D0BF0-6CD8-4E2F-AF94-58BAB7F716EC.htm)） | UsdPhysics | Pinocchio v1 |
|---|---|---|
| Rigid | `PhysicsFixedJoint` | 固定／焊死 |
| Revolute | `PhysicsRevoluteJoint` + `DriveAPI(angular)` | `JointModelR*` |
| Slider | `PhysicsPrismaticJoint` + `DriveAPI(linear)` | `JointModelP*` |
| Cylindrical | D6 或共軸 revolute+prismatic | 兩個 1-DOF 關節 |
| Pin-Slot | D6 自訂軸 | 後期 |
| Planar | D6（兩平移+一旋轉） | `JointModelPlanar` 或後期 |
| Ball | `PhysicsSphericalJoint` | spherical／unaligned | 後期 |

---

## 7. 仍然在的硬骨頭

縮成「只做建模」之後，下面兩項**還在**，而且是第 1–3 期主路徑。關節是第 5 期第三顆求解器，沒有讓它們變輕。

### 7.1 草圖約束求解器

- usd-brep 沒有 2D solver，之後也不會因為我們只用 Design 工作區就長出來。
- 要另選一顆核：幾何約束 + 尺寸 + 變數 + 欠／過約束。這是數值與 UX 問題，不是把 `create_rectangle` 畫上螢幕。
- 草圖必須活在自己的平面座標系，再把結果變成核吃的 3D 曲線。投影邊、斷面輪廓會倒逼「從 B-Rep 邊生成曲線」——核有相交／投影，沒有草圖語意。
- 第 1 期可以先出無約束輪廓；**第 3 期之前不能宣稱 Fusion 級草圖**。

### 7.2 特徵樹／時間軸

- Kernel 是破壞性的：布林消耗輸入、fillet 就地改、heal 可能改拓撲。沒有 rollback。
- 公開 `SmFeature` 不能當產品時間軸。`evaluate_csg_tree` 只覆蓋布林。
- 必須自建 DAG，並假設核會靜默失敗（可行性計畫：鏡像聯集丟半邊還回成功）。重播成功 = 幾何斷言通過，不是 API 回成功。
- 更難的是**選取持久化**：倒圓／布林後面的 ID 會變。USD 往返還會塌公差、改 trim。編輯迴圈必須留在 `SmBrep`；歷史裡存查詢，不存指標、不存 USD index。
- 第 2 期的巨集重播 ≠ Fusion 時間軸。真正的時間軸要等第 3 期草圖也成為樹節點。
- **第 5 期關節依賴這棵樹穩定**：零件重播後關節原點必須還找得到（面／軸查詢），否則機構和歷史脫鉤。

### 7.3 其他不會 magically 變輕的事

- 核正確性與單執行緒限制仍在；歷史重播會放大靜默 bug。
- 工作特徵圖、viewport、Undo 仍要自建。
- 關節是獨立的 3D 運動學問題，與 2D 草圖 solver 不是同一顆核。

---

## 8. 決策摘要

1. 範圍是 **Fusion Design 建模**，不是整個 Fusion。CAM／工程圖／協作／FEA 等已刪。
2. **組裝改為後期第 5 期（2026-10-13）：關節 + 驅動運動**。不進 MVP。
3. usd-brep 適合當實體／曲面核，不適合當 Design 工作區，也沒有關節 API。
4. 第一產品：無約束、單零件、直接／程式化建模。
5. 草圖 solver 與特徵樹仍是最大工程，必須排在關節之前。
6. 關節主路徑：**UsdPhysics 作者 + Pinocchio FK**；備援 Drake 運動學。v1 不上 PhysX／接觸動力學。

核與風險的完整證據見 [`fusion360-feasibility-plan.md`](fusion360-feasibility-plan.md)。關節公開文件見第 6 節連結。
