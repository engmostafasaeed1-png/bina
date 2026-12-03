<#
.SYNOPSIS
    Project 3D AI on this laptop: set up, run, back up and provision companies with one command.

.DESCRIPTION
    Runs the laptop stack (laptop/docker-compose.laptop.yml, project "manara-laptop") behind
    Caddy on https://<address>, with Keycloak at /auth and the API at /api.

    manara.ps1 setup                  first time: address, owner, secrets, images, database
    manara.ps1 up [--build]           start everything (and run database migrations)
    manara.ps1 down                   stop everything; the data stays in the volumes
    manara.ps1 status                 health of each service and the URL to share
    manara.ps1 address <name-or-ip>   move to a new address (no frontend rebuild)
    manara.ps1 backup                 encrypted backup into D:\ManaraBackups\<date>
    manara.ps1 restore <folder>       restore one of those backups
    manara.ps1 demo seed|reset [--force]
    manara.ps1 company ...            python -m app.platform company ... (e.g. company list)
    manara.ps1 owner ...              python -m app.platform owner ...
    manara.ps1 demo-users ...         python -m app.platform demo-users ...
    manara.ps1 logs [service]         follow the logs
    manara.ps1 firewall               allow TCP 443 from Private networks (asks first)

    Passwords are typed at a prompt and passed on stdin, never on a command line.
    Run it with: powershell -ExecutionPolicy Bypass -File laptop\manara.ps1 <command>
#>
param([string]$Command = 'help')

$script:LaptopDir = $PSScriptRoot
$script:ComposeFile = Join-Path $PSScriptRoot 'docker-compose.laptop.yml'
$script:EnvFile = Join-Path $PSScriptRoot '.env.local'
$script:StateDir = Join-Path $PSScriptRoot '.state'
$script:ProjectName = 'manara-laptop'
$script:Realm = 'manara'
$script:WebClientId = 'bina-web'
$script:DemoUsersFile = 'laptop/.state/demo-users.json'  # as the cli container sees it (/app)
$script:Utf8NoBom = New-Object System.Text.UTF8Encoding $false

# --- Pure functions (laptop/tests/manara.Tests.ps1) ---------------------------------------------

function Get-MemoryBudget {
    <# Memory limit per compose service in MB (ruling F31); the compose file must match. #>
    $budget = [ordered]@{}
    $budget['keycloak'] = 768  # JVM heap capped at 512 MB (JAVA_OPTS_KC_HEAP)
    $budget['db'] = 512
    $budget['api'] = 384
    $budget['worker'] = 384
    $budget['cli'] = 384       # one-off commands only (migrations, platform CLI, demo seed)
    $budget['frontend'] = 256
    $budget['s3'] = 256
    $budget['caddy'] = 64
    $budget['mail'] = 64
    return $budget
}

function New-RandomBytes([int]$Count) {
    $bytes = New-Object byte[] $Count
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return , $bytes
}

function ConvertTo-UrlSafeBase64([byte[]]$Bytes) {
    return [Convert]::ToBase64String($Bytes).Replace('+', '-').Replace('/', '_')
}

function New-Secret([int]$Bytes = 24) {
    <# A random secret that is safe in .env files, URLs and JSON (A-Z a-z 0-9 - _). #>
    return (ConvertTo-UrlSafeBase64 (New-RandomBytes $Bytes)).TrimEnd('=')
}

function Test-ManaraAddress([string]$Address) {
    <# A host name (e.g. laptop.local) or an IPv4 address; no scheme, port or path. #>
    if ([string]::IsNullOrWhiteSpace($Address)) { return $false }
    # \A and \z: .NET's $ also matches before a final newline (review M-3).
    if ($Address -match '\A[0-9.]+\z') {
        $parts = $Address.Split('.')
        if ($parts.Count -ne 4) { return $false }
        foreach ($part in $parts) {
            if ($part -notmatch '\A\d{1,3}\z' -or [int]$part -gt 255) { return $false }
        }
        return $true
    }
    $label = '[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?'
    return ($Address.Length -le 253) -and ($Address -match "\A$label(\.$label)*\z")
}

function Get-AddressSettings([string]$Address) {
    <# The .env.local values that follow the address. Lower case: browsers lower-case the host,
       and Keycloak compares redirect URIs exactly. #>
    if (-not (Test-ManaraAddress $Address)) {
        throw "'$Address' is not a host name or IPv4 address (no https://, port or path)."
    }
    $address = $Address.ToLowerInvariant()
    $origin = "https://$address"
    $settings = [ordered]@{}
    $settings['MANARA_ADDRESS'] = $address
    $settings['MANARA_ORIGIN'] = $origin
    $settings['KC_HOSTNAME'] = "$origin/auth"
    $settings['BINA_OIDC_ISSUER'] = "$origin/auth/realms/$script:Realm"
    $settings['BINA_PUBLIC_APP_URL'] = $origin
    return $settings
}

