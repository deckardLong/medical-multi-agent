# Sao lưu database Postgres của AURELIA (tài khoản, gia đình, hồ sơ, lịch, chat, ghi nhớ) ra backups\.
#   powershell -ExecutionPolicy Bypass -File scripts\backup-db.ps1            # sao lưu ngay
#   powershell -ExecutionPolicy Bypass -File scripts\backup-db.ps1 -Keep 30   # giữ 30 ngày thay vì 14
# Chạy tự động mỗi ngày: scripts\install-tasks.ps1. Khôi phục: xem docs/DEPLOY.md, mục "Sao lưu và khôi phục".
#
# Ảnh/tài liệu người dùng tải lên nằm ở storage\ (không nằm trong database) → được nén kèm vào backups\storage-*.zip.
# Vector Qdrant KHÔNG sao lưu: dựng lại được từ corpus (retrieval/), và quá lớn (vài GB).
param([int]$Keep = 14)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$dir = Join-Path $root "backups"
New-Item -ItemType Directory -Force $dir | Out-Null
$container = "medical-multi-agent-postgres-1"
$stamp = Get-Date -Format "yyyyMMdd-HHmm"
$file = Join-Path $dir "product-$stamp.dump"
$log = Join-Path $root "logs\backup.log"
New-Item -ItemType Directory -Force (Split-Path $log) | Out-Null

function Write-Log([string]$msg) {
    $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $msg"
    Write-Host $line
    Add-Content -Path $log -Value $line -Encoding utf8
}
# Chương trình ngoài ghi stderr → với ErrorActionPreference=Stop, PowerShell 5.1 coi là lỗi dừng script; chỉ xét mã thoát
function Invoke-Native([scriptblock]$cmd) {
    $old = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try { & $cmd } finally { $ErrorActionPreference = $old }
}

try {
    Invoke-Native { docker info *> $null }
    if ($LASTEXITCODE -ne 0) { throw "Docker Desktop chưa chạy" }
    $running = Invoke-Native { docker inspect -f "{{.State.Running}}" $container 2>$null }
    if ($running -ne "true") { throw "Container $container chưa chạy" }

    # Dump trong container rồi docker cp ra: đi qua pipe của PowerShell thì file nhị phân (-Fc) bị hỏng
    $tmp = "/tmp/aurelia-backup.dump"
    Invoke-Native { docker exec $container pg_dump -U user -d product -Fc -Z 6 -f $tmp }
    if ($LASTEXITCODE -ne 0) { throw "pg_dump lỗi (mã $LASTEXITCODE)" }
    # Kiểm tra file đọc được trước khi coi là bản sao lưu hợp lệ
    $tables = Invoke-Native { docker exec $container pg_restore -l $tmp } | Select-String " TABLE DATA "
    if ($LASTEXITCODE -ne 0 -or -not $tables) { throw "File sao lưu không đọc được (pg_restore -l)" }
    Invoke-Native { docker cp "${container}:$tmp" $file *> $null }
    if ($LASTEXITCODE -ne 0) { throw "docker cp lỗi" }
    Invoke-Native { docker exec $container rm -f $tmp }

    $storage = Join-Path $root "storage"
    $zip = $null
    if (Test-Path $storage) {
        $zip = Join-Path $dir "storage-$stamp.zip"
        Compress-Archive -Path "$storage\*" -DestinationPath $zip -CompressionLevel Optimal -Force
    }

    # Xoá bản cũ hơn $Keep ngày (luôn giữ lại ít nhất 3 bản database mới nhất, phòng khi máy tắt lâu)
    $cutoff = (Get-Date).AddDays(-$Keep)
    $dumps = Get-ChildItem $dir -Filter "product-*.dump" | Sort-Object LastWriteTime -Descending
    $old = @($dumps | Select-Object -Skip 3 | Where-Object { $_.LastWriteTime -lt $cutoff })
    $old += @(Get-ChildItem $dir -Filter "storage-*.zip" | Sort-Object LastWriteTime -Descending |
              Select-Object -Skip 3 | Where-Object { $_.LastWriteTime -lt $cutoff })
    $old | Remove-Item -Force

    $size = "{0:n1} MB" -f ((Get-Item $file).Length / 1MB)
    $extra = if ($zip) { ", storage {0:n1} MB" -f ((Get-Item $zip).Length / 1MB) } else { "" }
    Write-Log "OK  $(Split-Path $file -Leaf) ($size, $($tables.Count) bảng$extra); xoá $($old.Count) bản cũ"
} catch {
    Write-Log "LỖI $($_.Exception.Message)"
    exit 1
}
