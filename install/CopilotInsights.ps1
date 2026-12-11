#Requires -Version 5.1
<#
.SYNOPSIS
  Setup menu for Microsoft Copilot Insights.

.DESCRIPTION
  Installs or updates the solution with Docker on this computer, or in an Azure
  subscription; connects it to Microsoft 365 (app registration, consent, groups,
  sign-in) and to Azure OpenAI; and uninstalls it. Every step explains itself,
  asks only what it can't work out, and stops with a plain-language message when
  something needs fixing first.

  Started by CopilotInsights.cmd. Written for Windows PowerShell 5.1, which every
  supported Windows version has; ASCII only so it reads the same in any locale.
#>
param(
    [ValidateSet('', 'docker', 'azure', 'm365', 'openai', 'billing', 'uninstall')]
    [string]$Action = ''
)

Set-StrictMode -Off
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$AppName = 'Microsoft Copilot Insights'
$PackageRoot = Split-Path -Parent $PSScriptRoot
$Release = Get-Content (Join-Path $PackageRoot 'release.json') -Raw | ConvertFrom-Json
$Version = $Release.version
$StateDir = Join-Path $env:LOCALAPPDATA 'CopilotInsights'
$StateFile = Join-Path $StateDir 'installation.json'
$LogFile = Join-Path $StateDir ('setup-' + (Get-Date -Format 'yyyyMMdd') + '.log')
New-Item -ItemType Directory -Force $StateDir | Out-Null

# Files from a downloaded zip carry the "from the internet" mark; clear it so
# nothing in the package is blocked half way through.
Get-ChildItem $PackageRoot -Recurse -File -ErrorAction SilentlyContinue | Unblock-File -ErrorAction SilentlyContinue

# --- Console helpers ---------------------------------------------------------
function Write-Log([string]$Text) {
    Add-Content -Path $LogFile -Value ((Get-Date -Format 's') + '  ' + $Text) -ErrorAction SilentlyContinue
}
function Step([string]$Text) { Write-Host ''; Write-Host "== $Text" -ForegroundColor Cyan; Write-Log "STEP $Text" }
function Ok([string]$Text) { Write-Host "   OK  $Text" -ForegroundColor Green; Write-Log "OK   $Text" }
function Info([string]$Text) { Write-Host "       $Text" }
function Warn([string]$Text) { Write-Host "   !   $Text" -ForegroundColor Yellow; Write-Log "WARN $Text" }

class SetupStop : System.Exception { SetupStop([string]$m) : base($m) {} }
function Stop-Setup([string]$Text) { Write-Log "STOP $Text"; throw [SetupStop]::new($Text) }

function Ask([string]$Question, [string]$Default = '') {
    $prompt = if ($Default) { "   $Question [$Default]" } else { "   $Question" }
    $answer = Read-Host $prompt
    if ([string]::IsNullOrWhiteSpace($answer)) { return $Default }
    return $answer.Trim()
}
function Confirm-Choice([string]$Question, [bool]$Default = $true) {
    $hint = if ($Default) { 'Y/n' } else { 'y/N' }
    while ($true) {
        $a = Read-Host "   $Question ($hint)"
        if ([string]::IsNullOrWhiteSpace($a)) { return $Default }
        switch -Regex ($a.Trim()) { '^(y|yes)$' { return $true } '^(n|no)$' { return $false } }
    }
}
function Read-Secret([string]$Question) {
    $s = Read-Host "   $Question" -AsSecureString
    $b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
}
function Choose([string]$Question, [string[]]$Options, [int]$Default = 1) {
    Write-Host "   $Question"
    for ($i = 0; $i -lt $Options.Count; $i++) { Write-Host ("     {0}. {1}" -f ($i + 1), $Options[$i]) }
    while ($true) {
        $a = Ask 'Type a number' "$Default"
        $n = 0
        if ([int]::TryParse($a, [ref]$n) -and $n -ge 1 -and $n -le $Options.Count) { return $n - 1 }
    }
}
function Pause-Setup([string]$Text = 'Press Enter to continue') { [void](Read-Host "   $Text") }

# --- Organisation settings -----------------------------------------------------
# Names, network ranges, IP restrictions and group names an organisation wants
# instead of the defaults, read from CopilotInsights.settings.json beside
# CopilotInsights.cmd. A copy is kept in the setup folder, so the next package
# (which won't have the file) installs and upgrades with the same settings.
$SettingsName = 'CopilotInsights.settings.json'
$SavedSettings = Join-Path $StateDir $SettingsName
$script:Settings = $null
function Get-Settings {
    if ($null -ne $script:Settings) { return $script:Settings }
    $pkg = Join-Path $PackageRoot $SettingsName
    $src = if (Test-Path $pkg) { $pkg } elseif (Test-Path $SavedSettings) { $SavedSettings } else { $null }
    $script:Settings = [pscustomobject]@{}
    if ($src) {
        try { $script:Settings = Get-Content $src -Raw | ConvertFrom-Json }
        catch { Stop-Setup "$src isn't valid JSON ($($_.Exception.Message)). Fix it, or remove it to use the defaults." }
        if ($src -eq $pkg) { Copy-Item $pkg $SavedSettings -Force }
        Write-Log "Settings read from $src"
        Info "Using your organisation's settings from $src"
    }
    return $script:Settings
}
# A dotted path into the settings ('azure.resourceGroup'), or the default when unset or blank.
function Setting([string]$Path, $Default = $null) {
    $node = Get-Settings
    foreach ($part in $Path.Split('.')) {
        if ($null -eq $node -or -not ($node.PSObject.Properties.Name -contains $part)) { return $Default }
        $node = $node.$part
    }
    if ($null -eq $node -or ($node -is [string] -and [string]::IsNullOrWhiteSpace($node))) { return $Default }
    return $node
}
function ConvertTo-Hashtable($Object) {
    $h = @{}
    if ($Object) { foreach ($p in $Object.PSObject.Properties) { if ("$($p.Value)" -ne '') { $h[$p.Name] = "$($p.Value)" } } }
    return $h
}

# --- Running other programs ---------------------------------------------------
# Windows PowerShell treats anything a program writes to stderr as an error,
# so programs run through here: stdout is returned, stderr is kept for messages.
function Invoke-Tool([string]$File, [string[]]$ArgList, [switch]$AllowFail) {
    $errFile = [IO.Path]::GetTempFileName()
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { $out = & $File @ArgList 2> $errFile } finally { $ErrorActionPreference = $old }
    $code = $LASTEXITCODE
    $err = ''
    if (Test-Path $errFile) { $err = [IO.File]::ReadAllText($errFile); Remove-Item $errFile -Force -ErrorAction SilentlyContinue }
    $text = ''
    if ($null -ne $out) { $text = (@($out) | ForEach-Object { "$_" }) -join "`n" }
    if ($code -ne 0 -and -not $AllowFail) {
        Write-Log ("FAIL {0} {1}: {2}" -f (Split-Path $File -Leaf), ($ArgList -join ' '), $err)
        $clean = ($err -split "`n" | Where-Object { $_ -match '\S' -and $_ -notmatch '^\s*(At line|\+|CategoryInfo|FullyQualifiedErrorId)' } | Select-Object -First 6) -join ' '
        throw ("{0} failed: {1}" -f (Split-Path $File -Leaf), $clean)
    }
    return [pscustomobject]@{ Code = $code; Out = $text; Err = $err }
}

# --- Secrets -------------------------------------------------------------------
$Rng = [Security.Cryptography.RandomNumberGenerator]::Create()
function New-RandomString([int]$Length, [string]$Alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789') {
    $chars = $Alphabet.ToCharArray()
    $limit = 256 - (256 % $chars.Length)   # reject bytes that would bias the choice
    $sb = New-Object Text.StringBuilder
    $buf = New-Object byte[] 64
    while ($sb.Length -lt $Length) {
        $Rng.GetBytes($buf)
        foreach ($b in $buf) { if ($b -lt $limit -and $sb.Length -lt $Length) { [void]$sb.Append($chars[$b % $chars.Length]) } }
    }
    return $sb.ToString()
}
function New-StrongPassword([int]$Length = 32) {
    do { $p = New-RandomString $Length } until ($p -cmatch '[A-Z]' -and $p -cmatch '[a-z]' -and $p -match '[0-9]')
    return $p
}
function New-AdminPassword {
    # Easy to read and type: four groups of five, about 117 bits.
    do { $p = (1..4 | ForEach-Object { New-RandomString 5 }) -join '-' } until ($p -cmatch '[A-Z]' -and $p -cmatch '[a-z]' -and $p -match '[0-9]')
    return $p
}
function New-FernetKey {
    $bytes = New-Object byte[] 32
    $Rng.GetBytes($bytes)
    return [Convert]::ToBase64String($bytes).Replace('+', '-').Replace('/', '_')
}

