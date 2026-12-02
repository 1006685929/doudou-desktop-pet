# 豆豆 - 交互桌面小狗

一个使用 Python + PySide6 实现的交互式桌面宠物。小狗悬浮在桌面上，支持拖拽、抚摸、投喂、点击式中文指令、状态查看、真实狗叫以及整点喝水提醒。

## 主要功能

### 桌面交互

- 透明无边框窗口，支持置顶显示
- 可拖拽到屏幕任意位置，松手后停留在当前位置
- 单击摸头，出现爱心动画
- 轻摸时豆豆会抬头、眯眼和轻蹭。无按键来回移动鼠标可连续抚摸，尾巴会摇得更快，停手后豆豆会慢慢睁眼
- 双击可叫醒睡觉中的小狗
- 右键菜单支持投喂、状态查看、尺寸调整、声音和提醒开关
- “下达指令”和“查看状态”窗口默认显示在小狗头顶并自动避让屏幕边缘

### 指令

右键选择“下达指令”，点击动作即可执行。支持坐下、伸懒腰、散步、睡觉、回到右下角、投喂、叫一个、握手、捡球和摇尾巴。豆豆站着或坐着待机时会摇尾巴，偶尔歪一下头，坐着时也会打哈欠。坐下后同一按钮会显示“站起来”。散步中会显示“停止散步”，睡着时会显示“叫醒”。

点“捡球”后，豆豆会先压低身子，再追上球，叼回出发位置、放下球，再坐着摇尾巴。球落稳后，鼠标移上去会高亮，点击即可再扔一次，也可以用“停止散步”结束这一轮。坐着待机一段时间后，豆豆偶尔会把球推到身边邀请你玩，没人点击就会把球收回。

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

### 成长档案

- 右键打开“查看状态”，可查看年龄、陪伴天数、等级、距离升级所需经验和最近里程碑。
- 首次启用成长档案当天是陪伴第 1 天。每经过 7 个自然日折算为 1 个豆豆月，12 个豆豆月折算为 1 个豆豆年。
- 抚摸可获得 1 点经验，每天最多 10 点。有效投喂可获得 3 点经验，每天最多 9 点。每累计 30 点经验升一级。
- 抚摸和投喂会显示实际数值变化。每次主动投喂都计入累计次数，饱食度至少增加 1 点才可获得经验。同一段连续抚摸会合并好感度反馈，升级时会出现爱心提示。
- 达到 Lv. 2 后，指令面板解锁“握手”。点击后豆豆会抬爪摇一摇，再坐好。
- 成长数据通过 Python 自带的 SQLite 保存在本地，已有宠物数值继续从原存档读取。

### 喝水与休息提醒

- 默认每天 09:00 至 18:00 的每个整点提醒。右键打开“喝水提醒设置”可选择星期和时段。
- 小狗先移动到屏幕中央，再弹出提醒
- 显示喝水和休息文字，并播放狗叫
- 可点击“我已喝水并休息”确认，或延后 5 / 10 分钟。延后期间暂停声音和弹窗。
- 提醒窗口在等待确认或延后时保持置顶，并定期再次提示。确认或延后后，小狗回到提醒前的位置。
- 确认记录会持久化，避免同一整点重复提醒
- 可通过右键菜单独立开启或关闭

### 声音

右键打开“声音”，可切换“全部开启”“仅提醒”或“静音”。设置会在重启后保留。吃东西时播放咀嚼声，刚入睡时播放一次轻呼噜，主动叫醒时播放哈欠声，升级时播放两音提示。输入“叫一个”和喝水提醒弹出时会播放犬吠，等待确认期间的重复提示使用气泡和弹窗。

所有音效均在本地播放。咀嚼声、呼噜声和哈欠声经过裁剪和淡入淡出处理，升级提示为合成双音。

- 犬吠，Sadiquecat 的 “Dog bark 2”，CC0。[录音来源](https://freesound.org/people/Sadiquecat/sounds/850823/)
- 咀嚼，Ivelina Ivanova 录制，经 digital.arts.MA 发布，CC0。[录音来源](https://freesound.org/people/digital.arts.MA/sounds/626223/)
- 哈欠，qubodup 的 “Dog Yawning”，CC0。[录音来源](https://freesound.org/people/qubodup/sounds/826022/)

- 呼噜，alexdecastro 的 “Snoring dog”，CC0。[录音来源](https://freesound.org/people/alexdecastro/sounds/709430/)

## 皮肤

右键豆豆或托盘图标，打开「皮肤」，可在「蓝灰法斗」和「原版豆豆」之间切换。蓝灰法斗是默认皮肤。选择会保存，切换时保留宠物数值、等级和位置。

## 项目结构

```text
main.py                 # 程序入口
pet_window.py           # 桌面窗口、鼠标手势、菜单、弹窗、狗叫
pet_state_machine.py    # Idle / Walk / Sleep / Hungry / Happy / Drag 状态机
pet_stats.py            # 四项数值、时间衰减、离线衰减、JSON 持久化
pet_growth.py           # SQLite 成长档案、经验等级和里程碑
pet_settings.py         # 小狗尺寸和提醒开关
dog_animation.py        # 姿态图切换、轻微动态、睡眠、爱心和特效
assets/doudou_pose_*.png # 豆豆透明背景角色姿态图
water_reminder.py       # 整点提醒调度、强制确认窗口和确认记录
assets/*.wav            # 犬吠、咀嚼、哈欠及升级音效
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
- 整点提醒边界、去重、延后及设置持久化
- 成长档案、年龄换算、经验上限和互动反馈
- 小狗尺寸缩放、屏幕边缘避让和拖拽位置
- 弹窗置顶、小狗头顶定位和点击指令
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

## 构建 macOS 应用

在 Mac 上按前面的步骤创建虚拟环境并安装项目依赖，然后在项目目录中执行：

```bash
python -m pip install pyinstaller
python -m PyInstaller --noconfirm --windowed --onedir \
  --name DouDou --osx-bundle-identifier com.workbuddy.doudou \
  --add-data "assets:assets" main.py
```

在 Finder 中双击 `dist/DouDou.app` 即可启动。应用的处理器架构取决于构建时使用的 Python 和 PySide6。

## 本地数据

Windows 默认保存位置：

```text
%LOCALAPPDATA%\DouDouPet\pet_stats.json
%LOCALAPPDATA%\DouDouPet\window_settings.json
%LOCALAPPDATA%\DouDouPet\reminders.json
%LOCALAPPDATA%\DouDouPet\growth.sqlite3
```

分别保存四项数值、窗口与提醒偏好、已确认的整点提醒，以及成长档案。延后提醒保留到本次程序退出。

## 跨平台注意事项

- 核心 Python 与 PySide6 代码没有依赖 Windows API。
- Windows 使用 Microsoft YaHei UI 字体；其他系统通常会自动回退到本地中文字体。
- macOS 目前会暂时把数据保存到用户目录下的 `DouDouPet`；更规范的位置是 `~/Library/Application Support/DouDouPet`。
- Qt Multimedia 的音频后端在不同系统上可能不同；如果 Mac 首次运行没有声音，可以先在“声音”菜单中选择“静音”，不影响其他功能。

## GitHub

```text
https://github.com/1006685929/doudou-desktop-pet
```