function Get-DefaultBackupRoot {
    if (Test-Path 'D:\') { return 'D:/ManaraBackups' }
    return ($env:USERPROFILE -replace '\\', '/') + '/ManaraBackups'
}

function New-EnvLocal([string]$Address) {
    <# Every value of laptop/.env.local, with freshly generated secrets. #>
    $envLocal = Get-AddressSettings $Address
    $envLocal['POSTGRES_PASSWORD'] = New-Secret
    $envLocal['BINA_APP_DB_PASSWORD'] = New-Secret
    $envLocal['KC_DB_PASSWORD'] = New-Secret
    $envLocal['KEYCLOAK_ADMIN_PASSWORD'] = New-Secret
    $hex = -join ((New-RandomBytes 4) | ForEach-Object { $_.ToString('x2') })
    $envLocal['S3_ACCESS_KEY'] = "manara-$hex"
    $envLocal['S3_SECRET_KEY'] = New-Secret
    # Fernet: urlsafe base64 of exactly 32 bytes, padding kept (ruling F38).
    $envLocal['BINA_SECRETS_KEY'] = ConvertTo-UrlSafeBase64 (New-RandomBytes 32)
    $envLocal['BINA_DIRECTORY_CLIENT_SECRET'] = New-Secret 32
    $envLocal['MANARA_PROVISIONING_CLIENT_SECRET'] = New-Secret 32
    $envLocal['MANARA_BACKUP_ROOT'] = Get-DefaultBackupRoot
    return $envLocal
}

function ConvertTo-EnvText($EnvLocal) {
    $lines = @(
        '# Generated by manara.ps1 setup. Secrets for the laptop stack: never commit, never share.',
        '# The address values change with `manara.ps1 address`; the secrets must stay as they are,',
        '# because the database, Keycloak and the stored AI key were set up with them.'
    )
    foreach ($key in $EnvLocal.Keys) { $lines += "$key=$($EnvLocal[$key])" }
    return ($lines -join "`n") + "`n"
}

function ConvertFrom-EnvText([string]$Text) {
    $envLocal = [ordered]@{}
    foreach ($line in ($Text -split "`r?`n")) {
        if ($line -match '^\s*#' -or $line -notmatch '=') { continue }
        $key, $value = $line.Split('=', 2)
        $envLocal[$key.Trim()] = $value
    }
    return $envLocal
}

function Get-CaddyConfig([string]$Template, [string]$Address) {
    return $Template.Replace('{{ADDRESS}}', $Address)
}

function Get-RuntimeConfigJson([string]$Address) {
    <# /config.json for the frontend (ruling F18): issuer and client only. #>
    $settings = Get-AddressSettings $Address
    $config = [ordered]@{ oidcIssuer = $settings['BINA_OIDC_ISSUER']; oidcClientId = $script:WebClientId }
    return ($config | ConvertTo-Json -Compress)
}

function Get-KcadmAddressScript([string]$Origin) {
    <# Bash run inside the keycloak container: bina-web's redirect URIs and web origins follow the
       address (ruling F15; the realm file is imported only once). The admin password stays in
       the container's environment; it is never on a command line outside it. #>
    $kc = '/opt/keycloak/bin/kcadm.sh'
    $cfg = '--config /tmp/kcadm-manara.config'
    return @(
        'set -eu',
        "trap 'rm -f /tmp/kcadm-manara.config' EXIT",
        # kcadm reads the password from KC_CLI_PASSWORD: never in a process's argv (review M-1).
        "KC_CLI_PASSWORD=""`$KC_BOOTSTRAP_ADMIN_PASSWORD"" $kc config credentials --server http://localhost:8080/auth --realm master --user admin $cfg",
        "id=`$($kc get clients -r $script:Realm -q clientId=$script:WebClientId --fields id --format csv --noquotes $cfg)",
        "test -n ""`$id""",
        "$kc update ""clients/`$id"" -r $script:Realm $cfg -s 'redirectUris=[""$Origin/*""]' -s 'webOrigins=[""$Origin""]' -s 'attributes.""post.logout.redirect.uris""=$Origin/*'",
        "echo ""bina-web now redirects to $Origin"""
    ) -join "`n"
}

function Set-Address($EnvLocal, [string]$Address, [string]$CaddyTemplate) {
    <# Everything an address change rewrites, without touching disk or Docker: the new
       .env.local values (secrets kept), the Caddyfile, config.json and the kcadm script. #>
    $settings = Get-AddressSettings $Address
    $updated = [ordered]@{}
    foreach ($key in $EnvLocal.Keys) { $updated[$key] = $EnvLocal[$key] }
    foreach ($key in $settings.Keys) { $updated[$key] = $settings[$key] }
    $address = $settings['MANARA_ADDRESS']
    return [pscustomobject]@{
        EnvLocal    = $updated
        Caddyfile   = Get-CaddyConfig $CaddyTemplate $address
        ConfigJson  = Get-RuntimeConfigJson $address
        KcadmScript = Get-KcadmAddressScript $settings['MANARA_ORIGIN']
    }
}

function Get-SetupOptions([string[]]$Arguments) {
    <# setup flags. --non-interactive (for the smoke test and scripts) takes --address, --owner-email
       and --secrets-file (lines OWNER_PASSWORD= and DEMO_PASSWORD=), so no password is typed or put
       in a command line. It never touches the Windows firewall. #>
    $o = @{ NonInteractive = $false; Address = ''; OwnerEmail = ''; OwnerPassword = ''; DemoPassword = '' }
    $secretsFile = ''
    if ($null -eq $Arguments) { $Arguments = @() }
    for ($i = 0; $i -lt $Arguments.Count; $i++) {
        switch ($Arguments[$i]) {
            '--non-interactive' { $o.NonInteractive = $true }
            '--address' { $i++; $o.Address = [string]$Arguments[$i] }
            '--owner-email' { $i++; $o.OwnerEmail = [string]$Arguments[$i] }
            '--secrets-file' { $i++; $secretsFile = [string]$Arguments[$i] }
            default { throw "Unknown setup option: $($Arguments[$i])" }
        }
    }
    if (-not $o.NonInteractive) { return $o }
    if (-not (Test-ManaraAddress $o.Address)) { throw '--non-interactive needs --address (a host name or IPv4 address).' }
    if ($o.OwnerEmail -notmatch '^[^@\s]+@[^@\s]+\.[^@\s]+$') { throw '--non-interactive needs --owner-email.' }
    if (-not $secretsFile -or -not (Test-Path $secretsFile)) { throw '--non-interactive needs --secrets-file with OWNER_PASSWORD and DEMO_PASSWORD.' }
    $values = ConvertFrom-EnvText ([System.IO.File]::ReadAllText($secretsFile))
    $o.OwnerPassword = [string]$values['OWNER_PASSWORD']
    $o.DemoPassword = [string]$values['DEMO_PASSWORD']
    if ($o.OwnerPassword.Length -lt 10) { throw 'OWNER_PASSWORD in the secrets file needs at least 10 characters.' }
    if ($o.DemoPassword.Length -lt 8) { throw 'DEMO_PASSWORD in the secrets file needs at least 8 characters.' }
    return $o
}

function Get-FirewallRule {
    <# The only system change the kit makes, and only after asking: HTTPS from Private networks. #>
    return @{
        DisplayName = 'Manara HTTPS (TCP 443, Private networks)'
        Direction   = 'Inbound'
        Protocol    = 'TCP'
        LocalPort   = 443
        Profile     = 'Private'
        Action      = 'Allow'
    }
}

function Get-ExposureWarnings($Profiles, $Rules) {
    <# What makes Manara reachable beyond a Private network, read-only (review C-I1). Windows
       allows a connection when ANY allow rule matches: a Docker Desktop rule on Public or Any
       opens 443 on every network, whatever the kit's own Private-only rule says. #>
    $warnings = @()
    foreach ($p in @($Profiles)) {
        if ($null -ne $p -and "$($p.NetworkCategory)" -eq 'Public') {
            $warnings += "The network '$($p.Name)' is set to Public. Set it to Private (Windows Settings > Network) before customers connect, or keep Manara on this laptop only (MANARA_BIND_IP=127.0.0.1)."
        }
    }
    foreach ($r in @($Rules)) {
        if ($null -eq $r) { continue }
        $enabled = "$($r.Enabled)" -in @('True', '1')
        $inboundAllow = "$($r.Direction)" -eq 'Inbound' -and "$($r.Action)" -eq 'Allow'
        if ($enabled -and $inboundAllow -and "$($r.DisplayName)" -match 'docker' -and "$($r.Profile)" -match 'Public|Any') {
            $warnings += "The firewall rule '$($r.DisplayName)' allows Docker Desktop on $($r.Profile) networks, so Manara is reachable on any network, Public Wi-Fi included. Limit that rule to Private in Windows Defender Firewall (wf.msc), or set MANARA_BIND_IP=127.0.0.1."
        }
    }
    return ,$warnings
}

function Get-FirewallExposure {
    <# Reads the active network profiles and Docker's inbound rules; it never changes a rule. #>
    try {
        $profiles = @(Get-NetConnectionProfile -ErrorAction Stop)
        $rules = @(Get-NetFirewallRule -Direction Inbound -Action Allow -Enabled True -ErrorAction Stop |
            Where-Object { $_.DisplayName -match 'docker' })
    } catch {
        return ,@("Could not read the network profile or the firewall rules ($($_.Exception.Message)). Check by hand that the Wi-Fi is Private and that no Docker Desktop rule allows Public networks.")
    }
    return ,(Get-ExposureWarnings $profiles $rules)
}

function Write-ExposureWarnings {
    foreach ($warning in (Get-FirewallExposure)) { Write-Host "WARNING: $warning" -ForegroundColor Red }
}

function Test-WorkerReady([string]$PsLine) {
    <# "running healthy" from docker compose ps: the worker's heartbeat is fresh. #>
    return ($PsLine.Trim() -eq 'running healthy')
}

# --- Docker and files ---------------------------------------------------------------------------

$script:DefaultNetwork = @{
    # The stack's network (docker-compose.laptop.yml): Caddy's fixed address sits outside the
    # range Docker assigns from, so no other container can take it. Overridable in .env.local.
    MANARA_NET_SUBNET = '172.30.241.0/24'
    MANARA_NET_RANGE  = '172.30.241.128/25'
    MANARA_CADDY_IP   = '172.30.241.10'
}

function Get-NetworkSettings($EnvLocal) {
    <# The configured subnet and dynamic range: .env.local's values, else the defaults. #>
    $settings = @{}
    foreach ($key in $script:DefaultNetwork.Keys) {
        $value = if ($EnvLocal -and $EnvLocal[$key]) { $EnvLocal[$key] } else { $script:DefaultNetwork[$key] }
        $settings[$key] = $value
    }
    return $settings
}

function Test-NetworkNeedsRecreate([string]$IpamJson, [string]$Subnet, [string]$Range) {
    <# True when the stack's existing network (its `docker network inspect` IPAM config, as JSON)
       was created without the configured subnet and range: Compose then refuses `up` with
       "network config differs" until `down` removes it. No network (empty input): false. #>
    if ([string]::IsNullOrWhiteSpace($IpamJson) -or $IpamJson.Trim() -eq 'null') { return $false }
    $configs = @($IpamJson | ConvertFrom-Json)
    foreach ($config in $configs) {
        if ($config.Subnet -eq $Subnet -and $config.IPRange -eq $Range) { return $false }
    }
    return $true
}

function Initialize-DockerPath {
    if (Get-Command docker -ErrorAction SilentlyContinue) { return }
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA 'Programs\DockerDesktop\resources\bin'),
        (Join-Path $env:ProgramFiles 'Docker\Docker\resources\bin')
    )
    foreach ($dir in $candidates) {
        if (Test-Path (Join-Path $dir 'docker.exe')) { $env:PATH = "$dir;$env:PATH"; return }
    }
    throw 'Docker is not installed or not on PATH. Install and start Docker Desktop first.'
}