# --- Saved installation details ---------------------------------------------
function Get-State {
    if (Test-Path $StateFile) { return Get-Content $StateFile -Raw | ConvertFrom-Json }
    return $null
}
function Save-State([hashtable]$State) {
    $State['updated'] = (Get-Date -Format 's')
    $State | ConvertTo-Json -Depth 5 | Set-Content -Path $StateFile -Encoding UTF8
}

# --- Talking to the dashboard ---------------------------------------------------
Add-Type -TypeDefinition @'
using System.Net;
public static class CwiTls {
    public static void TrustAll() { ServicePointManager.ServerCertificateValidationCallback = (s, c, ch, e) => true; }
    public static void Reset() { ServicePointManager.ServerCertificateValidationCallback = null; }
}
'@

# A Docker installation uses its own self-signed certificate until the
# organisation supplies one, so calls to it skip certificate checks. Nothing
# else does.
function Invoke-Web([string]$Method, [string]$Url, $Body = $null, [string]$Token = '', [switch]$Insecure, [int]$TimeoutSec = 60) {
    $params = @{ Method = $Method; Uri = $Url; TimeoutSec = $TimeoutSec; UseBasicParsing = $true }
    if ($Token) { $params['Headers'] = @{ Authorization = "Bearer $Token" } }
    if ($null -ne $Body) { $params['Body'] = ($Body | ConvertTo-Json -Depth 6); $params['ContentType'] = 'application/json' }
    if ($Insecure) {
        if ($PSVersionTable.PSVersion.Major -ge 6) { $params['SkipCertificateCheck'] = $true } else { [CwiTls]::TrustAll() }
    }
    try { return Invoke-RestMethod @params } finally { if ($Insecure -and $PSVersionTable.PSVersion.Major -lt 6) { [CwiTls]::Reset() } }
}
function Get-WebError($Err) {
    # The response body (FastAPI's {"detail": ...}) is in ErrorDetails in both
    # Windows PowerShell and PowerShell 7; the stream itself is already read.
    $code = ''
    try { if ($Err.Exception.Response) { $code = "HTTP $([int]$Err.Exception.Response.StatusCode) " } } catch { }
    $body = ''
    if ($Err.ErrorDetails -and $Err.ErrorDetails.Message) { $body = $Err.ErrorDetails.Message }
    if ($body) {
        try {
            $d = ($body | ConvertFrom-Json).detail
            if ($d -is [string]) { return "$code$d" }
            if ($d) { return $code + (($d | ForEach-Object { $_.msg }) -join '; ') }
        } catch { }
        return "$code$body"
    }
    if ($code) { return "$code$($Err.Exception.Message)" }
    return $Err.Exception.Message
}
function Wait-Url([string]$Url, [int]$Minutes, [switch]$Insecure) {
    $deadline = (Get-Date).AddMinutes($Minutes)
    while ((Get-Date) -lt $deadline) {
        try { Invoke-Web GET $Url -Insecure:$Insecure -TimeoutSec 15 | Out-Null; return $true } catch { Start-Sleep -Seconds 10 }
    }
    return $false
}
function Connect-Dashboard([string]$Default) {
    while ($true) {
        $url = (Ask 'Address of the Copilot Insights dashboard' $Default).TrimEnd('/')
        if ($url -notmatch '^https?://') { $url = "https://$url" }
        $insecure = $false
        $state = Get-State
        if ($state -and $state.url -eq $url -and $state.self_signed) { $insecure = $true }
        try { Invoke-Web GET "$url/health" -Insecure:$insecure -TimeoutSec 20 | Out-Null }
        catch {
            if (-not $insecure) {
                try { Invoke-Web GET "$url/health" -Insecure -TimeoutSec 20 | Out-Null; $insecure = $true } catch { }
            }
            if (-not $insecure) { Warn "Couldn't reach $url ($(Get-WebError $_))."; if (-not (Confirm-Choice 'Try another address?' $true)) { return $null }; continue }
        }
        $user = Ask 'Dashboard administrator username' 'admin'
        $pass = Read-Secret 'Dashboard administrator password'
        try {
            $login = Invoke-Web POST "$url/auth/login" @{ username = $user; password = $pass } -Insecure:$insecure
            Ok 'Signed in to the dashboard.'
            return [pscustomobject]@{ Url = $url; Token = $login.access_token; Insecure = $insecure }
        } catch {
            Warn "Couldn't sign in: $(Get-WebError $_)"
            if (-not (Confirm-Choice 'Try again?' $true)) { return $null }
        }
    }
}

