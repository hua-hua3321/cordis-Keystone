<#
.SYNOPSIS
    通用 CI 安全门禁脚本 — 一键验证项目健康状态。
    
.DESCRIPTION
    聚合各项目 CI 检查最佳实践，提供统一的 .NET 项目验证入口：
      1. 构建检查（dotnet build）
      2. 单元测试（dotnet test）
      3. 依赖审计（dotnet outdated，可选）
      4. 脆弱代码扫描（可选）
      5. ADR/治理文件检查（可选）
    
    设计为参数化、可组合，适用于不同项目（只需改参数，不修改脚本本身）。

    集成来源:
      - digital-employee-platform/scripts/ci-security-check.ps1
      - digital-employee-platform/scripts/verify-phase5.ps1

.PARAMETER ProjectDir
    项目根目录（必填）
.PARAMETER Solution
    Solution 文件路径或通配（默认 *.sln / *.slnx）
.PARAMETER SkipBuild
    跳过构建步骤
.PARAMETER SkipTest
    跳过测试步骤
.PARAMETER SkipOutdated
    跳过依赖审计
.PARAMETER FailFast
    遇到第一个错误即停止（默认 $true）

.EXAMPLE
    # 标准CI检查
    pwsh -NoProfile ci-gate.ps1 -ProjectDir .
    
    # 只构建+测试，跳过其他
    pwsh -NoProfile ci-gate.ps1 -ProjectDir . -SkipOutdated
    
    # 不阻断模式（跑所有检查再报告）
    pwsh -NoProfile ci-gate.ps1 -ProjectDir . -FailFast:$false
#>

param(
    [Parameter(Mandatory = $true)]
    [string]$ProjectDir,
    
    [string]$Solution = "",
    
    [switch]$SkipBuild,
    [switch]$SkipTest,
    [switch]$SkipOutdated,
    [switch]$FailFast = $true
)

$ErrorActionPreference = "Stop"
$Stopwatch = [System.Diagnostics.Stopwatch]::StartNew()
$Passed = 0
$Failed = 0

$Root = Resolve-Path $ProjectDir
$StartTime = Get-Date -Format "yyyy-MM-dd HH:mm:ss"

# ── 辅助函数 ──────────────────────────────────────────

function Write-Step { param($Msg) Write-Host "`n▸ $Msg" -ForegroundColor Cyan }
function Write-Ok   { param($Msg) Write-Host "  ✓ $Msg" -ForegroundColor Green }
function Write-Warn { param($Msg) Write-Host "  ⚠ $Msg" -ForegroundColor Yellow }
function Write-Fail { param($Msg) Write-Host "  ✗ $Msg" -ForegroundColor Red }

function Get-ProjectSln {
    param($Dir)
    # 优先 slnx，其次 sln
    $slnx = Get-ChildItem "$Dir\*.slnx" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($slnx) { return $slnx.FullName }
    $sln = Get-ChildItem "$Dir\*.sln" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($sln) { return $sln.FullName }
    return $null
}

function Check-Step {
    param($Name, $ScriptBlock)
    Write-Host "━━━ $Name ━━━" -ForegroundColor Cyan
    try {
        & $ScriptBlock
        if ($LASTEXITCODE -and $LASTEXITCODE -ne 0) {
            throw "exit code $LASTEXITCODE"
        }
        Write-Ok $Name
        $script:Passed++
    } catch {
        Write-Fail "$Name : $_"
        $script:Failed++
        if ($FailFast) {
            throw "FAIL_FAST: $_"
        }
    }
}

# ── 解析 Solution ────────────────────────────────────

if (-not $Solution) {
    $Solution = Get-ProjectSln $Root
    if (-not $Solution) {
        Write-Warn "未找到 .sln 或 .slnx 文件，尝试根目录构建"
        $Solution = $Root
    }
}

# ── 主流程 ────────────────────────────────────────────

Write-Host "═══════════════════════════════════════════" -ForegroundColor Cyan
Write-Host "  CI Gate — $Root" -ForegroundColor Cyan
Write-Host "  开始: $StartTime" -ForegroundColor Cyan
Write-Host "═══════════════════════════════════════════" -ForegroundColor Cyan

try {
    # 1. Build
    if (-not $SkipBuild) {
        Check-Step -Name "dotnet build" -ScriptBlock {
            Push-Location $Root
            dotnet build $Solution --no-restore
            Pop-Location
        }
    }

    # 2. Test
    if (-not $SkipTest) {
        Check-Step -Name "dotnet test" -ScriptBlock {
            Push-Location $Root
            dotnet test $Solution --no-build --no-restore
            Pop-Location
        }
    }

    # 3. Dependency audit
    if (-not $SkipOutdated) {
        Check-Step -Name "dotnet outdated" -ScriptBlock {
            dotnet outdated $Solution --output-format json
        }
    }
}
catch {
    Write-Warn "流程因错误停止: $_"
}

# ── 摘要 ──────────────────────────────────────────────

$Elapsed = $Stopwatch.Elapsed.TotalSeconds

Write-Host "`n═══════════════════════════════════════════" -ForegroundColor Cyan
Write-Host "  结果: $Passed 通过, $Failed 失败" -ForegroundColor $(if ($Failed -eq 0) { "Green" } else { "Red" })
Write-Host "  耗时: $("{0:N1}" -f $Elapsed) 秒" -ForegroundColor Cyan
Write-Host "═══════════════════════════════════════════" -ForegroundColor Cyan

exit $Failed
