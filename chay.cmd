@echo off
rem Chay TOAN BO (AI Company + website chay thu) bang mot lenh. Bam dup tep nay, hoac go:
rem   chay.cmd           khoi dong
rem   chay.cmd dung      dung (giu du lieu)
rem   chay.cmd nhat-ky   xem nhat ky
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0chay.ps1" %*
set "LOI=%ERRORLEVEL%"
rem Bam dup (cua so tu dong khi xong): dung lai de doc ket qua
echo %cmdcmdline% | find /i "%~nx0" >nul && pause
exit /b %LOI%
