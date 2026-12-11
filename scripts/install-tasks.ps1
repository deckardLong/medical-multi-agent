# Đăng ký 2 tác vụ Windows Task Scheduler cho người dùng hiện tại (không cần quyền admin):
#   AURELIA - Start  : khi đăng nhập Windows (chờ 1 phút) → scripts\start-public.ps1 (Docker, Ollama, API, Tailscale Funnel)
#   AURELIA - Backup : mỗi ngày 21:00 → scripts\backup-db.ps1; máy tắt lúc đó thì chạy bù ngay khi bật lại
#
#   powershell -ExecutionPolicy Bypass -File scripts\install-tasks.ps1              # cài / cập nhật
#   powershell -ExecutionPolicy Bypass -File scripts\install-tasks.ps1 -Uninstall   # gỡ cả hai
#   powershell -ExecutionPolicy Bypass -File scripts\install-tasks.ps1 -BackupAt 12:30
param([switch]$Uninstall, [string]$BackupAt = "21:00")
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$names = "AURELIA - Start", "AURELIA - Backup"

foreach ($n in $names) {
    if (Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $n -Confirm:$false
    }
}
if ($Uninstall) {
    Write-Host "Đã gỡ: $($names -join ', ')"
    return
}

$user = "$env:USERDOMAIN\$env:USERNAME"
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
function New-PsAction([string]$script, [string]$logName) {
    # -WindowStyle Hidden: không để lại cửa sổ (chỉ thoáng hiện lúc khởi động); *>> ghi mọi output ra log vì Task Scheduler
    # không có cửa sổ để xem. Gọi thẳng powershell.exe — qua cmd /c thì cửa sổ cmd hiện suốt lúc chạy.
    New-ScheduledTaskAction -Execute "powershell.exe" -WorkingDirectory $root -Argument (
        "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -Command " +
        "`"& '$root\scripts\$script' *>> '$root\logs\$logName'`"")
}
New-Item -ItemType Directory -Force "$root\logs" | Out-Null

# --- Khởi động khi đăng nhập ---
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$trigger.Delay = "PT1M"                        # chờ mạng, Tailscale và khay hệ thống lên trước
# Không giới hạn thời gian chạy: uvicorn được bật từ script nên tác vụ có thể "Running" mãi; giới hạn mặc định 72 giờ
# sẽ làm Task Scheduler dừng tác vụ (và có thể kéo theo API)
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $names[0] -Principal $principal -Trigger $trigger -Settings $settings `
    -Action (New-PsAction "start-public.ps1" "startup.log") `
    -Description "Bật Docker (Postgres, Qdrant), Ollama, API AURELIA và Tailscale Funnel khi đăng nhập Windows." | Out-Null

# --- Sao lưu hằng ngày ---
$trigger = New-ScheduledTaskTrigger -Daily -At $BackupAt
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $names[1] -Principal $principal -Trigger $trigger -Settings $settings `
    -Action (New-PsAction "backup-db.ps1" "backup-task.log") `
    -Description "Sao lưu database Postgres của AURELIA vào backups\ (giữ 14 ngày)." | Out-Null

Get-ScheduledTask -TaskName $names | ForEach-Object {
    $info = $_ | Get-ScheduledTaskInfo
    "{0,-18} {1,-8} lần chạy tới: {2}" -f $_.TaskName, $_.State, $info.NextRunTime
}
Write-Host ""
Write-Host "Kiểm tra / chạy thử: mở Task Scheduler (taskschd.msc) → Task Scheduler Library → 'AURELIA - ...' → Run."
Write-Host "Log: logs\startup.log (khởi động), logs\backup.log (kết quả sao lưu)."