function Invoke-Native {
    <# Runs a native command; stderr passes through; a non-zero exit throws. #>
    param([string]$Exe, [string[]]$Arguments, [string]$InputText, [string]$Label = $Exe)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        if ($PSBoundParameters.ContainsKey('InputText')) { $InputText | & $Exe @Arguments }
        else { & $Exe @Arguments }
        $code = $LASTEXITCODE
    } finally { $ErrorActionPreference = $previous }
    if ($code -ne 0) { throw "$Label failed (exit $code); see the messages above." }
}

function Get-ComposeArgs {
    return @('compose', '-p', $script:ProjectName, '-f', $script:ComposeFile, '--env-file', $script:EnvFile)
}

function Invoke-Compose {
    <# docker compose for this stack. A simple function on purpose: its arguments (-d, -T, --wait)
       are passed through, and arrays among them are flattened. #>
    $flat = @()
    foreach ($a in $args) { $flat += $a }
    Invoke-Native -Exe 'docker' -Arguments ((Get-ComposeArgs) + $flat) -Label (Get-ComposeLabel $flat)
}

function Get-ComposeLabel([string[]]$Arguments) {
    <# "docker compose exec db" and the like: what failed, never the full command line. #>
    $words = @($Arguments | Where-Object { $_ -notmatch '^-' } | Select-Object -First 1)
    return "docker compose $($words -join ' ')"
}

