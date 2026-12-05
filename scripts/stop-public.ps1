# Tắt tunnel (Tailscale Funnel hoặc Cloudflare) và API do scripts\start-public.ps1 khởi động (không tắt Docker / Ollama).
$tailscale = (Get-Command tailscale -ErrorAction SilentlyContinue).Source
if (-not $tailscale -and (Test-Path "C:\Program Files\Tailscale\tailscale.exe")) { $tailscale = "C:\Program Files\Tailscale\tailscale.exe" }
if ($tailscale) { & $tailscale funnel reset 2>$null }     # gỡ cấu hình Funnel: URL .ts.net ngừng nhận truy cập từ Internet
Get-Process cloudflared -ErrorAction SilentlyContinue | Stop-Process
Get-CimInstance Win32_Process -Filter "Name = 'uvicorn.exe' OR Name = 'python.exe'" |
    Where-Object { $_.CommandLine -like "*product.apps.api.main:app*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }
Write-Host "Đã tắt tunnel và API."
