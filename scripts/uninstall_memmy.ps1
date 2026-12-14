<#
.SYNOPSIS
    Cleanly uninstall Memmy and remove injected plugins, hooks, skills, startup entries, and data directories.
.DESCRIPTION
    Runs in safe DryRun preview mode by default (no changes made).
    Pass -Execute to actually uninstall and clean up.
    Pass -AlsoRemoveOpenClaw to also remove ~/.openclaw if present.
    Compatible with Windows PowerShell 5.1 (C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe) and pwsh 7+.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\uninstall_memmy.ps1
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\uninstall_memmy.ps1 -Execute
#>
[CmdletBinding()]
param(
    [switch]$Execute,
    [switch]$AlsoRemoveOpenClaw,
    [switch]$SkipBackup
)

$ErrorActionPreference = "Continue"
$DryRun = -not $Execute
$UserHome = [Environment]::GetFolderPath("UserProfile")
$AppData = $env:APPDATA
$LocalAppData = $env:LOCALAPPDATA

function Write-Action([string]$Msg) {
    if ($DryRun) {
        Write-Host "[DryRun] $Msg" -ForegroundColor Yellow
    } else {
        Write-Host "[Exec]   $Msg" -ForegroundColor Cyan
    }
}

Write-Host "=====================================================" -ForegroundColor Green
Write-Host "  Memmy Clean Uninstall & Footprint Cleanup Script" -ForegroundColor Green
Write-Host ("  Mode: " + $(if ($DryRun) { "PREVIEW ONLY (pass -Execute to apply)" } else { "EXECUTE UNINSTALL" })) -ForegroundColor Green
Write-Host "=====================================================" -ForegroundColor Green

# 0. Optional backup of memory.sqlite before deletion
$LegacyDb = Join-Path $UserHome ".memmy\memory-service\memory.sqlite"
if ((Test-Path $LegacyDb) -and -not $SkipBackup) {
    $BackupDir = Join-Path $UserHome ("Desktop\memmy-backup-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
    Write-Action "Backup legacy SQLite DB: $LegacyDb -> $BackupDir"
    if (-not $DryRun) {
        New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
        Copy-Item -Path ($LegacyDb + "*") -Destination $BackupDir -Force -ErrorAction SilentlyContinue
    }
}

# 1. Stop all Memmy processes (desktop app, memory-service, gateway, open-computer-use, node workers)
Write-Host ""
Write-Host "[1/6] Checking Memmy processes..." -ForegroundColor White
$procs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
    $_.Name -match 'memmy|open-computer-use' -or
    ($_.CommandLine -and $_.CommandLine -match '\.memmy|memmy-memory|memmy-desktop|@memmy')
}
$procCount = 0
foreach ($p in $procs) {
    $procCount++
    Write-Action ("Stop PID=" + $p.ProcessId + " Name=" + $p.Name)
    if (-not $DryRun) {
        Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
    }
}
if ($procCount -eq 0) { Write-Host "  (none found)" -ForegroundColor DarkGray }

# 2. Check Windows Uninstall registry entries for Memmy
Write-Host ""
Write-Host "[2/6] Checking Windows installed Memmy applications..." -ForegroundColor White
$uninstallRoots = @(
    "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*",
    "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*",
    "HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*"
)
$memmyApps = Get-ItemProperty $uninstallRoots -ErrorAction SilentlyContinue | Where-Object {
    $_.DisplayName -match 'Memmy'
}
$appCount = 0
foreach ($app in $memmyApps) {
    $appCount++
    Write-Action ("Uninstall app: " + $app.DisplayName + " | " + $app.UninstallString)
    if (-not $DryRun -and $app.UninstallString) {
        $cmd = [string]$app.UninstallString
        if ($cmd.StartsWith('"')) {
            $endQuote = $cmd.IndexOf('"', 1)
            if ($endQuote -gt 1) {
                $exe = $cmd.Substring(1, $endQuote - 1)
                $rest = $cmd.Substring($endQuote + 1).Trim()
                if (Test-Path $exe) {
                    $argList = ($rest + " /S").Trim()
                    Start-Process -FilePath $exe -ArgumentList $argList -Wait -ErrorAction SilentlyContinue
                }
            }
        } elseif (Test-Path $cmd) {
            Start-Process -FilePath $cmd -ArgumentList "/S" -Wait -ErrorAction SilentlyContinue
        }
    }
}
if ($appCount -eq 0) { Write-Host "  (none found)" -ForegroundColor DarkGray }