function Invoke-ComposeWithInput([string]$InputText, [string[]]$Arguments) {
    Invoke-Native -Exe 'docker' -Arguments ((Get-ComposeArgs) + $Arguments) -InputText $InputText -Label (Get-ComposeLabel $Arguments)
}

function Invoke-InContainer([string]$Service, [string]$Script, [string[]]$Env = @()) {
    <# A bash script inside a running service, passed as base64 so PowerShell's native argument
       quoting and CRLF stdin cannot mangle it. #>
    $b64 = [Convert]::ToBase64String($script:Utf8NoBom.GetBytes($Script))
    $envArgs = @()
    foreach ($name in $Env) { $envArgs += @('-e', $name) }
    Invoke-Compose (@('exec', '-T') + $envArgs + @($Service, 'bash', '-c', "echo $b64 | base64 -d | bash"))
}

function Write-TextFile([string]$Path, [string]$Text) {
    $dir = Split-Path -Parent $Path
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force $dir | Out-Null }
    [System.IO.File]::WriteAllText($Path, $Text, $script:Utf8NoBom)
}

function Assert-EnvLocal($EnvLocal, [string]$Source = 'laptop\.env.local') {
    <# Every value New-EnvLocal makes must be there and non-empty (review M-2). #>
    $missing = @((New-EnvLocal -Address 'check.local').Keys | Where-Object { -not $EnvLocal[$_] })
    if ($missing.Count -gt 0) { throw "$Source lacks $($missing -join ', '). Run manara.ps1 setup, or restore a backup." }
}

function Read-EnvLocal {
    if (-not (Test-Path $script:EnvFile)) { throw 'laptop\.env.local is missing: run manara.ps1 setup first.' }
    $envLocal = ConvertFrom-EnvText ([System.IO.File]::ReadAllText($script:EnvFile))
    Assert-EnvLocal $envLocal
    return $envLocal
}

