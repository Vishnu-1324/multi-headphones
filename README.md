# Multi Headphones

Play your Windows PC's audio on several headphones at the same time.

One device (the **source**) plays directly with no delay. The app captures that audio
and sends a copy to every other headphone you add, each with its own volume slider.

<p align="center"><img src="assets/logo.png" width="140" alt="Multi Headphones logo"></p>

## Features

- Mirror the source audio to as many extra output devices as you like
- Add and remove devices while it is running
- Per-device volume (0 to 150%) and on/off switch
- Pick the source device inside the app
- Live level meter and a status dot for every device
- Dark and light theme, built-in "How to use" guide

## Download

Download [`release/MultiHeadphones.exe`](release/MultiHeadphones.exe) (click the file, then the
download button). No Python needed.
Some antivirus programs flag PyInstaller apps; choose "Run anyway" if that happens.

## Run from source

Requires Windows 10/11 and Python 3.10+.

```
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python multi_headphones_gui.py
```

## Build the exe

```
venv\Scripts\activate
build_exe.bat
```

The exe is created at `dist\MultiHeadphones.exe`.

## How to use

1. Connect all your headphones to the PC.
2. Set your main headphone as the Windows default output
   (Settings > System > Sound > Output), then press **Use default** in the app.
3. Press **+ Add device** and add the other headphones.
4. Press **Start** and play something.

The app has a full step-by-step guide under **How to use**.

## How it works

The app records the source device with WASAPI loopback (via the
[`soundcard`](https://github.com/bastibe/SoundCard) library) and sends each audio
block to a separate playback thread for every added device.

## Known limits

- Windows only.
- Bluetooth headphones add their own delay (roughly 100 to 250 ms), so copies play a
  little later than a wired source.
- Several Bluetooth headphones on one laptop adapter may stutter. Three or more is
  often too much for a built-in adapter.
- The app cannot change the Windows default output. Set it in Windows sound settings.
- Do not mute the source device, or the copies may go silent.

## License

MIT. See [LICENSE](LICENSE).