# --- Package checks ---------------------------------------------------------------
function Get-Sha256([string]$Path) {
    $sha = [Security.Cryptography.SHA256]::Create()
    $stream = [IO.File]::OpenRead($Path)
    try { return ([BitConverter]::ToString($sha.ComputeHash($stream))).Replace('-', '').ToLower() } finally { $stream.Dispose(); $sha.Dispose() }
}
function Test-PackageFiles([string[]]$Names) {
    $sums = @{}
    foreach ($line in Get-Content (Join-Path $PackageRoot 'SHA256SUMS.txt')) {
        if ($line -match '^([0-9a-f]{64})\s+\*?(.+)$') { $sums[$Matches[2].Trim().Replace('/', '\')] = $Matches[1] }
    }
    foreach ($n in $Names) {
        $rel = $n.Replace('/', '\')
        $path = Join-Path $PackageRoot $rel
        if (-not (Test-Path $path)) { Stop-Setup "The package is incomplete: $rel is missing. Download the package again and extract all of it." }
        $actual = Get-Sha256 $path
        if ($sums[$rel] -ne $actual) { Stop-Setup "$rel doesn't match its checksum, so it may have been damaged or changed. Download the package again." }
    }
    Ok 'Package files are complete and unchanged.'
}

# ==================================================================================
# Docker
# ==================================================================================
function Test-Docker {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        Stop-Setup ("Docker isn't installed on this computer. Ask your IT team to install Docker " +
            "(see 'Before you start' in the Installation Guide), then run this again.")
    }
    $r = Invoke-Tool docker @('info', '--format', '{{.OSType}}') -AllowFail
    if ($r.Code -ne 0) {
        Stop-Setup ("Docker is installed but isn't running. Start Docker (Docker Desktop or Rancher Desktop " +
            "from the Start menu), wait until it says it is running, then run this again.")
    }
    if ($r.Out.Trim() -ne 'linux') {
        Stop-Setup "Docker is set to Windows containers. Right-click the Docker icon by the clock, choose 'Switch to Linux containers', then run this again."
    }
    if ((Invoke-Tool docker @('compose', 'version') -AllowFail).Code -ne 0) {
        Stop-Setup "Docker Compose is missing. Update Docker to a current version, then run this again."
    }
    Ok 'Docker is running.'
}

function Test-PortFree([int]$Port) {
    $listener = $null
    try { $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Any, $Port); $listener.Start(); return $true }
    catch { return $false } finally { if ($listener) { $listener.Stop() } }
}

function Get-ComputerAddress {
    try { return [Net.Dns]::GetHostEntry('').HostName.ToLower() } catch { return $env:COMPUTERNAME.ToLower() }
}

function Set-PrivateFile([string]$Path) {
    # Only the installing account, Administrators and SYSTEM may read it.
    $me = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    Invoke-Tool icacls.exe @($Path, '/inheritance:r', '/grant:r', "${me}:(F)", '*S-1-5-32-544:(F)', '*S-1-5-18:(F)') | Out-Null
}

function Read-EnvFile([string]$Path) {
    $map = [ordered]@{}
    foreach ($line in Get-Content $Path) { if ($line -match '^\s*([A-Z0-9_]+)=(.*)$') { $map[$Matches[1]] = $Matches[2] } }
    return $map
}
function Write-EnvFile([string]$Path, $Map) {
    $lines = @('# Microsoft Copilot Insights settings and secrets.',
        '# Keep this file private: anyone who can read it can read the data. Do not email or copy it.')
    foreach ($k in $Map.Keys) { $lines += "$k=$($Map[$k])" }
    [IO.File]::WriteAllText($Path, (($lines -join "`n") + "`n"))
}

function Invoke-Compose([string]$Dir, [string[]]$ArgList) {
    return Invoke-Tool docker (@('compose', '--project-directory', $Dir) + $ArgList)
}

function Wait-ContainerHealthy([string]$Name, [int]$Minutes) {
    $deadline = (Get-Date).AddMinutes($Minutes)
    while ((Get-Date) -lt $deadline) {
        $s = (Invoke-Tool docker @('inspect', '-f', '{{.State.Health.Status}}', $Name) -AllowFail).Out.Trim()
        if ($s -eq 'healthy') { return $true }
        Start-Sleep -Seconds 5
    }
    return $false
}

function Write-ManageScripts([string]$Dir) {
    $start = "@echo off`r`ntitle Start Copilot Insights`r`ndocker compose --project-directory `"%~dp0.`" up -d`r`npause`r`n"
    $stop = "@echo off`r`ntitle Stop Copilot Insights`r`ndocker compose --project-directory `"%~dp0.`" stop`r`npause`r`n"
    $status = "@echo off`r`ntitle Copilot Insights status`r`ndocker compose --project-directory `"%~dp0.`" ps`r`npause`r`n"
    $backup = @(
        '@echo off', 'title Back up Copilot Insights',
        'for /f %%i in (''powershell -NoProfile -Command "Get-Date -Format yyyyMMdd-HHmm"'') do set TS=%%i',
        'if not exist "%~dp0backups" mkdir "%~dp0backups"',
        'docker compose --project-directory "%~dp0." exec -T db pg_dump -U cowork -Fc copilotinsights > "%~dp0backups\copilot-insights-%TS%.dump"',
        'if errorlevel 1 (echo Backup FAILED.) else (echo Backup saved to %~dp0backups\copilot-insights-%TS%.dump)',
        'pause') -join "`r`n"
    [IO.File]::WriteAllText((Join-Path $Dir 'Start Copilot Insights.cmd'), $start)
    [IO.File]::WriteAllText((Join-Path $Dir 'Stop Copilot Insights.cmd'), $stop)
    [IO.File]::WriteAllText((Join-Path $Dir 'Copilot Insights status.cmd'), $status)
    [IO.File]::WriteAllText((Join-Path $Dir 'Back up Copilot Insights.cmd'), $backup + "`r`n")
}

function Show-AdminPassword([string]$Url, [string]$Password) {
    Write-Host ''
    Write-Host '   ------------------------------------------------------------' -ForegroundColor Green
    Write-Host "   Dashboard:  $Url" -ForegroundColor Green
    Write-Host '   Username:   admin' -ForegroundColor Green
    Write-Host "   Password:   $Password" -ForegroundColor Green
    Write-Host '   ------------------------------------------------------------' -ForegroundColor Green
    try { Set-Clipboard -Value $Password; Info 'The password has also been copied to the clipboard.' } catch { }
    Info 'Save this password in your organisation''s password manager now.'
    Info 'It is shown only once and is not saved anywhere on this computer.'
    Pause-Setup 'Press Enter once you have saved the password'
    try { Set-Clipboard -Value ' ' } catch { }
}

function Install-WithDocker {
    Step 'Checking Docker'
    Test-Docker

    $state = Get-State
    $defaultDir = 'C:\CopilotInsights'
    if ($state -and $state.type -eq 'docker' -and $state.folder) { $defaultDir = $state.folder }
    Step 'Choosing where to install'
    $dir = Ask 'Folder for Copilot Insights' $defaultDir
    $envPath = Join-Path $dir '.env'
    $update = Test-Path $envPath
    if ($update) {
        $current = Read-EnvFile $envPath
        if (-not (Confirm-Choice ("Copilot Insights {0} is installed here. Update it to {1}? Data and settings are kept." -f $current['APP_VERSION'], $Version) $true)) { return }
    }
    New-Item -ItemType Directory -Force $dir, (Join-Path $dir 'certificates') | Out-Null

    Step 'Checking the package'
    $images = @($Release.images.api, $Release.images.worker, $Release.images.postgres, $Release.images.caddy)
    Test-PackageFiles ($images | ForEach-Object { $_.file })

    Step 'Loading the software into Docker (this can take a few minutes)'
    foreach ($img in $images) {
        Invoke-Tool docker @('load', '-i', (Join-Path $PackageRoot $img.file)) | Out-Null
        Ok "Loaded $($img.ref)"
    }

    $adminPassword = $null
    if ($update) {
        $envMap = Read-EnvFile $envPath
        $envMap['APP_VERSION'] = $Version
        $envMap['POSTGRES_IMAGE'] = $Release.images.postgres.ref
        $envMap['CADDY_IMAGE'] = $Release.images.caddy.ref
        $url = $envMap['PUBLIC_BASE_URL']
        $selfSigned = -not (Test-Path (Join-Path $dir 'certificates\certificate.crt'))
    } else {
        Step 'Choosing the address'
        Info 'People will open Copilot Insights in their browser at this address. It must be the name'
        Info 'of this computer that other computers can reach (your IT team can add a friendlier name later).'
        $site = (Ask 'Address' (Get-ComputerAddress)).ToLower() -replace '^https?://', '' -replace '/.*$', ''
        $https = @(443, 8443, 9443) | Where-Object { Test-PortFree $_ } | Select-Object -First 1
        $http = @(80, 8080, 8081) | Where-Object { Test-PortFree $_ } | Select-Object -First 1
        if (-not $https -or -not $http) { Stop-Setup 'No free network ports were found (tried 443/8443/9443 and 80/8080/8081). Stop the other web software on this computer, then try again.' }
        if ($https -ne 443) { Warn "Port 443 is in use, so Copilot Insights will use port $https." }
        $suffix = if ($https -eq 443) { '' } else { ":$https" }
        $url = "https://$site$suffix"

        Step 'Choosing the certificate'
        Info 'Browsers need a certificate to trust the address. Without one from your IT team, Cowork'
        Info 'Insights makes its own: it works, but browsers show a warning until IT replaces it.'
        $tls = 'tls internal'
        $selfSigned = $true
        if (Confirm-Choice 'Has your IT team given you a certificate (a .crt and a .key file) for this address?' $false) {
            $crt = (Ask 'Full path of the .crt (or .pem) certificate file').Trim('"')
            $key = (Ask 'Full path of the .key file').Trim('"')
            if (-not (Test-Path $crt) -or -not (Test-Path $key)) { Stop-Setup 'One of those files was not found. Check the paths and run the installer again.' }
            Copy-Item $crt (Join-Path $dir 'certificates\certificate.crt') -Force
            Copy-Item $key (Join-Path $dir 'certificates\certificate.key') -Force
            Set-PrivateFile (Join-Path $dir 'certificates\certificate.key')
            $tls = 'tls /certificates/certificate.crt /certificates/certificate.key'
            $selfSigned = $false
        }
        $caddy = (Get-Content (Join-Path $PSScriptRoot 'docker\Caddyfile.template') -Raw).Replace('__SITE__', $site).Replace('__HTTPS_SUFFIX__', $suffix).Replace('__TLS__', $tls)
        [IO.File]::WriteAllText((Join-Path $dir 'Caddyfile'), $caddy.Replace("`r`n", "`n"))

        Step 'Creating passwords and keys'
        $adminPassword = New-AdminPassword
        $envMap = [ordered]@{
            APP_VERSION = $Version
            POSTGRES_IMAGE = $Release.images.postgres.ref
            CADDY_IMAGE = $Release.images.caddy.ref
            HTTPS_PORT = "$https"
            HTTP_PORT = "$http"
            PUBLIC_BASE_URL = $url
            POSTGRES_PASSWORD = New-StrongPassword 32
            SECRET_KEY = New-RandomString 64
            FERNET_KEY = New-FernetKey
            ADMIN_USERNAME = 'admin'
            ADMIN_PASSWORD = $adminPassword
            ACCESS_TOKEN_EXPIRE_MINUTES = '720'
            LOG_LEVEL = 'INFO'
        }
        Ok 'Created strong random passwords and keys.'
    }
    Copy-Item (Join-Path $PSScriptRoot 'docker\compose.yaml') (Join-Path $dir 'compose.yaml') -Force
    Write-EnvFile $envPath $envMap
    Set-PrivateFile $envPath
    Ok 'Settings saved; only your account and administrators can read them.'

    Step 'Starting Copilot Insights'
    Invoke-Compose $dir @('up', '-d', '--remove-orphans') | Out-Null
    if (-not (Wait-ContainerHealthy 'copilot-insights-api-1' 5)) {
        Stop-Setup "Copilot Insights didn't start within 5 minutes. Run 'Copilot Insights status.cmd' in $dir and send a screenshot to your support contact."
    }
    if ($adminPassword) {
        # The first administrator now exists; don't leave its password on disk.
        $envMap.Remove('ADMIN_PASSWORD')
        Write-EnvFile $envPath $envMap
        Invoke-Compose $dir @('up', '-d') | Out-Null
        [void](Wait-ContainerHealthy 'copilot-insights-api-1' 5)
    }
    if (Wait-Url "$url/health" 2 -Insecure) { Ok "Copilot Insights is running at $url" }
    else { Warn "Copilot Insights is running, but $url didn't answer from this computer. Check the address resolves on your network." }

    Write-ManageScripts $dir
    Save-State @{ type = 'docker'; folder = $dir; url = $url; version = $Version; self_signed = $selfSigned }
    if ($adminPassword) { Show-AdminPassword $url $adminPassword }
    Step 'Done'
    Info "Next: choose 'Connect to Microsoft 365' from the menu (a Global Administrator must sign in)."
    if ($selfSigned) { Info 'Browsers will warn about the certificate until your IT team replaces it - see the Installation Guide.' }
    try { Start-Process $url } catch { }
}

function Uninstall-Docker {
    $state = Get-State
    $default = if ($state -and $state.type -eq 'docker') { $state.folder } else { 'C:\CopilotInsights' }
    $dir = Ask 'Folder Copilot Insights is installed in' $default
    if (-not (Test-Path (Join-Path $dir 'compose.yaml'))) { Stop-Setup "Copilot Insights isn't installed in $dir." }
    Test-Docker
    Step 'Removing Copilot Insights'
    $deleteData = $false
    Warn 'You can keep the collected data (to reinstall later) or delete it permanently.'
    if ((Ask "Type DELETE to delete all data permanently, or press Enter to keep it") -ceq 'DELETE') { $deleteData = $true }
    $downArgs = @('down', '--remove-orphans')
    if ($deleteData) { $downArgs += '-v' }
    Invoke-Compose $dir $downArgs | Out-Null
    Ok 'Stopped and removed the containers.'
    if ($deleteData) {
        Remove-Item $dir -Recurse -Force
        Ok "Deleted the data and $dir."
        if (Test-Path $StateFile) { Remove-Item $StateFile -Force }
    } else {
        Info "Data and settings are kept in Docker and in $dir. Run the installer again to bring it back."
    }
}

# ==================================================================================
# Azure
# ==================================================================================
$script:Az = $null
function Get-AzCli {
    if ($script:Az) { return $script:Az }
    $env:AZURE_CONFIG_DIR = Join-Path $StateDir 'azure-config'
    $env:AZURE_CORE_COLLECT_TELEMETRY = 'false'
    $env:AZURE_CORE_LOGIN_EXPERIENCE_V2 = 'off'
    $env:AZURE_CORE_NO_COLOR = 'true'
    # Prefer az.cmd itself: "az" alone can resolve to an alias or a script that
    # doesn't run the same way through Invoke-Tool.
    $cmd = Get-Command az.cmd -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $cmd) { $cmd = Get-Command az -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1 }
    if ($cmd) { $script:Az = $cmd.Source; return $script:Az }
    $local = Join-Path $StateDir 'azure-cli\bin\az.cmd'
    if (-not (Test-Path $local)) {
        Step 'Downloading the Azure command-line tools (one time, about 100 MB)'
        $zip = Join-Path $env:TEMP 'cowork-azure-cli.zip'
        Invoke-WebRequest 'https://aka.ms/installazurecliwindowszipx64' -OutFile $zip -UseBasicParsing
        $target = Join-Path $StateDir 'azure-cli'
        if (Test-Path $target) { Remove-Item $target -Recurse -Force }
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [IO.Compression.ZipFile]::ExtractToDirectory($zip, $target)
        Remove-Item $zip -Force
        if (-not (Test-Path $local)) {
            $found = Get-ChildItem $target -Recurse -Filter az.cmd | Select-Object -First 1
            if (-not $found) { Stop-Setup "The Azure command-line tools didn't download correctly. Check this computer can reach aka.ms and try again." }
            $local = $found.FullName
        }
        Ok 'Azure command-line tools are ready.'
    }
    $script:Az = $local
    return $script:Az
}
function Az([string[]]$ArgList, [switch]$AllowFail) { return Invoke-Tool (Get-AzCli) $ArgList -AllowFail:$AllowFail }
# Windows PowerShell 5.1's ConvertFrom-Json returns a JSON array as one object,
# so @(...) around it gave a single item. Enumerate it so lists stay lists.
function AzJson([string[]]$ArgList) { $r = Az ($ArgList + @('-o', 'json')); if ($r.Out) { return ($r.Out | ConvertFrom-Json) | ForEach-Object { $_ } } return $null }