function Get-ComposeOutput {
    <# Like Invoke-Compose, but returns stdout as one string (stderr still shows). #>
    $flat = @()
    foreach ($a in $args) { $flat += $a }
    $composeArgs = (Get-ComposeArgs) + $flat
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $lines = & docker @composeArgs
        $code = $LASTEXITCODE
    } finally { $ErrorActionPreference = $previous }
    if ($code -ne 0) { throw "$(Get-ComposeLabel $flat) failed (exit $code); see the messages above." }
    return (@($lines) -join "`n")
}

function Write-EnvLocal($EnvLocal) { Write-TextFile $script:EnvFile (ConvertTo-EnvText $EnvLocal) }

function Get-CaddyTemplate { return [System.IO.File]::ReadAllText((Join-Path $script:LaptopDir 'Caddyfile.tmpl')) }

function Write-RuntimeFiles($EnvLocal) {
    <# laptop/.state/caddy/Caddyfile and laptop/.state/public/config.json from the address. #>
    $result = Set-Address -EnvLocal $EnvLocal -Address $EnvLocal['MANARA_ADDRESS'] -CaddyTemplate (Get-CaddyTemplate)
    Write-TextFile (Join-Path $script:StateDir 'caddy\Caddyfile') $result.Caddyfile
    Write-TextFile (Join-Path $script:StateDir 'public\config.json') $result.ConfigJson
    $root = $EnvLocal['MANARA_BACKUP_ROOT'] -replace '/', '\'
    if (-not (Test-Path $root)) { New-Item -ItemType Directory -Force $root | Out-Null }
    return $result
}

function Read-Secret([string]$Prompt, [int]$MinLength = 8, [switch]$Once) {
    while ($true) {
        $first = ConvertFrom-SecureText (Read-Host -AsSecureString $Prompt)
        if ($first.Length -lt $MinLength) { Write-Host "At least $MinLength characters." -ForegroundColor Yellow; continue }
        if ($Once) { return $first }
        $second = ConvertFrom-SecureText (Read-Host -AsSecureString 'Again, to check')
        if ($first -ceq $second) { return $first }
        Write-Host 'The two entries differ. Try again.' -ForegroundColor Yellow
    }
}

function ConvertFrom-SecureText([securestring]$Secure) {
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($Secure)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
}

function Read-Value([string]$Prompt, [string]$Default) {
    $suffix = if ($Default) { " [$Default]" } else { '' }
    $value = Read-Host "$Prompt$suffix"
    if ([string]::IsNullOrWhiteSpace($value)) { return $Default }
    return $value.Trim()
}

function Confirm-Action([string]$Question) {
    return (Read-Host "$Question [y/N]") -match '^(y|yes)$'
}

# --- Steps --------------------------------------------------------------------------------------

function Sync-StackNetwork {
    <# Before any `up`: a stack created before the fixed network (or with other values) has a
       network Compose will not reuse. `down` removes the containers and that network only; the
       volumes, and so all data, stay (never -v). #>
    $net = Get-NetworkSettings (ConvertFrom-EnvText ([System.IO.File]::ReadAllText($script:EnvFile)))
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $ipam = & docker network inspect "$($script:ProjectName)_default" --format '{{json .IPAM.Config}}' 2>$null
        $found = $LASTEXITCODE -eq 0
    } finally { $ErrorActionPreference = $previous }
    if (-not $found) { return }
    if (Test-NetworkNeedsRecreate (@($ipam) -join '') $net['MANARA_NET_SUBNET'] $net['MANARA_NET_RANGE']) {
        Write-Host 'The stack network changed: recreating the containers once (your data stays).' -ForegroundColor Yellow
        Invoke-Compose down
    }
}

function Start-Database {
    Sync-StackNetwork
    Invoke-Compose up -d --wait db
    # Idempotent: creates bina_app and the keycloak role and database when the volume predates them.
    Invoke-Compose exec -T db sh /docker-entrypoint-initdb.d/10-manara.sh
}

function Invoke-Migrations {
    Write-Host 'Database migrations...'
    Invoke-Compose run --rm --no-deps cli python -m alembic upgrade head
}

function Start-Stack([string[]]$Extra = @()) {
    Start-Database
    Invoke-Migrations
    Invoke-Compose (@('up', '-d', '--wait', '--wait-timeout', '900') + $Extra)
    Export-CaCertificate
}

function Export-CaCertificate {
    <# Caddy's local CA, for customer devices (also served at https://<address>/manara-ca.crt). #>
    $target = Join-Path $script:StateDir 'manara-ca.crt'
    try { Invoke-Compose cp caddy:/data/caddy/pki/authorities/local/root.crt $target }
    catch { Write-Host 'The CA certificate is not ready yet; run status again in a minute.' -ForegroundColor Yellow }
}

