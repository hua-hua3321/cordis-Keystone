<#
.SYNOPSIS
    通用开发环境启动脚本 — 一键拉起项目依赖（Docker Compose）。
    
.DESCRIPTION
    检查并确保 Docker 容器就绪（PostgreSQL / Redis 等），
    为本地开发提供稳定的基础设施。

    用法: pwsh -NoProfile bootstrap-dev.ps1 [选项]
    
    两种接入方式，任选其一（脚本主体都不用改）：
      A) 软链引用真源 + 项目侧 bootstrap-dev.config.json 写项目值（推荐，
         中央库的修复能跟随，不产生漂移副本）；
      B) 复制本脚本进项目根 + 改顶部 $CONFIG 哈希表（shared/README.md 的模板类用法）。
    
    内置 $CONFIG 是**占位值**（my-project / myproject-dev），不是任何项目的真实配置。
    方式 A 未放配置文件、或方式 B 未改 CONFIG 时，脚本会在动容器之前报错退出，
    不会带着占位值去操作容器。

.PARAMETER ProjectDir
    项目根目录（默认脚本所在目录）。同时作为 config 的第二个查找位置。
.PARAMETER SkipContainers
    跳过容器检查，只做预检
.PARAMETER NoBuild
    跳过构建

    集成来源:
      - SharpAutoCode/bootstrap-dev.ps1: Docker Compose 依赖管理
      - SharpAutoCode/dev_up.cmd: 替代入口
      - SharpAutoCode/setup-deps.ps1: 依赖安装
#>

param(
    [string]$ProjectDir = "",
    [switch]$SkipContainers,
    [switch]$NoBuild
)

$ErrorActionPreference = "Continue"

# ═══════════════════════════════════════════════
# 项目配置 — 直接修改此区域即可接入
# ═══════════════════════════════════════════════

$CONFIG = @{
    Project     = "my-project"
    
    # Docker Compose
    ComposeFile = "docker-compose.yml"
    ComposeProject = "myproject-dev"
    
    # 容器定义
    Containers = @(
        @{ Name = "myproject-pg-dev";  Service = "postgres"; Port = 5432; HealthCheck = "pg_isready" }
        @{ Name = "myproject-redis-dev"; Service = "redis"; Port = 6379 }
    )
    
    # 启动命令（--no-build 时可省略）
    RunCommand = "dotnet run --project src/MyApp"
    
    # 预检脚本（相对路径，可选）
    PreflightScript = ""
}

# ── 项目定制注入（可选外部配置）──────────────────────────────────
# 为什么需要它：本脚本按「文件一律软链接」的纪律被各项目引用（复制副本会漂移，
# 真源的修复永远到不了存量仓）。软链接意味着**不能改真源里的 CONFIG**——那是
# 所有项目共用的默认值。项目特有值（容器名 / 端口 / compose 项目名 / 启动命令）
# 改为从脚本同级目录的 bootstrap-dev.config.json 注入。
#
# - 文件不存在：完全沿用上面的内置 $CONFIG（对既有项目零行为变化）。
# - 文件存在：逐键覆盖（缺失的键保留默认）。不需要写全。
# - 解析失败：告警并沿用默认，不静默吞掉错误。
#
# 查找基准是**调用路径**（$PSCommandPath / $MyInvocation），即软链接所在目录，
# 而非真源目录——因此配置文件放在项目里，跟着项目走。
$ExternalConfigName = "bootstrap-dev.config.json"
$KnownConfigKeys = @("Project", "ComposeFile", "ComposeProject", "Containers", "RunCommand", "PreflightScript")

