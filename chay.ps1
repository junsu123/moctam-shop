# CHẠY TOÀN BỘ trên máy Windows bằng một lệnh: AI Company (trang quản trị AI) + website chạy thử, tự nối với nhau.
# Thường không gọi trực tiếp tệp này: bấm đúp chay.cmd, hoặc gõ  chay.cmd  /  chay.cmd dung  /  chay.cmd nhat-ky
param([ValidateSet("chay", "dung", "nhat-ky")][string]$Lenh = "chay")
# "Continue": PowerShell 5.1 biến dòng stderr của lệnh ngoài thành lỗi khi để "Stop". Kiểm tra $LASTEXITCODE thủ công.
$ErrorActionPreference = "Continue"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Set-Location $PSScriptRoot

function Buoc($m) { Write-Host ""; Write-Host ("▸ " + $m) -ForegroundColor White }
function Dung($m) { Write-Host ""; Write-Host ("✘ " + $m) -ForegroundColor Red; exit 1 }
function NgauNhien([int]$soByte) {
    $b = New-Object byte[] $soByte
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($b); $rng.Dispose()
    return ([System.BitConverter]::ToString($b) -replace "-", "").ToLower()
}
function GhiTep($duongDan, [string[]]$dong) {
    [System.IO.File]::WriteAllLines((Join-Path $PSScriptRoot $duongDan), $dong, (New-Object System.Text.UTF8Encoding($false)))
}
function SanSang($url) {
    try { return (Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3).StatusCode -eq 200 } catch { return $false }
}

# ------------------------------------------------------------- Docker
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Dung "Chưa cài Docker Desktop. Tải ở https://www.docker.com/products/docker-desktop/ , cài xong khởi động lại máy rồi chạy lại chay.cmd."
}
cmd /c "docker info >nul 2>&1"
if ($LASTEXITCODE -ne 0) {
    $dd = Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe"
    if (Test-Path $dd) {
        Write-Host "Đang mở Docker Desktop (chờ tối đa 3 phút)..."
        Start-Process $dd
        for ($i = 0; $i -lt 60; $i++) { Start-Sleep -Seconds 3; cmd /c "docker info >nul 2>&1"; if ($LASTEXITCODE -eq 0) { break } }
    }
    if ($LASTEXITCODE -ne 0) { Dung "Docker chưa chạy. Mở Docker Desktop, chờ biểu tượng cá voi chuyển xanh rồi chạy lại chay.cmd." }
}
$ver = (cmd /c "docker compose version --short 2>nul") -replace "^v", ""
if ($LASTEXITCODE -ne 0 -or -not $ver) { Dung "Thiếu Docker Compose v2. Cập nhật Docker Desktop rồi chạy lại." }
$p = "$ver".Split(".")
if ([int]$p[0] -lt 2 -or ([int]$p[0] -eq 2 -and [int]$p[1] -lt 20)) { Dung ("Docker Compose " + $ver + " quá cũ (cần 2.20 trở lên). Cập nhật Docker Desktop rồi chạy lại.") }

if ($Lenh -eq "dung") {
    & docker compose stop
    Write-Host "Đã dừng. Dữ liệu được giữ; chạy lại: chay.cmd" -ForegroundColor Green
    exit 0
}
if ($Lenh -eq "nhat-ky") { & docker compose logs --tail 100 -f; exit 0 }

# ------------------------------------------------------------- mật khẩu
Buoc "Mật khẩu và khóa"
$luc = Get-Date -Format "yyyy-MM-dd HH:mm"
if (-not (Test-Path "ai-company\.env")) {
    GhiTep "ai-company\.env" @("# Tạo tự động lúc $luc. Giữ bí mật; không đưa lên git.", ("AICO_DB_PASSWORD=" + (NgauNhien 24)), ("AICO_MASTER_KEY=" + (NgauNhien 32)))
    Write-Host "  • Đã tạo ai-company\.env. Chép tệp này ra nơi an toàn (vd USB riêng): mất AICO_MASTER_KEY thì phải nhập lại các secret." -ForegroundColor Yellow
} else { Write-Host "  • Giữ ai-company\.env" }
if (-not (Test-Path ".env")) {
    GhiTep ".env" @("# Website chạy thử (tạo tự động lúc $luc). Đổi cổng website: thêm dòng XUONG_PORT=8081", ("XUONG_DB_PASSWORD=" + (NgauNhien 24)))
    Write-Host "  • Đã tạo .env (mật khẩu CSDL website chạy thử)"
} else { Write-Host "  • Giữ .env" }
$cong = "8080"
$m = Select-String -Path ".env" -Pattern "^XUONG_PORT=(\d+)" | Select-Object -Last 1
if ($m) { $cong = $m.Matches[0].Groups[1].Value }

# ------------------------------------------------------------- khởi động
Buoc "Dựng và khởi động (lần đầu mất 5–10 phút để tải và build)"
& docker compose up -d --build
if ($LASTEXITCODE -ne 0) { Dung "docker compose báo lỗi. Xem chi tiết:  docker compose logs --tail 50" }

Buoc "Chờ hệ thống sẵn sàng"
$ok = $false
for ($i = 0; $i -lt 60; $i++) {
    if ((SanSang "http://127.0.0.1:3000/api/v1/health/ready") -and (SanSang "http://127.0.0.1:$cong/api/health")) { $ok = $true; break }
    Start-Sleep -Seconds 3
}
if ($ok) { Write-Host "  • Đã sẵn sàng" -ForegroundColor Green }
else { Write-Host "  • Chưa sẵn sàng sau 3 phút: trang quản trị vẫn mở để xem mục nào chưa chạy (chay.cmd nhat-ky)." -ForegroundColor Yellow }
$noi = cmd /c "docker compose logs --no-log-prefix connect-website 2>nul" | Select-Object -Last 1

Write-Host ""
Write-Host "✔ Đã chạy toàn bộ." -ForegroundColor Green
Write-Host "  Trang quản trị AI:  http://127.0.0.1:3000"
Write-Host "  Website chạy thử:   http://localhost:$cong   (quản trị: /admin · admin@xuong.local / Demo@12345, dữ liệu mẫu)"
if ($noi) { Write-Host "  Nối website:        $noi" }
Write-Host "  Dừng:               chay.cmd dung   (dữ liệu được giữ) · Nhật ký: chay.cmd nhat-ky"

# Lần đầu (chưa có tài khoản Owner): in mã thiết lập dùng một lần và mở thẳng trang thiết lập
$setup = cmd /c "docker compose exec -T backend python -m app.cli setup-token 2>nul"
if ($LASTEXITCODE -eq 0) {
    Write-Host ""
    Write-Host ($setup -join "`r`n") -ForegroundColor Cyan
    Write-Host "Giữ cửa sổ này mở trong lúc thiết lập." -ForegroundColor Cyan
    Start-Process "http://127.0.0.1:3000/thiet-lap"
} else {
    Start-Process "http://127.0.0.1:3000"
}