function Get-CliInvocation([string]$Module, [string[]]$Arguments = @(), [switch]$NoTty) {
    <# How to run `python -m <Module> <Arguments>` in the cli container with the arguments intact.
       Windows PowerShell 5.1 does not escape embedded double quotes for native commands, so a
       value such as  x" --country EG "y  would be split into extra arguments (review M-4). The
       arguments therefore travel as JSON in MANARA_CLI_ARGS (docker compose run -e NAME reads
       it from this process); the docker command line holds constants only. #>
    if ($Module -notin @('app.platform', 'app.demo')) { throw "Not a Project 3D AI CLI module: $Module" }
    $json = ConvertTo-Json -InputObject @($Arguments | ForEach-Object { [string]$_ }) -Compress
    if ($Arguments.Count -eq 0) { $json = '[]' }
    $runner = "import json, os, runpy, sys; sys.argv = ['$Module'] + json.loads(os.environ['MANARA_CLI_ARGS']); runpy.run_module('$Module', run_name='__main__', alter_sys=True)"
    $argv = @('run', '--rm', '--no-deps', '-e', 'MANARA_CLI_ARGS')
    if ($NoTty) { $argv += '-T' }
    $argv += @('cli', 'python', '-c', $runner)
    return [pscustomobject]@{ Module = $Module; Argv = $argv; ArgsJson = $json }
}

function Invoke-Cli([string]$Module, [string[]]$Arguments, [string]$InputText) {
    $withInput = $PSBoundParameters.ContainsKey('InputText')
    $call = Get-CliInvocation -Module $Module -Arguments $Arguments -NoTty:$withInput
    $env:MANARA_CLI_ARGS = $call.ArgsJson
    try {
        if ($withInput) { Invoke-ComposeWithInput $InputText $call.Argv }
        else { Invoke-Compose $call.Argv }
    } finally { Remove-Item Env:\MANARA_CLI_ARGS -ErrorAction SilentlyContinue }
}

function Invoke-Platform([string[]]$Arguments, [string]$InputText) {
    if ($PSBoundParameters.ContainsKey('InputText')) { Invoke-Cli 'app.platform' $Arguments $InputText }
    else { Invoke-Cli 'app.platform' $Arguments }
}

function Add-FirewallRule {
    $rule = Get-FirewallRule
    if (Get-NetFirewallRule -DisplayName $rule.DisplayName -ErrorAction SilentlyContinue) {
        Write-Host "Firewall rule '$($rule.DisplayName)' exists already."
        return
    }
    Write-Host 'Customer devices on the same Wi-Fi or LAN reach Project 3D AI on TCP port 443.'
    if (-not (Confirm-Action "Add the Windows Firewall rule '$($rule.DisplayName)' (inbound, Private networks only)?")) {
        Write-Host 'Skipped. Run manara.ps1 firewall later, or only this laptop can open Project 3D AI.'
        return
    }
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if ($principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        New-NetFirewallRule @rule | Out-Null
    } else {
        $cmd = "New-NetFirewallRule -DisplayName '$($rule.DisplayName)' -Direction $($rule.Direction) " +
            "-Protocol $($rule.Protocol) -LocalPort $($rule.LocalPort) -Profile $($rule.Profile) -Action $($rule.Action)"
        Write-Host 'Windows asks for administrator approval next.'
        Start-Process powershell -Verb RunAs -Wait -ArgumentList @('-NoProfile', '-Command', $cmd)
    }
    Write-Host 'Firewall rule added.'
}

# --- Commands -----------------------------------------------------------------------------------

function Invoke-Setup([string[]]$Arguments) {
    $options = Get-SetupOptions $Arguments
    Initialize-DockerPath
    $existing = Test-Path $script:EnvFile
    if ($existing) {
        $envLocal = Read-EnvLocal
        Write-Host 'laptop\.env.local exists: its secrets are kept.'
        $default = $envLocal['MANARA_ADDRESS']
    } else {
        $default = "$($env:COMPUTERNAME.ToLowerInvariant()).local"
    }
    if ($options.NonInteractive) {
        $address = $options.Address
        $makeAccounts = $true
        $ownerEmail = $options.OwnerEmail
        $ownerPassword = $options.OwnerPassword
        $demoPassword = $options.DemoPassword
    } else {
    Write-Host "The address customers type, e.g. $default (this laptop over mDNS) or its IP."
    $address = Read-Value 'Laptop address' $default
    while (-not (Test-ManaraAddress $address)) { $address = Read-Value 'A host name or IPv4 address, please' $default }

    $makeAccounts = (-not $existing) -or (Confirm-Action 'Create the owner and demo accounts now?')
    if ($makeAccounts) {
        $ownerEmail = Read-Value "The owner's email (your sign-in)" ''
        while ($ownerEmail -notmatch '^[^@\s]+@[^@\s]+\.[^@\s]+$') { $ownerEmail = Read-Value 'An email address, please' '' }
        $ownerPassword = Read-Secret "The owner's password" 10
        $demoPassword = Read-Secret 'One password for the demo users (demo-admin, demo-planner, demo-viewer)' 8
    }
    }

    if ($existing) {
        $moved = $envLocal['MANARA_ADDRESS'] -ne $address.ToLowerInvariant()
        if ($moved) { $envLocal = (Set-Address -EnvLocal $envLocal -Address $address -CaddyTemplate '').EnvLocal }
    } else {
        $envLocal = New-EnvLocal -Address $address
        $moved = $false
    }
    Write-EnvLocal $envLocal
    Write-RuntimeFiles $envLocal | Out-Null
    Write-Host 'Building the images (the first time takes several minutes)...'
    Invoke-Compose build db api frontend
    Start-Stack
    if ($moved) { Update-KeycloakAddress $envLocal }

    if ($makeAccounts) {
        Write-Host "Creating the owner's account..."
        Invoke-Platform @('owner', 'create', '--email', $ownerEmail, '--password-stdin') $ownerPassword
        Write-Host 'Creating the demo users...'
        Invoke-Platform @('demo-users', '--out', $script:DemoUsersFile, '--password-stdin') $demoPassword
    }
    if (-not $options.NonInteractive) { Add-FirewallRule }
    Show-Status
    Write-Host 'Next: manara.ps1 demo seed (the demo company).'
}