$RoleAssigners = @('Owner', 'User Access Administrator', 'Role Based Access Control Administrator')
# The template gives the app's identity access to the key vault and registry,
# which Contributor alone can't do. Check first, rather than fail 15 minutes in.
function Test-RoleRights([string]$Sub, [string]$Group, [string]$Purpose) {
    $me = (Az @('ad', 'signed-in-user', 'show', '--query', 'id', '-o', 'tsv') -AllowFail).Out
    if (-not $me) { return }
    $scopes = @("/subscriptions/$Sub", "/subscriptions/$Sub/resourceGroups/$Group")
    $roles = @(AzJson @('role', 'assignment', 'list', '--assignee', $me.Trim(), '--all', '--include-inherited', '--include-groups',
            '--query', '[].{role:roleDefinitionName, scope:scope}') |
        Where-Object { $scopes -contains $_.scope -or $_.scope -eq '/' -or $_.scope -like '/providers/Microsoft.Management/*' } |
        ForEach-Object { $_.role })
    if ($roles | Where-Object { $RoleAssigners -contains $_ }) { Ok "You can assign Azure roles here ($((@($roles) | Select-Object -Unique) -join ', '))."; return }
    Warn "Your account has $(if ($roles) { ($roles | Select-Object -Unique) -join ', ' } else { 'no direct role' }) here, but $Purpose needs one of: $($RoleAssigners -join ', ')."
    Info 'Contributor can create the resources but not give access to them. Ask your Azure administrator for'
    Info "Owner, or Contributor plus Role Based Access Control Administrator, on the resource group or subscription."
    Info 'If you have the role through Privileged Identity Management, activate it now.'
    if (-not (Confirm-Choice 'Carry on anyway?' $false)) { Stop-Setup 'Stopped before making changes. Get the role above, then run this step again.' }
}

function Connect-Azure([string]$Purpose, [switch]$NoSubscription) {
    $az = Get-AzCli
    Step "Signing in to Azure ($Purpose)"
    Info 'A Microsoft sign-in window will open. Sign in with your work account.'
    $loginArgs = @('login', '--only-show-errors', '-o', 'none')
    if ($NoSubscription) { $loginArgs += '--allow-no-subscriptions' }
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { & $az @loginArgs } finally { $ErrorActionPreference = $old }
    if ($LASTEXITCODE -ne 0) { Stop-Setup 'Signing in to Azure did not complete. Run this step again and finish signing in.' }
    $who = AzJson @('account', 'show', '--query', '{user:user.name, tenant:tenantId}')
    Ok "Signed in as $($who.user)."
    return $who
}

function Select-Subscription([string]$Preferred = '') {
    $subs = @(AzJson @('account', 'list', '--query', "[?state=='Enabled'].{name:name, id:id}"))
    if ($subs.Count -eq 0) { Stop-Setup 'This account has no Azure subscriptions it can use. Ask your Azure administrator for Owner (or Contributor plus Role Based Access Control Administrator) on a subscription.' }
    $fixed = Setting 'azure.subscriptionId'
    if ($fixed) {
        $match = @($subs | Where-Object { $_.id -eq $fixed })
        if ($match.Count -eq 0) { Stop-Setup "The settings file names subscription $fixed, but this account can't use it. Sign in with an account that has access, or correct the settings file." }
        Az @('account', 'set', '--subscription', $fixed) | Out-Null
        Ok "Using subscription $($match[0].name) (from the settings file)."
        return $fixed
    }
    $index = 0
    if ($Preferred) { for ($i = 0; $i -lt $subs.Count; $i++) { if ($subs[$i].id -eq $Preferred) { $index = $i } } }
    if ($subs.Count -gt 1) { $index = Choose 'Which Azure subscription?' ($subs | ForEach-Object { "$($_.name)  ($($_.id))" }) ($index + 1) }
    Az @('account', 'set', '--subscription', $subs[$index].id) | Out-Null
    Ok "Using subscription $($subs[$index].name)."
    return $subs[$index].id
}

function Select-Region([string]$Default = 'australiaeast') {
    $common = @('australiaeast', 'australiasoutheast', 'eastus', 'eastus2', 'westus2', 'westus3', 'westeurope', 'northeurope', 'uksouth', 'southeastasia', 'japaneast', 'canadacentral')
    $valid = @(@(AzJson @('account', 'list-locations', '--query', '[].name')) | ForEach-Object { "$_".Trim().ToLowerInvariant() })
    $fixed = "$(Setting 'azure.region')".ToLower().Replace(' ', '')
    if ($fixed) {
        if ($valid -contains $fixed) { Ok "Using region $fixed (from the settings file)."; return $fixed }
        Warn "The settings file names region '$fixed', which isn't an Azure region name."
    }
    while ($true) {
        Info ('Common regions: ' + ($common -join ', '))
        $r = (Ask 'Azure region (keep data in your country where possible)' $Default).ToLower().Replace(' ', '')
        if ($valid -contains $r) { return $r }
        Warn "'$r' isn't an Azure region name."
    }
}