# 3. Check Windows Startup / Run registry entries & Scheduled Tasks
Write-Host ""
Write-Host "[3/6] Checking Windows startup & scheduled tasks..." -ForegroundColor White
$runKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
$startupCount = 0
if (Test-Path $runKey) {
    $props = (Get-ItemProperty $runKey).PSObject.Properties | Where-Object {
        $_.Name -match 'memmy' -or ([string]$_.Value) -match 'memmy'
    }
    foreach ($prop in $props) {
        $startupCount++
        Write-Action ("Remove Run key: " + $prop.Name + " = " + $prop.Value)
        if (-not $DryRun) {
            Remove-ItemProperty -Path $runKey -Name $prop.Name -ErrorAction SilentlyContinue
        }
    }
}
$tasks = Get-ScheduledTask -ErrorAction SilentlyContinue | Where-Object { $_.TaskName -match 'memmy' }
foreach ($t in $tasks) {
    $startupCount++
    Write-Action ("Remove ScheduledTask: " + $t.TaskName)
    if (-not $DryRun) {
        Unregister-ScheduledTask -TaskName $t.TaskName -Confirm:$false -ErrorAction SilentlyContinue
    }
}
if ($startupCount -eq 0) { Write-Host "  (none found)" -ForegroundColor DarkGray }

# 4. Clean injected plugins, hooks, and skills from local AI tools
Write-Host ""
Write-Host "[4/6] Checking injected Memmy plugins/hooks/skills in local AI tools..." -ForegroundColor White
$injectCount = 0

# DeepSeek Harness (~/.dsh/cordis.patch.yml)
$dshPatch = Join-Path $UserHome ".dsh\cordis.patch.yml"
if (Test-Path $dshPatch) {
    $raw = Get-Content -Path $dshPatch -Raw -Encoding UTF8
    if ($raw -match '# memmy-memory plugin:start') {
        $injectCount++
        Write-Action "Remove memmy-memory plugin block from $dshPatch"
        if (-not $DryRun) {
            $cleaned = [regex]::Replace($raw, '(?s)# memmy-memory plugin:start.*?# memmy-memory plugin:end\r?\n?', '')
            if ([string]::IsNullOrWhiteSpace($cleaned)) { $cleaned = '[]' }
            Set-Content -Path $dshPatch -Value $cleaned.TrimEnd() -Encoding UTF8
        }
    }
}

