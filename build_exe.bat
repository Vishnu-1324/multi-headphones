@echo off
rem Run this inside the project's virtual environment (see steps in the chat).
if not exist help_images mkdir help_images
if not exist help_images\README.txt echo Put step screenshots here> help_images\README.txt
pip install pyinstaller customtkinter pillow
pyinstaller --onefile --noconsole --name MultiHeadphones --icon assets\app_icon.ico --collect-submodules soundcard --collect-all customtkinter --add-data "help_images;help_images" --add-data "assets;assets" multi_headphones_gui2.py
echo.
echo Done. Your exe is at dist\MultiHeadphones.exe
pause
