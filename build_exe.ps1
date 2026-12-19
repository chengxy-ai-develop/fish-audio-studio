# 一键打包 Fish Audio Studio 为独立 Windows 桌面应用 (.exe)
# 运行前请先安装: pip install -r requirements.txt

$ErrorActionPreference = "Stop"

Write-Host "正在使用 PyInstaller 打包 Fish Audio Studio..." -ForegroundColor Cyan

pyinstaller `
  --noconfirm `
  --clean `
  --windowed `
  --name "FishAudioStudio" `
  --add-data "fish_audio_app\web_ui;fish_audio_app\web_ui" `
  fish_studio.py

Write-Host "打包完成！可执行文件位于: dist\FishAudioStudio\FishAudioStudio.exe" -ForegroundColor Green
