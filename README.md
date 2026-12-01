# 豆豆 - 交互桌面小狗

一个使用 Python + PySide6 实现的交互式桌面宠物。小狗悬浮在桌面上，支持拖拽、抚摸、投喂、中文指令、状态查看、真实狗叫以及整点喝水提醒。

## 主要功能

### 桌面交互

- 透明无边框窗口，支持置顶显示
- 可拖拽到屏幕任意位置，松手后停留在当前位置
- 单击摸头，出现爱心动画
- 无按键来回移动鼠标，识别为连续抚摸并提升好感度
- 双击可叫醒睡觉中的小狗
- 右键菜单支持投喂、状态查看、尺寸调整、声音和提醒开关
- “下达指令”和“查看状态”窗口默认显示在小狗头顶并自动避让屏幕边缘

### 指令

支持“坐下 / 伸懒腰 / 散步 / 停下 / 睡觉 / 叫醒 / 回到右下角 / 投喂 / 叫一个 / 你好”等中文指令。

### 状态机

- `Idle`：待机，包含站立、坐下、踱步和伸懒腰
- `Walk`：在屏幕内随机游走，到达边缘自动转向
- `Sleep`：无交互一段时间后趴下睡觉，显示 Zzz 动画
- `Hungry`：饱食度低于阈值时出现骨头气泡
- `Happy`：摸头、投喂后跳跃、摇尾巴并出现爱心
- `Drag`：拖拽期间拥有最高优先级

程序不会轮询全局鼠标位置，也不会因短时间不理小狗而主动追逐鼠标，避免干扰正常电脑工作。

### 数值系统

- 好感度
- 饱食度
- 精力值
- 心情值

数值会随时间衰减，睡眠会恢复精力；好感度和饱食度变化会影响互动反馈。所有数值都会持久化到本地 JSON 文件。

### 喝水与休息提醒

- 每天 09:00 至 18:00 的每个整点提醒
- 小狗先移动到屏幕中央，再弹出提醒
- 显示喝水和休息文字，并播放狗叫
- 只有点击“我已喝水并休息”才能关闭
- 未确认前窗口保持置顶并定期再次提示
- 确认记录会持久化，避免同一整点重复提醒
- 可通过右键菜单独立开启或关闭

### 声音

互动内容通过气泡显示，声音使用本地犬吠录音，不调用任何人声语音服务。真实狗叫音频来源于 Mixkit 的 “Dog barking twice”（资源 177），已转换为 16 位单声道 PCM WAV。

## 项目结构

```text
main.py                 # 程序入口
pet_window.py           # 桌面窗口、鼠标手势、菜单、弹窗、狗叫
pet_state_machine.py    # Idle / Walk / Sleep / Hungry / Happy / Drag 状态机
pet_stats.py            # 四项数值、时间衰减、离线衰减、JSON 持久化
pet_settings.py         # 小狗尺寸和提醒开关
dog_animation.py        # QPainter 小狗姿态、尾巴、睡眠、爱心和特效
water_reminder.py       # 整点提醒调度、强制确认窗口和确认记录
assets/dog_bark.wav     # 本地犬吠音频
requirements.txt        # Python 依赖
test_pet.py             # 自动化测试
启动小狗.bat             # Windows 启动脚本
```

## 环境要求

- Python 3.10 或更高版本
- PySide6 6.8 至 6.x
- Windows、macOS 或 Linux（当前 Windows 体验最完整）

## 从源码运行

### Windows

```bat
python -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
python main.py
```

也可以双击：

```text
启动小狗.bat
```

### macOS / Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
python main.py
```

`启动小狗.bat` 仅适用于 Windows，Mac 和 Linux 请直接执行 `python main.py`。

## 运行测试

```bash
python -m unittest -v test_pet.py
```

测试覆盖：

- 数值边界、衰减、睡眠恢复和 JSON 持久化
- 状态转换和拖拽优先级
- 整点提醒边界、去重、强制确认和开关持久化
- 小狗尺寸缩放、屏幕边缘避让和位置持久化
- 弹窗置顶、小狗头顶定位和输入框可用性
- 所有状态与待机动作绘制
- 真实犬吠音频格式检查

## 构建 Windows 独立程序

安装 PyInstaller 后执行：

```bat
pip install pyinstaller
pyinstaller --noconfirm --clean --onefile --windowed ^
  --name DouDou ^
  --add-data "assets;assets" ^
  main.py
```

生成文件位于：

```text
dist\DouDou.exe
```

现有的 Windows EXE 不能直接运行在 macOS 上；如需 Mac 独立程序，需要在 Mac 上重新安装依赖并使用 PyInstaller 构建。

## 本地数据

Windows 默认保存位置：

```text
%LOCALAPPDATA%\DouDouPet\pet_stats.json
%LOCALAPPDATA%\DouDouPet\window_settings.json
%LOCALAPPDATA%\DouDouPet\reminders.json
```

分别保存四项数值、窗口与提醒偏好、已确认的整点提醒。数据使用原子写入，文件损坏时自动回退到默认值。

## 跨平台注意事项

- 核心 Python 与 PySide6 代码没有依赖 Windows API。
- Windows 使用 Microsoft YaHei UI 字体；其他系统通常会自动回退到本地中文字体。
- macOS 目前会暂时把数据保存到用户目录下的 `DouDouPet`；更规范的位置是 `~/Library/Application Support/DouDouPet`。
- Qt Multimedia 的音频后端在不同系统上可能不同；如果 Mac 首次运行没有声音，可以先关闭“狗叫声音”，不影响其他功能。

## GitHub

```text
https://github.com/1006685929/doudou-desktop-pet
```
