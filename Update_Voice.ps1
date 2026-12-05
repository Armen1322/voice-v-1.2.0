$ErrorActionPreference = "Stop"
$repo = "Armen1322/voice-v-1.2.0"
$target = Join-Path $PSScriptRoot "Voice.exe"
$hasExisting = Test-Path -LiteralPath $target

try {
    Write-Host "Проверяю последнюю версию Voice на GitHub..."
    $headers = @{ "User-Agent" = "Voice-Manual-Updater"; "Accept" = "application/vnd.github+json" }
    $release = Invoke-RestMethod -Uri "https://api.github.com/repos/$repo/releases/latest" -Headers $headers
    $exeAsset = $release.assets | Where-Object { $_.name -eq "Voice.exe" } | Select-Object -First 1
    $hashAsset = $release.assets | Where-Object { $_.name -eq "Voice.exe.sha256" } | Select-Object -First 1
    if (-not $exeAsset -or -not $hashAsset) { throw "В последнем релизе нет Voice.exe или файла контрольной суммы." }

    $tempExe = Join-Path $env:TEMP ("Voice-" + [guid]::NewGuid().ToString("N") + ".exe")
    $tempHash = $tempExe + ".sha256"
    Invoke-WebRequest -Uri $exeAsset.browser_download_url -OutFile $tempExe -Headers $headers -UseBasicParsing
    Invoke-WebRequest -Uri $hashAsset.browser_download_url -OutFile $tempHash -Headers $headers -UseBasicParsing

    $expected = ((Get-Content -LiteralPath $tempHash -Raw).Trim() -split "\s+")[0].ToLowerInvariant()
    $actual = (Get-FileHash -LiteralPath $tempExe -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($expected -notmatch "^[0-9a-f]{64}$" -or $actual -ne $expected) {
        throw "Проверка SHA-256 не пройдена. Старый Voice не изменён."
    }

    Write-Host "Найдена версия $($release.tag_name). Проверка файла пройдена." -ForegroundColor Green
    if ($hasExisting) {
        Write-Host "Закройте Voice, если он сейчас запущен. Скрипт подождёт."
        while (Get-Process -Name "Voice" -ErrorAction SilentlyContinue) {
            Start-Sleep -Seconds 2
        }
    }

    $backup = "$target.bak"
    if ($hasExisting -and (Test-Path -LiteralPath $backup)) { Remove-Item -LiteralPath $backup -Force }
    if ($hasExisting -and (Test-Path -LiteralPath $target)) { Move-Item -LiteralPath $target -Destination $backup }
    try {
        Move-Item -LiteralPath $tempExe -Destination $target
    } catch {
        if ($hasExisting -and (Test-Path -LiteralPath $backup)) { Move-Item -LiteralPath $backup -Destination $target -Force }
        throw
    }
    if (Test-Path -LiteralPath $tempHash) { Remove-Item -LiteralPath $tempHash -Force }
    Write-Host "Voice обновлён. Запускаю программу..." -ForegroundColor Green
    Start-Process -FilePath $target -WorkingDirectory $PSScriptRoot
} catch {
    Write-Host "Не удалось обновить Voice: $($_.Exception.Message)" -ForegroundColor Red
    if ($tempExe -and (Test-Path -LiteralPath $tempExe)) { Remove-Item -LiteralPath $tempExe -Force }
    if ($tempHash -and (Test-Path -LiteralPath $tempHash)) { Remove-Item -LiteralPath $tempHash -Force }
    Read-Host "Нажмите Enter для выхода"
    exit 1
}