function Invoke-Up([string[]]$Arguments) {
    Initialize-DockerPath
    Write-RuntimeFiles (Read-EnvLocal) | Out-Null
    # --build: new images first, so the migrations run with the new code.
    if ($Arguments -contains '--build') { Invoke-Compose build db api frontend }
    Start-Stack @($Arguments | Where-Object { $_ -ne '--build' })
    Show-Status
}

function Update-KeycloakAddress($EnvLocal) {
    $kcadm = Get-KcadmAddressScript $EnvLocal['MANARA_ORIGIN']
    Invoke-InContainer 'keycloak' $kcadm
}

function Invoke-Address([string]$Address) {
    if (-not $Address) { throw 'Usage: manara.ps1 address <name-or-ip>' }
    Initialize-DockerPath
    $result = Set-Address -EnvLocal (Read-EnvLocal) -Address $Address -CaddyTemplate (Get-CaddyTemplate)
    Write-EnvLocal $result.EnvLocal
    Write-RuntimeFiles $result.EnvLocal | Out-Null
    # Keycloak is re-created with the new hostname, then bina-web's URIs follow; the api and worker
    # are re-created with the new issuer, and Caddy reloads its new site address.
    Sync-StackNetwork
    Invoke-Compose up -d --wait keycloak
    Invoke-InContainer 'keycloak' $result.KcadmScript
    Invoke-Compose up -d --wait --wait-timeout 900
    Invoke-Compose restart caddy
    Show-Status
}

function Show-Status {
    Initialize-DockerPath
    $envLocal = Read-EnvLocal
    Invoke-Compose ps --all --format 'table {{.Service}}\t{{.State}}\t{{.Status}}'
    $origin = $envLocal['MANARA_ORIGIN']
    Write-Host ''
    Write-Host "Open Project 3D AI: $origin" -ForegroundColor Green
    Write-Host "CA certificate:     $origin/manara-ca.crt  (also laptop\.state\manara-ca.crt)"
    Write-Host '  Customer devices either install that certificate as a trusted root, or accept'
    Write-Host '  the browser warning on the first visit.'
    Write-ExposureWarnings
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $composeArgs = Get-ComposeArgs
    $build = & docker @composeArgs exec -T api python -c 'from app.licensing._build import BUILD; print(BUILD)' 2>$null
    $ErrorActionPreference = $previous
    if ($build) {
        Write-Host "Build:              $build build (BINA_BUILD=$build): development licences only, not for production." -ForegroundColor Yellow
    } else {
        Write-Host 'Build:              dev build (BINA_BUILD=dev): development licences only, not for production. (api not running)' -ForegroundColor Yellow
    }
}

function Invoke-Backup {
    Initialize-DockerPath
    $envLocal = Read-EnvLocal
    $passphrase = Read-Secret 'Backup passphrase (needed to restore; it is not stored)' 12
    $name = Get-Date -Format 'yyyy-MM-dd_HHmmss'
    Write-Host 'The app pauses while the files are copied.'
    Sync-StackNetwork
    Invoke-Compose up -d --wait db
    Invoke-Compose stop api worker s3
    try {
        $env:MANARA_BACKUP_PASSPHRASE = $passphrase
        # laptop/.env.local goes in on stdin and is encrypted with the rest (review M-5).
        $envText = [System.IO.File]::ReadAllText($script:EnvFile)
        Invoke-ComposeWithInput $envText @('exec', '-T', '-e', 'MANARA_BACKUP_PASSPHRASE', 'db', 'bash', '/manara/backup.sh', $name)
    } finally {
        Remove-Item Env:\MANARA_BACKUP_PASSPHRASE -ErrorAction SilentlyContinue
        Invoke-Compose up -d --wait s3 api worker
    }
    Write-Host "Backup written to $(($envLocal['MANARA_BACKUP_ROOT'] -replace '/', '\'))\$name" -ForegroundColor Green
}