$agentSkillPaths = @(
    (Join-Path $UserHome ".dsh\profiles\node_modules\@memmy"),
    (Join-Path $UserHome ".dsh\skills\memmy-memory"),
    (Join-Path $UserHome ".dsh\skills\memmy-resume"),
    (Join-Path $UserHome ".dsh\skills\memmy-project"),
    (Join-Path $UserHome ".claude\hooks\memmy-project-hook.mjs"),
    (Join-Path $UserHome ".claude\hooks\memmy-resume-hook.mjs"),
    (Join-Path $UserHome ".claude\skills\memmy-memory"),
    (Join-Path $UserHome ".claude\skills\memmy-resume"),
    (Join-Path $UserHome ".claude\skills\memmy-project"),
    (Join-Path $UserHome ".codex\hooks\memmy-project-hook.mjs"),
    (Join-Path $UserHome ".codex\hooks\memmy-resume-hook.mjs"),
    (Join-Path $UserHome ".codex\skills\memmy-memory"),
    (Join-Path $UserHome ".codex\skills\memmy-resume"),
    (Join-Path $UserHome ".codex\skills\memmy-project"),
    (Join-Path $UserHome ".cursor\hooks\memmy-project-hook.mjs"),
    (Join-Path $UserHome ".cursor\hooks\memmy-resume-hook.mjs"),
    (Join-Path $UserHome ".cursor\skills\memmy-memory"),
    (Join-Path $UserHome ".cursor\skills\memmy-resume"),
    (Join-Path $UserHome ".cursor\skills\memmy-project"),
    (Join-Path $UserHome ".workbuddy\hooks\memmy-project-hook.mjs"),
    (Join-Path $UserHome ".workbuddy\hooks\memmy-resume-hook.mjs"),
    (Join-Path $UserHome ".workbuddy\skills\memmy-memory"),
    (Join-Path $UserHome ".workbuddy\skills\memmy-resume"),
    (Join-Path $UserHome ".workbuddy\skills\memmy-project"),
    (Join-Path $UserHome ".config\opencode\plugins\memmy-memory.js"),
    (Join-Path $UserHome ".hermes\plugins\memmy"),
    (Join-Path $UserHome ".qwenworkcn\skills\memmy-memory"),
    (Join-Path $UserHome ".pi\agent\skills\memmy-memory"),
    (Join-Path $AppData "npm\memmy"),
    (Join-Path $AppData "npm\memmy.cmd"),
    (Join-Path $AppData "npm\memmy.ps1"),
    (Join-Path $AppData "npm\node_modules\memmy"),
    (Join-Path $AppData "npm\node_modules\@memmy")
)
foreach ($p in $agentSkillPaths) {
    if (Test-Path $p) {
        $injectCount++
        Write-Action "Remove injected path: $p"
        if (-not $DryRun) {
            Remove-Item -Path $p -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

# Clean Memmy hook/permission entries inside JSON config files without losing user settings
$jsonHookFiles = @(
    (Join-Path $UserHome ".claude\settings.json"),
    (Join-Path $UserHome ".codex\hooks.json"),
    (Join-Path $UserHome ".cursor\hooks.json"),
    (Join-Path $UserHome ".workbuddy\settings.json")
)
foreach ($jf in $jsonHookFiles) {
    if (-not (Test-Path $jf)) { continue }
    $rawJson = Get-Content -Path $jf -Raw -Encoding UTF8
    if ($rawJson -notmatch 'memmy') { continue }
    $injectCount++
    Write-Action "Prune memmy hook/permission entries from $jf"
    if (-not $DryRun) {
        try {
            $obj = $rawJson | ConvertFrom-Json
            if ($obj.permissions -and $obj.permissions.allow) {
                $obj.permissions.allow = @($obj.permissions.allow | Where-Object { ([string]$_) -notmatch 'memmy' })
            }
            if ($obj.hooks) {
                $hookNames = @($obj.hooks.PSObject.Properties | ForEach-Object { $_.Name })
                foreach ($hn in $hookNames) {
                    $arr = @($obj.hooks.$hn)
                    $kept = @()
                    foreach ($entry in $arr) {
                        $entryJson = ($entry | ConvertTo-Json -Depth 10 -Compress)
                        if ($entryJson -notmatch 'memmy') {
                            $kept += $entry
                        }
                    }
                    if ($kept.Count -eq 0) {
                        $obj.hooks.PSObject.Properties.Remove($hn)
                    } else {
                        $obj.hooks.$hn = $kept
                    }
                }
            }
            foreach ($prop in @($obj.PSObject.Properties)) {
                if ($prop.Value -and $prop.Value.PSObject -and $prop.Value.PSObject.Properties['memmy-project']) {
                    $prop.Value.PSObject.Properties.Remove('memmy-project')
                }
            }
            $outJson = $obj | ConvertTo-Json -Depth 20
            Set-Content -Path $jf -Value $outJson -Encoding UTF8
        } catch {
            Write-Warning ("Could not auto-prune JSON " + $jf + ": " + $_.Exception.Message)
        }
    }
}
if ($injectCount -eq 0) { Write-Host "  (none found)" -ForegroundColor DarkGray }

# 5. Remove Memmy app, cache, and data directories
Write-Host ""
Write-Host "[5/6] Checking Memmy data, cache, and program directories..." -ForegroundColor White
$memmyDirs = @(
    (Join-Path $UserHome ".memmy"),
    (Join-Path $AppData "Memmy"),
    (Join-Path $LocalAppData "Memmy"),
    (Join-Path $LocalAppData "memmy-updater"),
    (Join-Path $LocalAppData "Programs\Memmy")
)
if ($AlsoRemoveOpenClaw) {
    $memmyDirs += (Join-Path $UserHome ".openclaw")
}
$dirCount = 0
foreach ($d in ($memmyDirs | Select-Object -Unique)) {
    if (Test-Path $d) {
        $dirCount++
        Write-Action "Remove directory: $d"
        if (-not $DryRun) {
            Remove-Item -Path $d -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}
if ($dirCount -eq 0) { Write-Host "  (none found)" -ForegroundColor DarkGray }

# 6. Summary
Write-Host ""
Write-Host "[6/6] Summary" -ForegroundColor White
if ($DryRun) {
    Write-Host "Preview complete. No files were modified." -ForegroundColor Yellow
    Write-Host ("To execute real uninstall, run:") -ForegroundColor White
    Write-Host ("  powershell -ExecutionPolicy Bypass -File `"" + $PSCommandPath + "`" -Execute") -ForegroundColor Green
} else {
    Write-Host "Memmy clean uninstall complete! Restart DSH / Cursor / Claude Code to finalize plugin removal." -ForegroundColor Green
}
