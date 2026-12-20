# PX VirtualPad

Turn almost any gamepad into a virtual **PlayStation 4 (DualShock 4)** or **Xbox 360** controller, or into **keyboard + mouse** input, so every game recognizes it.

[العربية](#العربية)

## Features

- Virtual DualShock 4 / Xbox 360 pad, or keyboard + mouse output
- Up to 4 players
- Click-to-map editor: click a control on the picture, then pick its source or press Detect
- Layout export / import
- Stick Drift Fix per player (dead zones, smoothing, response curve)
- Option to hide the real controller from games (needs HidHide, optional)
- Tray icon with quick commands, optional start with Windows
- Automatic update check from GitHub

## Install

1. Go to the [Releases](../../releases/latest) page.
2. Download `PX_VirtualPad_Setup.exe`.
3. Run it and press Next, Next, Finish.

The setup installs the virtual gamepad driver (ViGEmBus) for you if it is missing.

> Windows may show an "Unknown publisher" warning the first time because the installer is not code-signed. Choose **More info** then **Run anyway**.

## Requirements

- Windows 10 or 11 (64-bit)
- A gamepad connected to the PC

## Updates

The program checks this repository for a newer release (Settings, Updates). When one exists, press **Download & install** and the setup wizard opens. Your settings are kept.

## Build from source

Install Python 3.12, put these files in one folder and run `build_exe_v1.bat`:

`px_virtualpad_v1.py`, `build_exe_v1.bat`, `setup_v1.iss`, `px_icon.ico`

The installer appears in `installer_output\PX_VirtualPad_Setup.exe` (needs Inno Setup 6, the script tries to install it with winget).

---

<a name="العربية"></a>
## العربية

حوّل أي دراع تقريبًا إلى دراع **PlayStation 4 (DualShock 4)** أو **Xbox 360** وهمي، أو إلى كيبورد وماوس، بحيث تتعرف عليه كل الألعاب.

### المميزات

- دراع DualShock 4 أو Xbox 360 وهمي، أو إخراج كيبورد وماوس
- حتى 4 لاعبين
- محرر بالضغط على الصورة: اضغط على زر في الدراع ثم اختر مصدره أو اضغط Detect
- تصدير واستيراد الـ Layouts
- Stick Drift Fix لكل لاعب لضبط الديدزون والنعومة ومنحنى الاستجابة
- خيار إخفاء الدراع الأصلي عن الألعاب (يحتاج HidHide، اختياري)
- أيقونة في الـ Tray بأوامر سريعة، وخيار التشغيل مع ويندوز
- فحص تحديثات تلقائي من GitHub

### التثبيت

1. افتح صفحة [Releases](../../releases/latest).
2. نزّل ملف `PX_VirtualPad_Setup.exe`.
3. شغّله واضغط Next ثم Next ثم Finish.

الـ Setup بيثبّت درايفر الدراع الوهمي (ViGEmBus) لوحده لو مش موجود.

> ممكن يظهر تحذير "Unknown publisher" من ويندوز أول مرة لأن الـ Setup غير موقّع رقميًا. اختر **More info** ثم **Run anyway**.

### المتطلبات

- Windows 10 أو 11 (64 بت)
- دراع متوصّل بالجهاز

### التحديثات

البرنامج بيفحص الريبو ده عن نسخة أحدث (من Settings ثم Updates). لو فيه نسخة جديدة اضغط **Download & install** وهيفتح الـ Setup، وإعداداتك بتفضل زي ما هي.