function Invoke-Restore([string]$Folder) {
    if (-not $Folder) { throw 'Usage: manara.ps1 restore <folder>  (a folder under the backup root)' }
    Initialize-DockerPath
    $envLocal = Read-EnvLocal
    $root = $envLocal['MANARA_BACKUP_ROOT'] -replace '/', '\'
    $name = Split-Path -Leaf $Folder.TrimEnd('\', '/')
    $dir = Join-Path $root $name
    if (-not (Test-Path (Join-Path $dir 'bina.dump.mbk'))) {
        throw "No Project 3D AI backup in $dir (restore reads backups from $root)."
    }
    Write-Host "This replaces ALL current data (companies, users, files) and laptop\.env.local with the backup $name." -ForegroundColor Yellow
    if ((Read-Host 'Type RESTORE to go on') -cne 'RESTORE') { Write-Host 'Nothing changed.'; return }
    $passphrase = Read-Secret 'Backup passphrase' 1 -Once
    Sync-StackNetwork
    Invoke-Compose up -d --wait db
    $stopped = $false
    try {
        $env:MANARA_BACKUP_PASSPHRASE = $passphrase
        # Every chunk of every part is authenticated first, while everything still runs: a wrong
        # passphrase or a changed byte stops here and changes nothing.
        Invoke-Compose exec -T -e MANARA_BACKUP_PASSPHRASE db bash /manara/restore.sh --check $name
        $restored = ConvertFrom-EnvText (Get-ComposeOutput exec -T -e MANARA_BACKUP_PASSPHRASE db bash /manara/restore.sh --env $name)
        Assert-EnvLocal $restored 'The backed-up .env.local'
        $stopped = $true
        Invoke-Compose stop caddy frontend api worker keycloak s3
        Invoke-Compose exec -T -e MANARA_BACKUP_PASSPHRASE db bash /manara/restore.sh $name
    } catch {
        if ($stopped) {
            Write-Host 'The restore did not complete; the services stay stopped. Fix the cause and run restore again.' -ForegroundColor Red
        } else {
            Write-Host 'Nothing was changed; Project 3D AI keeps running.' -ForegroundColor Red
        }
        throw
    } finally {
        Remove-Item Env:\MANARA_BACKUP_PASSPHRASE -ErrorAction SilentlyContinue
    }
    # The databases and Keycloak expect the backup's secrets. This laptop keeps its own address
    # and backup folder; init-manara.sh (in Start-Stack) resets the database passwords to match.
    $moved = $restored['MANARA_ADDRESS'] -ne $envLocal['MANARA_ADDRESS']
    if ($moved) { $restored = (Set-Address -EnvLocal $restored -Address $envLocal['MANARA_ADDRESS'] -CaddyTemplate '').EnvLocal }
    $restored['MANARA_BACKUP_ROOT'] = $envLocal['MANARA_BACKUP_ROOT']
    Write-EnvLocal $restored
    Write-RuntimeFiles $restored | Out-Null
    Start-Stack
    if ($moved) { Update-KeycloakAddress $restored }
    Show-Status
}

function Invoke-Demo([string[]]$Arguments) {
    if (-not $Arguments -or $Arguments[0] -notin @('seed', 'reset')) { throw 'Usage: manara.ps1 demo seed|reset [--force]' }
    Initialize-DockerPath
    $rest = if ($Arguments.Count -gt 1) { $Arguments[1..($Arguments.Count - 1)] } else { @() }
    # The seed waits on the worker for every step: with no live worker a reset would wipe and then
    # hang for ten minutes, leaving the demo empty. Its healthcheck reads the heartbeat file.
    $worker = Get-ComposeOutput ps --all --format '{{.State}} {{.Health}}' worker
    if (-not (Test-WorkerReady $worker)) {
        throw "The worker is not running with a fresh heartbeat ($($worker.Trim())). Run manara.ps1 up, wait until manara.ps1 status shows it healthy, then try again. Nothing was changed."
    }
    # The seed queues jobs and waits for the worker container to run them (no in-process drain).
    Invoke-Cli 'app.demo' (@($Arguments[0], '--users-json', $script:DemoUsersFile) + $rest)
}

function Show-Help { Get-Help $PSCommandPath -Detailed | Out-Host }

$script:ExitCode = 0

function Invoke-Manara([string]$Name, [string[]]$Rest) {
    <# Called as a statement (not captured), so docker keeps the console for prompts and output. #>
    $ErrorActionPreference = 'Stop'
    $global:OutputEncoding = $script:Utf8NoBom  # passwords on stdin keep non-ASCII characters
    if ($null -eq $Rest) { $Rest = @() }
    try {
        switch ($Name) {
            'setup' { Invoke-Setup $Rest }
            'up' { Invoke-Up $Rest }
            'down' { Initialize-DockerPath; Read-EnvLocal | Out-Null; Invoke-Compose down }
            'status' { Show-Status }
            'address' { Invoke-Address ($Rest | Select-Object -First 1) }
            'backup' { Invoke-Backup }
            'restore' { Invoke-Restore ($Rest | Select-Object -First 1) }
            'demo' { Invoke-Demo $Rest }
            { $_ -in @('company', 'owner', 'demo-users') } { Initialize-DockerPath; Read-EnvLocal | Out-Null; Invoke-Platform (@($Name) + $Rest) }
            'logs' { Initialize-DockerPath; Invoke-Compose (@('logs', '--tail', '200', '-f') + $Rest) }
            'firewall' { Add-FirewallRule }
            default { Show-Help }
        }
        $script:ExitCode = 0
    } catch {
        Write-Host "error: $($_.Exception.Message)" -ForegroundColor Red
        $script:ExitCode = 1
    }
}

if ($MyInvocation.InvocationName -ne '.') {
    Invoke-Manara $Command $args
    exit $script:ExitCode
}
