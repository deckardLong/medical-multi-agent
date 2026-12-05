# Chạy backend AURELIA trên máy này và mở API ra Internet (miễn phí):
#   powershell -ExecutionPolicy Bypass -File scripts\start-public.ps1                      # Tailscale Funnel (mặc định)
#   powershell -ExecutionPolicy Bypass -File scripts\start-public.ps1 -Tunnel cloudflare   # Cloudflare Quick Tunnel
# Dừng: scripts\stop-public.ps1
#
# - Tailscale Funnel: URL CỐ ĐỊNH https://<tên-máy>.<tailnet>.ts.net → chỉ cần đặt VITE_API_BASE trên Vercel MỘT lần.
#   Cần cài Tailscale + đăng nhập + bật Funnel cho tailnet (lần đầu), xem docs/DEPLOY.md.
# - Cloudflare Quick Tunnel: không cần tài khoản nhưng URL ĐỔI mỗi lần chạy → phải sửa VITE_API_BASE và Redeploy.
param([ValidateSet("tailscale", "cloudflare")][string]$Tunnel = "tailscale")
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$logs = Join-Path $root "logs"
New-Item -ItemType Directory -Force $logs | Out-Null

function Find-Exe([string]$name, [string]$fallback, [string]$install) {
    $exe = (Get-Command $name -ErrorAction SilentlyContinue).Source
    if (-not $exe -and (Test-Path $fallback)) { $exe = $fallback }
    if (-not $exe) { throw "Chưa cài $name`: $install" }
    return $exe
}
# Windows PowerShell 5.1 + ErrorActionPreference=Stop: chương trình ngoài ghi gì ra stderr (vd `docker info` khi Docker
# Desktop chưa bật) là thành lỗi dừng script. Chạy chúng qua hàm này và chỉ xét mã thoát.
function Invoke-Native([scriptblock]$cmd) {
    $old = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try { & $cmd } finally { $ErrorActionPreference = $old }
}
function Test-Docker { Invoke-Native { docker info *> $null }; return $LASTEXITCODE -eq 0 }

if ($Tunnel -eq "tailscale") {
    $tailscale = Find-Exe "tailscale" "C:\Program Files\Tailscale\tailscale.exe" `
        "winget install --id Tailscale.Tailscale (rồi đăng nhập), hoặc chạy lại với -Tunnel cloudflare"
} else {
    $cloudflared = Find-Exe "cloudflared" "C:\Program Files (x86)\cloudflared\cloudflared.exe" `
        "winget install --id Cloudflare.cloudflared"
}

Write-Host "1/4 Docker: Postgres + Qdrant"
if (-not (Test-Docker)) {
    Write-Host "    Docker Desktop chưa chạy — đang bật (có thể mất 1–2 phút)..."
    Start-Process "C:\Program Files\Docker\Docker\Docker Desktop.exe"
    for ($i = 0; $i -lt 60; $i++) { Start-Sleep 5; if (Test-Docker) { break } }
    if (-not (Test-Docker)) { throw "Docker Desktop không khởi động được sau 5 phút — mở Docker Desktop bằng tay rồi chạy lại." }
}
Invoke-Native { docker start medical-multi-agent-postgres-1 medical-multi-agent-qdrant-1 *> $null }
if ($LASTEXITCODE -ne 0) { throw "Không bật được container Postgres/Qdrant (docker start)." }