function Register-Providers {
    foreach ($ns in 'Microsoft.App', 'Microsoft.ContainerRegistry', 'Microsoft.DBforPostgreSQL', 'Microsoft.KeyVault',
        'Microsoft.ManagedIdentity', 'Microsoft.Network', 'Microsoft.OperationalInsights') {
        $s = (Az @('provider', 'show', '-n', $ns, '--query', 'registrationState', '-o', 'tsv')).Out.Trim()
        if ($s -ne 'Registered') { Info "Enabling $ns in this subscription..."; Az @('provider', 'register', '-n', $ns, '--wait') | Out-Null }
    }
    Ok 'The subscription has the Azure services it needs.'
}

function Get-Crane {
    $crane = Join-Path $PSScriptRoot 'tools\crane.exe'
    if (-not (Test-Path $crane)) { Stop-Setup 'The package is incomplete: install\tools\crane.exe is missing.' }
    return $crane
}

function Push-Images([string]$Registry, [string]$LoginServer) {
    Step 'Copying the software into your private Azure registry (a few minutes)'
    $token = (Az @('acr', 'login', '-n', $Registry, '--expose-token', '--query', 'accessToken', '-o', 'tsv')).Out.Trim()
    $crane = Get-Crane
    $cfg = Join-Path $env:TEMP ('cwi-registry-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory $cfg | Out-Null
    $env:DOCKER_CONFIG = $cfg
    try {
        Invoke-Tool $crane @('auth', 'login', $LoginServer, '-u', '00000000-0000-0000-0000-000000000000', '-p', $token) | Out-Null
        foreach ($name in 'api', 'worker') {
            $img = $Release.images.$name
            Invoke-Tool $crane @('push', (Join-Path $PackageRoot $img.file), "$LoginServer/copilot-insights/${name}:$Version") | Out-Null
            Ok "Copied $name"
        }
    } finally {
        Remove-Item Env:\DOCKER_CONFIG -ErrorAction SilentlyContinue
        Remove-Item $cfg -Recurse -Force -ErrorAction SilentlyContinue
    }
}

function Invoke-Deployment([string]$Group, [string]$Name, [hashtable]$Parameters) {
    $p = @{}
    foreach ($k in $Parameters.Keys) { $p[$k] = @{ value = $Parameters[$k] } }
    $file = Join-Path $env:TEMP ('cwi-params-' + [guid]::NewGuid().ToString('N') + '.json')
    @{ '$schema' = 'https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#'; contentVersion = '1.0.0.0'; parameters = $p } |
        ConvertTo-Json -Depth 6 | Set-Content $file -Encoding UTF8
    try {
        $r = Az @('deployment', 'group', 'create', '-g', $Group, '-n', $Name, '--template-file', (Join-Path $PSScriptRoot 'azure\azuredeploy.json'),
            '--parameters', "@$file", '--query', 'properties.outputs', '-o', 'json') -AllowFail
    } finally { Remove-Item $file -Force -ErrorAction SilentlyContinue }
    if ($r.Code -ne 0) {
        $msg = ($r.Err -split "`n" | Where-Object { $_ -match '\S' } | Select-Object -Last 4) -join ' '
        Write-Log "Deployment $Name failed: $($r.Err)"
        Stop-Setup "Azure couldn't create the resources: $msg"
    }
    $o = $r.Out | ConvertFrom-Json
    $out = @{}
    foreach ($prop in $o.PSObject.Properties) { $out[$prop.Name] = $prop.Value.value }
    return $out
}

function Update-ContainerApp([string]$Group, [string]$App, [string]$Image) {
    $sub = (Az @('account', 'show', '--query', 'id', '-o', 'tsv')).Out.Trim()
    $url = "https://management.azure.com/subscriptions/$sub/resourceGroups/$Group/providers/Microsoft.App/containerApps/${App}?api-version=2024-03-01"
    $app = AzJson @('rest', '--method', 'get', '--url', $url)
    $app.properties.template.containers[0].image = $Image
    $body = @{ properties = @{ template = $app.properties.template } } | ConvertTo-Json -Depth 20
    $file = Join-Path $env:TEMP ('cwi-app-' + [guid]::NewGuid().ToString('N') + '.json')
    Set-Content $file $body -Encoding UTF8
    try { Az @('rest', '--method', 'patch', '--url', $url, '--body', "@$file", '--headers', 'Content-Type=application/json') | Out-Null }
    finally { Remove-Item $file -Force -ErrorAction SilentlyContinue }
}

function Install-InAzure {
    $state = Get-State
    $who = Connect-Azure 'to create the resources'
    $preferredSub = if ($state -and $state.type -eq 'azure') { $state.subscription } else { '' }
    $sub = Select-Subscription $preferredSub
    $defaultGroup = if ($state -and $state.type -eq 'azure') { $state.resource_group } else { Setting 'azure.resourceGroup' 'rg-copilot-insights' }
    $group = if ((Setting 'azure.resourceGroup') -and -not ($state -and $state.type -eq 'azure')) { Ok "Using resource group $defaultGroup (from the settings file)."; $defaultGroup } else { Ask 'Resource group name' $defaultGroup }

    $existing = AzJson @('group', 'list', '--query', "[?name=='$group'] | [0]")
    $installed = $null
    if ($existing -and $existing.tags -and ($existing.tags.PSObject.Properties.Name -contains 'copilot-insights-version')) { $installed = $existing.tags.'copilot-insights-version' }

    Step 'Checking the package'
    Test-PackageFiles @($Release.images.api.file, $Release.images.worker.file, 'install/tools/crane.exe', 'install/azure/azuredeploy.json')

    if ($installed) {
        if (-not (Confirm-Choice "Copilot Insights $installed is installed in $group. Update it to $Version? Data and settings are kept." $true)) { return }
        $outputs = AzJson @('deployment', 'group', 'show', '-g', $group, '-n', 'copilot-insights-apps', '--query', 'properties.outputs')
        $registry = $outputs.registryName.value
        Push-Images $registry $outputs.registryLoginServer.value
        Step 'Switching to the new version'
        foreach ($name in 'api', 'worker') {
            $appName = $outputs.("${name}AppName").value
            Update-ContainerApp $group $appName "$($outputs.registryLoginServer.value)/copilot-insights/${name}:$Version"
            Ok "Updated $name"
        }
        Az @('group', 'update', '-n', $group, '--set', "tags.copilot-insights-version=$Version") | Out-Null
        $url = $outputs.dashboardUrl.value
        if (Wait-Url "$url/health" 10) { Ok "Copilot Insights $Version is running at $url" } else { Warn "The update was applied but $url hasn't answered yet. Check it again in a few minutes." }
        Save-State @{ type = 'azure'; url = $url; subscription = $sub; resource_group = $group; region = $existing.location; version = $Version; self_signed = $false }
        return
    }

    $region = Select-Region $(if ($existing) { $existing.location } else { 'australiaeast' })
    Step 'Preparing the subscription'
    Test-RoleRights $sub $group 'installing'
    Register-Providers
    $tags = @{ app = 'copilot-insights' }
    foreach ($k in (ConvertTo-Hashtable (Setting 'azure.tags')).GetEnumerator()) { $tags[$k.Key] = $k.Value }
    $tagArgs = @($tags.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" })
    Az (@('group', 'create', '-n', $group, '-l', $region, '-o', 'none', '--tags') + $tagArgs) | Out-Null
    Ok "Resource group $group is ready."

    $adminPassword = New-AdminPassword
    $params = @{
        adminPassword = $adminPassword
        postgresAdminPassword = New-StrongPassword 32
        fernetKey = New-FernetKey
        secretKey = New-RandomString 64
        imageRegistry = ''
        imageTag = $Version
        tags = $tags
        deployApps = $false
        namePrefix = Setting 'azure.namePrefix' 'cowork'
        resourceNames = ConvertTo-Hashtable (Setting 'azure.resourceNames')
        allowedIpRanges = @(Setting 'azure.allowedIpRanges' @())
        vnetAddressPrefix = Setting 'azure.network.vnet' '10.40.0.0/16'
        appsSubnetPrefix = Setting 'azure.network.appsSubnet' '10.40.0.0/23'
        databaseSubnetPrefix = Setting 'azure.network.databaseSubnet' '10.40.2.0/24'
    }
    if ($params.allowedIpRanges.Count -gt 0) { Info "The dashboard will only answer these addresses: $($params.allowedIpRanges -join ', ')" }
    if ($params.resourceNames.Count -gt 0) { Info "Resource names from the settings file: $(($params.resourceNames.GetEnumerator() | Sort-Object Key | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join ', ')" }
    Step 'Creating the network, database, key vault and registry (10-20 minutes)'
    Info 'Passwords and keys are created on this computer and stored only in your Azure Key Vault.'
    $outputs = Invoke-Deployment $group 'copilot-insights-infra' $params
    Ok 'Created the network, private database, key vault and registry.'

    Push-Images $outputs['registryName'] $outputs['registryLoginServer']

    Step 'Starting Copilot Insights (about 5 minutes)'
    $params['deployApps'] = $true
    $outputs = Invoke-Deployment $group 'copilot-insights-apps' $params
    $url = $outputs['dashboardUrl']
    Az @('group', 'update', '-n', $group, '--set', "tags.copilot-insights-version=$Version") | Out-Null
    if (Wait-Url "$url/health" 10) { Ok "Copilot Insights is running at $url" }
    else { Warn "The resources were created but $url hasn't answered yet. Wait a few minutes, then open it in your browser." }

    Save-State @{ type = 'azure'; url = $url; subscription = $sub; resource_group = $group; region = $region; version = $Version; self_signed = $false }
    Show-AdminPassword $url $adminPassword
    Step 'Done'
    Info "Next: choose 'Connect to Microsoft 365' from the menu (a Global Administrator must sign in)."
    try { Start-Process $url } catch { }
}

function Uninstall-Azure {
    $state = Get-State
    Connect-Azure 'to remove the resources' | Out-Null
    $sub = Select-Subscription $(if ($state -and $state.type -eq 'azure') { $state.subscription } else { '' })
    $group = Ask 'Resource group to delete' $(if ($state -and $state.type -eq 'azure') { $state.resource_group } else { 'rg-copilot-insights' })
    Warn "This permanently deletes the resource group $group and everything in it, including all collected data."
    if ((Ask "Type the resource group name to confirm") -cne $group) { Info 'Nothing was deleted.'; return }
    $vaults = @(AzJson @('keyvault', 'list', '-g', $group, '--query', '[].name'))
    Step "Deleting $group (5-15 minutes)"
    Az @('group', 'delete', '-n', $group, '--yes') | Out-Null
    foreach ($v in $vaults) { Az @('keyvault', 'purge', '-n', $v) -AllowFail | Out-Null }
    if (Test-Path $StateFile) { Remove-Item $StateFile -Force }
    Ok "Deleted $group."
}

# ==================================================================================
# Connect to Microsoft 365
# ==================================================================================
$GraphAppId = '00000003-0000-0000-c000-000000000000'
$GraphRoles = @('AiEnterpriseInteraction.Read.All', 'AuditLogsQuery.Read.All', 'Directory.Read.All',
    'CopilotCostManagement.Read.All', 'CopilotCostManagement-Reports.Read.All', 'CopilotCostManagement-Policy.Read.All',
    'CopilotCostManagement-Assignment.Read.All', 'GroupMember.Read.All')

function Get-IanaTimeZone {
    $map = @{
        'AUS Eastern Standard Time' = 'Australia/Sydney'; 'E. Australia Standard Time' = 'Australia/Brisbane'
        'Cen. Australia Standard Time' = 'Australia/Adelaide'; 'AUS Central Standard Time' = 'Australia/Darwin'
        'W. Australia Standard Time' = 'Australia/Perth'; 'Tasmania Standard Time' = 'Australia/Hobart'
        'New Zealand Standard Time' = 'Pacific/Auckland'; 'Singapore Standard Time' = 'Asia/Singapore'
        'Tokyo Standard Time' = 'Asia/Tokyo'; 'India Standard Time' = 'Asia/Kolkata'
        'GMT Standard Time' = 'Europe/London'; 'W. Europe Standard Time' = 'Europe/Berlin'
        'Romance Standard Time' = 'Europe/Paris'; 'Eastern Standard Time' = 'America/New_York'
        'Central Standard Time' = 'America/Chicago'; 'Mountain Standard Time' = 'America/Denver'
        'Pacific Standard Time' = 'America/Los_Angeles'; 'UTC' = 'UTC'
    }
    $id = [TimeZoneInfo]::Local.Id
    if ($map.ContainsKey($id)) { return $map[$id] }
    return 'UTC'
}

function Graph([string]$Method, [string]$Path, $Body = $null, [switch]$AllowFail) {
    # az.cmd runs through cmd.exe, so the URL must not contain spaces or "&".
    $url = 'https://graph.microsoft.com/v1.0' + $Path.Replace(' ', '%20').Replace('&', '%26')
    $argList = @('rest', '--method', $Method, '--url', $url, '--output', 'json')
    $file = $null
    if ($null -ne $Body) {
        $file = Join-Path $env:TEMP ('cwi-graph-' + [guid]::NewGuid().ToString('N') + '.json')
        Set-Content $file ($Body | ConvertTo-Json -Depth 8) -Encoding UTF8
        $argList += @('--body', "@$file", '--headers', 'Content-Type=application/json')
    }
    try { $r = Az $argList -AllowFail:$AllowFail } finally { if ($file) { Remove-Item $file -Force -ErrorAction SilentlyContinue } }
    if ($r.Out) { return $r.Out | ConvertFrom-Json }
    return $null
}

function Get-OrCreateGroup([string]$Name, [string]$Description) {
    $found = Graph GET ("/groups?`$filter=displayName eq '" + $Name.Replace("'", "''") + "'")
    if (@($found.value).Count -gt 0) { Ok "Found the group '$Name'."; return $found.value[0].id }
    $nick = ($Name.ToLower() -replace '[^a-z0-9]+', '-').Trim('-')
    $g = Graph POST '/groups' @{ displayName = $Name; mailNickname = $nick.Substring(0, [Math]::Min(60, $nick.Length)); description = $Description; mailEnabled = $false; securityEnabled = $true }
    Ok "Created the group '$Name'."
    return $g.id
}

function Get-AppRegistrationName { return (Setting 'm365.appRegistrationName' $AppName) }

function Connect-Microsoft365 {
    $state = Get-State
    Info 'This step must be done by a Global Administrator of your Microsoft 365 tenant.'
    Info 'It creates the app registration Copilot Insights uses to read Cowork activity, grants'
    Info 'admin consent, creates two security groups, and enters it all into the dashboard.'
    Step 'Finding the dashboard'
    $dash = Connect-Dashboard $(if ($state) { $state.url } else { '' })
    if (-not $dash) { Stop-Setup 'The dashboard is needed for this step. Install Copilot Insights first, or check its address.' }

    $who = Connect-Azure 'as a Global Administrator' -NoSubscription
    $tenant = $who.tenant

    Step 'Creating the app registration'
    $graphSp = @((Graph GET "/servicePrincipals?`$filter=appId eq '$GraphAppId'").value)[0]
    $roles = @($graphSp.appRoles | Where-Object { $GraphRoles -contains $_.value })
    $foundRoles = @($roles | ForEach-Object { $_.value })
    foreach ($name in $GraphRoles) {
        if ($foundRoles -notcontains $name) { Warn "Microsoft doesn't expose the permission '$name' in this tenant's directory yet (preview permissions can take time to roll out); skipping it. The rest will still be requested." }
    }
    $redirect = "$($dash.Url)/auth/oidc/callback"
    $existing = @((Graph GET ("/applications?`$filter=displayName eq '" + (Get-AppRegistrationName).Replace("'", "''") + "'")).value)
    if ($existing.Count -gt 0) {
        $app = $existing[0]
        Ok 'Found the existing app registration; updating it.'
    } else {
        $app = Graph POST '/applications' @{ displayName = (Get-AppRegistrationName); signInAudience = 'AzureADMyOrg' }
        Ok "Created the app registration '$(Get-AppRegistrationName)'."
    }
    $uris = @($redirect)
    if ($app.web -and $app.web.redirectUris) { $uris = @($app.web.redirectUris + $redirect | Select-Object -Unique) }
    # Add to whatever the registration already has; never take permissions away.
    $access = @()
    $graphIds = @($roles | ForEach-Object { $_.id })
    $hadGraph = $false
    if ($app.requiredResourceAccess) {
        foreach ($res in $app.requiredResourceAccess) {
            if ($res.resourceAppId -eq $GraphAppId) {
                $hadGraph = $true
                $merged = @($res.resourceAccess | ForEach-Object { @{ id = $_.id; type = $_.type } })
                foreach ($id in $graphIds) { if (-not ($res.resourceAccess | Where-Object { $_.id -eq $id -and $_.type -eq 'Role' })) { $merged += @{ id = $id; type = 'Role' } } }
                $access += @{ resourceAppId = $GraphAppId; resourceAccess = $merged }
            } else {
                $access += @{ resourceAppId = $res.resourceAppId; resourceAccess = @($res.resourceAccess | ForEach-Object { @{ id = $_.id; type = $_.type } }) }
            }
        }
    }
    if (-not $hadGraph) { $access += @{ resourceAppId = $GraphAppId; resourceAccess = @($graphIds | ForEach-Object { @{ id = $_; type = 'Role' } }) } }
    Graph PATCH "/applications/$($app.id)" @{
        web = @{ redirectUris = $uris }
        groupMembershipClaims = 'SecurityGroup'
        requiredResourceAccess = $access
    } | Out-Null
    $sp = @((Graph GET "/servicePrincipals?`$filter=appId eq '$($app.appId)'").value)
    if ($sp.Count -gt 0) { $spId = $sp[0].id } else { $spId = (Graph POST '/servicePrincipals' @{ appId = $app.appId }).id }
    Ok 'Set the permissions and the sign-in address.'

    Step 'Granting admin consent'
    $granted = @((Graph GET "/servicePrincipals/$spId/appRoleAssignments").value | ForEach-Object { $_.appRoleId })
    foreach ($r in $roles) {
        if ($granted -notcontains $r.id) { Graph POST "/servicePrincipals/$spId/appRoleAssignments" @{ principalId = $spId; resourceId = $graphSp.id; appRoleId = $r.id } | Out-Null }
        Ok "Consented to $($r.value)"
    }

    Step 'Creating a client secret (valid for 12 months)'
    $expires = (Get-Date).AddMonths(12)
    $secret = Graph POST "/applications/$($app.id)/addPassword" @{ passwordCredential = @{ displayName = "copilot-insights $(Get-Date -Format 'yyyy-MM-dd')"; endDateTime = $expires.ToUniversalTime().ToString('o') } }
    Ok ("Created. It expires on {0:d MMMM yyyy} - put a reminder in your calendar to renew it (see the Installation Guide)." -f $expires)

    Step 'Creating the security groups'
    $adminName = Setting 'm365.groups.admins' 'Copilot Insights - Administrators'
    $orgName = Setting 'm365.groups.orgView' 'Copilot Insights - Organisation view'
    $execName = Setting 'm365.groups.execView' 'Copilot Insights - Executive view'
    $adminGroup = Get-OrCreateGroup $adminName 'Administer Microsoft Copilot Insights.'
    $orgGroup = Get-OrCreateGroup $orgName 'See organisation-wide reporting in Microsoft Copilot Insights.'
    $execGroup = Get-OrCreateGroup $execName 'See executive reporting (totals and trends, nobody named) in Microsoft Copilot Insights.'
    Info 'Administrators see only the Administration pages, not anyone''s Cowork tasks. Use a separate'
    Info 'admin account (not an everyday account) for each administrator.'
    $firstAdmin = Ask 'Email address of the first Copilot Insights administrator (their admin account)' $who.user
    try {
        $u = Graph GET "/users/$([uri]::EscapeDataString($firstAdmin))?`$select=id"
        Graph POST "/groups/$adminGroup/members/`$ref" @{ '@odata.id' = "https://graph.microsoft.com/v1.0/directoryObjects/$($u.id)" } -AllowFail | Out-Null
        Ok "$firstAdmin is an administrator."
    } catch { Warn "Couldn't add $firstAdmin to the administrators group; add them in the Entra admin centre." }
    Info "Add the people who should see organisation-wide reporting to '$orgName',"
    Info "and senior leaders to '$execName'. Anyone who can manage groups in Entra"
    Info "can add themselves to these groups, so agree who may change them."

    Step 'Entering the details into the dashboard'
    $tz = Ask 'Your organisation''s time zone' (Get-IanaTimeZone)
    $config = @{
        tenant_id = $tenant; client_id = $app.appId; client_secret = $secret.secretText
        admin_group_id = $adminGroup; org_view_group_id = $orgGroup; exec_view_group_id = $execGroup; time_zone = $tz
    }
    try { Invoke-Web PUT "$($dash.Url)/admin/config" $config $dash.Token -Insecure:$dash.Insecure | Out-Null }
    catch { Stop-Setup "The dashboard didn't accept the details: $(Get-WebError $_)" }
    Ok 'Saved in the dashboard (the secret is encrypted there and is not shown again).'

    Step 'Testing the connection (permissions can take a few minutes to apply)'
    $test = $null
    for ($i = 1; $i -le 9; $i++) {
        try { $test = Invoke-Web POST "$($dash.Url)/admin/test-connection" $null $dash.Token -Insecure:$dash.Insecure -TimeoutSec 120 } catch { $test = $null }
        if ($test -and $test.ok -and $test.audit_read) { break }
        Info "Not ready yet; trying again in 20 seconds ($i of 9)..."
        Start-Sleep -Seconds 20
    }
    if ($test -and $test.ok) {
        Ok "Connected. $($test.copilot_licensed_users) people have a Microsoft Copilot licence."
        if (-not $test.audit_read) { Warn "Audit log access isn't working yet: $($test.audit_detail). Test again from Settings later." }
        if (Confirm-Choice 'Start collecting the last 30 days of Cowork activity now?' $true) {
            Invoke-Web POST "$($dash.Url)/admin/backfill/run?lookback_days=30" $null $dash.Token -Insecure:$dash.Insecure | Out-Null
            Ok 'Collection started. It runs in the background; progress is on the dashboard''s Historical backfill page.'
        }
    } else {
        $detail = if ($test) { $test.detail } else { 'no answer' }
        Warn "The connection test didn't pass yet ($detail). Wait 10 minutes, then use Settings > Test connection in the dashboard."
    }
    Step 'Done'
    Info 'People can now sign in with their work account. Next: choose "Connect Azure OpenAI" from the menu,'
    Info 'then "Give access to Azure billing" if you want Azure pay-as-you-go spend on the cost pages.'
}

# ==================================================================================
# Give access to Azure billing (optional)
# ==================================================================================
# The cost pages read Copilot pay-as-you-go spend from Azure Cost Management as
# the app registration, so its service principal needs Cost Management Reader
# on each subscription the Copilot billing policies charge to.
function Grant-BillingAccess {
    $state = Get-State
    Info 'This gives the Copilot Insights app registration read-only access to Azure costs, so the'
    Info 'cost pages can show Copilot pay-as-you-go spend. It needs someone with Owner, User Access'
    Info 'Administrator or Role Based Access Control Administrator on the billing subscription(s).'
    Info 'Run "Connect to Microsoft 365" first: it creates the app registration.'
    Step 'Finding the dashboard'
    $dash = Connect-Dashboard $(if ($state) { $state.url } else { '' })
    if (-not $dash) { Stop-Setup 'The dashboard is needed for this step. Install Copilot Insights first, or check its address.' }

    Connect-Azure 'to give access to Azure billing' | Out-Null
    Step 'Finding the app registration'
    $name = Get-AppRegistrationName
    $sp = @(AzJson @('ad', 'sp', 'list', '--display-name', $name, '--query', '[].{id:id, appId:appId}'))
    if ($sp.Count -eq 0) { Stop-Setup "There's no app registration called '$name'. Run 'Connect to Microsoft 365' first." }
    Ok "Found '$name'."

    $subs = @(AzJson @('account', 'list', '--query', "[?state=='Enabled'].{name:name, id:id}"))
    $fromSettings = @(Setting 'billing.subscriptionIds' @())
    if ($fromSettings.Count -gt 0) {
        $ids = $fromSettings
        Info "Billing subscriptions from the settings file: $($ids -join ', ')"
    } else {
        Info 'Which subscriptions do your Copilot pay-as-you-go billing policies charge to? In the Microsoft 365'
        Info 'admin centre: Billing > Pay-as-you-go services > Billing policies; each policy shows its subscription.'
        for ($i = 0; $i -lt $subs.Count; $i++) { Info ("{0}. {1}  ({2})" -f ($i + 1), $subs[$i].name, $subs[$i].id) }
        $pick = Ask 'Subscription numbers or IDs, separated by commas' '1'
        $ids = @($pick.Split(',') | ForEach-Object { $_.Trim() } | Where-Object { $_ } | ForEach-Object {
                $n = 0; if ([int]::TryParse($_, [ref]$n) -and $n -ge 1 -and $n -le $subs.Count) { $subs[$n - 1].id } else { $_ } })
    }

    Step 'Assigning Cost Management Reader'
    $done = @()
    foreach ($id in $ids) {
        $r = Az @('role', 'assignment', 'create', '--assignee-object-id', $sp[0].id, '--assignee-principal-type', 'ServicePrincipal',
            '--role', 'Cost Management Reader', '--scope', "/subscriptions/$id", '-o', 'none') -AllowFail
        if ($r.Code -eq 0) { Ok "Cost Management Reader on $id"; $done += $id }
        else {
            Warn "Couldn't assign it on $id. Ask an Owner of that subscription to add the role assignment:"
            Info "  Subscription > Access control (IAM) > Add role assignment > Cost Management Reader >"
            Info "  User, group, or service principal > select '$name'."
            Write-Log "Role assignment on $id failed: $($r.Err)"
        }
    }
    if ($done.Count -eq 0) { Stop-Setup 'No access was given. Use the steps above, then enter the subscription IDs in Settings > Cost and credits.' }

    Step 'Entering the subscriptions into the dashboard'
    try { Invoke-Web PUT "$($dash.Url)/admin/config" @{ azure_subscription_ids = @($done) } $dash.Token -Insecure:$dash.Insecure | Out-Null }
    catch { Stop-Setup "The dashboard didn't accept the subscriptions: $(Get-WebError $_)" }
    Ok 'Saved. Costs are read on the next collection (role assignments can take up to 30 minutes to apply).'
}

# ==================================================================================
# Connect Azure OpenAI
# ==================================================================================
function Connect-AzureOpenAI {
    $state = Get-State
    Info 'Copilot Insights uses your own Azure OpenAI model to analyse tasks and coach people.'
    Step 'Finding the dashboard'
    $dash = Connect-Dashboard $(if ($state) { $state.url } else { '' })
    if (-not $dash) { Stop-Setup 'The dashboard is needed for this step.' }

    $choice = Choose 'How do you want to connect a model?' @('Create a new Azure OpenAI resource and model for me (recommended)', 'Use an Azure OpenAI deployment we already have')
    if ($choice -eq 1) {
        $endpoint = Ask 'Endpoint (for example https://strantheavy.openai.azure.com)'
        $deployment = Ask 'Deployment name'
        $key = Read-Secret 'API key'
    } else {
        Connect-Azure 'to create the model' | Out-Null
        $sub = Select-Subscription $(if ($state -and $state.subscription) { $state.subscription } else { '' })
        $group = Ask 'Resource group for the model' $(if ($state -and $state.resource_group) { $state.resource_group } else { 'rg-copilot-insights' })
        $region = Select-Region $(if ($state -and $state.region) { $state.region } else { 'australiaeast' })
        Az @('provider', 'register', '-n', 'Microsoft.CognitiveServices', '--wait') | Out-Null
        if ((Az @('group', 'exists', '-n', $group)).Out.Trim() -ne 'true') { Az @('group', 'create', '-n', $group, '-l', $region, '-o', 'none') | Out-Null }
        $account = 'cowork-openai-' + (New-RandomString 6 'abcdefghijklmnopqrstuvwxyz0123456789')
        Step 'Creating the Azure OpenAI resource'
        Az @('cognitiveservices', 'account', 'create', '-n', $account, '-g', $group, '-l', $region, '--kind', 'OpenAI', '--sku', 'S0', '--custom-domain', $account, '--yes', '-o', 'none') | Out-Null
        Ok "Created $account."

        Step 'Choosing and deploying a model'
        $models = @(AzJson @('cognitiveservices', 'account', 'list-models', '-n', $account, '-g', $group))
        $pick = $null
        foreach ($name in 'gpt-5.4-mini', 'gpt-5-mini', 'gpt-4.1-mini', 'gpt-4o-mini') {
            $cands = @($models | Where-Object { $_.name -eq $name -and $_.skus } | Sort-Object { $_.version } -Descending)
            foreach ($c in $cands) {
                foreach ($sku in 'Standard', 'DataZoneStandard', 'GlobalStandard') {
                    if (@($c.skus | ForEach-Object { $_.name }) -contains $sku) { $pick = @{ name = $c.name; version = $c.version; sku = $sku }; break }
                }
                if ($pick) { break }
            }
            if ($pick) { break }
        }
        if (-not $pick) { Stop-Setup "No suitable model is available in $region. Run this step again and choose another region (for example eastus2 or swedencentral)." }
        if ($pick.sku -eq 'GlobalStandard') { Warn "In $region this model runs as 'Global Standard': Microsoft may process requests in any of its regions (data stored at rest stays in $region)." }
        $deployed = $false
        foreach ($capacity in 50, 20, 10) {
            $r = Az @('cognitiveservices', 'account', 'deployment', 'create', '-n', $account, '-g', $group, '--deployment-name', $pick.name,
                '--model-name', $pick.name, '--model-version', $pick.version, '--model-format', 'OpenAI', '--sku-name', $pick.sku, '--sku-capacity', "$capacity", '-o', 'none') -AllowFail
            if ($r.Code -eq 0) { $deployed = $true; break }
            Write-Log "Deployment at capacity $capacity failed: $($r.Err)"
        }
        if (-not $deployed) { Stop-Setup "Azure didn't have capacity to deploy $($pick.name) in this subscription. Ask your Azure administrator to request Azure OpenAI quota, then run this step again." }
        Ok "Deployed $($pick.name) ($($pick.sku))."
        $endpoint = (Az @('cognitiveservices', 'account', 'show', '-n', $account, '-g', $group, '--query', 'properties.endpoint', '-o', 'tsv')).Out.Trim()
        $deployment = $pick.name
        $kr = Az @('cognitiveservices', 'account', 'keys', 'list', '-n', $account, '-g', $group, '--query', 'key1', '-o', 'tsv') -AllowFail
        if ($kr.Code -ne 0) { Stop-Setup 'Key-based access is turned off for Azure OpenAI in this subscription (an Azure Policy). Ask your Azure administrator to allow keys for this resource.' }
        $key = $kr.Out.Trim()
    }

    Step 'Entering the model into the dashboard'
    try { Invoke-Web PUT "$($dash.Url)/admin/config" @{ aoai_endpoint = $endpoint; aoai_deployment = $deployment; aoai_key = $key } $dash.Token -Insecure:$dash.Insecure | Out-Null }
    catch { Stop-Setup "The dashboard didn't accept the details: $(Get-WebError $_)" }
    $ok = $false
    for ($i = 1; $i -le 6; $i++) {
        try { $t = Invoke-Web POST "$($dash.Url)/admin/test-aoai" $null $dash.Token -Insecure:$dash.Insecure -TimeoutSec 120; if ($t.ok) { $ok = $true; break } } catch { }
        Info "The model isn't answering yet; trying again in 20 seconds ($i of 6)..."
        Start-Sleep -Seconds 20
    }
    if ($ok) {
        Ok 'The model answered. Analysis runs after each collection.'
        try { Invoke-Web POST "$($dash.Url)/admin/analysis/run" $null $dash.Token -Insecure:$dash.Insecure | Out-Null; Ok 'Started analysing the tasks collected so far.' } catch { }
    } else { Warn 'Saved, but the model did not answer the test. Use Settings > Test Azure OpenAI in the dashboard in a few minutes.' }
    Step 'Done'
}

# ==================================================================================
# Menu
# ==================================================================================
function Show-Menu {
    Clear-Host
    Write-Host ''
    Write-Host "  $AppName  -  version $Version" -ForegroundColor Cyan
    Write-Host '  ------------------------------------------------------------'
    $s = Get-State
    if ($s) { Write-Host "  Installed: $($s.type), version $($s.version), at $($s.url)" -ForegroundColor DarkGray }
    Write-Host ''
    Write-Host '   1. Install or update on this computer (Docker)'
    Write-Host '   2. Install or update in Azure'
    Write-Host '   3. Connect to Microsoft 365            (Global Administrator)'
    Write-Host '   4. Connect Azure OpenAI'
    Write-Host '   5. Give access to Azure billing          (optional)'
    Write-Host '   6. Uninstall'
    Write-Host '   7. Exit'
    Write-Host ''
    return (Ask 'Choose an option' '')
}

function Invoke-Action([string]$Name) {
    try {
        switch ($Name) {
            'docker' { Install-WithDocker }
            'azure' { Install-InAzure }
            'm365' { Connect-Microsoft365 }
            'openai' { Connect-AzureOpenAI }
            'billing' { Grant-BillingAccess }
            'uninstall' {
                $c = Choose 'Uninstall from where?' @('This computer (Docker)', 'Azure', 'Cancel') 3
                if ($c -eq 0) { Uninstall-Docker } elseif ($c -eq 1) { Uninstall-Azure }
            }
        }
    } catch [SetupStop] {
        Write-Host ''
        Write-Host "   X   $($_.Exception.Message)" -ForegroundColor Red
    } catch {
        Write-Log "ERROR $($_.Exception.Message) $($_.ScriptStackTrace)"
        Write-Host ''
        Write-Host "   X   Something went wrong: $($_.Exception.Message)" -ForegroundColor Red
        Write-Host "       Details are in $LogFile - send that file to your support contact." -ForegroundColor Red
    }
    Write-Host ''
    Pause-Setup 'Press Enter to return to the menu'
}

Write-Log "Setup started, version $Version, PowerShell $($PSVersionTable.PSVersion)"
if ($Action) { Invoke-Action $Action; exit 0 }
while ($true) {
    switch (Show-Menu) {
        '1' { Invoke-Action 'docker' }
        '2' { Invoke-Action 'azure' }
        '3' { Invoke-Action 'm365' }
        '4' { Invoke-Action 'openai' }
        '5' { Invoke-Action 'billing' }
        '6' { Invoke-Action 'uninstall' }
        '7' { exit 0 }
    }
}
