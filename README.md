# 海洋数据工坊 · Ocean Data Studio

面向海洋观测的中文绘图工作台。用同一套界面读取时间序列、剖面、轨迹与格点场；桌面版在 Windows 本机运行，网页版由自己的服务器运行。两种方式都不会修改输入文件。内置测量数据均为模拟样例，不是现场观测。

## 从一个例子开始

登录后点 **打开模拟潜标断面**，即可看到 96 个时次、26 个深度层的温度断面。转到 **统计** 计算全场或选区的平均值、中位数、标准差及中央 90% / 95% 分位区间。切换 **变量** 查看维度、单位和预览，更改温度、盐度、经纬度等变量的角色；压力不默认当作深度。

### Windows 用户

在仓库 **Actions → Build and verify → 最近一次成功运行 → Artifacts** 下载 Windows 构建。只有验证和打包通过的运行才会有完整的安装包和便携包。这是开发版产物，不是带数字签名的正式发行版。

- 安装版：解压下载的 Actions artifact 后运行 `OceanDataStudio-0.1.0-Windows-x64-Setup.exe`。
- 便携版：再完整解压 `OceanDataStudio-0.1.0-Windows-x64-portable.zip` 后双击文件夹中的 `OceanDataStudio.exe`，不可单独移动 EXE。
- 要求 Windows x64，安装 Microsoft Edge **WebView2 Runtime**。如果缺少 Runtime，程序会明确提示并退出。无网电脑需预先准备微软官方 **x64 Evergreen Standalone Installer（完整离线版）**。安装包不内置 WebView2，不使用在线 bootstrapper 冒充离线安装。桌面主程序、前端、样例和底图离线运行，不需要 Node 或 Python。图形窗口交互和下载仍需在目标 Windows 上实测。
- 自行构建：使用 Python 3.12 x64、Node 20+ 和 Inno Setup 6；在项目根目录依次执行 `npm ci --ignore-scripts`、`npm run assets`、`powershell -ExecutionPolicy RemoteSigned -File scripts/build-windows.ps1`。构建过程需要下载依赖，运行已经构建好的程序不需要。

### 开发或自托管

发布源码 ZIP 已带本地前端资源和模拟数据；Git 仓库保持精简，初次获取后先执行前两条命令准备离线资源。

```sh
npm ci --ignore-scripts
npm run assets
python3.12 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python scripts/make_samples.py
# 设置一个自己选择的随机口令（至少 12 字符），不要将它提交到仓库。
read -rs -p '访问口令: ' OCEAN_PASSWORD; echo; export OCEAN_PASSWORD
python -m ocean
```

打开 http://127.0.0.1:8765 。Windows PowerShell 中用 `.venv\Scripts\python.exe` 代替虚拟环境的 python，用 `$env:OCEAN_PASSWORD` 设置环境变量。不要直接双击 index.html，数据解析和导出需要本地服务。

**Docker :** 设置 `OCEAN_PASSWORD` 后运行 `docker compose up --build`；首次构建联网，镜像构建好后不依赖 CDN。默认仅映射到主机回环地址，**不会自动部署到公网**。需要对外提供服务时，应自行配置限流、TLS 反向代理、`OCEAN_HOSTS=你的域名` 和 `OCEAN_HTTPS=1`，通过认证后再接收文件。运行单 worker；浏览器使用独立临时数据目录、HttpOnly 同站 Cookie，闲置一小时清理；登出立即清空。当前为访问口令模式，不是多人组织账号系统，不适合无审核公开收数。

## 文件、绘图与统计

| 功能 | 当前支持 |
|---|---|
| 输入 | NetCDF classic / NetCDF4（含 groups、单位、填充值、比例与偏移），普通 MAT、MATLAB v7.3 常见数值结构及引用，TXT/CSV/TSV，Excel XLS 与 XLSX（多工作表） |
| 数据浏览 | 变量名称、可编辑的识别角色、单位、维度和形状；原始变量名称不覆盖；前 48 个选区数值预览 |
| 选区 | 每个维度索引（从 0 起、终点不含）、步长，可追加一个一维坐标的物理值/日期区间（含端点）。多维变量可把无关轴切到一项 |
| 时间 | CF 数字时间及非公历日历、ISO 文本、Unix 秒/毫秒、MATLAB datenum、Excel 1900/1904。数字基准不明时不猜；原时区不明不强转。日期页给出典型/最大间隔、倒序和长间隔 |
| 统计 | 有效/缺测/总数、均值、中位数、极值、总体标准差、中央 90% / 95% 的上下界和区间内样本均值，以及自选百分位。分位数采用线性法、端点含在内；不是均值置信区间 |
| 绘图 | 折线、散点、深度剖面、温盐图、时间–深度填色、等值线、地理分布、轨迹、流矢量。区域图内置 Natural Earth 等经纬海岸线，无外部瓦片 |
| 参数与导出 | 坐标映射、色带、标题/轴标题、深度向下、矩阵转置、矢量比例、保存浏览器版式模板、导出完整参数 JSON；Matplotlib PNG、选区 CSV / Excel |
| 缺测 | 声明的 NC 填充值自动遮罩，另可手工声明哨兵值；不把普通极值当缺测，不插值生成观测。时间图遇超过典型间隔 3 倍的空档留白；选区、时间换算、填充值和统计均为只读处理 |

### 使用边界

- 服务端单文件上传上限 32 MiB、每会话 10 文件 / 96 MiB。NC 按所选切片读取；常规 MAT、文本和表格需要在内存中解码。单次选区 100 万值、交互图最多 15 万点、日期转换 10 万条、选区文件导出 25 万行。超限时显式提示；不自动抽样做统计。
- MATLAB 复杂对象、表、稀疏数组、超大的嵌套引用、曲线坐标网格、任意多文件拼接和遥感瓦片不在本版范围。TXT/CSV 需含表头。缺失日期不会被推测。Excel 1900 系统的虚构日期（序号 60）标为无效。
- PNG 为基于同一数据与配置的静态重绘，不承诺与交互图像素相同。矢量的方向和展示比例是坐标平面上的示意，不代表地理距离积分；地理图不是导航用途。PNG 若使用自定义中文标题，主机需要可用的 CJK 字体。压力转米、速度单位改变都不默认执行。
- 在线访问口令不是多租户鉴权；请只给受信任使用者。普通 MAT/XLS 等二进制解析依赖第三方库；部署时启用容器资源限制。原始文件和会话不做云同步。

## 验证

```sh
pip install -r requirements-test.txt
python -m unittest discover -s tests -v
```

端到端脚本 `scripts/browser_smoke.py` 使用 Playwright 和已安装的 Chromium（可通过 `CHROME_BIN` 指定），经实际网页入口验证登录→模拟 NC→断面图/PNG→TXT 缺测规则与统计→Excel→退出，并检查页面没有外站请求。纸面比较不是测试。构建记录见 Actions；可运行工作流按需复核，不自动发布 Release。

前端及底图的第三方许可见 `THIRD_PARTY.md`。源数据均由本仓库的确定性生成器制作，不包含项目实测文件。