Write-Host "2/4 Ollama"
try { Invoke-WebRequest http://127.0.0.1:11434/api/tags -UseBasicParsing -TimeoutSec 5 | Out-Null }
catch { Start-Process ollama -ArgumentList "serve" -WindowStyle Hidden; Start-Sleep 5 }

Write-Host "3/4 API (127.0.0.1:8000 — chỉ tunnel mới truy cập được từ ngoài)"
$api = $null
try { $api = Invoke-WebRequest http://127.0.0.1:8000/health -UseBasicParsing -TimeoutSec 3 } catch { }
if (-not $api) {
    $env:PYTHONIOENCODING = "utf-8"
    # --proxy-headers: tunnel chạy trên chính máy này (127.0.0.1, được tin mặc định) và gửi IP thật của người dùng
    # trong X-Forwarded-For → giới hạn tần suất đăng nhập (ratelimit.py) đếm theo từng người, không gộp chung
    Start-Process -FilePath "$root\venv\Scripts\uvicorn.exe" -WindowStyle Minimized `
        -ArgumentList "product.apps.api.main:app --host 127.0.0.1 --port 8000 --workers 1 --proxy-headers" `
        -RedirectStandardOutput "$logs\api.log" -RedirectStandardError "$logs\api.err.log"
    for ($i = 0; $i -lt 120; $i++) {
        Start-Sleep 3
        try { Invoke-WebRequest http://127.0.0.1:8000/health -UseBasicParsing -TimeoutSec 3 | Out-Null; break } catch { }
    }
}
Write-Host "    API sẵn sàng"

if ($Tunnel -eq "tailscale") {
    Write-Host "4/4 Tailscale Funnel"
    $state = (Invoke-Native { & $tailscale status --json 2>$null } | Out-String | ConvertFrom-Json)
    if ($state.BackendState -ne "Running") {
        throw "Tailscale chưa đăng nhập / chưa chạy (trạng thái: $($state.BackendState)). Mở Tailscale và đăng nhập, rồi chạy lại."
    }
    # --bg: Funnel chạy trong dịch vụ Tailscale, không cần giữ cửa sổ này. Lần đầu, nếu tailnet chưa bật Funnel,
    # lệnh in ra một đường link login.tailscale.com — mở link, bấm bật, lệnh sẽ tự chạy tiếp.
    Invoke-Native { & $tailscale funnel --bg 8000 }
    if ($LASTEXITCODE -ne 0) { throw "Không bật được Funnel (xem thông báo ở trên)." }
    $url = "https://" + $state.Self.DNSName.TrimEnd(".")
    Set-Content -Path "$logs\public-url.txt" -Value $url
    Write-Host ""
    Write-Host "  URL công khai của API (cố định):  $url" -ForegroundColor Green
    Write-Host "  Kiểm tra:                         $url/health"
    Write-Host ""
    Write-Host "  Lần đầu: Vercel → Settings → Environment Variables → VITE_API_BASE = $url → Redeploy."
    Write-Host "  Những lần sau URL không đổi, không cần làm gì trên Vercel. Tắt: scripts\stop-public.ps1"
    return
}

Write-Host "4/4 Cloudflare Tunnel"
$tlog = "$logs\tunnel.log"
Remove-Item $tlog -ErrorAction SilentlyContinue
$proc = Start-Process -FilePath $cloudflared -PassThru -WindowStyle Hidden `
    -ArgumentList "tunnel --no-autoupdate --url http://127.0.0.1:8000" -RedirectStandardError $tlog
$url = $null
for ($i = 0; $i -lt 60 -and -not $url; $i++) {
    Start-Sleep 2
    if (Test-Path $tlog) { $url = (Select-String -Path $tlog -Pattern "https://[a-z0-9-]+\.trycloudflare\.com" | Select-Object -First 1).Matches.Value }
}
if (-not $url) { throw "Không lấy được URL tunnel, xem $tlog" }

Write-Host ""
Write-Host "  URL công khai của API:  $url" -ForegroundColor Green
Write-Host "  Kiểm tra:               $url/health"
Write-Host ""
Write-Host "  Nếu URL khác lần trước: Vercel → Settings → Environment Variables → VITE_API_BASE = $url"
Write-Host "  rồi Deployments → Redeploy. Giữ cửa sổ này mở; Ctrl+C để tắt tunnel."
Set-Content -Path "$logs\public-url.txt" -Value $url
try { Wait-Process -Id $proc.Id } finally { Stop-Process -Id $proc.Id -ErrorAction SilentlyContinue }
