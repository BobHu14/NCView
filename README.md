NC Viewer — NetCDF 快速浏览器（PyQt5 版）
面向海洋、气象数据的轻量级 Python 桌面工具。全程本地读取，不上传文件，不依赖在线地图，不修改原始文件。

1. 安装（Windows + Miniconda / Anaconda）
推荐使用独立环境，避免与原有科学计算环境的 Qt / Matplotlib 发生冲突。打开 Anaconda Prompt 或 Miniconda Prompt，进入解压目录（将路径替换为实际目录）：

conda create -n ncviewer_qt5 python=3.11 -y
conda activate ncviewer_qt5
cd /d D:\NCViewer_PyQt5
python -m pip install -r requirements.txt
python nc_viewer.py
也可以使用 conda-forge 安装依赖（与上面的 pip 安装二选一）：

conda install -c conda-forge pyqt matplotlib numpy xarray netcdf4 cftime -y
在 PyCharm 中选择 ncviewer_qt5 环境的 Python 解释器，直接运行 nc_viewer.py。run.bat 用于在已经激活 ncviewer_qt5 的命令行里启动。也支持 python nc_viewer.py "D:\data\sample.nc" 直接打开文件。首次安装需要联网，后续可离线使用。

2. 操作流程
点击“打开 NC 文件”，或将文件拖进窗口。
左侧变量列表显示变量、维度、形状、单位。支持筛选。
点击变量，左下角查看存储类型、解码类型、属性；其他标签显示文件全局属性和维度长度。
程序优先根据 CF standard_name、units、axis 和常见名称自动识别经纬度。也可以手动设置 X/Y。
上方维度框中选择其他维度的索引（从 0 开始）。例如 time=3、depth=2。读取后会显示对应坐标值（如果存在一维维度坐标）。
选择色标、预览分辨率，支持手动填写色标上下限、自动更新或手动绘图。
使用图形工具栏缩放、平移、复位；“导出图片”支持 PNG / PDF / SVG。
3. 数据支持
数据形态	默认效果
(lat, lon)	规则网格填色
(time, lat, lon)	时间索引切换
(depth, lat, lon)	深度索引切换
(time, depth, lat, lon)	时间和深度独立切换
(lon, time, depth, lat)	自动转置为绘图顺序
(time, y, x) + lon(y,x), lat(y,x)	曲线网格填色
(time, siglay, node) + lon(node), lat(node)	非结构网格散点预览
(time, siglay, nele) + lonc(nele), latc(nele)	非结构网格单元中心散点预览
一维、标量	折线或数值
非数值变量	元数据查看
未识别经纬度时，默认尝试最后两个非时间/深度维度作为坐标（可手动切换）；不保证此时的图是真实地理坐标图。曲线网格支持静态一维/二维坐标；动态多维经纬度、NetCDF-4 子组、三角网连接关系、地图投影/海岸线暂未实现。FVCOM sigma 层选择是层索引，不自动计算空间变化的真实物理深度。

4. 性能策略
元数据与绘图分离；不调用 Dataset.load() 读取整个数据集。
选择维度索引后先 isel，再读取当前切片。
400/800/1600 为单个空间轴的预览采样上限（规则网格可能比这个更小）；非结构网格使用点数上限。
缩减的是采样点数，不进行重网格插值。图形底部统计只代表当前预览切片。
CF 缺测值与 scale_factor/add_offset 由 xarray 解码；未使用 scale_factor/add_offset 打包的数据的 valid_range/valid_min/valid_max 也参与掩膜。
读取在单独的工作线程执行；快速切换索引时合并请求，防止积压过多绘图任务。文件 I/O 为串行，避免多个读取线程竞争。
每次切片重新打开文件并关闭，避免长期占用文件。实际速度受磁盘、文件压缩、HDF5 chunk 布局和坐标规模影响；未承诺固定秒数。旧版 xarray 可能会预读维度索引。
5. 测试数据与开发
demo/ 内附三个合成 NC 文件（非真实观测数据）：

ocean_demo.nc：海温 thetao（time=8, depth=6, latitude=91, longitude=121）、sst、sss、bathymetry。
curvilinear_demo.nc：二维经纬度曲线网格。
points_demo.nc：非结构网格散点和垂向层。
运行核心测试：python -m unittest -v test_core。重新生成演示数据：python make_demo.py。

文件	说明
nc_viewer.py	PyQt5 GUI、异步读取任务、Matplotlib 绘图
nc_core.py	元数据、坐标识别、切片、降采样
requirements.txt	安装依赖
make_demo.py	合成测试数据生成
test_core.py	核心读取模块自动测试
run.bat	启动脚本（已激活 Python 环境）
6. 打包 Windows EXE（PyInstaller）
在 Windows 64 位、Python 3.11 独立环境中，先确认 python nc_viewer.py 能正常运行。

python -m pip install -r requirements-build.txt
build_exe.bat
默认生成 dist\NCViewer\NCViewer.exe，需保留整个 dist\NCViewer 目录。若需要单文件，执行：

build_exe.bat onefile
生成 dist\NCViewer.exe。若程序启动闪退，可执行 build_exe.bat onedir debug 或 build_exe.bat onefile debug 保留控制台查看报错。

打包脚本显式选择 PyQt5，排除其他 Qt Python 绑定，收集 netCDF4、cftime、xarray 的依赖。首次安装依赖需联网；正常打包后的程序运行不依赖网络。Windows 下打包和目标机器运行仍需本地验证。不要将源码目录与已有 PySide6 工程混合，也不建议在同一 Python 环境中安装多个 Qt 绑定。

7. 迁移说明及验证情况
PySide6 替换为 PyQt5 5.15 系列；Signal 改为 pyqtSignal，异步回调使用 pyqtSlot。
QAction 移至 QtWidgets，Qt 枚举及事件循环调整为 Qt5 兼容接口。
Matplotlib 使用 backend_qt5agg，启动时明确 QT_API=pyqt5，并启用高 DPI 支持。
nc_core.py、原有界面布局、绘图逻辑和三个演示文件保留。
7 项核心读取测试全部通过；所有 Python 文件通过语法编译。
当前 Linux 验证环境未安装 PyQt5 和 netCDF4，因此没有运行实际 GUI，也没有验证 Windows 打包及 NetCDF-4/HDF5 后端。核心测试使用环境已有 NetCDF 后端。
