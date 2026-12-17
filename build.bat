@echo off
chcp 65001 >nul
echo ==========================================
echo  Coating Path Generator - Build Script
echo ==========================================
echo.

python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found. Please install Python 3.10+.
    pause
    exit /b 1
)

echo [1/2] Installing dependencies...
pip install matplotlib numpy pillow pyinstaller -q

echo [2/2] Building EXE (--onefile --noconsole)...
python -m PyInstaller --onefile --noconsole ^
    --name CoatingPathGenerator_Tk ^
    --hidden-import matplotlib.backends.backend_tkagg ^
    --hidden-import PIL._tkinter_finder ^
    --hidden-import tkinter ^
    --hidden-import tkinter.ttk ^
    --hidden-import tkinter.filedialog ^
    --hidden-import tkinter.messagebox ^
    --hidden-import tkinter.simpledialog ^
    main_gui_tkinter.py

if exist "dist\CoatingPathGenerator_Tk.exe" (
    echo.
    echo ==========================================
    echo  BUILD OK: dist\CoatingPathGenerator_Tk.exe
    echo ==========================================
) else (
    echo.
    echo  BUILD FAILED - check the errors above.
)
pause
