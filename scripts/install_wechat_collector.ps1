param(
    [switch]$DryRun,
    [switch]$Json,
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'PersonalWorkbench\tools'),
    [string]$ReleaseUrl = $env:WECHAT_CLI_INSTALL_URL
)
$ErrorActionPreference = 'Stop'

function Write-Status {
    param([string]$State, [string]$Message, [string]$Tool, $Environment)
    if ($Json) {
        $payload = [ordered]@{ state = $State; message = $Message; tool = $Tool }
        if ($Environment) { $payload['environment'] = $Environment }
        $payload | ConvertTo-Json -Compress -Depth 3
    } else {
        Write-Host $Message
    }
    if ($State -eq 'ready' -or $State -eq 'dry_run') { exit 0 }
    exit 1
}

function Find-WechatCli {
    foreach ($name in @('wechat-cli.exe', 'wechat-cli')) {
        $command = Get-Command $name -ErrorAction SilentlyContinue
        if ($command) { return $command.Source }
    }
    foreach ($folder in @($InstallDir, (Join-Path $env:USERPROFILE 'go\bin'),
                         (Join-Path $env:LOCALAPPDATA 'wechat-cli'),
                         (Join-Path $env:LOCALAPPDATA 'Programs\wechat-cli'))) {
        if (-not $folder) { continue }
        foreach ($name in @('wechat-cli.exe', 'wechat-cli')) {
            $file = Join-Path $folder $name
            if (Test-Path -LiteralPath $file) { return $file }
        }
    }
    return $null
}

function Test-Command {
    param([string]$Name)
    return [bool](Get-Command $Name -ErrorAction SilentlyContinue)
}

function Install-FromArchive {
    param([string]$Url, [string]$Target)
    $temp = Join-Path ([System.IO.Path]::GetTempPath()) ('wechat-cli-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Force -Path $temp | Out-Null
    $archive = Join-Path $temp 'wechat-cli.zip'
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri $Url -OutFile $archive -UseBasicParsing -TimeoutSec 120
        Expand-Archive -LiteralPath $archive -DestinationPath $temp -Force
        $binary = Get-ChildItem -Path $temp -Recurse -Filter 'wechat-cli.exe' | Select-Object -First 1
        if (-not $binary) { throw '压缩包内未找到 wechat-cli.exe' }
        New-Item -ItemType Directory -Force -Path $Target | Out-Null
        Copy-Item -LiteralPath $binary.FullName -Destination (Join-Path $Target 'wechat-cli.exe') -Force
        return (Join-Path $Target 'wechat-cli.exe')
    } finally {
        Remove-Item -LiteralPath $temp -Recurse -Force -ErrorAction SilentlyContinue
    }
}

$existing = Find-WechatCli
if ($existing) {
    Write-Status -State 'ready' -Message '微信采集工具已就绪' -Tool $existing
}

$environment = [ordered]@{
    python = (Test-Command 'python') -or (Test-Command 'py')
    node   = (Test-Command 'node')
    go     = (Test-Command 'go')
    winget = (Test-Command 'winget')
}

if ($DryRun) {
    $plan = if ($ReleaseUrl -or $environment.go) { '检测到可用的安装方式' } else { '未找到可用的安装方式' }
    Write-Status -State 'dry_run' -Message $plan -Tool '' -Environment $environment
}

try {
    if ($ReleaseUrl) {
        $tool = Install-FromArchive -Url $ReleaseUrl -Target $InstallDir
        Write-Status -State 'ready' -Message '微信采集工具已就绪' -Tool $tool
    }
    if ($environment.go) {
        & go install 'github.com/r266-tech/wechat-cli@latest'
        if ($LASTEXITCODE -ne 0) { throw 'go install 失败' }
        $goBinary = Join-Path (Join-Path $env:USERPROFILE 'go\bin') 'wechat-cli.exe'
        if (-not (Test-Path -LiteralPath $goBinary)) { throw '未找到 go install 产物' }
        New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
        $tool = Join-Path $InstallDir 'wechat-cli.exe'
        Copy-Item -LiteralPath $goBinary -Destination $tool -Force
        Write-Status -State 'ready' -Message '微信采集工具已就绪' -Tool $tool
    }
    Write-Status -State 'manual' -Message ("未找到可用的安装方式。你可以继续使用工作台「粘贴文本」直接建卡；或自行下载 wechat-cli.exe 放入 {0}，再回到工作台点「检测微信连接」。" -f $InstallDir) -Tool ''
} catch {
    Write-Status -State 'error' -Message ('安装未完成：' + $_.Exception.Message) -Tool ''
}
