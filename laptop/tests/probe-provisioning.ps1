<#
.SYNOPSIS
    Probes what the manara-provisioning Keycloak client may grant (see probe_provisioning.py).
    Needs the laptop stack up. Run from the repo root:
    powershell -ExecutionPolicy Bypass -File laptop\tests\probe-provisioning.ps1
#>
. (Join-Path (Split-Path -Parent $PSScriptRoot) 'manara.ps1')
$ErrorActionPreference = 'Stop'
Initialize-DockerPath
Read-EnvLocal | Out-Null

# Role ids, read as the realm's master admin (the password comes from the container's own
# environment, never from a command line). kcadm's messages go to stderr, which shows on the
# console (it prints no secret), and set -e stops at the first failing call with its exit code.
$kc = @'
set -e
export KC_CLI_PASSWORD="$KC_BOOTSTRAP_ADMIN_PASSWORD"
K=/opt/keycloak/bin/kcadm.sh
A="--no-config --server http://localhost:8080/auth --realm master --user $KC_BOOTSTRAP_ADMIN_USERNAME"
ID=$($K get clients -r manara $A -q clientId=realm-management --fields id --format csv --noquotes)
printf '{"client":'
$K get clients/$ID/roles -r manara $A --fields id,name
printf ',"realm":'
$K get roles -r manara $A --fields id,name
printf '}'
'@
$b64 = [Convert]::ToBase64String($script:Utf8NoBom.GetBytes($kc))
$json = Get-ComposeOutput exec -T keycloak bash -c "echo $b64 | base64 -d | bash"
$file = Join-Path ([IO.Path]::GetTempPath()) ('roles-' + [guid]::NewGuid().ToString('N') + '.json')
try {
    [IO.File]::WriteAllText($file, $json, $script:Utf8NoBom)
    $probe = Join-Path $PSScriptRoot 'probe_provisioning.py'
    Invoke-Compose run --rm --no-deps -e ROLES_FILE=/tmp/roles.json -v "${probe}:/tmp/probe.py:ro" -v "${file}:/tmp/roles.json:ro" cli python /tmp/probe.py
} finally {
    if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file -Force }
}