# 候选查找顺序（先命中先用，附去重）：
#   1) 脚本所在目录 —— 覆盖「软链引用」与「脚本复制进项目」两种主用法
#      （软链时脚本目录就是项目根）。
#   2) -ProjectDir    —— 显式指定项目根时的用法。
#   3) 当前工作目录    —— 从别处调用真源脚本、但人在项目根时的用法。
#   4) git 仓库根      —— 最后兜底：万一 $PSCommandPath 被解析成真源目录
#      （软链解析行为随 PowerShell 版本/平台而异），仍能命中项目配置，
#      不会退化成拿占位值去操作容器。
# 每次命中都会把**完整路径**打印出来，出现"配置不是这个项目的"时肉眼可见。
function Resolve-ExternalConfigPath {
    $candidates = New-Object System.Collections.ArrayList

    $scriptDir = ""
    if ($PSCommandPath) { $scriptDir = Split-Path -Parent $PSCommandPath }
    elseif ($MyInvocation.MyCommand.Path) { $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
    if ($scriptDir) { [void]$candidates.Add((Join-Path $scriptDir $ExternalConfigName)) }

    if ($ProjectDir -and (Test-Path -LiteralPath $ProjectDir)) {
        [void]$candidates.Add((Join-Path (Resolve-Path -LiteralPath $ProjectDir).Path $ExternalConfigName))
    }

    try { [void]$candidates.Add((Join-Path (Get-Location).Path $ExternalConfigName)) } catch { }

    try {
        $top = (& git rev-parse --show-toplevel 2>$null | Select-Object -First 1)
        if ($top) { [void]$candidates.Add((Join-Path $top.Trim() $ExternalConfigName)) }
    } catch { }

    $seen = @{}
    foreach ($p in $candidates) {
        if (-not $p) { continue }
        if ($seen.ContainsKey($p)) { continue }
        $seen[$p] = $true
        if (Test-Path -LiteralPath $p) { return $p }
    }
    return $null
}

# 逐键写入，带类型校验：坏值一律回退默认，绝不流进 docker 调用。
function Set-ConfigValue {
    param([string]$Key, $Value)

    if ($Key -eq "Containers") {
        $list = @($Value)
        if ($list.Count -eq 0) { return $false }
        $normalized = @()
        foreach ($item in $list) {
            if ($null -eq $item) { return $false }
            $name = [string]$item.Name
            if ([string]::IsNullOrWhiteSpace($name)) { return $false }
            $port = 0
            if (-not [int]::TryParse([string]$item.Port, [ref]$port)) { return $false }
            $entry = @{ Name = $name; Port = $port }
            if (@($item.PSObject.Properties.Name) -contains "Service")     { $entry["Service"] = [string]$item.Service }
            if (@($item.PSObject.Properties.Name) -contains "HealthCheck") { $entry["HealthCheck"] = [string]$item.HealthCheck }
            $normalized += $entry
        }
        $script:CONFIG.Containers = $normalized
        return $true
    }

    # 标量键：非空、且不能是数组/对象
    if ($null -eq $Value) { return $false }
    if ($Value -is [System.Array]) { return $false }
    if ($Value -is [System.Management.Automation.PSCustomObject]) { return $false }
    $script:CONFIG[$Key] = [string]$Value
    return $true
}

function Import-ExternalConfig {
    param([string]$Path)

    $raw = ""
    try { $raw = Get-Content -LiteralPath $Path -Raw -Encoding UTF8 }
    catch {
        Write-Host "  ⚠️ $ExternalConfigName 读取失败，沿用内置默认 CONFIG: $($_.Exception.Message)" -ForegroundColor Yellow
        return
    }
    if ([string]::IsNullOrWhiteSpace($raw)) {
        Write-Host "  ⚠️ $ExternalConfigName 是空文件，沿用内置默认 CONFIG" -ForegroundColor Yellow
        return
    }

    $ext = $null
    try { $ext = $raw | ConvertFrom-Json }
    catch {
        Write-Host "  ⚠️ $ExternalConfigName 解析失败（JSON 不合法），沿用内置默认 CONFIG: $($_.Exception.Message)" -ForegroundColor Yellow
        return
    }
    if ($null -eq $ext) {
        Write-Host "  ⚠️ $ExternalConfigName 内容为空，沿用内置默认 CONFIG" -ForegroundColor Yellow
        return
    }
    if ($ext -isnot [System.Management.Automation.PSCustomObject]) {
        Write-Host "  ⚠️ $ExternalConfigName 顶层必须是 JSON 对象，沿用内置默认 CONFIG" -ForegroundColor Yellow
        return
    }

    $applied = @()
    $rejected = @()
    foreach ($prop in $ext.PSObject.Properties) {
        if ($prop.Name -like "//*") { continue }   # 注释键，静默跳过（与中央库其它配置同约定）
        if ($KnownConfigKeys -notcontains $prop.Name) {
            $rejected += "$($prop.Name)(未知键)"
            continue
        }
        if (Set-ConfigValue -Key $prop.Name -Value $prop.Value) {
            $applied += $prop.Name
        } else {
            $rejected += "$($prop.Name)(类型不合法)"
        }
    }

    Write-Host "  ℹ️ 已加载项目配置 $Path" -ForegroundColor DarkGray
    Write-Host "     生效键: $($applied -join ', ')" -ForegroundColor DarkGray
    if ($rejected.Count -gt 0) {
        Write-Host "  ⚠️ 以下键被忽略，仍用默认值: $($rejected -join ', ')（可写键: $($KnownConfigKeys -join ', ')）" -ForegroundColor Yellow
    }
}

$ExternalConfigPath = Resolve-ExternalConfigPath
if ($ExternalConfigPath) { Import-ExternalConfig -Path $ExternalConfigPath }
# 无配置文件时不输出任何提示 —— 对未接入本机制的既有项目保持零行为变化。

# 占位符守卫：真源 CONFIG 是"尚未接入项目"的占位值。带着占位值去跑
# docker compose 会以 myproject-dev 为项目名操作一批根本不存在的容器，
# 属于静默做错事——这里显式拦下并给出修法，而不是让它"看起来跑通了"。
function Test-ConfigIsPlaceholder {
    if ($CONFIG.Project -eq "my-project") { return $true }
    if ($CONFIG.ComposeProject -eq "myproject-dev") { return $true }
    foreach ($c in @($CONFIG.Containers)) {
        if ([string]$c.Name -like "myproject-*") { return $true }
    }
    return $false
}

# ═══════════════════════════════════════════════
# 辅助函数
# ═══════════════════════════════════════════════

function Write-Step($msg) { Write-Host "`n▸ $msg" -ForegroundColor Cyan }
function Write-Ok($msg)   { Write-Host "  ✓ $msg" -ForegroundColor Green }
function Write-Warn($msg) { Write-Host "  ⚠ $msg" -ForegroundColor Yellow }
function Write-Fail($msg) { Write-Host "  ✗ $msg" -ForegroundColor Red }

function Test-ContainerRunning($name) {
    $status = docker inspect --format '{{.State.Running}}' $name 2>$null
    return $status -eq "true"
}

function Test-ContainerHealthy($name) {
    $health = docker inspect --format '{{.State.Health.Status}}' $name 2>$null
    if (-not $health -or $health -eq "") { return $true }
    return $health -eq "healthy"
}

function Test-PortListening($port, $timeoutSeconds = 5) {
    try {
        $tcp = New-Object System.Net.Sockets.TcpClient
        $async = $tcp.BeginConnect("127.0.0.1", $port, $null, $null)
        $wait = $async.AsyncWaitHandle.WaitOne([TimeSpan]::FromSeconds($timeoutSeconds))
        if ($wait) {
            $tcp.EndConnect($async)
            $tcp.Close()
            return $true
        }
        $tcp.Close()
        return $false
    } catch {
        return $false
    }
}

# ═══════════════════════════════════════════════
# 主流程
# ═══════════════════════════════════════════════

if (-not $ProjectDir) {
    $ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
}

$Root = Resolve-Path $ProjectDir
$ComposeFile = Join-Path $Root $CONFIG.ComposeFile

Write-Host "═══════════════════════════════════════════" -ForegroundColor Cyan
Write-Host "  Bootstrap: $($CONFIG.Project)" -ForegroundColor Cyan
Write-Host "  项目路径: $Root" -ForegroundColor Cyan
Write-Host "═══════════════════════════════════════════" -ForegroundColor Cyan

if (Test-ConfigIsPlaceholder) {
    Write-Fail "bootstrap-dev 尚未接入项目配置：当前值仍是真源的占位值（my-project / myproject-dev / myproject-*）。"
    Write-Host "  带着占位值跑下去会以错误的项目名操作容器，故在此拦停。" -ForegroundColor Yellow
    Write-Host "  修法：把 $ExternalConfigName 放到脚本同目录 / -ProjectDir 指向的目录 / 当前目录任一位置，" -ForegroundColor Yellow
    Write-Host "        至少写 Project / ComposeProject / Containers。模板：cp scripts/shared/dotnet/bootstrap-dev.config.example.json <项目根>/bootstrap-dev.config.json" -ForegroundColor Yellow
    exit 1
}

# 1. 预检（可选）
if ($CONFIG.PreflightScript) {
    $PreflightPath = Join-Path $Root $CONFIG.PreflightScript
    if (Test-Path $PreflightPath) {
        Write-Step "预检"
        & $PreflightPath
        if ($LASTEXITCODE -ne 0) {
            Write-Warn "预检发现异常（仅提示，不阻断）"
        }
    }
}

# 2. Docker 检查
Write-Step "Docker 环境"
try {
    $dockerVersion = docker --version 2>$null
    if (-not $dockerVersion) {
        Write-Fail "Docker 未安装或未运行"
        exit 1
    }
    Write-Ok "Docker: $dockerVersion"
} catch {
    Write-Fail "Docker 不可用"
    exit 1
}

# 3. 容器管理
if (-not $SkipContainers) {
    Write-Step "基础设施容器"
    
    $allRunning = $true
    foreach ($c in $CONFIG.Containers) {
        $name = $c.Name
        $running = Test-ContainerRunning $name
        $healthy = Test-ContainerHealthy $name
        
        if ($running -and $healthy) {
            Write-Ok "$name 运行中"
        } else {
            $allRunning = $false
        }
    }
    
    if (-not $allRunning) {
        if (Test-Path $ComposeFile) {
            Write-Step "启动 Docker Compose 服务"
            docker compose -f $ComposeFile -p $CONFIG.ComposeProject up -d
            if ($LASTEXITCODE -ne 0) {
                Write-Fail "Docker Compose 启动失败"
                exit 1
            }
            Write-Ok "Docker Compose 已启动"
            
            # 等待端口就绪
            foreach ($c in $CONFIG.Containers) {
                $name = $c.Name
                $port = $c.Port
                Write-Host "  ⏳ 等待 $name (端口 $port)..." -NoNewline
                $ready = $false
                for ($i = 0; $i -lt 30; $i++) {
                    if (Test-PortListening $port 2) {
                        $ready = $true
                        break
                    }
                    Start-Sleep -Seconds 1
                }
                if ($ready) {
                    Write-Host " 就绪" -ForegroundColor Green
                } else {
                    Write-Host " 超时" -ForegroundColor Yellow
                }
            }
        } else {
            Write-Warn "未找到 $($CONFIG.ComposeFile)，跳过容器启动"
        }
    }
}

# 4. 构建（可选）
if (-not $NoBuild) {
    Write-Step "构建"
    Push-Location $Root
    
    # 找 sln 或 slnx
    $sln = Get-ChildItem "*.slnx" -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $sln) { $sln = Get-ChildItem "*.sln" -ErrorAction SilentlyContinue | Select-Object -First 1 }
    
    if ($sln) {
        dotnet build $sln.FullName --no-restore
        if ($LASTEXITCODE -eq 0) {
            Write-Ok "构建成功"
        } else {
            Write-Warn "构建有错误（exit: $LASTEXITCODE）"
        }
    } else {
        Write-Warn "未找到 Solution 文件，跳过构建"
    }
    
    Pop-Location
}

# 5. 启动提示
Write-Step "就绪"
Write-Ok "开发环境已就绪"
if ($CONFIG.RunCommand) {
    Write-Host "`n运行: $($CONFIG.RunCommand)" -ForegroundColor Gray
}

Write-Host "`n═══════════════════════════════════════════" -ForegroundColor Cyan
Write-Host "  Bootstrap 完成" -ForegroundColor Green
Write-Host "═══════════════════════════════════════════" -ForegroundColor Cyan
